"""Spatial staging: who speaks to whom is not who they look at.

These tests pin the separation the production line kept collapsing: a character
can address someone while looking down at a letter, and the listener can stay
entirely offscreen.  Absence must render nothing and invent nothing.
"""

from __future__ import annotations

import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
from unittest.mock import patch

from tools import spatial_dialogue_contract as sdc
from tools.role_semantic_prompt_gate import SCHEMA, validate_role_semantics
from tools.sd2_provider_prompt_renderer import _role_line


def row(**overrides):
    base = {
        "schema": SCHEMA,
        "status": "PASS",
        "shot_id": "E99-S01-01",
        "primary_actor": "陈迹",
        "primary_actor_kind": "CHARACTER",
        "dialogue_speaker": "陈迹",
        "dialogue_listener": "王龙",
        "dialogue_mode": "ADDRESSED_SPEECH",
        "action_patient": "",
        "entity_states": {"陈迹": "一字一句报出暗号", "王龙": "站在旁边闭口"},
        "entity_presence": {
            "陈迹": "VISIBLE_AND_IDENTITY_LOCKED",
            "王龙": "VISIBLE_AND_IDENTITY_LOCKED",
        },
        "forbidden_role_swaps": True,
        "unresolved": [],
    }
    base.update(overrides)
    return base


class SpatialValidationTests(unittest.TestCase):
    def test_fields_absent_is_legal_and_renders_nothing(self):
        value = row()
        self.assertEqual(sdc.validate(value), [])
        self.assertEqual(sdc.render_zh(value), "")
        self.assertNotIn("视线", _role_line(value))

    def test_speaking_to_someone_while_looking_at_an_object_is_legal(self):
        value = row(
            speaker_facing_direction="身体转向王龙",
            speaker_gaze_target="落在手中的药方",
            entity_states={"陈迹": "低头看药方说话", "王龙": "站在旁边闭口", "药方": "被展开"},
            entity_presence={
                "陈迹": "VISIBLE_AND_IDENTITY_LOCKED",
                "王龙": "VISIBLE_AND_IDENTITY_LOCKED",
                "药方": "VISIBLE_AND_IDENTITY_LOCKED",
            },
        )
        self.assertEqual(sdc.validate(value), [])
        clause = sdc.render_zh(value)
        self.assertIn("陈迹身体转向王龙", clause)
        self.assertIn("陈迹的视线落在手中的药方", clause)
        self.assertNotIn("王龙的视线", clause)

    def test_no_spatial_declaration_at_all_is_legal_even_with_an_offscreen_listener(self):
        # Absence must never break an in-production contract: E66 VU030 declares
        # an offscreen listener with no staging fields at all.
        value = row(
            entity_states={"陈迹": "报出暗号"},
            entity_presence={"陈迹": "VISIBLE_AND_IDENTITY_LOCKED", "王龙": "ABSENT_REFERENCE_ONLY"},
        )
        self.assertEqual(sdc.validate(value), [])
        self.assertEqual(sdc.render_zh(value), "")

    def test_declared_staging_with_an_offscreen_listener_requires_a_visual_cue(self):
        without = row(
            speaker_facing_direction="身体略转向画左门外",
            entity_states={"陈迹": "报出暗号"},
            entity_presence={"陈迹": "VISIBLE_AND_IDENTITY_LOCKED", "王龙": "ABSENT_REFERENCE_ONLY"},
        )
        self.assertIn("SPATIAL_OFFSCREEN_LISTENER_WITHOUT_VISUAL_CUES", sdc.validate(without))
        with_cue = dict(without, offscreen_listener_visual_cues="陈迹说完后视线扫向画左门外")
        self.assertEqual(sdc.validate(with_cue), [])
        self.assertIn("画内视觉线索", sdc.render_zh(with_cue))

    def test_offscreen_cue_on_a_visible_listener_is_a_contradiction(self):
        value = row(offscreen_listener_visual_cues="看向画外")
        self.assertIn("SPATIAL_OFFSCREEN_CUES_FOR_VISIBLE_LISTENER", sdc.validate(value))

    def test_gaze_at_an_unregistered_target_fails(self):
        value = row(speaker_gaze_target="落在第三个人的脸上")
        self.assertIn(
            "SPATIAL_GAZE_TARGET_UNREGISTERED:speaker_gaze_target:落在第三个人的脸上",
            sdc.validate(value),
        )

    def test_camera_and_offscreen_sentinels_are_legal_targets(self):
        for sentinel in ("CAMERA", "OFFSCREEN_LEFT"):
            value = row(speaker_gaze_target=sentinel)
            self.assertEqual(sdc.validate(value), [], sentinel)

    def test_listener_fields_without_a_listener_fail(self):
        value = row(dialogue_listener="", listener_gaze_target="落在陈迹脸上")
        self.assertIn(
            "SPATIAL_LISTENER_FIELD_WITHOUT_LISTENER:listener_gaze_target",
            sdc.validate(value),
        )

    def test_speaker_facing_without_a_speaker_fails(self):
        value = row(dialogue_speaker="", speaker_facing_direction="身体转向门口")
        self.assertIn("SPATIAL_SPEAKER_FACING_WITHOUT_SPEAKER", sdc.validate(value))


class SpatialRenderingTests(unittest.TestCase):
    def test_sd2_role_line_carries_the_declared_staging(self):
        value = row(
            speaker_facing_direction="身体转向王龙",
            listener_position_relative_to_speaker="坐在陈迹右侧约一米",
            listener_gaze_target="落在陈迹脸上",
        )
        line = _role_line(value)
        self.assertIn("陈迹身体转向王龙", line)
        self.assertIn("王龙坐在陈迹右侧约一米", line)
        self.assertIn("王龙的视线落在陈迹脸上", line)

    def test_english_clause_uses_provider_labels_not_chinese_names(self):
        value = row(
            speaker_facing_direction="身体转向王龙",
            speaker_gaze_target="落在药方上",
            entity_states={"陈迹": "报暗号", "王龙": "闭口", "药方": "被展开"},
        )
        clause = sdc.render_en(value, speaker_label="SUBJECT_1", listener_label="SUBJECT_2")
        self.assertIn("SUBJECT_1", clause)
        self.assertNotIn("陈迹", clause)

    def test_role_gate_reports_spatial_contradictions(self):
        value = row(offscreen_listener_visual_cues="看向画外")
        failures = validate_role_semantics(
            {"episode": "E99", "role_semantic_disambiguation": value},
            prompt_text="anything",
            required_from_episode=48,
        )
        self.assertTrue(any("SPATIAL_OFFSCREEN_CUES_FOR_VISIBLE_LISTENER" in item for item in failures))


class AuthoredMapBlockingTests(unittest.TestCase):
    """Exercise the actual subspace producer and final keyframe renderer."""

    @classmethod
    def setUpClass(cls):
        runtime_tools = Path(__file__).resolve().parents[2] / 'lines/nalu/runtime/tools'
        sys.path.insert(0, str(runtime_tools))
        import build_nalu_preproduction
        import build_keyframe_manifest
        cls.pre = build_nalu_preproduction
        cls.kf = build_keyframe_manifest

    def fixture(self, authored=True, spatial=True):
        shots = []
        declarations = {}
        for n, (actor, listener, facing, x) in enumerate([
                ('甲', '乙', 'east', 3), ('乙', '甲', 'west', 7)], 1):
            sid = f'E99-S01-{n:02}'
            role = row(shot_id=sid, dialogue_speaker=actor, dialogue_listener=listener,
                       dialogue_speaker_id=actor, dialogue_listener_id=listener,
                       primary_actor=actor, entity_names={'甲': '甲', '乙': '乙'},
                       entity_states={actor: '坐在原位', listener: '坐在画外'},
                       entity_presence={actor: 'VISIBLE_AND_IDENTITY_LOCKED', listener: 'OFFSCREEN_PRESENT'})
            if spatial:
                role.update(speaker_facing_direction=f'身体朝向{listener}', speaker_gaze_target=listener,
                            offscreen_listener_visual_cues='画内眼线指向画外对方')
            shots.append({'shot_id': sid, 'scene_id': 'E99-S01', 'shot_size': '中近景',
                          'target_seconds': 4, 'entry_state': f'{actor}坐着尚未开口',
                          'completion_state': f'{actor}说完停口', 'camera': '固定机位', 'axis': 'AXIS-A',
                          'prompt_spec': {'camera': '固定机位', 'role_semantic_disambiguation': role,
                                          'cast': [{'character_id': actor, 'character': actor}],
                                          'scene_state': {}, 'visual_design': {}, 'space': {}}})
            declarations[sid] = {'characters': [
                {'character_id': actor, 'character': actor, 'zone_id': 'ZONE-1',
                 'position': [x, 5], 'facing': facing}]}
        mapping = {'scene_id': 'E99-S01', 'room_id': 'ROOM-1', 'zone_ids': ['ZONE-1']}
        if authored:
            mapping['shot_blocking'] = declarations
        gsm = {'episode_global_space_map_id': 'GLOBAL-E99', 'space_maps': [{
            'global_space_map_id': 'PLACE-1', 'scene_mappings': [mapping], 'rooms': [{
                'room_id': 'ROOM-1', 'zones': [{'zone_id': 'ZONE-1', 'name': '平地',
                    'polygon': [[0, 0], [10, 0], [10, 10], [0, 10]]}],
                'axes': [{'axis_id': 'AXIS-A', 'endpoint_a': [0, 5], 'endpoint_b': [10, 5]}],
                'fixed_elements': [], 'camera_positions': [{
                    'angle_id': 'ANGLE-1', 'name': '固定机位', 'zone_id': 'ZONE-1',
                    'position': [5, 1], 'facing': 'north', 'axis_id': 'AXIS-A'}]}]}]}
        return {'shots': shots, 'character_entities': [], 'visual_culture_contract': {}}, gsm, mapping

    def test_reverse_shots_keep_authored_position_and_facing_in_final_prompts(self):
        contract, gsm, _ = self.fixture()
        before = deepcopy((contract, gsm))
        tasks, _ = self.pre.build_subspace_tasks(contract, self.pre.SpaceIndex(gsm), 'E99')
        inputs = SimpleNamespace(episode='E99', contract=contract, visual_culture={},
            shots={s['shot_id']: s for s in contract['shots']},
            subspace_tasks={t['unit_id']: t for t in tasks},
            wardrobe_by_character={}, place_maps={'PLACE-1': gsm['space_maps'][0]})
        for n, (actor, listener, facing, x) in enumerate([
                ('甲', '乙', 'east', 3), ('乙', '甲', 'west', 7)]):
            blocking = tasks[n]['blocking']['characters']
            self.assertEqual(len(blocking), 1)
            self.assertEqual(blocking[0]['position'], [x, 5])
            self.assertEqual(blocking[0]['facing'], facing)
            self.assertEqual(blocking[0]['derived_from'], 'AUTHORED_GSM_SHOT_BLOCKING')
            bindings = [{'role': 'character', 'entity_id': actor, 'entity_name': actor}]
            with patch.object(self.kf, 'keyframe_eyeline', side_effect=AssertionError('default eyeline used')):
                prompt = self.kf.build_prompt(inputs, contract['shots'][n]['shot_id'],
                                             bindings, [actor], {}, [])
            self.assertIn(f'朝向 {facing}', prompt)
            self.assertNotIn('朝向 south', prompt)
            self.assertIn(f'{actor}身体朝向{listener}', prompt)
            self.assertIn(f'{actor}的视线{listener}', prompt)
            self.assertEqual(prompt.count('空间对话（作者声明）'), 1)
        self.assertEqual(before, (contract, gsm))

    def test_declared_dialogue_without_geometry_never_defaults_to_camera(self):
        contract, gsm, _ = self.fixture(authored=False)
        with self.assertRaisesRegex(ValueError, 'AUTHORING_REQUIRED:shot_blocking.characters'):
            self.pre.build_subspace_tasks(contract, self.pre.SpaceIndex(gsm), 'E99')

    def test_unstamped_legacy_layout_is_unchanged(self):
        contract, gsm, _ = self.fixture(authored=False, spatial=False)
        tasks, _ = self.pre.build_subspace_tasks(contract, self.pre.SpaceIndex(gsm), 'E99')
        self.assertEqual(tasks[0]['blocking']['characters'][0]['position'], [5.0, 5.0])
        self.assertEqual(tasks[0]['blocking']['characters'][0]['facing'], 'south')

    def test_invalid_authored_geometry_is_rejected_not_replaced(self):
        for mutate, failure in [
            (lambda r: r.update(character_id='画外听者'), 'VISIBLE_CAST_MISMATCH'),
            (lambda r: r.update(zone_id='OTHER'), 'ZONE_INVALID'),
            (lambda r: r.update(position=[float('nan'), 5]), 'POSITION_INVALID'),
            (lambda r: r.update(position=[30, 5]), 'POSITION_OUTSIDE_ZONE'),
            (lambda r: r.pop('facing'), 'FACING_INVALID'),
            (lambda r: r.update(character='错误名字'), 'CHARACTER_NAME_MISMATCH'),
        ]:
            with self.subTest(failure=failure):
                contract, gsm, mapping = self.fixture()
                mutate(mapping['shot_blocking']['E99-S01-01']['characters'][0])
                with self.assertRaisesRegex(ValueError, failure):
                    self.pre.build_subspace_tasks(contract, self.pre.SpaceIndex(gsm), 'E99')

    def test_duplicate_visible_character_and_invalid_spatial_role_fail(self):
        contract, gsm, mapping = self.fixture()
        rows = mapping['shot_blocking']['E99-S01-01']['characters']
        rows.append(deepcopy(rows[0]))
        with self.assertRaisesRegex(ValueError, 'VISIBLE_CAST_MISMATCH'):
            self.pre.build_subspace_tasks(contract, self.pre.SpaceIndex(gsm), 'E99')
        contract, gsm, _ = self.fixture()
        contract['shots'][0]['prompt_spec']['role_semantic_disambiguation']['dialogue_speaker'] = ''
        with self.assertRaisesRegex(ValueError, 'SPATIAL_DIALOGUE_INVALID'):
            self.pre.build_subspace_tasks(contract, self.pre.SpaceIndex(gsm), 'E99')


class H3SpatialFinalProjectionTests(unittest.TestCase):
    """Synthetic fixtures exercise the real compiler and both final H3 renderers."""

    @staticmethod
    def compiled_fixture(style):
        from tools.tests.test_shared_video_execution_compiler import _unit
        from tools.h3_provider_english_contract import bind_h3_provider_english_contract
        unit = _unit('MiniMax-H3')
        if style:
            unit['h3_prompt_style'] = style
        role = unit['ordered_prompt_specs'][0]['role_semantic_disambiguation']
        role.update(dialogue_speaker='蒙面人', dialogue_speaker_id='CHAR-MASKED',
                    dialogue_listener='陈迹', dialogue_listener_id='CHAR-CHENJI', lip_owner_id='CHAR-MASKED',
                    entity_names={'CHAR-MASKED': '蒙面人', 'CHAR-CHENJI': '陈迹'},
                    speaker_facing_direction='身体朝向陈迹', speaker_gaze_target='OFFSCREEN_DOWN',
                    listener_position_relative_to_speaker='站在蒙面人左侧',
                    listener_facing_direction='身体朝向蒙面人', listener_gaze_target='OFFSCREEN_DOWN')
        translated = {
            'speaker_facing_direction': 'The attacker turns the torso toward Chen Ji',
            'speaker_gaze_target': 'The attacker looks down at the floor',
            'listener_position_relative_to_speaker': 'Chen Ji stands to the left of the attacker',
            'listener_facing_direction': 'Chen Ji faces the attacker',
            'listener_gaze_target': 'Chen Ji looks downward',
        }
        bind_h3_provider_english_contract(unit, {
            'identity_prop_fact': 'Chen Ji and a masked attacker, one blade and one table',
            'space_weather_fact': 'Night inn by the north window',
            'beats': [{'entry_state': 'attacker lands; Chen stands', 'primary_action': 'attacker thrusts blade hard',
                       'contact_point': 'blade strikes left forearm', 'force_feedback': 'Chen recoils into table',
                       'exit_state': 'Chen reaches table corner', 'microexpression_cue': 'pupils tighten once'}],
            'sounds': {'ambience': ['rain outside'], 'foley': ['cloth and wood friction'],
                       'action_sound': ['blade whoosh and impact']},
            'environment_motion': [], 'negative_constraints': ['No extra people', 'No malformed limbs'],
            'spatial_dialogue': [translated],
        })
        return unit, translated

    def test_real_compiler_preserves_each_declared_field_and_covers_actual_text(self):
        from tools.video_prompt_compiler import compile_model_prompt, compile_receipt
        from tools.video_execution_plan_compiler import compile_video_execution_plan
        from tools.h3_english_contract_io import request_row
        for style in ('', 'DIRECTOR_PROMPT_V2'):
            with self.subTest(style=style):
                unit, translated = self.compiled_fixture(style)
                before = deepcopy(unit)
                plan = compile_video_execution_plan(unit)
                self.assertTrue(request_row(unit, plan)['source']['spatial_dialogue'])
                prompt = compile_model_prompt(unit)
                receipt = compile_receipt(unit['unit_id'])['provider_semantic_coverage_receipt']
                self.assertEqual(unit, before)
                self.assertEqual(receipt['status'], 'PASS')
                coverage = {row['fact_id']: row['covered'] for row in receipt['coverage_rows']}
                for key, value in translated.items():
                    self.assertEqual(prompt.count(value), 1)
                    self.assertTrue(coverage[f'SPATIAL_DIALOGUE.1.{key.upper()}'])

    def test_missing_translation_or_wrong_shot_fails_without_generic_fallback(self):
        from tools.video_prompt_compiler import compile_model_prompt
        for style in ('', 'DIRECTOR_PROMPT_V2'):
            for change, error in (
                (lambda row: row.pop('speaker_gaze_target'), 'SPATIAL_FIELD_MISSING'),
                (lambda row: row.update(speaker_gaze_target=''), 'SPATIAL_FIELD_MISSING'),
                (lambda row: row.update(speaker_gaze_target=['down']), 'SPATIAL_FIELD_MISSING'),
                (lambda row: row.update(speaker_gaze_target='看向地面'), 'CONTRACT_CJK'),
                (lambda row: row.update(shot_id='ANOTHER-SHOT'), 'SPATIAL_SHOT_MISMATCH'),
            ):
                with self.subTest(style=style, error=error):
                    unit, _ = self.compiled_fixture(style)
                    change(unit['h3_provider_english_contract']['spatial_dialogue'][0])
                    with self.assertRaisesRegex(ValueError, error):
                        compile_model_prompt(unit)

    def test_coverage_rejects_a_declared_field_removed_from_final_text(self):
        from tools import h3_provider_prompt_renderer as renderer
        from tools.video_prompt_compiler import compile_model_prompt
        original = renderer.spatial_staging_by_source
        for style in ('', 'DIRECTOR_PROMPT_V2'):
            unit, translated = self.compiled_fixture(style)
            def drop_gaze(plan, contract):
                rows = original(plan, contract)
                rows[1]['clause'] = rows[1]['clause'].replace(translated['speaker_gaze_target'], '')
                return rows  # retain the evidence, but deliberately omit its actual text
            with self.subTest(style=style), patch.object(renderer, 'spatial_staging_by_source', drop_gaze):
                with self.assertRaisesRegex(ValueError, 'FACT_UNCOVERED:.*SPATIAL_DIALOGUE.1.SPEAKER_GAZE_TARGET'):
                    compile_model_prompt(unit)

    def test_explicit_gaze_removes_only_generated_defaults_not_dialogue(self):
        from tools.tests.test_h3_director_prompt_v2 import fixture
        from tools.h3_provider_prompt_renderer import render_h3_prompt
        for style in (False, True):
            unit, plan = fixture(style=style)
            baseline, _ = render_h3_prompt(unit, plan)
            source = {'speaker_facing_direction': '身体朝向贝塔', 'speaker_gaze_target': 'OFFSCREEN_DOWN',
                      'listener_gaze_target': 'OFFSCREEN_DOWN'}
            english = {'speaker_facing_direction': 'Alpha turns the torso toward Beta',
                       'speaker_gaze_target': 'Alpha looks down at the table',
                       'listener_gaze_target': 'Beta looks down at the floor'}
            unit['ordered_prompt_specs'][0]['role_semantic_disambiguation'].update(source)
            plan['role_bindings'][0]['spatial_dialogue'] = source
            unit['h3_provider_english_contract']['spatial_dialogue'] = [english]
            before = deepcopy((unit, plan))
            prompt, receipt = render_h3_prompt(unit, plan)
            self.assertEqual((unit, plan), before)
            self.assertEqual(receipt['status'], 'PASS')
            self.assertIn('looks just off the lens', baseline)
            self.assertNotIn('looks just off the lens', prompt)
            self.assertNotIn("holding Alpha's gaze", prompt)
            self.assertEqual(prompt.count('<d>[Chinese] 你好。</d>'), 1)
            for value in english.values():
                self.assertIn(value, prompt)

    def test_sparse_multibeat_spatial_is_bound_to_source_not_filtered_row_number(self):
        from tools.tests.test_h3_shot_scope_v1 import A, B, build
        from tools.h3_provider_prompt_renderer import render_h3_prompt
        for style in ('', 'DIRECTOR_PROMPT_V2'):
            unit, plan = build([{'cast': [A, B], 'speaker': A} for _ in range(3)])
            if style:
                unit['h3_prompt_style'] = style
            translations = []
            for index, target in ((1, 'the floor'), (2, 'the window')):
                source = {'speaker_gaze_target': 'OFFSCREEN_DOWN' if index == 1 else 'OFFSCREEN_LEFT'}
                unit['ordered_prompt_specs'][index]['role_semantic_disambiguation'].update(source)
                plan['role_bindings'][index]['spatial_dialogue'] = source
                translations.append({'shot_id': plan['role_bindings'][index]['shot_id'],
                                     'speaker_gaze_target': f'Alpha looks toward {target}'})
            unit['h3_provider_english_contract']['spatial_dialogue'] = translations
            prompt, receipt = render_h3_prompt(unit, plan)
            lines = ([line for line in prompt.splitlines() if line.startswith(('[0s-', '[3s-', '[6s-'))]
                     if not style else [line for line in prompt.splitlines() if line.startswith(('0–3 s:', '3–6 s:', '6–9 s:'))])
            self.assertEqual(len(lines), 3, prompt)
            self.assertNotIn('Staging:', lines[0])
            self.assertIn('Alpha looks toward the floor', lines[1])
            self.assertNotIn('Alpha looks toward the window', lines[1])
            self.assertIn('Alpha looks toward the window', lines[2])
            facts = {row['fact_id'] for row in receipt['provider_semantic_coverage_receipt']['coverage_rows']}
            self.assertIn('SPATIAL_DIALOGUE.2.SPEAKER_GAZE_TARGET', facts)
            self.assertIn('SPATIAL_DIALOGUE.3.SPEAKER_GAZE_TARGET', facts)
            self.assertNotIn('SPATIAL_DIALOGUE.1.SPEAKER_GAZE_TARGET', facts)

    def test_offscreen_listener_cue_is_preserved_without_adding_a_visible_listener(self):
        from tools.tests.test_h3_shot_scope_v1 import A, build
        from tools.h3_provider_prompt_renderer import render_h3_prompt
        for style in ('', 'DIRECTOR_PROMPT_V2'):
            unit, plan = build([{'cast': [A], 'speaker': A}])
            if style:
                unit['h3_prompt_style'] = style
            source = {'offscreen_listener_visual_cues': '画内人物对画外门口说话'}
            plan['role_bindings'][0]['spatial_dialogue'] = source
            unit['h3_provider_english_contract']['spatial_dialogue'] = [{
                'offscreen_listener_visual_cues': 'Alpha addresses the offscreen doorway; the listener stays unseen'}]
            prompt, _ = render_h3_prompt(unit, plan)
            self.assertIn('Alpha addresses the offscreen doorway; the listener stays unseen', prompt)
            self.assertEqual(len(unit['ordered_prompt_specs'][0]['cast']), 1)
            self.assertNotIn('Beta', prompt)

    def test_mixed_staging_default_uses_current_spec_not_first_same_speaker(self):
        from tools.tests.test_h3_shot_scope_v1 import A, B, build
        from tools.tests.test_h3_director_prompt_v2 import CAMERA
        from tools.h3_provider_prompt_renderer import render_h3_prompt
        for style in ('', 'DIRECTOR_PROMPT_V2'):
            unit, plan = build([{'cast': [A, B], 'speaker': A} for _ in range(2)], camera_plan=CAMERA)
            if style:
                unit['h3_prompt_style'] = style
            unit['character_entities'] = [{'character_id': A, 'english_name': 'Alpha'},
                                          {'character_id': B, 'english_name': 'Beta'}]
            for index, side in enumerate(('left', 'right')):
                unit['ordered_prompt_specs'][index]['role_semantic_disambiguation'].update(
                    dialogue_speaker_id=A, dialogue_listener_id=B, dialogue_listener_screen_side=side)
            plan['role_bindings'][0]['spatial_dialogue'] = {'speaker_gaze_target': 'OFFSCREEN_DOWN'}
            unit['h3_provider_english_contract']['spatial_dialogue'] = [
                {'speaker_gaze_target': 'Alpha looks at the floor'}]
            prompt, _ = render_h3_prompt(unit, plan)
            self.assertIn('Alpha looks at the floor', prompt)
            self.assertIn('Alpha looks just off the lens to the right, at Beta', prompt)
            self.assertNotIn('Alpha looks just off the lens to the left', prompt)

    def test_staging_requires_an_unambiguous_source_beat_but_no_new_legacy_requirement(self):
        from tools.tests.test_h3_director_prompt_v2 import fixture
        from tools.h3_provider_prompt_renderer import render_h3_prompt, spatial_staging_by_source
        self.assertEqual(spatial_staging_by_source({'beats': [{}]}, {}), {})
        for invalid in (None, 0, 2, True, '1'):
            unit, plan = fixture()
            plan['role_bindings'][0]['spatial_dialogue'] = {'speaker_gaze_target': 'OFFSCREEN_DOWN'}
            unit['h3_provider_english_contract']['spatial_dialogue'] = [
                {'speaker_gaze_target': 'Alpha looks at the floor'}]
            plan['beats'][0]['source_index'] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'H3_SPATIAL_SOURCE_INDEX_INVALID'):
                render_h3_prompt(unit, plan)

    def test_position_only_authoring_does_not_invent_mutual_eye_contact(self):
        from tools.tests.test_h3_director_prompt_v2 import fixture
        from tools.h3_provider_prompt_renderer import render_h3_prompt
        unit, plan = fixture()
        plan['role_bindings'][0]['spatial_dialogue'] = {'listener_position_relative_to_speaker': '在说话人后方'}
        unit['h3_provider_english_contract']['spatial_dialogue'] = [
            {'listener_position_relative_to_speaker': 'Beta stands behind Alpha'}]
        prompt, _ = render_h3_prompt(unit, plan)
        self.assertIn('Beta stands behind Alpha', prompt)
        self.assertIn('Beta listens without speaking.', prompt)
        self.assertNotIn('looks just off the lens', prompt)
        self.assertNotIn("holding Alpha's gaze", prompt)


if __name__ == "__main__":
    unittest.main()
