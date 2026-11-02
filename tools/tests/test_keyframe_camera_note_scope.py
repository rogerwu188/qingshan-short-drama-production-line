"""K070 KEYFRAME_CAMERA_NOTE_SCOPE: 机位说明 must not carry other shots bound to the same angle.

E10 S5 Q1: the inherited angle label lists the shot_size／camera of every shot on that angle,
so E10-S03-03 / S10-01 / S05-01 keyframes drew another shot's box, covered mouth and end state.
"""
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"))
import build_keyframe_manifest as bkm  # noqa: E402

POLICY = bkm.load_camera_note_policy()

# E10-S03-03 as compiled from disk (angle ANGLE-XU-HOUSE-INT-09 is shared with E10-S17-04).
SP_TASK = {"angle_id": "ANGLE-XU-HOUSE-INT-09"}
SUBSPACE = {
    "angle_id": "ANGLE-XU-HOUSE-INT-09",
    "axis_id": "AXIS-XU-HOUSE-INT-SOUTH-NORTH",
    "camera_position": [424.0, 28.9],
    "camera_facing": "north",
    "screen_direction": "A_BOTTOM_B_TOP",
    "authored_camera_note": "特写／特写横摇到愕然的许岳平；中近景／50mm环绕拄杖探身盯着木盒的刘老头（E10-S03-03、E10-S17-04）",
}
SHOT = {"shot_id": "E10-S03-03", "shot_size": "特写"}
SPEC = {"camera": "特写／特写横摇到愕然的许岳平；机位 ANGLE-XU-HOUSE-INT-09，轴线 AXIS-XU-HOUSE-INT-SOUTH-NORTH，子空间 SUBSPACE-E10-S03-03"}


class CameraNoteScopeTests(unittest.TestCase):
    def test_still_camera_uses_start_geometry_not_video_action_or_terminal_framing(self):
        spec = {'camera': '保持全身构图，人物随后坐下，摄影机追到终点',
                'camera_plan': {'shot_scale': 'WIDE', 'camera_height': 'EYE_LEVEL',
                    'camera_side': 'AXIS_A', 'lens_mm': 50,
                    'start_framing': '双人全身画框，上界留头顶余量，下界包括原站位附近地面。摄影机位置、焦距、朝向与取景边界全程不变。',
                    'end_framing': '两人已坐地，摄影机追到终点',
                    'lens_intent': '保持原焦距，先站立后坐下',
                    'motion_family': 'LOCKED', 'motion_direction': 'NONE'}}
        before = deepcopy(spec)
        text = bkm.keyframe_camera_text(spec, 'WIDE')
        for wanted in ('WIDE', 'EYE_LEVEL', 'AXIS_A', '50mm', '双人全身画框',
                       '上界留头顶余量', '下界包括原站位附近地面', '摄影机位置、焦距、朝向与取景边界固定'):
            self.assertIn(wanted, text)
        for leak in ('保持', '全程', '两人已坐地', '先站立后坐下', '摄影机追到终点'):
            self.assertNotIn(leak, text)
        note = bkm.scoped_camera_note(SP_TASK, SUBSPACE, SHOT, spec, POLICY)
        self.assertIn('双人全身画框', note)
        self.assertNotIn('人物随后坐下', note)
        self.assertEqual(spec, before)

    def test_static_camera_projection_keeps_authored_coverage_for_moving_shot(self):
        spec = {'camera': '摄影机向右跟随，人物已进入车斗',
                'camera_plan': {'shot_scale': 'WIDE', 'camera_height': 'EYE_LEVEL',
                    'camera_side': 'AXIS_A', 'lens_mm': 35, 'motion_family': 'TRACK',
                    'motion_direction': 'LEFT_TO_RIGHT',
                    'start_framing': '人物在墙边，肩侧猫可见；全身与右方车沿、落脚区在画内。',
                    'end_framing': '人物已进入车斗'}}
        text = bkm.keyframe_camera_text(spec, 'WIDE')
        self.assertIn('人物在墙边', text)
        self.assertIn('全身与右方车沿、落脚区', text)
        self.assertNotIn('向右跟随', text)
        self.assertNotIn('人物已进入车斗', text)
        self.assertNotIn('锁定机位', text)  # a static projection must not rewrite the video move

    def test_static_camera_projection_does_not_strip_arbitrary_motion_words(self):
        spec = {'camera_plan': {'start_framing': '人物保持前进', 'shot_scale': 'MEDIUM'}}
        self.assertIn('保持前进', bkm.keyframe_camera_text(spec, 'MEDIUM'))
        self.assertEqual(bkm.has_forbidden_word(bkm.keyframe_camera_text(spec, 'MEDIUM')), '保持')
        with self.assertRaisesRegex(ValueError, 'KEYFRAME_CAMERA_START_FRAMING_REQUIRED'):
            bkm.keyframe_camera_text({'camera': '视频终点', 'camera_plan': {'shot_scale': 'WIDE'}}, 'WIDE')

    def test_static_weather_projection_keeps_entry_predicate_not_motion(self):
        self.assertEqual(bkm.entry_weather_text("未写降水；街地保持干燥可辨"), "未写降水；街地干燥可辨")
        self.assertEqual(bkm.entry_weather_text("地面保持湿润"), "地面湿润")
        for value in ("持续下雨", "保持前进", "连续闪电", "保持干燥，随后持续下雨"):
            self.assertIsNotNone(bkm.has_forbidden_word(bkm.entry_weather_text(value)))

    def test_policy_gates_e11_onward_and_keeps_e01_e10_legacy(self):
        self.assertEqual(POLICY.get("schema"), bkm.CAMERA_NOTE_POLICY_SCHEMA)
        start = int(POLICY["active_from_episode"])
        self.assertEqual(start, 11)
        for episode in ("E01", "E09", "E10"):
            self.assertFalse(bkm.camera_note_scoped(episode))
        self.assertTrue(bkm.camera_note_scoped("E11"))
        self.assertTrue(bkm.camera_note_scoped("E12"))
        self.assertFalse(bkm.camera_note_scoped("E11", {}))  # missing policy = legacy

    def test_scoped_note_has_geometry_and_only_this_shot(self):
        note = bkm.scoped_camera_note(SP_TASK, SUBSPACE, SHOT, SPEC, POLICY)
        for token in ("ANGLE-XU-HOUSE-INT-09", "[424.0, 28.9]", "north",
                      "AXIS-XU-HOUSE-INT-SOUTH-NORTH", "A_BOTTOM_B_TOP", "景别 特写",
                      "本镜：特写／特写横摇到愕然的许岳平"):
            self.assertIn(token, note)
        for leaked in ("盯着木盒", "刘老头", "E10-S17-04", "E10-S03-03", "子空间"):
            self.assertNotIn(leaked, note)

    def test_own_camera_text_strips_machine_suffix_and_falls_back(self):
        self.assertEqual(bkm.own_camera_text(SPEC["camera"], "特写"), "特写／特写横摇到愕然的许岳平")
        self.assertEqual(bkm.own_camera_text("", "中景"), "中景")
        self.assertEqual(bkm.own_camera_text(None, None), "无")


class AuthoredEntrySubjectTests(unittest.TestCase):
    def test_entry_visibility_helper_is_shared_and_fail_closed(self):
        from tools.prop_state_contract import prop_visible_at_entry
        self.assertIs(bkm.prop_visible_at_entry, prop_visible_at_entry)
        self.assertTrue(prop_visible_at_entry({}))
        self.assertTrue(prop_visible_at_entry({'visibility_scope': 'VISIBLE_AT_START',
                                             'state': {'visibility_scope': 'HIDDEN_UNTIL_ACTION'}}))
        for scope in ('HIDDEN_UNTIL_ACTION', 'APPEARS_LATER', 'OFFSCREEN_PRESENT',
                      'OFFSCREEN', 'REFERENCE_ONLY', 'ABSENT_REFERENCE_ONLY'):
            with self.subTest(scope=scope):
                self.assertFalse(prop_visible_at_entry({'visibility_scope': scope}))
                self.assertFalse(prop_visible_at_entry({'state': {'visibility_scope': scope}}))
        with self.assertRaisesRegex(ValueError, 'PROP_ENTRY_VISIBILITY_UNKNOWN'):
            prop_visible_at_entry({'prop_id': 'PROP-X', 'visibility_scope': 'MAYBE'})

    def prop(self, pid='PROP-CAT', name='猫', visibility='VISIBLE_AT_START', position='窗内沿'):
        return {'prop_id': pid, 'prop': name, 'visibility_scope': visibility,
                'state': {'entry': {'owner': '自主生物', 'hand': '前爪在窗内沿',
                                    'position': position, 'disposition': '后腿仍在窗沿'},
                          'exit': {'position': '柜台', 'disposition': '已经落地'}}}

    def test_nonhuman_framing_does_not_request_human_portrait(self):
        inputs = SimpleNamespace(contract={'camera_grammar_policy': 'CAMERA_GRAMMAR_V1'}, episode='E99')
        for size in ('CLOSE_UP', 'MEDIUM'):
            rule = bkm.keyframe_framing_rule(inputs, {'shot_size': size}, {'cast': []})
            self.assertEqual(rule['subject_kind'], 'NON_CHARACTER')
            self.assertNotIn('头肩', rule['picture_range_zh'])
            self.assertNotIn('腰部', rule['picture_range_zh'])
            self.assertNotIn('人物占满', bkm.fixed_elements_prompt_line(rule, 'BEAM'))
        human = bkm.keyframe_framing_rule(inputs, {'shot_size': 'CLOSE_UP'},
                                        {'cast': [{'character_id': 'CHAR-A'}]})
        self.assertIn('头肩', human['picture_range_zh'])

    def test_named_nonhuman_actor_resolves_only_exact_authored_prop(self):
        props = [self.prop('ANIMAL-MOTH', '蛾蚋', position='蛛网内')]
        role = {'primary_actor': '蛾蚋', 'primary_actor_kind': 'ENVIRONMENT', 'primary_actor_id': ''}
        before = deepcopy((role, props))
        result = bkm.normalize_keyframe_role_semantics(role, shot_id='S1',
            entry_state='蛾蚋在网内', visible_contract_ids=[], prop_entries=props)
        self.assertEqual(result['primary_actor_id'], 'ANIMAL-MOTH')
        self.assertEqual(result['entity_presence']['ANIMAL-MOTH'], 'VISIBLE_AND_IDENTITY_LOCKED')
        self.assertIn('蛛网内', result['entity_states']['ANIMAL-MOTH'])
        self.assertNotIn('已经落地', str(result))
        self.assertNotIn('本首帧不入画', str(result))
        self.assertEqual(before, (role, props))

    def test_prop_evidence_does_not_admit_absent_human(self):
        with self.assertRaisesRegex(ValueError, 'ENTRY_STATE_BINDS_TO_ABSENT_ACTOR'):
            bkm.normalize_keyframe_role_semantics(
                {'primary_actor': '甲', 'primary_actor_id': 'CHAR-A'}, shot_id='S1',
                entry_state='甲在窗边', visible_contract_ids=[], prop_entries=[self.prop()])

    def test_static_props_override_ordinal_geometry_not_explicit_geometry(self):
        props = [self.prop()]
        blocking = [{'prop_id': 'PROP-CAT', 'prop': '猫', 'position': [99, 99],
                     'zone_id': 'WRONG', 'facing': 'south', 'derived_from': 'AUTHORED_SHOT_PROP_LIST'}]
        before = deepcopy((props, blocking))
        text = bkm.describe_entry_props({'props': props}, blocking)
        for expected in ('窗内沿', '前爪在窗内沿', '后腿仍在窗沿', '自主生物'):
            self.assertIn(expected, text)
        self.assertNotIn('[99, 99]', text)
        self.assertNotIn('已经落地', text)
        self.assertEqual(before, (props, blocking))
        blocking[0]['derived_from'] = 'AUTHORED_GSM_SHOT_BLOCKING'
        self.assertIn('[99, 99]', bkm.describe_entry_props({'props': props}, blocking))

    def test_hidden_drawer_content_not_promoted_to_visible_subject(self):
        hidden = self.prop('PROP-HERB', '药材', 'HIDDEN_UNTIL_ACTION', '关闭抽屉内')
        self.assertFalse(bkm.prop_visible_at_entry(hidden))
        self.assertIn('首帧不展示', bkm.describe_entry_props({'props': [hidden]}, []))
        self.assertNotIn('已经落地', bkm.describe_entry_props({'props': [hidden]}, []))

    def test_keyframe_blocking_and_precheck_share_authored_entry_visibility(self):
        from tools.shot_media_admission_gate import precheck_submission_inputs
        hidden = self.prop('PROP-HERB', '药材', 'HIDDEN_UNTIL_ACTION', '关闭抽屉内')
        source = {'resolved_after_subspace_lock': True, 'characters': [], 'props': [
            {'prop_id': 'PROP-HERB', 'prop': '药材', 'position': [2, 3],
             'visibility_scope': 'HIDDEN_UNTIL_ACTION'}]}
        before = deepcopy(source)
        task = {'media_stage': 'KEYFRAME', 'canonical_characters': [], 'canonical_props': [],
                'blocking': source}
        self.assertEqual(precheck_submission_inputs(task)['missing_props'], ['PROP-HERB'])
        task['blocking'] = bkm.keyframe_entry_blocking(source, {'props': [hidden]})
        self.assertEqual(task['blocking']['props'], [])
        self.assertEqual(precheck_submission_inputs(task)['status'], 'PASS')
        self.assertEqual(source, before)  # video/subspace state is not rewritten
        # An explicit visible/canonical requirement must still fail without its anchor.
        task['canonical_props'] = ['PROP-HERB']
        self.assertEqual(precheck_submission_inputs(task)['missing_props'], ['PROP-HERB'])
        hidden['visibility_scope'] = 'VISIBLE_AT_START'
        task['canonical_props'] = []
        task['blocking'] = bkm.keyframe_entry_blocking(source, {'props': [hidden]})
        self.assertEqual(precheck_submission_inputs(task)['missing_props'], ['PROP-HERB'])

    def test_keyframe_blocking_never_drops_unannotated_or_unknown_props(self):
        source = {'characters': [], 'props': [{'prop_id': 'PROP-UNKNOWN', 'position': [1, 2]}]}
        self.assertEqual(bkm.keyframe_entry_blocking(source, {'props': []}), source)
        prop = self.prop('PROP-UNKNOWN', visibility='UNRECOGNIZED')
        with self.assertRaisesRegex(ValueError, 'PROP_ENTRY_VISIBILITY_UNKNOWN'):
            bkm.keyframe_entry_blocking(source, {'props': [prop]})

    def test_two_vehicles_and_carried_objects_keep_distinct_authored_positions(self):
        positions = [('VEH-CART', '炭车', '巷口原停靠处'),
                     ('VEH-CARRIAGE', '马车', '炭车旁独立停靠'),
                     ('PROP-CAT', '猫', '陈迹身旁同一车斗'),
                     ('PROP-BAG', '背包', '陈迹背部')]
        props = [self.prop(pid, name, position=pos) for pid, name, pos in positions]
        blocking = [{'prop_id': pid, 'prop': name, 'position': [0.4, 4],
                     'derived_from': 'AUTHORED_SHOT_PROP_LIST'} for pid, name, _ in positions]
        text = bkm.describe_entry_props({'props': props}, blocking)
        for _, name, pos in positions:
            self.assertIn(name, text)
            self.assertIn(pos, text)
        self.assertNotIn('[0.4, 4]', text)

    def test_weather_qa_uses_renderer_projection_but_rejects_actual_change(self):
        import prompt_batch_qa as qa
        source = '原文未写降水；街地保持干燥可辨'
        self.assertTrue(qa.keyframe_weather_matches(source, '天气：原文未写降水；街地干燥可辨'))
        self.assertFalse(qa.keyframe_weather_matches(source, '天气：原文未写降水；街地湿润可辨'))
        self.assertFalse(qa.keyframe_weather_matches('持续下雨', '天气：下雨'))

    def test_final_prompt_keeps_visible_creature_and_frozen_prop_state(self):
        moth = self.prop('ANIMAL-MOTH', '蛾蚋', position='蛛网内')
        moth['state']['entry'].update(hand='网丝接触虫体', disposition='翅膀尚未轻颤')
        spec = {'cast': [], 'props': [moth], 'scene_state': {'weather': '地面保持干燥'},
                'camera': '锁定蛛网局部',
                'role_semantic_disambiguation': {'primary_actor': '蛾蚋', 'primary_actor_kind': 'ENVIRONMENT'}}
        shot = {'shot_id': 'E99-S01-01', 'scene_id': 'SCENE', 'shot_size': 'CLOSE_UP',
                'entry_state': '蛾蚋被困于网内', 'completion_state': '蛾蚋已经颤动一次', 'prompt_spec': spec}
        inputs = SimpleNamespace(episode='E99', contract={'camera_grammar_policy': 'CAMERA_GRAMMAR_V1'},
            shots={shot['shot_id']: shot}, wardrobe_by_character={}, visual_culture={}, place_maps={},
            subspace_tasks={shot['shot_id']: {'blocking': {'characters': [], 'props': [
                {'prop_id': 'ANIMAL-MOTH', 'prop': '蛾蚋', 'position': [99, 99],
                 'derived_from': 'AUTHORED_SHOT_PROP_LIST'}]}, 'subspace_layout': {}}})
        before = deepcopy((shot, inputs.subspace_tasks))
        text = bkm.build_prompt(inputs, shot['shot_id'],
            [{'role': 'prop', 'entity_id': 'ANIMAL-MOTH', 'entity_name': '蛾蚋'}], [], {}, [])
        for bad in ('头肩', '腰部以上', '以人物肩宽', '人物占满', '本首帧不入画',
                    'ABSENT_REFERENCE_ONLY', '[99, 99]', '蛾蚋已经颤动一次', '已经落地'):
            self.assertNotIn(bad, text)
        for good in ('ANIMAL-MOTH=VISIBLE_AND_IDENTITY_LOCKED', '位置=蛛网内', '翅膀尚未轻颤',
                     '默认道具点仅为非权威示意', '天气：地面干燥'):
            self.assertIn(good, text)
        self.assertEqual(before, (shot, inputs.subspace_tasks))

    def test_human_and_prop_creature_have_separate_first_frame_allowlists(self):
        cat = self.prop()
        spec = {'cast': [{'character_id': 'CHAR-A'}], 'props': [cat], 'camera': '首帧中景',
                'role_semantic_disambiguation': {'primary_actor': '甲', 'primary_actor_id': 'CHAR-A'}}
        shot = {'shot_id': 'E99-S01-01', 'scene_id': 'SCENE', 'shot_size': 'MEDIUM',
                'entry_state': '甲坐在车斗内，猫在身旁', 'completion_state': '甲已经起身', 'prompt_spec': spec}
        inputs = SimpleNamespace(episode='E99', contract={'camera_grammar_policy': 'CAMERA_GRAMMAR_V1'},
            shots={shot['shot_id']: shot}, wardrobe_by_character={}, visual_culture={}, place_maps={},
            subspace_tasks={shot['shot_id']: {'blocking': {'characters': [
                {'character_id': 'CHAR-A', 'character': '甲', 'position': [1, 2]}], 'props': []},
                'subspace_layout': {}}})
        bindings = [{'role': 'character', 'entity_id': 'CHAR-A', 'entity_name': '甲'},
                    {'role': 'prop', 'entity_id': 'PROP-CAT', 'entity_name': '猫'}]
        text = bkm.build_prompt(inputs, shot['shot_id'], bindings, ['CHAR-A'], {}, [])
        self.assertIn('允许入画的道具/生物（仅首帧可见）：猫（PROP-CAT）', text)
        self.assertIn('动物仅限上述首帧可见道具/生物名单', text)
        self.assertNotIn('未列入允许入画名单的人物、动物不得出现', text)
        cat['visibility_scope'] = 'HIDDEN_UNTIL_ACTION'
        text = bkm.build_prompt(inputs, shot['shot_id'], bindings, ['CHAR-A'], {}, [])
        self.assertNotIn('允许入画的道具/生物（仅首帧可见）：猫', text)
        self.assertIn('允许入画的道具/生物（仅首帧可见）：无', text)

    def test_incomplete_prop_state_and_ambiguous_nonhuman_name_fail_closed(self):
        prop = self.prop()
        del prop['state']['entry']['owner']
        with self.assertRaisesRegex(ValueError, 'PROP_ENTRY_STATE_INCOMPLETE'):
            bkm.describe_entry_props({'props': [prop]}, [])
        with self.assertRaisesRegex(ValueError, 'NONCHARACTER_ROLE_NAME_AMBIGUOUS'):
            bkm.normalize_keyframe_role_semantics(
                {'primary_actor': '猫', 'primary_actor_kind': 'CREATURE'},
                shot_id='S1', entry_state='猫在窗边', visible_contract_ids=[],
                prop_entries=[self.prop(), self.prop('PROP-CAT-2')])

    def test_real_subspace_path_marks_inferred_props_but_preserves_explicit_geometry(self):
        from tools.tests.test_spatial_dialogue_contract import AuthoredMapBlockingTests
        import build_nalu_preproduction as pre
        from tools.render_global_space_map_assets import authoritative_geometry_rows
        contract, gsm, mapping = AuthoredMapBlockingTests().fixture()
        prop = self.prop()
        contract['non_character_entities'] = [{'entity_id': 'PROP-CAT', 'name': '猫', 'kind': 'CREATURE'}]
        contract['shots'][0]['prompt_spec']['props'] = [prop]
        before = deepcopy((contract, gsm))
        tasks, _ = pre.build_subspace_tasks(contract, pre.SpaceIndex(gsm), 'E99')
        generated = tasks[0]['blocking']['props'][0]
        self.assertEqual(generated['authored_entry_state'], prop['state']['entry'])
        self.assertEqual(generated['position_authority'], 'ILLUSTRATIVE_NOT_AUTHORITATIVE')
        self.assertEqual(authoritative_geometry_rows([generated]), [])
        self.assertEqual(authoritative_geometry_rows(tasks[0]['trajectory_overlays']), [])
        self.assertEqual(before, (contract, gsm))
        sid = contract['shots'][0]['shot_id']
        mapping['shot_blocking'][sid]['props'] = [
            {'prop_id': 'PROP-CAT', 'zone_id': 'ZONE-1', 'position': [3.5, 5], 'facing': 'west'}]
        tasks, _ = pre.build_subspace_tasks(contract, pre.SpaceIndex(gsm), 'E99')
        authored = tasks[0]['blocking']['props'][0]
        self.assertEqual(authoritative_geometry_rows([authored]), [authored])
        self.assertEqual(authored['position'], [3.5, 5])
        self.assertEqual(authored['derived_from'], 'AUTHORED_GSM_SHOT_BLOCKING')
        mapping['shot_blocking'][sid]['props'][0]['position'] = [999, 999]
        with self.assertRaisesRegex(ValueError, 'AUTHORED_PROP_BLOCKING_GEOMETRY_INVALID'):
            pre.build_subspace_tasks(contract, pre.SpaceIndex(gsm), 'E99')

    def test_hidden_prop_marker_does_not_render_even_with_author_coordinates(self):
        from tools.render_global_space_map_assets import authoritative_geometry_rows
        hidden = {'prop_id': 'PROP-HERB', 'position': [2, 2], 'visibility_scope': 'HIDDEN_UNTIL_ACTION',
                  'position_authority': 'AUTHORED_GSM_SHOT_BLOCKING'}
        self.assertEqual(authoritative_geometry_rows([hidden]), [])
        old = {'prop_id': 'PROP-LEGACY', 'position': [2, 2]}
        self.assertEqual(authoritative_geometry_rows([old]), [old])

    def test_keyword_axis_endpoint_is_not_authored_geometry(self):
        from tools.tests.test_spatial_dialogue_contract import AuthoredMapBlockingTests
        from tools.render_global_space_map_assets import authoritative_geometry_rows
        import build_nalu_preproduction as pre
        for camera in ('摄影机不随人物起身追拍', '人物向前走'):
            with self.subTest(camera=camera):
                contract, gsm, mapping = AuthoredMapBlockingTests().fixture()
                shot = contract['shots'][0]
                shot['camera'] = camera
                shot['entry_state'] = '甲坐在原处'
                shot['completion_state'] = '甲在原处站稳'
                before = deepcopy((contract, gsm))
                tasks, _ = pre.build_subspace_tasks(contract, pre.SpaceIndex(gsm), 'E99')
                task = tasks[0]
                start = task['blocking']['characters'][0]
                end = task['action_end_blocking']['characters'][0]
                self.assertEqual(start['derived_from'], 'AUTHORED_GSM_SHOT_BLOCKING')
                self.assertEqual(authoritative_geometry_rows([start]), [start])
                self.assertNotEqual(end['position'], start['position'])
                self.assertEqual(end['derived_from'], 'KEYWORD_AXIS_TRAVEL_ESTIMATE')
                self.assertEqual(authoritative_geometry_rows([end]), [])
                travel = [r for r in task['trajectory_overlays'] if r['kind'] == 'CHARACTER_TRAVEL']
                self.assertTrue(travel)
                self.assertEqual(authoritative_geometry_rows(travel), [])
                video = pre.authored_video_end_blocking(task['action_end_blocking'])
                projected = video['characters'][0]
                self.assertNotIn('position', projected)
                self.assertNotIn('movement', projected)
                self.assertEqual(projected['character_id'], start['character_id'])
                self.assertEqual(projected['state'], '甲在原处站稳')
                self.assertIn('position', end)  # diagnostic input not mutated
                self.assertEqual(before, (contract, gsm))

    def test_video_end_projection_keeps_explicit_author_geometry(self):
        import build_nalu_preproduction as pre
        block = {'characters': [{'character_id': 'CHAR-A', 'position': [4, 2],
            'derived_from': 'AUTHORED_GSM_SHOT_BLOCKING',
            'position_authority': 'AUTHORED_GSM_SHOT_BLOCKING', 'state': '到达门口'}], 'props': []}
        self.assertEqual(pre.authored_video_end_blocking(block), block)


if __name__ == "__main__":
    unittest.main()
