"""Typed, authored entry appearance must not leak across people or shots."""
import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from tools.keyframe_entry_appearance import project_entry_appearance

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"))
import build_keyframe_manifest as bkm


class EntryAppearanceTests(unittest.TestCase):
    def fixture(self):
        role = {"entity_states": {"CHAR-A": "甲坐在车内", "CHAR-B": "本首帧不入画"},
                "entity_presence": {"CHAR-A": "VISIBLE_AND_IDENTITY_LOCKED",
                                    "CHAR-B": "OFFSCREEN_PRESENT"}}
        row = {"shot_id": "S2", "author": "fixture author", "source_ref": "fixture source",
               "persistent_state_contract": {"characters": [
                   {"character_id": "CHAR-A", "entry_state": {"appearance": "脸上有一层炭灰"},
                    "exit_state": {"appearance": "脸上的炭灰已经洗净"}},
                   {"character_id": "CHAR-B", "entry_state": {"appearance": "鼻尖有红泥"}}],
                   "props": {"entry_state": {"a_face_ash": "不应猜测归属的道具状态"}},
                   "environment": {"entry_state": {"population": "很多其他人"}}}}
        first = copy.deepcopy(row)
        first["shot_id"] = "S1"
        first["persistent_state_contract"]["characters"][0]["entry_state"]["appearance"] = "脸上没有炭灰"
        unit = {"editorial_shot_ids": ["S1", "S2"], "shot_state_contracts": [first, row],
                "persistent_state_contract": copy.deepcopy(first["persistent_state_contract"])}
        return role, unit

    def project(self, role, unit, shot_id="S2", visible=("CHAR-A",)):
        return project_entry_appearance(role, unit=unit, shot_id=shot_id,
            visible_character_ids=visible, known_character_ids=["CHAR-A", "CHAR-B"])

    def test_only_current_shot_visible_character_entry_and_no_input_mutation(self):
        role, unit = self.fixture()
        before = copy.deepcopy((role, unit))
        result = self.project(role, unit)
        self.assertEqual(result["entity_states"]["CHAR-A"], "甲坐在车内；脸上有一层炭灰")
        self.assertEqual(result["entity_states"]["CHAR-B"], "本首帧不入画")
        self.assertEqual(result["entity_presence"], role["entity_presence"])
        for forbidden in ("洗净", "没有炭灰", "鼻尖有红泥", "很多其他人", "猜测归属"):
            self.assertNotIn(forbidden, str(result))
        self.assertEqual((role, unit), before)

    def test_absent_optional_field_does_not_infer_from_props_or_exit(self):
        role, unit = self.fixture()
        for row in unit["shot_state_contracts"]:
            for character in row["persistent_state_contract"]["characters"]:
                character["entry_state"].pop("appearance", None)
        self.assertEqual(self.project(role, unit), role)

    def test_missing_shot_does_not_fall_back_to_unit_envelope(self):
        role, unit = self.fixture()
        self.assertEqual(self.project(role, unit, shot_id="S3"), role)
        self.assertEqual(self.project(role, None), role)

    def test_no_visible_cast_does_not_promote_physical_roster(self):
        role, unit = self.fixture()
        self.assertEqual(self.project(role, unit, visible=()), role)

    def test_repeated_projection_does_not_duplicate_authored_text(self):
        role, unit = self.fixture()
        first = self.project(role, unit)
        self.assertEqual(self.project(first, unit), first)
        self.assertEqual(first["entity_states"]["CHAR-A"].count("脸上有一层炭灰"), 1)

    def test_duplicate_shot_is_ambiguous(self):
        role, unit = self.fixture()
        unit["shot_state_contracts"].append(copy.deepcopy(unit["shot_state_contracts"][1]))
        with self.assertRaisesRegex(ValueError, "SHOT_AMBIGUOUS"):
            self.project(role, unit)

    def test_same_entity_cannot_have_two_appearance_bindings(self):
        role, unit = self.fixture()
        characters = unit["shot_state_contracts"][1]["persistent_state_contract"]["characters"]
        characters.append(copy.deepcopy(characters[0]))
        with self.assertRaisesRegex(ValueError, "ENTITY_DUPLICATE"):
            self.project(role, unit)

    def test_unknown_entity_is_not_a_name_inference_even_if_offscreen(self):
        role, unit = self.fixture()
        unit["shot_state_contracts"][1]["persistent_state_contract"]["characters"][1]["character_id"] = "甲"
        with self.assertRaisesRegex(ValueError, "ENTITY_UNKNOWN"):
            self.project(role, unit)

    def test_entity_binding_cannot_name_multiple_or_conflicting_owners(self):
        for identity in (["CHAR-A", "CHAR-B"], {"character_id": "CHAR-A", "entity_id": "CHAR-B"}):
            role, unit = self.fixture()
            character = unit["shot_state_contracts"][1]["persistent_state_contract"]["characters"][0]
            if isinstance(identity, dict):
                character.update(identity)
            else:
                character["character_id"] = identity
            with self.assertRaisesRegex(ValueError, "ENTITY_(INVALID|AMBIGUOUS)"):
                self.project(role, unit)

    def test_explicit_appearance_requires_author_and_source(self):
        for field in ("author", "source_ref"):
            role, unit = self.fixture()
            unit["shot_state_contracts"][1].pop(field)
            with self.assertRaisesRegex(ValueError, "AUTHOR_REQUIRED"):
                self.project(role, unit)

    def test_explicit_appearance_must_be_nonempty_string(self):
        for value in (None, "", "  ", ["脸上有灰"], {"exit": "洗净"}):
            role, unit = self.fixture()
            unit["shot_state_contracts"][1]["persistent_state_contract"]["characters"][0]["entry_state"]["appearance"] = value
            with self.assertRaisesRegex(ValueError, "TEXT_REQUIRED"):
                self.project(role, unit)

    def test_real_prompt_entry_sentence_and_role_state_are_preserved(self):
        _, unit = self.fixture()
        spec = {"cast": [{"character_id": "CHAR-A"}], "camera": "首帧中景",
                "role_semantic_disambiguation": {"primary_actor": "甲", "primary_actor_id": "CHAR-A"}}
        shot = {"shot_id": "S2", "scene_id": "SCENE", "shot_size": "MEDIUM",
                "entry_state": "甲坐在车内", "completion_state": "甲站在车外", "prompt_spec": spec}
        inputs = SimpleNamespace(episode="E99", contract={"camera_grammar_policy": "CAMERA_GRAMMAR_V1",
            "character_entities": [{"character_id": "CHAR-A"}, {"character_id": "CHAR-B"}]},
            shots={"S2": shot}, unit_by_shot={"S2": unit}, wardrobe_by_character={},
            visual_culture={}, place_maps={}, subspace_tasks={"S2": {"blocking": {"characters": [
                {"character_id": "CHAR-A", "character": "甲", "position": [1, 2]}], "props": []},
                "subspace_layout": {}}})
        before = copy.deepcopy(inputs)
        text = bkm.build_prompt(inputs, "S2", [{"role": "character", "entity_id": "CHAR-A", "entity_name": "甲"}],
                                ["CHAR-A"], {}, [])
        self.assertIn("逐实体状态=CHAR-A=甲坐在车内；脸上有一层炭灰", text)
        self.assertIn("画面只表现上面的 entry_state：甲坐在车内", text)
        self.assertEqual(text.count("脸上有一层炭灰"), 1)
        for forbidden in ("脸上没有炭灰", "洗净", "鼻尖有红泥", "很多其他人", "甲站在车外", "猜测归属"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(inputs.__dict__, before.__dict__)


if __name__ == "__main__":
    unittest.main()
