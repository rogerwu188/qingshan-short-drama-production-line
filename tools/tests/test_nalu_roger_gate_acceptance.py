"""A gate FAIL is accepted only by a source-receipted line owner and exact media SHA."""
from __future__ import annotations

import hashlib
import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "roger_gate_acceptance", ROOT / "lines/nalu/runtime/tools/roger_gate_acceptance.py")
mod = importlib.util.module_from_spec(SPEC)
sys.modules["roger_gate_acceptance"] = mod
SPEC.loader.exec_module(mod)

SHA = "a" * 64


def _order(root: Path, *, bound=SHA, issuer="owner-1", status="active",
           detectors=("a", "b"), include_receipt=True):
    verbatim = "Accept the named gate failures for this exact media file."
    row = {
        "seq": 2, "id": "ACCEPT-2", "issued_by": issuer, "status": status,
        "order": verbatim,
        "decision": {"kind": mod.KIND, "episode": "E04", "gate_id": "G",
                     "detectors": list(detectors), "media_sha256": bound},
    }
    if include_receipt:
        receipt = {
            "schema": mod.RECEIPT_SCHEMA, "status": "CONFIRMED", "issued_by": issuer,
            "order_seq": 2, "order_id": "ACCEPT-2", "verbatim": verbatim,
            "recorded_at_utc": "2026-09-20T00:00:00Z",
        }
        path = root / "accept-source.json"
        path.write_text(json.dumps(receipt), encoding="utf-8")
        row["source_receipt"] = {
            "path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return row


class Acceptance(unittest.TestCase):
    def test_matching_order_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            row = _order(Path(d))
            self.assertIs(mod.find_acceptance(
                [row], episode="E04", gate_id="G", failing=["a"],
                media_sha256=SHA, expected_issuer="owner-1"), row)

    def test_missing_null_or_mismatched_media_binding_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for bound, current in ((None, SHA), (SHA, None), ("b" * 64, SHA)):
                row = _order(root, bound=bound)
                self.assertIsNone(mod.find_acceptance(
                    [row], episode="E04", gate_id="G", failing=["a"],
                    media_sha256=current, expected_issuer="owner-1"))

    def test_new_or_empty_failing_detector_is_not_covered(self):
        with tempfile.TemporaryDirectory() as d:
            row = _order(Path(d))
            self.assertIsNone(mod.find_acceptance(
                [row], episode="E04", gate_id="G", failing=["a", "c"],
                media_sha256=SHA, expected_issuer="owner-1"))
            self.assertIsNone(mod.find_acceptance(
                [row], episode="E04", gate_id="G", failing=[],
                media_sha256=SHA, expected_issuer="owner-1"))

    def test_wrong_issuer_status_or_unreceipted_order_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            rows = [_order(root, issuer="agent"), _order(root, status="superseded"),
                    _order(root, include_receipt=False)]
            for row in rows:
                self.assertIsNone(mod.find_acceptance(
                    [row], episode="E04", gate_id="G", failing=["a"],
                    media_sha256=SHA, expected_issuer="owner-1"))

    def test_record_keeps_fail_and_exact_binding(self):
        with tempfile.TemporaryDirectory() as d:
            row = _order(Path(d))
            rec = mod.acceptance_record(
                row, episode="E04", gate_id="G", failing=["b", "a"],
                media_sha256=SHA, gate_result_path="r.json")
            self.assertEqual(rec["gate_status_kept"], "FAIL")
            self.assertEqual(rec["accepted_detectors"], ["a", "b"])
            self.assertFalse(rec["self_issued"])
            self.assertEqual(rec["media_sha256_bound_by_order"], SHA)
            with self.assertRaises(ValueError):
                mod.acceptance_record(row, episode="E04", gate_id="G", failing=["a"],
                                      media_sha256="b" * 64, gate_result_path="r.json")

    def test_private_order_inbox_requires_current_unique_latest_seq(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); row = _order(root)
            inbox = root / "SUPERVISOR_ORDERS.json"
            inbox.write_text(json.dumps({"_schema": mod.ORDERS_SCHEMA,
                                         "latest_order_seq": 2, "orders": [row]}))
            self.assertEqual(mod._orders(inbox, expected_latest_seq=2), [row])
            self.assertEqual(mod._orders(inbox, expected_latest_seq=3), [])
            inbox.write_text(json.dumps({"_schema": mod.ORDERS_SCHEMA,
                                         "latest_order_seq": 2, "orders": [row, dict(row)]}))
            self.assertEqual(mod._orders(inbox, expected_latest_seq=2), [])

    def test_failing_detectors_from_gate_result(self):
        self.assertEqual(mod.failing_detectors({"detectors": {"a": "FAIL", "b": "PASS"}}), ["a"])
        self.assertEqual(mod.failing_detectors({"failures": ["x:FAIL:code", "y:FAIL"]}), ["x", "y"])


class HistoricalVoicePairAcceptance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.failure = "COPRESENT_F0_DIFF_BELOW_40HZ:A:B:10.0"
        binding = {"schema": "qingshan.voice_cast_pair_binding.v1", "episode": "E04",
                   "scene_indexes": [0], "minimum_separation_hz": 40.0,
                   "references": [{"character_id": cid, "voice_id": "voice-" + cid,
                                   "episode_first_locked": "E03", "reference_sha256": SHA,
                                   "reference_sha256_matches_registry": True,
                                   "historical_provenance": {"status": "VERIFIED"}}
                                  for cid in ("A", "B")]}
        self.pair = {"media_item_id": "VOICE_PAIR:A:B", "binding": binding}
        self.rebind()
        self.row = _order(self.root, detectors=(self.failure,))
        self.row["decision"].update({"gate_id": mod.VOICE_CAST_GATE,
            "scope_rule": mod.HISTORICAL_VOICE_SCOPE, "historical_character_ids": ["A", "B"],
            "risk_disposition": "FINAL_AUDITION_REQUIRED", "audition_performed": False,
            "media_sha256_by_item": {self.pair["media_item_id"]: self.pair["binding_sha256"]}})

    def rebind(self):
        self.pair["binding_sha256"] = hashlib.sha256(json.dumps(self.pair["binding"], ensure_ascii=False,
            sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def find(self, *, failure=None):
        return mod.find_historical_voice_pair_acceptance([self.row], episode="E04",
            pair_binding=self.pair, failing=[failure or self.failure], expected_issuer="owner-1")

    def test_matching_history_and_receipt_only(self):
        self.assertIs(self.find(), self.row)
        self.row.pop("source_receipt")
        self.assertIsNone(self.find())

    def test_exact_pair_scope_and_explicit_unheard_risk_are_required(self):
        original = copy.deepcopy(self.row)
        for key, value in (("scope_rule", "ANY_FAILURE"), ("historical_character_ids", ["A"]),
                           ("historical_character_ids", [{}]), ("audition_performed", True),
                           ("risk_disposition", "AUDITION_PASSED"), ("paid_requests_allowed", True)):
            with self.subTest(key=key, value=value):
                self.row = copy.deepcopy(original)
                self.row["decision"][key] = value
                self.assertIsNone(self.find())

    def test_new_reference_unknown_history_and_stale_binding_are_rejected(self):
        original = copy.deepcopy(self.pair)
        for key, value in (("episode_first_locked", "E04"), ("historical_provenance", {}),
                           ("historical_provenance", "invalid"), ("reference_sha256_matches_registry", False),
                           ("reference_sha256", "b" * 64), ("voice_id", "voice-B")):
            with self.subTest(key=key):
                self.pair = copy.deepcopy(original)
                self.pair["binding"]["references"][0][key] = value
                self.rebind()
                self.assertIsNone(self.find())

    def test_ineligible_failure_cannot_be_accepted_even_when_named_in_order(self):
        for failure in ("NEW_VOICE_TOO_CLOSE_IN_SCENE:A:B:0.1", "VOICE_ID_SHARED_IN_SCENE:A:B",
                        "COPRESENT_F0_DIFF_BELOW_40HZ:A:C:10.0"):
            with self.subTest(failure=failure):
                self.row["decision"]["detectors"] = [failure]
                self.assertIsNone(self.find(failure=failure))


if __name__ == "__main__":
    unittest.main()
