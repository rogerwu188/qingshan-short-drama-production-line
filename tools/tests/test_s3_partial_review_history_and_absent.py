"""焚骨宴 E06 (box .11, 2026-12-07): S3 stopped after a redo round.

* The redo round's identity review named only the redone subjects; 春桃 / 春杏 / 主母 had PASSED the earlier review
  of this episode, but a requirement rebuild reset their rows to NEEDS_REVALIDATION and nothing re-locked them, so
  their character rows (and so their wardrobe rows) stayed unlocked.  The identity lock now carries partial review
  history over, sha-bound, newest review first.
* (the wardrobe-side history / seq214 acceptance carry-over is PR #455, test_non_plate_partial_review_acceptance)
* Neither 秋雁 nor 晚翠 has a shot in E06: a character with no shot never blocks S3 on review findings, while a
  character who IS in a shot still fails closed.
* A structured non-plate FAIL overflowed the 4 KB stdout tail and was labelled CRASHED; the summary is compact."""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

SCHEMA = "ai_drama.production_asset_library.v1"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def contract(*present: str, entities: tuple[str, ...] = ()) -> dict:
    ids = sorted(set(present) | set(entities))
    return {"character_entities": [{"character_id": cid, "canonical_name": cid.split("-")[-1]} for cid in ids],
            "shots": [{"shot_id": "S1", "prompt_spec": {"cast": [{"character_id": cid} for cid in present]}}]}


class PresenceTests(unittest.TestCase):
    def test_cast_dialogue_and_unknown(self):
        common = importlib.import_module("nalu_qa_common")
        c = contract("CHAR-A", entities=("CHAR-B", "CHAR-C"))
        c["shots"][0]["prompt_spec"]["dialogue"] = ["C：offscreen line"]
        self.assertEqual(common.characters_in_episode_shots(c), {"CHAR-A", "CHAR-C"})
        self.assertIsNone(common.characters_in_episode_shots({"shots": []}))
        self.assertIsNone(common.characters_in_episode_shots(None))


class IdentityLockHistoryTests(unittest.TestCase):
    def setUp(self):
        self.lock = importlib.import_module("identity_qa_lock")
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.reviews = self.base / "reviews"
        self.reviews.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def plate(self, cid: str, data: bytes | None = None) -> Path:
        path = self.base / f"E06_{cid}.png"
        path.write_bytes(data or cid.encode())
        return path

    def item(self, cid: str, verdict: str, plate: Path) -> dict:
        return {"item_id": cid, "verdict": verdict, "answers": {"wardrobe_matches_bible": "PASS"}, "defects": [],
                "request_item": {"category": "characters", "media": [
                    {"role": "IDENTITY_PLATE", "path": str(plate), "sha256": sha(plate.read_bytes())}]}}

    def review(self, stamp: str, items: list[dict]) -> tuple[Path, dict]:
        data = {"kind": "identity", "validation": {"status": "PASS"}, "questionnaire": {},
                "reviewed_at": stamp, "items": items}
        path = self.reviews / f"E06-identity-{stamp}_submitted.json"
        path.write_text(json.dumps(data))
        return path, data

    def run_lock(self, latest: tuple[Path, dict], rows: dict, contract_doc: dict) -> tuple[dict, dict]:
        lib = self.base / "episode_library.json"
        lib.write_text(json.dumps({"schema": SCHEMA, "project_id": "SER", "assets": {"characters": rows}}))
        reqs = self.base / "asset_requirements.json"
        reqs.write_text(json.dumps({"assets": {"characters": [{"asset_id": cid} for cid in rows]}}))
        p = SimpleNamespace(identity_library=lib, asset_library=self.base / "absent_series.json", series_id="SER",
                            asset_requirements=reqs, character_registry=self.base / "reg.json",
                            identity_qa=self.base / "qa.json", identity=self.base, character_sources=self.base,
                            plates=self.base, scope_id="SER")
        measured = {"method": "INSIGHTFACE_COSINE_V1", "decision": "PASS", "failures": []}
        with mock.patch.object(self.lock, "QaPaths", return_value=p), \
                mock.patch.object(self.lock, "Expectations", return_value=SimpleNamespace(contract=contract_doc)), \
                mock.patch.object(self.lock, "build_registry", return_value={"status": "WRITTEN"}), \
                mock.patch.object(self.lock, "distinctness_summary", return_value={}), \
                mock.patch.object(self.lock, "measure_plate_identity", return_value=measured), \
                mock.patch.object(self.lock, "_studio_link", return_value={}), \
                mock.patch.object(self.lock, "_identity_acceptance_orders", return_value=([], "")), \
                mock.patch.object(self.lock._render_style, "resolve_runtime", return_value="live_action"):
            record = self.lock.materialise("E06", latest[1], latest[0], rights_basis="R")
        return record, json.loads(lib.read_text())["assets"]["characters"]

    def test_earlier_review_pass_carries_over_for_subject_absent_from_latest(self):
        a, b = self.plate("CHAR-A"), self.plate("CHAR-B")
        self.review("20261207T012540Z", [self.item("CHAR-A", "REJECT", a), self.item("CHAR-B", "PASS", b)])
        latest = self.review("20261207T013621Z", [self.item("CHAR-A", "PASS", a)])
        rows = {"CHAR-A": {"status": "REQUIRED_UNCREATED"},
                "CHAR-B": {"status": "NEEDS_REVALIDATION", "artifacts": [{"sha256": sha(b.read_bytes())}]}}
        record, lib = self.run_lock(latest, rows, contract("CHAR-A", "CHAR-B"))
        self.assertEqual(record["status"], "PASS")
        self.assertEqual(lib["CHAR-B"]["status"], "LOCKED")
        self.assertIn("012540Z", lib["CHAR-B"]["qa"]["review_file"])
        self.assertEqual(record["carried_from_earlier_reviews"], ["CHAR-B"])

    def test_changed_plate_bytes_are_not_carried(self):
        a, b = self.plate("CHAR-A"), self.plate("CHAR-B")
        self.review("20261207T012540Z", [self.item("CHAR-B", "PASS", b)])
        b.write_bytes(b"a new plate nobody reviewed")
        latest = self.review("20261207T013621Z", [self.item("CHAR-A", "PASS", a)])
        rows = {"CHAR-A": {"status": "REQUIRED_UNCREATED"}, "CHAR-B": {"status": "NEEDS_REVALIDATION"}}
        record, lib = self.run_lock(latest, rows, contract("CHAR-A", "CHAR-B"))
        self.assertEqual(lib["CHAR-B"]["status"], "NEEDS_REVALIDATION")
        self.assertEqual(record["carried_from_earlier_reviews"], [])

    def test_newer_review_outranks_older_one(self):
        a, b = self.plate("CHAR-A"), self.plate("CHAR-B")
        self.review("20261207T010000Z", [self.item("CHAR-B", "PASS", b)])
        self.review("20261207T012540Z", [self.item("CHAR-B", "REJECT", b)])
        latest = self.review("20261207T013621Z", [self.item("CHAR-A", "PASS", a)])
        rows = {"CHAR-A": {"status": "REQUIRED_UNCREATED"}, "CHAR-B": {"status": "NEEDS_REVALIDATION"}}
        record, lib = self.run_lock(latest, rows, contract("CHAR-A", "CHAR-B"))
        self.assertEqual(lib["CHAR-B"]["status"], "QA_FAILED_NOT_LOCKED")
        self.assertEqual(record["status"], "FAIL")  # CHAR-B is in a shot: fail closed

    def test_absent_character_reject_does_not_block_but_present_one_does(self):
        a, c = self.plate("CHAR-A"), self.plate("CHAR-C")
        latest = self.review("20261207T013621Z", [self.item("CHAR-A", "PASS", a), self.item("CHAR-C", "REJECT", c)])
        rows = {"CHAR-A": {"status": "REQUIRED_UNCREATED"}, "CHAR-C": {"status": "REQUIRED_UNCREATED"}}
        record, lib = self.run_lock(latest, rows, contract("CHAR-A", entities=("CHAR-C",)))
        self.assertEqual(record["status"], "PASS")
        self.assertEqual(record["absent_not_locked"], ["CHAR-C"])
        self.assertEqual(lib["CHAR-C"]["status"], "QA_FAILED_NOT_LOCKED")  # honest: never locked
        record, lib = self.run_lock(latest, rows, contract("CHAR-A", "CHAR-C"))
        self.assertEqual(record["status"], "FAIL")
        self.assertEqual(record["absent_not_locked"], [])

    def test_unknown_contract_fails_closed(self):
        a, c = self.plate("CHAR-A"), self.plate("CHAR-C")
        latest = self.review("20261207T013621Z", [self.item("CHAR-A", "PASS", a), self.item("CHAR-C", "REJECT", c)])
        rows = {"CHAR-A": {"status": "REQUIRED_UNCREATED"}, "CHAR-C": {"status": "REQUIRED_UNCREATED"}}
        record, _lib = self.run_lock(latest, rows, {})
        self.assertEqual(record["status"], "FAIL")


class NonPlateSummaryTests(unittest.TestCase):
    def test_stdout_summary_stays_small_and_keeps_the_labels(self):
        np_lock = importlib.import_module("library_lock_non_plate")
        long_errors = ["registry_row_locked_production_ready:FAIL"] * 6
        failures = [{"category": "voices", "asset_id": f"VOICE-{i}", "errors": long_errors,
                     "expected_before_s4": True, "note": "VOICE_REFERENCE_PENDING_S4: " + "x" * 120}
                    for i in range(12)]
        failures.append({"category": "wardrobe", "asset_id": "WARD-C", "errors": ["x:FAIL"],
                         "absent_from_episode": True})
        report = {"status": "FAIL", "locked_count": 24, "failed_count": len(failures), "failures": failures}
        line = json.dumps(np_lock.compact_summary(report, "/r.json"), ensure_ascii=False, separators=(",", ":"))
        self.assertLess(len(line.encode()), 4096)
        self.assertGreater(len(json.dumps(report).encode()), 4096)  # the E06 shape that overflowed
        parsed = json.loads(line)
        self.assertEqual(parsed["failed_count"], 13)
        self.assertTrue(parsed["failures"][0]["expected_before_s4"])
        self.assertTrue(parsed["failures"][-1]["absent_from_episode"])


class RedoSkipsAbsentCharacterTests(unittest.TestCase):
    def test_rejected_card_of_absent_character_is_not_redone(self):
        sys.path.insert(0, str(ROOT / "tools"))
        np_ = importlib.import_module("nalu_pipeline")
        item = {"item_id": "CHAR-C", "verdict": "REJECT", "answers": {"wardrobe_matches_bible": "FAIL"},
                "failed_answers": ["wardrobe_matches_bible"], "defects": []}
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            prompts = tmp / "prompts"
            prompts.mkdir()
            plates = tmp / "plates"
            plates.mkdir()
            (plates / "E06_CHAR-C_tsk_abcdefgh123.png").write_bytes(b"p")
            contract_path = tmp / "contract.json"
            contract_path.write_text(json.dumps(contract("CHAR-A", entities=("CHAR-C",))))
            ctx = SimpleNamespace(p=SimpleNamespace(prompt_dir=prompts, identity_plan=tmp / "plan.json",
                                                    identity=tmp, identity_harvest_dir=plates,
                                                    contract=contract_path),
                                  episode="E06", say=lambda *_a: None)
            with mock.patch.object(np_, "latest_submitted_review", return_value=(tmp / "r.json", {"items": [item]})), \
                    mock.patch.object(np_, "sha256_file", return_value="S"), \
                    mock.patch.object(np_, "_identity_order_texts", return_value=[]):
                out = np_.s3_identity_redo_revisions(ctx, {})
            self.assertEqual(out["rows"], {"CHAR-C": "SKIPPED_ABSENT_FROM_EPISODE"})
            self.assertTrue(any(plates.glob("*.png")))  # nothing parked, nothing paid


if __name__ == "__main__":
    unittest.main()
