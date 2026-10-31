"""Synthetic gate smoke tests for the public StoryClaw package.

The portable release must not depend on a prior show's contract, characters,
media measurements, or episode receipts merely to prove that its core gate
functions load and fail closed.
"""

import copy
import unittest

from tools import continuity_state_contract_gate as continuity
from tools import final_cut_audience_gate as audience
from tools import script_structure_contract_gate as structure


class GenericGateSmokeTest(unittest.TestCase):
    def _address_fixture(self):
        contract = {
            "character_entities": [
                {"character_id": "CHAR-A", "canonical_name": "甲"},
                {"character_id": "CHAR-B", "canonical_name": "乙"},
                {"character_id": "CHAR-C", "canonical_name": "丙"},
            ],
            "shots": [{"shot_id": "E01-S01-01", "dialogue_speaker": "甲",
                       "dialogue_listener": "乙",
                       "prompt_spec": {"dialogue": "甲：乙兄，你好。"}}],
            "audio_contract": {"dialogue_units": [
                {"shot_id": "E01-S01-01", "speaker_id": "CHAR-A", "listener_id": "CHAR-B",
                 "text": "乙兄，你好。"}
            ]},
        }
        lexicon = {"schema": "qingshan.lexicon.v1", "forbidden_terms": ["禁用占位词"],
                   "canonical_names": {"乙": ["乙兄", "乙错误"]},
                   "address_terms": {"甲→乙": ["乙兄"]}}
        return contract, lexicon

    def test_explicit_pair_scoped_address_is_allowed_in_audio_and_shot(self):
        contract, lexicon = self._address_fixture()
        self.assertEqual(structure.check_lexicon(contract, lexicon)["failures"], [])

    def test_address_permission_is_not_global_for_other_speaker_or_listener(self):
        for field, value in (("speaker_id", "CHAR-C"), ("listener_id", "CHAR-C"),
                             ("speaker_id", ""), ("listener_id", "")):
            with self.subTest(field=field, value=value):
                contract, lexicon = self._address_fixture()
                contract["audio_contract"]["dialogue_units"][0][field] = value
                self.assertIn("NAME_VARIANT:乙兄:E01-S01-01",
                              structure.check_lexicon(contract, lexicon)["failures"])

    def test_address_does_not_allow_other_alias_misspelling_or_forbidden_term(self):
        contract, lexicon = self._address_fixture()
        unit = contract["audio_contract"]["dialogue_units"][0]
        unit["text"] = "乙兄，乙错误，你用了禁用占位词。"
        failures = structure.check_lexicon(contract, lexicon)["failures"]
        self.assertNotIn("NAME_VARIANT:乙兄:E01-S01-01", failures)
        self.assertIn("NAME_VARIANT:乙错误:E01-S01-01", failures)
        self.assertIn("MODERN_LEXICON:禁用占位词:E01-S01-01", failures)

    def test_address_alias_cannot_be_speaker_label_or_name_substring(self):
        for text in ("乙兄：乙兄，你好。", "假乙兄，你好。", "乙兄弟，你好。"):
            with self.subTest(text=text):
                contract, lexicon = self._address_fixture()
                contract["shots"][0]["prompt_spec"]["dialogue"] = text
                self.assertIn("NAME_VARIANT:乙兄:E01-S01-01",
                              structure.check_lexicon(contract, lexicon)["failures"])

    def test_missing_pair_metadata_or_prose_only_rule_is_not_permission(self):
        contract, lexicon = self._address_fixture()
        contract["shots"][0].pop("dialogue_listener")
        self.assertIn("NAME_VARIANT:乙兄:E01-S01-01",
                      structure.check_lexicon(contract, lexicon)["failures"])
        contract, lexicon = self._address_fixture()
        for rules in ({}, {"乙兄": "甲 对乙"}, {"甲→乙": "乙兄"}, {"乙→甲": ["乙兄"]}):
            with self.subTest(rules=rules):
                lexicon["address_terms"] = rules
                self.assertIn("NAME_VARIANT:乙兄:E01-S01-01",
                              structure.check_lexicon(contract, lexicon)["failures"])

    def test_same_text_in_another_dialogue_unit_keeps_its_own_pair_scope(self):
        contract, lexicon = self._address_fixture()
        other = copy.deepcopy(contract["audio_contract"]["dialogue_units"][0])
        other["speaker_id"] = "CHAR-C"
        contract["audio_contract"]["dialogue_units"].append(other)
        self.assertIn("NAME_VARIANT:乙兄:E01-S01-01",
                      structure.check_lexicon(contract, lexicon)["failures"])

    def test_project_lexicon_is_data_driven(self):
        contract = {
            "shots": [
                {
                    "shot_id": "E01-S01-01",
                    "prompt_spec": {"dialogue": "角色甲：禁用占位词"},
                }
            ]
        }
        lexicon = {
            "schema": "qingshan.lexicon.v1",
            "world": "SYNTHETIC_TEST",
            "forbidden_terms": ["禁用占位词"],
            "canonical_names": {},
            "address_terms": {},
        }
        result = structure.check_lexicon(contract, lexicon)
        self.assertTrue(any("禁用占位词" in row for row in result["failures"]))

    def test_continuity_rejects_undeclared_life_state(self):
        contract = {
            "shots": [
                {
                    "shot_id": "E01-S01-01",
                    "scene_id": "E01-S01",
                    "prompt_spec": {
                        "cast": [{"character_id": "CHAR-A"}],
                        "props": [],
                        "dialogue": "",
                        "action": {"subject_id": "CHAR-A", "primary_action": "行走"},
                    },
                }
            ]
        }
        failures = continuity.check_life_state(contract)["failures"]
        self.assertIn("LIFE_STATE_UNDECLARED:E01-S01-01:CHAR-A", failures)

    def test_audience_report_is_required_and_sha_bound(self):
        self.assertEqual("FAIL", audience.evaluate(None)["status"])
        report = {
            "schema": audience.REPORT_SCHEMA,
            "media_sha256": "a" * 64,
            "detectors": {"hook_present": {"status": "PASS"}},
        }
        self.assertEqual("PASS", audience.evaluate(report, video_sha256="a" * 64)["status"])
        stale = audience.evaluate(report, video_sha256="b" * 64)
        self.assertIn("AUDIENCE_DETECTOR_REPORT_STALE_MEDIA_SHA", stale["failures"])


if __name__ == "__main__":
    unittest.main()
