"""SCRIPT_GIVEN_CONTRACT_SHAPES_V1 (ROAN order E01, device 0430, 2026-12-16): a hand-written contract carries a shot's
props as ``{"reference_cards": [ids]}`` and its effects as ``sound.effects``; every S5-S8 reader must take both shapes."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, REPO / "tools", REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import contract_shapes as cs  # noqa: E402
import foley_sfx_layer as foley  # noqa: E402
import gemini_review_passes as grp  # noqa: E402
import nalu_qa_common as qa  # noqa: E402
import processing_artifact_check as pac  # noqa: E402


def contract() -> dict:
    return {
        "episode": "E01",
        "props": {"reference_cards": [
            {"prop_id": "PROP-TABLE", "entity_id": "PROP-TABLE", "name": "kitchen table", "description": "Worn table."},
            {"prop_id": "PROP-NOTE", "entity_id": "PROP-NOTE", "name": "note", "description": "A handwritten note."}]},
        "non_character_entities": [{"entity_id": "PROP-DOOR", "name": "door", "note": "Plain door."}],
        "shots": [
            {"shot_id": "E01-S01-01", "scene_id": "E01-S01", "props": ["PROP-TABLE"], "blocking": "x",
             "prompt_spec": {"cast": [], "props": {"reference_cards": ["PROP-TABLE", "PROP-NOTE"]},
                             "sound": {"ambient": "soft rain outside", "effects": []}}},
            {"shot_id": "E01-S01-02", "scene_id": "E01-S01", "props": ["PROP-DOOR"],
             "prompt_spec": {"cast": [], "props": {"reference_cards": ["PROP-DOOR"]},
                             "sound": {"ambient": "soft rain", "effects": ["front door opens in the next room"]}}},
            {"shot_id": "E01-S01-03", "scene_id": "E01-S01",
             "prompt_spec": {"cast": [], "props": {"reference_cards": []}}},
        ],
    }


class PropRows(unittest.TestCase):
    def test_every_shape(self):
        cards = cs.card_index(contract())
        rows = cs.prop_rows({"reference_cards": ["PROP-TABLE", "PROP-DOOR", "PROP-X"]}, cards)
        self.assertEqual([r["prop"] for r in rows], ["kitchen table", "door", "PROP-X"])
        self.assertTrue(all(r[cs.REFERENCE_ONLY] for r in rows))
        authored = {"prop_id": "PROP-GUN", "prop": "gun"}
        self.assertIs(cs.prop_rows([authored])[0], authored)
        self.assertEqual(cs.prop_rows(["PROP-TABLE"])[0]["prop_id"], "PROP-TABLE")
        for empty in (None, "", [], {}, {"reference_cards": []}, {"reference_cards": None}, 3, [None, ""]):
            self.assertEqual(cs.prop_rows(empty), [], empty)

    def test_normalise_keeps_a_standard_contract_and_the_input(self):
        standard = {"shots": [{"shot_id": "A", "prompt_spec": {"props": [{"prop_id": "P", "prop": "p"}]}},
                              {"shot_id": "B", "prompt_spec": {}}]}
        self.assertIs(cs.normalise(standard), standard)
        source = contract()
        before = copy.deepcopy(source)
        out = cs.normalise(source)
        self.assertEqual(source, before)
        self.assertEqual([r["prop_id"] for r in out["shots"][0]["prompt_spec"]["props"]], ["PROP-TABLE", "PROP-NOTE"])
        self.assertEqual(out["shots"][2]["prompt_spec"]["props"], [])


class Readers(unittest.TestCase):
    def test_review_expectations_do_not_crash(self):
        exp = qa.Expectations.__new__(qa.Expectations)
        exp.episode, exp.contract = "E01", cs.normalise(contract())
        self.assertEqual(exp.seq19_expectations(["E01-S01-01"])["creature_cards"], {})

    def test_loader_normalises(self):
        source = (TOOLS / "nalu_qa_common.py").read_text(encoding="utf-8")
        self.assertIn("self.contract = _shapes.normalise(read_json(self.p.contract, {}) or {})", source)

    def test_drift_check_reads_prop_writing(self):
        self.assertEqual(pac.ledger_prop_texts(contract())[0].strip(), "A handwritten note.")

    def test_foley_hears_the_authored_effect_and_ambience(self):
        shot = contract()["shots"][1]
        self.assertEqual(foley.authored_sfx(shot), [{"text": "front door opens in the next room", "at_s": None}])
        self.assertIn(("props", "PROP-DOOR"), foley.shot_texts(shot))
        profile = foley.scene_profile({"scene_id": "E01-S01", "location_id": "LOC-PORCH-EXT"}, contract(),
                                      contract()["shots"])
        self.assertTrue([b for b in profile["beds"] if "rain" in str(b).lower()], profile)

    def test_review_plan_names_the_props(self):
        units = grp.plan_units(contract(), {"units": [{"unit_id": "E01-VU-001", "scene_id": "E01-S01",
                                                       "editorial_shot_ids": ["E01-S01-01"]}]}, {}, {}, {})
        self.assertEqual(len(units[0]["props"]), 2)


class RequestFailure(unittest.TestCase):
    def _run(self, step):
        from unittest import mock
        import nalu_pipeline as np_
        res = np_.StageResult(np_.PASS)
        ctx = SimpleNamespace(episode="E01", say=lambda *_a: None)
        with mock.patch.object(np_, "qa_run", return_value=step):
            return np_.request_review(ctx, res, "keyframe", sub_stage="S5.q1"), res, np_

    def test_a_crashed_request_builder_is_reported_as_such(self):
        detail, res, np_ = self._run({"exit_code": 1, "stdout_tail": "", "stderr_tail": "x\nAttributeError: boom"})
        self.assertEqual(res.status, np_.BLOCKED)
        self.assertEqual(res.blockers, ["S5.q1:REVIEW_REQUEST_FAILED:keyframe:AttributeError: boom"])
        self.assertEqual(detail["how_to_answer"], [])

    def test_a_written_request_still_asks_for_review(self):
        _detail, res, np_ = self._run({"exit_code": 0, "stdout_tail": '{"request": "/x_request.json", "items": 3}'})
        self.assertEqual(res.status, np_.REVIEW_REQUIRED)


class ReviewVocabulary(unittest.TestCase):
    def test_contract_props_are_nameable(self):
        import vlm_review_protocol as v
        source = Path(v.__file__).read_text(encoding="utf-8")
        self.assertIn('getattr(exp, "contract_props", None)', source)


if __name__ == "__main__":
    unittest.main()
