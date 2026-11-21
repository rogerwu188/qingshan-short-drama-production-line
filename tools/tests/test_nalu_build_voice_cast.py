"""build_voice_cast: measured reference bands + co-presence precheck (no provider calls)."""
import importlib.util
import copy
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("build_voice_cast", ROOT / "lines/nalu/runtime/tools/build_voice_cast.py")
mod = importlib.util.module_from_spec(SPEC)
sys.modules["build_voice_cast"] = mod
SPEC.loader.exec_module(mod)

CONTRACT = {"episode": "EXX",
            "character_entities": [{"character_id": "CHAR-A"}, {"character_id": "CHAR-B"}, {"character_id": "CHAR-SILENT"}],
            "audio_contract": {"dialogue_units": [{"shot_id": "EXX-S01-01", "speaker_id": "CHAR-A"},
                                                  {"shot_id": "EXX-S01-01", "speaker_id": "CHAR-B"}]},
            "shots": [{"shot_id": "EXX-S01-01", "scene_id": "EXX-S01",
                       "prompt_spec": {"cast": [{"character_id": "CHAR-A"}, {"character_id": "CHAR-B"}, {"character_id": "CHAR-SILENT"}]}}]}


def sawtooth_wav(path: Path, f0: float, seconds: float = 1.5, sr: int = 48000):
    import numpy as np
    import soundfile as sf
    t = np.arange(int(seconds * sr)) / sr
    y = 0.5 * (2 * ((t * f0) % 1.0) - 1.0)
    sf.write(str(path), y.astype("float32"), sr)


@patch.dict(os.environ, {"NALU_VOICE_COPRESENT_RULE": "F0_40HZ"})
class VoiceCast(unittest.TestCase):
    def test_copresence(self):
        self.assertEqual(mod.scene_copresence(CONTRACT), [["CHAR-A", "CHAR-B"]])

    @unittest.skipIf(shutil.which("ffmpeg") is None or importlib.util.find_spec("numpy") is None
                     or importlib.util.find_spec("soundfile") is None, "ffmpeg + numpy + soundfile needed")
    def test_measured_bands_and_precheck(self):
        tmp = Path(tempfile.mkdtemp())
        sawtooth_wav(tmp / "a.wav", 120.0)
        sawtooth_wav(tmp / "b.wav", 125.0)          # close pitch: overlap plus the current hard 40 Hz rule
        registry = {"major_roles": [
            {"character_id": "CHAR-A", "status": "LOCKED_PRODUCTION_READY", "generation_voice_id": "v1", "local_reference": str(tmp / "a.wav")},
            {"character_id": "CHAR-B", "status": "LOCKED_PRODUCTION_READY", "generation_voice_id": "v2", "local_reference": str(tmp / "b.wav")}]}
        (tmp / "contract.json").write_text(json.dumps(CONTRACT)); (tmp / "registry.json").write_text(json.dumps(registry))
        report = mod.build("EXX", tmp / "contract.json", tmp / "registry.json", tmp / "cast.json", tmp / "report.json")
        cast = json.loads((tmp / "cast.json").read_text())
        self.assertNotIn("CHAR-SILENT", cast["characters"])            # silent characters need no voice
        f0 = cast["characters"]["CHAR-A"]["reference_f0_hz"]
        self.assertTrue(f0 and abs(f0 - 120.0) / 120.0 < 0.05)
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any(r.startswith("COPRESENT_F0_DIFF_BELOW_40HZ") for r in report["failures"]))
        self.assertEqual(cast["characters"]["CHAR-A"]["reference_f0_method"], mod.F0_METHOD)
        self.assertTrue(any(r.startswith("F0_BAND_OVERLAP_REQUIRES_HUMAN") for r in report["requires_human"]))
        shutil.rmtree(tmp, ignore_errors=True)


@patch.dict(os.environ, {"NALU_VOICE_COPRESENT_RULE": "F0_40HZ"})
class HistoricalVoiceAdmission(unittest.TestCase):
    """Synthetic references exercise real order receipts and the real CLI, offline."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.contract = copy.deepcopy(CONTRACT)
        self.contract["episode"] = "E67"
        self.registry = {"major_roles": []}
        self.add_voice("CHAR-A", 120.0)
        self.add_voice("CHAR-B", 125.0)
        self.f0_patch = patch.object(mod, "measure_reference_f0", side_effect=lambda p: {
            "reference_f0_hz": float(p.read_text().split("|")[0]),
            "reference_f0_method": "SYNTHETIC_TEST_ONLY", "reference_duration_s": 1.0})
        self.f0_patch.start()
        self.addCleanup(self.f0_patch.stop)

    def add_voice(self, cid, f0, *, first="E66"):
        path = self.root / (cid + ".wav")
        path.write_text(str(f0))
        self.registry["major_roles"].append({
            "character_id": cid, "status": "LOCKED_PRODUCTION_READY", "generation_voice_id": "v-" + cid,
            "local_reference": str(path), "local_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "episode_first_locked": first})
        if cid not in {r["character_id"] for r in self.contract["character_entities"]}:
            self.contract["character_entities"].append({"character_id": cid})
            self.contract["audio_contract"]["dialogue_units"].append({"shot_id": "EXX-S01-01", "speaker_id": cid})

    def build(self, *, with_order=False):
        for name, data in (("contract", self.contract), ("registry", self.registry)):
            (self.root / (name + ".json")).write_text(json.dumps(data))
        return mod.build("E67", self.root / "contract.json", self.root / "registry.json",
                         self.root / "cast.json", self.root / "report.json",
                         orders_path=self.root / "orders.json" if with_order else None,
                         expected_latest_seq=2, expected_issuer="owner-1")

    def authorize(self, report, ids=("CHAR-A", "CHAR-B")):
        verbatim = "Keep these historical voices; accept pitch proximity as a final-audition risk."
        items = [r for r in report["historical_pair_bindings"]
                 if set(r["media_item_id"].split(":")[1:]) <= set(ids)]
        failures = [f for f in report["failures"] + report["requires_human"]
                    if set(f.split(":")[1:3]) <= set(ids)]
        receipt = {"schema": mod._rga.RECEIPT_SCHEMA, "status": "CONFIRMED", "issued_by": "owner-1",
                   "order_seq": 2, "order_id": "VOICE-2", "verbatim": verbatim,
                   "recorded_at_utc": "2026-10-31T00:00:00Z"}
        path = self.root / "receipt.json"
        path.write_text(json.dumps(receipt))
        row = {"seq": 2, "id": "VOICE-2", "issued_by": "owner-1", "status": "active", "order": verbatim,
               "source_receipt": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
               "decision": {"kind": mod._rga.KIND, "episode": "E67", "gate_id": mod._rga.VOICE_CAST_GATE,
                            "scope_rule": mod._rga.HISTORICAL_VOICE_SCOPE, "historical_character_ids": list(ids),
                            "risk_disposition": "FINAL_AUDITION_REQUIRED", "audition_performed": False,
                            "detectors": failures,
                            "media_sha256_by_item": {r["media_item_id"]: r["binding_sha256"] for r in items}}}
        inbox = {"_schema": mod._rga.ORDERS_SCHEMA, "latest_order_seq": 2, "orders": [row]}
        (self.root / "orders.json").write_text(json.dumps(inbox))
        return inbox

    def cli(self):
        argv = ["build_voice_cast.py", "--episode", "E67", "--contract", str(self.root / "contract.json"),
                "--registry", str(self.root / "registry.json"), "--out", str(self.root / "cast.json"),
                "--report", str(self.root / "report.json"), "--orders", str(self.root / "orders.json"),
                "--latest-order-seq", "2", "--line-owner-id", "owner-1"]
        stdout = io.StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(stdout):
            code = mod.main()
        return code, json.loads(stdout.getvalue())

    def test_exact_historical_acceptance_keeps_measured_fail_and_cli_exit_zero(self):
        before = self.build()
        self.authorize(before)
        after = self.build(with_order=True)
        self.assertEqual(after["status"], "FAIL")
        self.assertEqual(after["failures"], before["failures"])
        self.assertEqual(after["requires_human"], before["requires_human"])
        self.assertEqual(after["admission_status"], "ACCEPTED_BY_LINE_OWNER")
        self.assertFalse(after["line_owner_acceptances"][0]["audition_performed"])
        self.assertEqual(after["line_owner_acceptances"][0]["gate_status_kept"], "FAIL")
        self.assertEqual(after["copresent_f0_matrix"]["min_diff_hz"], 40.0)
        code, output = self.cli()
        self.assertEqual(code, 0)
        self.assertEqual(output["status"], "FAIL")
        self.assertEqual(output["admission_status"], "ACCEPTED_BY_LINE_OWNER")

    def test_partial_acceptance_keeps_new_character_pairs_blocked_even_if_named(self):
        self.add_voice("CHAR-NEW", 150.0, first="E67")
        before = self.build()
        self.authorize(before, ids=("CHAR-A", "CHAR-B", "CHAR-NEW"))
        after = self.build(with_order=True)
        self.assertEqual(after["admission_status"], "PARTIALLY_ACCEPTED_BLOCKED")
        self.assertEqual(len(after["line_owner_acceptances"]), 1)
        self.assertTrue(any("CHAR-NEW" in f for f in after["remaining_failures"]))
        self.assertEqual(self.cli()[0], 1)

    def test_reference_byte_change_or_unknown_history_cannot_reuse_acceptance(self):
        self.authorize(self.build())
        row = self.registry["major_roles"][0]
        path = Path(row["local_reference"])
        path.write_text("120.0|different-bytes-same-f0")
        row["local_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(self.build(with_order=True)["admission_status"], "BLOCKED")
        self.authorize(self.build())
        row.pop("episode_first_locked")
        self.assertEqual(self.build(with_order=True)["admission_status"], "BLOCKED")

    def test_registry_sha_mismatch_and_shared_voice_never_admitted(self):
        row = self.registry["major_roles"][0]
        row["local_sha256"] = "0" * 64
        self.authorize(self.build())
        self.assertEqual(self.build(with_order=True)["admission_status"], "BLOCKED")
        row["local_sha256"] = hashlib.sha256(Path(row["local_reference"]).read_bytes()).hexdigest()
        self.registry["major_roles"][1]["generation_voice_id"] = row["generation_voice_id"]
        self.authorize(self.build())
        after = self.build(with_order=True)
        self.assertEqual(after["admission_status"], "BLOCKED")
        self.assertTrue(any(f.startswith("VOICE_ID_SHARED_IN_SCENE:") for f in after["remaining_failures"]))

    def test_receipt_missing_or_new_blocker_is_not_covered(self):
        self.authorize(self.build())
        (self.root / "receipt.json").unlink()
        self.assertEqual(self.build(with_order=True)["admission_status"], "BLOCKED")
        self.authorize(self.build())
        self.contract["character_entities"].append({"character_id": "MISSING"})
        self.contract["audio_contract"]["dialogue_units"].append({"shot_id": "EXX-S01-01", "speaker_id": "MISSING"})
        after = self.build(with_order=True)
        self.assertNotEqual(after["admission_status"], "ACCEPTED_BY_LINE_OWNER")
        self.assertIn("VOICE_CAST_CHARACTER_MISSING:MISSING", after["remaining_failures"])

    def test_legacy_unreceipted_environment_does_not_claim_pass(self):
        with patch.dict(os.environ, {"NALU_VOICE_CAST_OVERLAP_DECISION": "ACCEPT_ADVISORY"}):
            report = self.build()
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["admission_status"], "BLOCKED")
        self.assertNotIn("human_acceptance", report)

    def test_unverified_cannot_be_hidden_by_any_admission_or_pass_status(self):
        report = self.build()
        inbox = self.authorize(report)
        cast = json.loads((self.root / "cast.json").read_text())
        report["unverified"] = ["UNKNOWN_REFERENCE_MEASUREMENT"]
        mod.historical_pair_admission(report, cast, episode="E67", orders=inbox["orders"],
                                      expected_issuer="owner-1", report_path=self.root / "report.json")
        self.assertEqual(report["admission_status"], "PARTIALLY_ACCEPTED_BLOCKED")
        # A contradictory upstream status cannot override the admission overlay.
        report["status"] = "PASS"
        with patch.object(mod, "build", return_value=report):
            self.assertEqual(self.cli()[0], 1)

    def test_sha_bound_legacy_registry_proves_matching_voice_only(self):
        source = self.root / "prior.json"
        source.write_text(json.dumps({"episode_scope": "E66", "major_roles": [
            {"entity_id": "old", "remote_asset_id": "legacy-voice"}]}))
        row = {"reuse_provenance": {"source_registry": str(source), "source_entity_id": "old",
                "source_registry_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}}
        proof = mod.historical_voice_provenance(row, "E67", "legacy-voice")
        self.assertEqual(proof["status"], "VERIFIED")
        self.assertEqual(mod.historical_voice_provenance(row, "E67", "different")["status"], "UNVERIFIED")
        self.assertEqual(mod.historical_voice_provenance({**row, "episode_first_locked": "E67"}, "E67", "legacy-voice")["status"], "NEW_THIS_EPISODE")
        source.write_text(source.read_text() + "\n")
        self.assertEqual(mod.historical_voice_provenance(row, "E67", "legacy-voice")["status"], "UNVERIFIED")

    def refresh_row(self, row, *, revision="r2"):
        previous = copy.deepcopy(row)
        request = {"episode": "E67", "revision": revision, "mode": "REFRESH_SAME_VOICE",
                   "character_id": row["character_id"], "previous_reference_sha256": row["local_sha256"],
                   "previous_voice_id": row["generation_voice_id"], "voice_id": row["generation_voice_id"]}
        request_sha = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        new_sha = hashlib.sha256(revision.encode()).hexdigest()
        old_history = previous.pop("reference_revision_history", [])
        row.clear()
        row.update({"character_id": previous["character_id"], "generation_voice_id": previous["generation_voice_id"],
                    "local_sha256": new_sha, "reference_revision": request,
                    "reference_revision_request_sha256": request_sha,
                    "reference_revision_history": old_history + [{"request": request, "request_sha256": request_sha,
                        "previous_reference": previous, "new_reference_sha256": new_sha}]})
        return row

    def test_same_voice_refresh_preserves_sha_bound_historical_intake_proof(self):
        source = self.root / "old-registry.json"
        source.write_text(json.dumps({"episode_scope": "E66", "major_roles": [
            {"entity_id": "old", "generation_voice_id": "v-CHAR-A"}]}))
        row = copy.deepcopy(self.registry["major_roles"][0])
        row.pop("episode_first_locked")
        row["reuse_provenance"] = {"source_registry": str(source), "source_entity_id": "old",
            "source_registry_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
        self.refresh_row(row)
        proof = mod.historical_voice_provenance(row, "E67", "v-CHAR-A")
        self.assertEqual(proof["basis"], "SAME_VOICE_REFERENCE_REFRESH_CHAIN")
        self.assertEqual(proof["previous_provenance"]["basis"], "SHA_BOUND_HISTORICAL_REGISTRY")
        self.refresh_row(row, revision="r3")
        self.assertEqual(mod.historical_voice_provenance(row, "E67", "v-CHAR-A")["status"], "VERIFIED")
        source.write_text(source.read_text() + "\n")
        self.assertEqual(mod.historical_voice_provenance(row, "E67", "v-CHAR-A")["status"], "UNVERIFIED")

    def test_refresh_chain_rejects_recast_broken_sha_character_and_new_voice(self):
        original = self.refresh_row(copy.deepcopy(self.registry["major_roles"][0]))
        variants = []
        for key, value in (("mode", "RECAST"), ("previous_voice_id", "different"),
                           ("character_id", "different"), ("previous_reference_sha256", "0" * 64)):
            row = copy.deepcopy(original)
            row["reference_revision"][key] = value
            variants.append(row)
        for key, value in (("local_sha256", "0" * 64), ("reference_revision_request_sha256", "0" * 64),
                           ("episode_first_locked", "E67")):
            variants.append({**copy.deepcopy(original), key: value})
        row = copy.deepcopy(original)
        row["reference_revision_history"][-1]["previous_reference"]["episode_first_locked"] = "E67"
        variants.append(row)
        row = copy.deepcopy(original)
        row["reference_revision_history"][-1]["previous_reference"].pop("episode_first_locked")
        variants.append(row)
        for index, row in enumerate(variants):
            with self.subTest(index=index):
                self.assertNotEqual(mod.historical_voice_provenance(row, "E67", "v-CHAR-A")["status"], "VERIFIED")


if __name__ == "__main__":
    unittest.main()
