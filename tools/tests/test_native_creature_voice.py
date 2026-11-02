"""Offline real S2/S3/H3 consumers for a native offscreen creature; no paid calls."""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for directory in (ROOT, ROOT / "tools", ROOT / "lines/nalu/runtime/tools"):
    sys.path.insert(0, str(directory))

from tools.creature_voice_contract import (native_creature_references, needs_human_identity_plate,
                                          validate_native_creature_contract)
from tools.voice_over_narration import separate_voice_over
from tools.h3_crossmodal_speaker_gate import evaluate
from tools.provider_scope_projection import build_provider_scope_projection, validate_provider_scope_projection
from tools.h3_provider_prompt_renderer import render_h3_prompt
from tools.tests.test_voice_over_narration import EditorialBase, ELIAS, entities, shot
from tools.tests.test_h3_shot_scope_v1 import A, LOCKED, build

CAT, PROP = "CHAR-TEST-CAT", "PROP-TEST-CAT"


def creature():
    return {"character_id": CAT, "canonical_name": "灰猫", "english_name": "Gray the cat", "species": "cat",
            "identity_source": {"mode": "CREATURE_REFERENCE", "visual_entity_id": PROP},
            "audio_route": "NATIVE_DIEGETIC_OFFSCREEN"}


def contract():
    return {"episode": "E67", "character_entities": [creature()],
            "non_character_entities": [{"entity_id": PROP, "name": "灰猫本体", "kind": "ANIMAL",
                                        "creature_card": {"locomotion": "quadruped", "eye_color": "green",
                                                          "silhouette_ref": "small grey cat"}}],
            "shots": [{"prompt_spec": {"dialogue": "灰猫：你好。", "cast": [],
                       "role_semantic_disambiguation": {"dialogue_speaker_id": CAT,
                            "entity_presence": {CAT: "OFFSCREEN_VOICE_ONLY"}, "lip_owner_id": ""}}}]}


class DeclarationTest(unittest.TestCase):
    def test_nonspeaking_creature_roles_are_registered_but_cannot_become_speaker(self):
        from tools.character_entity_contract import validate_character_entity_contract
        c=contract(); c["character_entities"].append({"character_id":A,"canonical_name":"阿尔"})
        s=c["shots"][0]["prompt_spec"]
        s.update({"dialogue":"","role_semantic_disambiguation":{"primary_actor":"灰猫本体","primary_actor_id":PROP,
            "primary_actor_kind":"CREATURE","dialogue_listener":"灰猫本体","dialogue_listener_id":PROP},
            "action":{"subject_id":PROP,"primary_action":"猫落地"}})
        self.assertEqual(validate_character_entity_contract(c)["failures"],[])
        s["role_semantic_disambiguation"]["dialogue_speaker"]="灰猫本体"
        s["role_semantic_disambiguation"]["dialogue_speaker_id"]=PROP
        s["dialogue"]="灰猫本体：你好。"
        self.assertTrue(any("DIALOGUE_SPEAKER_UNREGISTERED" in e for e in validate_character_entity_contract(c)["failures"]))

    def test_referent_gate_accepts_declared_noncharacter_but_rejects_unknown(self):
        from tools.writer_production_field_gate import validate_generation_contract
        c=contract();s=c["shots"][0]["prompt_spec"]
        s["referent_resolution_contract"]={"status":"PASS","source_scan_complete":True,
            "resolved_source_referents":[{"surface_form":"灰猫本体","entity_id":PROP}],"unresolved_source_referents":[]}
        self.assertFalse(any("ENTITY_ID_UNREGISTERED" in e for e in validate_generation_contract(c)["failures"]))
        s["referent_resolution_contract"]["resolved_source_referents"][0]["entity_id"]="PROP-UNKNOWN"
        self.assertTrue(any("ENTITY_ID_UNREGISTERED" in e for e in validate_generation_contract(c)["failures"]))

    def test_explicit_route_and_visual_binding(self):
        self.assertEqual(native_creature_references([creature()]), {CAT: PROP})
        self.assertFalse(needs_human_identity_plate(creature()))
        self.assertEqual(validate_native_creature_contract(contract()), [])

    def test_missing_visual_wrong_species_and_old_mode_do_not_silently_exempt(self):
        for change in ({"identity_source": {"mode": "CREATURE_REFERENCE"}}, {"species": "human"},
                       {"identity_source": {"mode": "VOICE_ONLY_NO_PLATE"}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                native_creature_references([{**creature(), **change}])
        self.assertTrue(needs_human_identity_plate({"character_id": CAT, "species": "cat"}))

    def test_missing_card_visible_human_cast_and_lip_owner_fail(self):
        for mutate, code in (
            (lambda c: c.update(non_character_entities=[]), "VISUAL_CARD_MISSING"),
            (lambda c: c["shots"][0]["prompt_spec"].update(cast=[{"character_id": CAT}]), "IN_HUMAN_VISIBLE_CAST"),
            (lambda c: c["shots"][0]["prompt_spec"]["role_semantic_disambiguation"].update(lip_owner_id=CAT), "LIP_OWNER_FORBIDDEN"),
        ):
            c = contract(); mutate(c)
            self.assertTrue(any(code in failure for failure in validate_native_creature_contract(c)))

    def test_current_portable_narration_unchanged_native_cat_not_split(self):
        narrator = {"character_id": "CHAR-NARRATOR", "canonical_name": "Narrator",
                    "identity_source": {"mode": "VOICE_ONLY_NO_PLATE"}}
        with patch.dict(os.environ, {"NALU_POLICY_PROFILE": "CURRENT_PORTABLE"}):
            native, vo = separate_voice_over("灰猫：你好。\nNarrator：Later.", [creature(), narrator])
        self.assertEqual(native, "灰猫：你好。")
        self.assertEqual([r["character_id"] for r in vo], ["CHAR-NARRATOR"])


class GroupedCreatureCatalogTest(unittest.TestCase):
    def test_finalized_task_projection_preserves_creature_card_from_both_sources(self):
        from tools.submit_giggle_video_manifest_v2 import provider_prompt_unit
        from tools.character_entity_contract import validate_character_entity_contract
        for location in ("task", "machine"):
            with self.subTest(location=location):
                source = contract()
                spec = {"shot_id": "E67-S01-01", "dialogue": "", "cast": [],
                        "role_semantic_disambiguation": {"primary_actor": "灰猫本体",
                            "primary_actor_id": PROP, "primary_actor_kind": "CREATURE"},
                        "action": {"subject_id": PROP, "primary_action": "猫落地"}}
                task = {"unit_id": "E67-VU-001", "model": "MiniMax-H3",
                        "character_entities": source["character_entities"],
                        "ordered_prompt_specs": [spec], "machine_contract": {}}
                target = task if location == "task" else task["machine_contract"]
                target["non_character_entities"] = source["non_character_entities"]
                unit = provider_prompt_unit(task)
                self.assertEqual(unit["non_character_entities"], source["non_character_entities"])
                self.assertEqual(validate_character_entity_contract(unit)["failures"], [])
                unit["non_character_entities"][0].pop("creature_card")
                self.assertIn("creature_card", source["non_character_entities"][0])
                self.assertIn(f"CREATURE_NATIVE_VISUAL_CARD_MISSING:{CAT}:{PROP}",
                              validate_native_creature_contract(unit))

    def test_final_projection_missing_visual_still_fails(self):
        from tools.submit_giggle_video_manifest_v2 import provider_prompt_unit
        unit = provider_prompt_unit({"unit_id": "E67-VU-001", "model": "MiniMax-H3",
                                     "character_entities": contract()["character_entities"]})
        self.assertNotIn("non_character_entities", unit)
        self.assertIn(f"CREATURE_NATIVE_VISUAL_CARD_MISSING:{CAT}:{PROP}",
                      validate_native_creature_contract(unit))

    def test_final_projection_registered_card_does_not_excuse_wrong_actor_id(self):
        from tools.submit_giggle_video_manifest_v2 import provider_prompt_unit
        from tools.character_entity_contract import validate_character_entity_contract
        source = contract()
        source.update(unit_id="E67-VU-001", model="MiniMax-H3", ordered_prompt_specs=[{
            "shot_id": "E67-S01-01", "dialogue": "", "cast": [],
            "role_semantic_disambiguation": {"primary_actor": "灰猫本体", "primary_actor_kind": "CREATURE",
                                             "primary_actor_id": "PROP-WRONG"}}])
        failures = validate_character_entity_contract(provider_prompt_unit(source))["failures"]
        self.assertTrue(any("PRIMARY_ACTOR_NAME_ID_MISMATCH" in code for code in failures))

    def inputs(self):
        from tools.tests.test_video_prompt_compiler import _unit
        from tools.tests.test_compile_grouped_seedance_manifest import creative_contract, wardrobe_row
        source = _unit()
        source["audio_contract"] = {"bgm": "NONE_WHOLE_EPISODE"}
        source["character_entities"].append(creature())
        source["non_character_entities"] = contract()["non_character_entities"]
        spec = source["ordered_prompt_specs"][0]
        spec.update(creative_contract())
        spec["action"].update(contact_point="白鲤手指与车帘边缘", motion_direction="向门框一侧",
                              physical_causality="手指抬起带动车帘离开门框")
        spec["performance"]["actor_performance"] = {"白鲤": {
            key: spec["performance"][key] for key in
            ("expression_arc", "continuous_micro_action", "event_reaction", "body_sync")}}
        grouping = {"episode": "E45", "video_unit_count": 1, "runtime_seconds": 6,
                    "wardrobe_bible": {"bible_id": "TEST", "characters": [wardrobe_row(
                        "白鲤", "NOBLE", "象牙白", "浅青", "交领长衫", "素玉簪")]},
                    "units": [{"unit_id": source["unit_id"], "scene_id": "S1", "duration_seconds": 6,
                               "editorial_shot_ids": ["S1-1"], "narrative_beat": "The listener waits.",
                               "camera_plan": source["camera_plan"], "internal_transition_contracts": []}]}
        anchors = {"units": [{"unit_id": source["unit_id"], "planned_reference_image_count": 1,
                              "reference_image_paths": ["synthetic-only-unmade-frame.png"],
                              "anchor_count_decision": {"anchor_roles": ["ADMITTED_SCENE_START_STATE"]}}]}
        editorial = {"shots": [{"shot_id": "S1-1", "model": "MiniMax-H3", "resolution": "768p",
                                "prompt_spec": spec}]}
        return source, grouping, anchors, editorial

    def test_grouped_compiler_preserves_card_and_missing_card_still_fails(self):
        from tools.compile_grouped_seedance_manifest import compile_manifest
        source, grouping, anchors, editorial = self.inputs()
        compiled = compile_manifest(grouping, anchors, editorial, planning_only=True,
            visual_culture_contract=source["visual_culture_contract"],
            character_entities=source["character_entities"],
            non_character_entities=source["non_character_entities"])
        unit = compiled["units"][0]
        self.assertEqual(unit["non_character_entities"], source["non_character_entities"])
        self.assertEqual(validate_native_creature_contract(unit), [])
        unit["non_character_entities"][0].pop("creature_card")
        self.assertIn(f"CREATURE_NATIVE_VISUAL_CARD_MISSING:{CAT}:{PROP}",
                      validate_native_creature_contract(unit))
        self.assertIn("creature_card", source["non_character_entities"][0])

    def test_real_cli_reads_noncharacter_catalog_from_generation_contract(self):
        from tools.compile_grouped_seedance_manifest import main
        source, grouping, anchors, editorial = self.inputs()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            paths = {name: directory / f"{name}.json" for name in ("source", "grouping", "anchors", "editorial")}
            for name, value in (("source", source), ("grouping", grouping), ("anchors", anchors), ("editorial", editorial)):
                paths[name].write_text(json.dumps(value), encoding="utf-8")
            output = directory / "compiled.json"
            argv = ["compile_grouped_seedance_manifest", "--grouping-plan", str(paths["grouping"]),
                    "--anchor-plan", str(paths["anchors"]), "--editorial-seedance-manifest", str(paths["editorial"]),
                    "--generation-contract", str(paths["source"]), "--out", str(output), "--planning-only"]
            with patch.object(sys, "argv", argv):
                self.assertEqual(main(), 0)
            unit = json.loads(output.read_text())["units"][0]
            self.assertEqual(unit.get("non_character_entities"), source["non_character_entities"])
            self.assertEqual(validate_native_creature_contract(unit), [])


class RealEditorialTest(EditorialBase):
    def test_real_asset_plan_excludes_human_plate_keeps_creature_reference(self):
        from tools.storyclaw_asset_plan_gate import extract_requirements, AssetPlanRefused
        c=contract(); c["character_entities"].insert(0,{"character_id":A,"canonical_name":"阿尔"})
        c["character_entities"].append({"character_id":"CHAR-VO","canonical_name":"Narrator","identity_source":{"mode":"VOICE_ONLY_NO_PLATE"}})
        c["scene_states"]=[{"scene_id":"SCENE-1"}]
        result=extract_requirements(c)
        self.assertEqual(result["character"],[A]);self.assertEqual(result["prop"],[PROP])
        c["character_entities"][1]["identity_source"].pop("visual_entity_id")
        with self.assertRaisesRegex(AssetPlanRefused,"CREATURE_INVALID"):extract_requirements(c)

    def test_confirmed_prop_materializes_for_actual_s3_scanner_without_qa_claim(self):
        from tools.storyclaw_nalu_runtime import _materialize_confirmed_character_sources
        bootstrap=importlib.import_module("bootstrap_identity_cards")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/"input.png";source.write_bytes(b"synthetic-cat-card")
            plan=root/"plan.json";plan.write_text(json.dumps({"prop_matches":[{"entity_id":PROP,"source_path":str(source)}]}))
            context={"series_scope_id":"TEST","plan_path":plan}
            written=_materialize_confirmed_character_sources(root,context)
            self.assertEqual(len(written),1);self.assertEqual(written[0]["entity_type"],"prop")
            self.assertNotIn("qa",written[0])
            folder=root/"runtime/series/TEST/character_sources"
            files,_=bootstrap.scan_source_folder(folder)
            subjects=bootstrap.build_subjects(contract(),{"assets":{"characters":[],"props":[{"asset_id":PROP,"label":"cat","specification":{}}]}})
            _,matched=bootstrap.match_files(files,subjects,folder)
            self.assertEqual(list(matched),[PROP])
            self.assertEqual(_materialize_confirmed_character_sources(root,context),[])
            source.write_bytes(b"changed")
            with self.assertRaisesRegex(SystemExit,"different bytes"):_materialize_confirmed_character_sources(root,context)

    def test_real_s2_keeps_native_line_and_adds_only_offscreen_cast(self):
        ents = [*entities(with_ledger=False), creature()]
        manifest = self.build([shot("S1-1", 5, "灰猫：你好。", [ELIAS], speaker_id=CAT)], ents, language="zh")
        spec = manifest["shots"][0]["prompt_spec"]
        self.assertEqual(spec["dialogue"], "灰猫：你好。")
        self.assertFalse(spec.get("voice_over"))
        self.assertEqual(manifest["native_creature_reference_bindings"], {CAT: PROP})
        self.assertEqual([r["face_visibility"] for r in spec["cast"] if r["character_id"] == CAT], ["OFFSCREEN_VOICE_ONLY"])
        self.assertNotIn(CAT, [r["character_id"] for r in manifest["wardrobe_bible"]["characters"]])

    def test_real_s3_subjects_and_sheets_skip_human_plate(self):
        bootstrap = importlib.import_module("bootstrap_identity_cards")
        sheet = importlib.import_module("character_reference_sheet")
        req = {"assets": {"characters": [], "props": [{"asset_id": PROP, "label": "cat", "specification": {}}]}}
        subjects = bootstrap.build_subjects(contract(), req)
        self.assertEqual([(r["subject_id"], r["kind"]) for r in subjects], [(PROP, "PROP")])
        c = {**contract(), "camera_grammar_policy": "CAMERA_GRAMMAR_V1"}
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(sheet.plan_rows(c, {}, episode="E67", prompt_dir=Path(tmp),
                                            plates_dir=None, new_subject_ids={CAT}), ([], [], []))

    def test_real_anchor_reads_prop_card_never_face_and_rejects_bad_sha(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp); image = directory / "cat.png"; image.write_bytes(b"synthetic-card")
            library = directory / "library.json"
            row = {"project_id": "TEST", "assets": {"props": {PROP: {"status": "LOCKED", "qa": {"status": "PASS"},
                      "artifacts": [{"path": str(image), "sha256": hashlib.sha256(image.read_bytes()).hexdigest()}]}}}}
            library.write_text(json.dumps(row))
            scope = {"series_id": "TEST", "asset_library": str(library), "asset_library_seed": str(library)}
            editorial = {"native_creature_reference_bindings": {CAT: PROP}, "shots": [{"shot_id": "S1",
                "prompt_spec": {"dialogue": "灰猫：你好。", "cast": [{"character_id": CAT, "character": "灰猫",
                                                                            "face_visibility": "OFFSCREEN_VOICE_ONLY"}]}}]}
            plan = {"units": [{"unit_id": "U1", "editorial_shot_ids": ["S1"]}]}
            anchor = {"units": [{"unit_id": "U1"}]}
            with patch.object(self.bnp._series_scope, "resolve_scope", return_value=scope), \
                 patch.object(self.bnp, "_h3_reference_plate", side_effect=AssertionError("human plate path")):
                self.assertEqual(self.bnp.append_h3_identity_plates(anchor, plan, editorial, episode="E67"), [])
                unit = anchor["units"][0]
                self.assertEqual(unit["reference_entity_bindings"][0]["entity_id"], PROP)
                self.assertEqual(unit["anchor_count_decision"]["anchor_roles"], ["CREATURE_REFERENCE"])
                image.write_bytes(b"tampered")
                with self.assertRaisesRegex(ValueError, "CREATURE_REFERENCE_SHA_MISMATCH"):
                    self.bnp._locked_creature_reference(PROP, episode="E67")


def h3_fixture():
    unit, plan = build([{"cast": [A], "speaker": CAT, "offscreen": True}], camera_plan={**LOCKED, "camera_grammar": "CAMERA_GRAMMAR_V1"})
    unit["character_entities"] = [{"character_id": A, "canonical_name": "阿尔", "english_name": "Alpha"}, creature()]
    spec = unit["ordered_prompt_specs"][0]
    spec["dialogue"] = "灰猫：你好。"
    spec["cast"].append({"character_id": CAT, "character": "灰猫", "face_visibility": "OFFSCREEN_VOICE_ONLY"})
    unit["reference_images"] = [{"path": "a.png", "entity_id": A, "role": "CHARACTER_IDENTITY_REFERENCE", "provider_entity_label": "Alpha"},
                                {"path": "cat.png", "entity_id": PROP, "role": "CREATURE_REFERENCE", "provider_entity_label": "Gray the cat"}]
    unit["provider_scope_projection"] = build_provider_scope_projection(
        visible_character_ids=[A], visible_prop_ids=[], episode_character_catalog=unit["character_entities"],
        reference_images=unit["reference_images"], scene_domain="TEST")
    unit["provider_scope_projection"]["absent_episode_entities"] = []  # offscreen speech is intentionally named
    unit["provider_entity_token_map"] = {"灰猫": "SUBJECT_2", "阿尔": "SUBJECT_1"}
    unit["speaker_voice_contract"] = {"bindings": [{"speaker": "灰猫", "character_id": CAT,
        "audio_slot": "@音频1", "voice_reference_asset_id": "VOICE-CAT", "visible_speaker": False, "lip_sync": False}]}
    plan["h3_crossmodal_speaker_binding"] = evaluate(unit)
    return unit, plan


class CrossmodalTest(unittest.TestCase):
    def test_native_voice_maps_to_prop_image_not_human_identity(self):
        unit, plan = h3_fixture()
        report = evaluate(unit)
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["bindings"][0]["visual_entity_id"], PROP)
        self.assertEqual(report["bindings"][0]["image_slot"], "@Image2")
        self.assertFalse(report["bindings"][0]["lip_sync"])

    def test_human_plate_substitution_and_visible_cat_fail(self):
        for kind in ("human_plate", "visible"):
            unit, _ = h3_fixture()
            if kind == "human_plate":
                unit["provider_scope_projection"]["reference_identity_bindings"][1]["role"] = "CHARACTER_REFERENCE"
            else:
                unit["speaker_voice_contract"]["bindings"][0]["visible_speaker"] = True
            self.assertEqual(evaluate(unit)["status"], "FAIL")

    def test_actual_h3_render_keeps_exact_line_and_offscreen_voice(self):
        unit, plan = h3_fixture()
        text, receipt = render_h3_prompt(unit, plan)
        self.assertEqual(receipt["status"], "PASS")
        self.assertIn("<d>[Chinese] 你好。</d>", text)
        self.assertIn("no visible lip owner", text)
        self.assertIn("creature appearance reference", text)
        self.assertNotIn("exclusive identity of Gray", text)

    def test_v2_subject_inventory_never_makes_cat_a_person(self):
        from tools.h3_director_prompt_v2 import subject_sources, _reference_lines
        unit, plan = h3_fixture()
        subjects = subject_sources(unit)
        self.assertEqual([(r["entity_id"], r["kind"]) for r in subjects], [(A, "PERSON")])
        lines = _reference_lines(unit, plan, onscreen={A}, people=1, beings=0)
        self.assertTrue(any("creature appearance" in line and "stays out of frame" in line for line in lines))

    def test_actual_v2_render_keeps_one_visible_human_and_native_creature_dialogue(self):
        unit, plan = h3_fixture()
        unit["h3_prompt_style"] = "DIRECTOR_PROMPT_V2"
        unit["h3_provider_english_contract"]["director_v2"] = {
            "subjects": {A: {"appearance": "An adult man with short black hair", "wardrobe": "A plain grey shirt"}},
            "setting": "A quiet wooden room"}
        text, receipt = render_h3_prompt(unit, plan)
        self.assertEqual(receipt["status"], "PASS")
        self.assertIn("offscreen and not shown", text)
        self.assertIn("creature appearance", text)
        self.assertIn("exactly this one person", text)
        self.assertIn("<d>[Chinese] 你好。</d>", text)

    def test_v2_native_creature_reference_passes_full_scope_gate(self):
        unit, plan = h3_fixture()
        unit["h3_prompt_style"] = "DIRECTOR_PROMPT_V2"
        unit["provider_scope_prompt_checks"] = "ENFORCED"
        unit["h3_provider_english_contract"]["director_v2"] = {
            "subjects": {A: {"appearance": "An adult man with short black hair", "wardrobe": "A plain grey shirt"}},
            "setting": "A quiet wooden room"}
        text, receipt = render_h3_prompt(unit, plan)
        self.assertEqual(receipt["status"], "PASS", receipt)
        report = validate_provider_scope_projection(unit, prompt_text=text, model="MiniMax-H3")
        self.assertEqual(report["status"], "PASS", report)
        self.assertIn("@Image2 is a creature appearance reference for Gray the cat, not a human facial identity.", text)
        self.assertIn("Gray the cat is an offscreen sound source and stays out of frame in this clip.", text)
        self.assertIn("<d>[Chinese] 你好。</d>", text)
        self.assertEqual(evaluate(unit)["status"], "PASS")

    def test_v2_native_creature_missing_reference_mapping_fails_full_scope_gate(self):
        unit, plan = h3_fixture()
        unit["h3_prompt_style"] = "DIRECTOR_PROMPT_V2"
        unit["provider_scope_prompt_checks"] = "ENFORCED"
        unit["h3_provider_english_contract"]["director_v2"] = {
            "subjects": {A: {"appearance": "An adult man with short black hair", "wardrobe": "A plain grey shirt"}},
            "setting": "A quiet wooden room"}
        text, _ = render_h3_prompt(unit, plan)
        text = "\n".join(line for line in text.splitlines() if not line.startswith("@Image2 "))
        report = validate_provider_scope_projection(unit, prompt_text=text, model="MiniMax-H3")
        self.assertEqual(report["status"], "FAIL", report)
        self.assertIn("H3_PROVIDER_SCOPE_REFERENCE_MAPPING_MISSING:" + PROP, report["failures"])


if __name__ == "__main__":
    unittest.main()
