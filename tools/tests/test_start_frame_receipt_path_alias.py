"""A start-frame receipt that binds another path to the SAME bytes is the same evidence (fleet …0301 焚骨宴 E01,
2026-12-04): the review request bound keyframes/E01-S01-05-keyframe-v1.png (a continuity-derived byte copy of the
predecessor's real tail) while the rolling wave compiled real_final_frames/E01-VU-002.png.  The exact sha256 is the
binding; a sha mismatch is still refused."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "lines" / "nalu" / "runtime" / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import build_nalu_preproduction as bnp  # noqa: E402
import start_frame_evidence_writer as sfw  # noqa: E402
from tools.grouped_anchor_semantic_contract import same_reference, validate_start_anchor_semantics  # noqa: E402

UNIT = "E01-VU-003"
SPEC = {"cast": [], "props": [], "space": {"location": "LOC-1", "subspace": "edge"},
        "action": {"start_state": "x"}, "visual_design": {"still_prompt_contract": "x"}, "camera": {}}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _layout(d: str, *, same_bytes: bool = True):
    root = Path(d)
    tails = root / "real_final_frames"
    keys = root / "keyframes"
    tails.mkdir()
    keys.mkdir()
    tail = tails / "E01-VU-002.png"
    tail.write_bytes(b"\x89PNG tail of VU-002")
    key = keys / "E01-S01-05-keyframe-v1.png"
    key.write_bytes(tail.read_bytes() if same_bytes else b"\x89PNG other")
    (keys / "E01-S01-05-keyframe-v1.derived.json").write_text(json.dumps({
        "source_real_final_frame": str(tail), "source_sha256": _sha(tail), "sha256": _sha(key)}))
    return root, tail, key


def _receipt(root: Path, path: Path, sha: str) -> None:
    target = root / "reports" / "start_frame_evidence" / f"{UNIT}_start_frame_evidence.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({
        "status": "PASS", "reference_path": str(path), "reference_sha256": sha,
        "observed_visible_characters": [], "observed_visible_props": [],
        "observed_space_anchors": ["LOC-1", "edge"], "camera_start_framing_match": True,
        "space_match": True, "empty_establishing_frame": True}))


def _contract(tail: Path, root: Path) -> list[dict]:
    editorial = {"shots": [{"shot_id": "E01-S01-05", "prompt_spec": SPEC}]}
    anchor = {"units": [{"unit_id": UNIT, "editorial_shot_ids": ["E01-S01-05"],
                         "reference_image_task_keys": ["E01-VU-002:REAL_FINAL_FRAME"],
                         "reference_image_paths": [str(tail)]}]}
    return bnp.build_start_frame_contracts(anchor, editorial, root, None, tail.parent)


class CompilerPickupTests(unittest.TestCase):
    def test_receipt_on_keyframe_path_passes_wave_contract_on_tail_path(self):
        with tempfile.TemporaryDirectory() as d:
            root, tail, key = _layout(d)
            _receipt(root, key, _sha(key))
            row = _contract(tail, root)[0]
            self.assertEqual(row["pending_inputs"], [])
            self.assertEqual(row["status"], "PASS")
            self.assertEqual(row["reference_path"], str(tail))
            self.assertEqual(row["evidence_reference_path"], str(key))

    def test_different_path_and_different_sha_still_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            root, tail, key = _layout(d)
            _receipt(root, key, "0" * 64)
            row = _contract(tail, root)[0]
            self.assertIn("START_FRAME_OBSERVATION_EVIDENCE_RECEIPT_PATH_MISMATCH", row["pending_inputs"])
            self.assertNotEqual(row["status"], "PASS")

    def test_same_path_stale_sha_still_stale(self):
        with tempfile.TemporaryDirectory() as d:
            root, tail, _ = _layout(d)
            _receipt(root, tail, "0" * 64)
            row = _contract(tail, root)[0]
            self.assertIn("START_FRAME_OBSERVATION_EVIDENCE_RECEIPT_SHA_STALE", row["pending_inputs"])


class ValidatorTests(unittest.TestCase):
    def _validate(self, root: Path, evidence_path: Path, evidence_sha: str, tail: Path):
        evidence = root / "evidence.json"
        evidence.write_text(json.dumps({
            "status": "PASS", "reference_path": str(evidence_path), "reference_sha256": evidence_sha,
            "observed_visible_characters": [], "observed_visible_props": [],
            "observed_space_anchors": ["edge"], "camera_start_framing_match": True,
            "space_match": True, "empty_establishing_frame": True}))
        contract = {"status": "PASS", "reference_path": str(tail), "reference_sha256": _sha(tail),
                    "evidence_ref": str(evidence), "observed_visible_characters": [],
                    "observed_visible_props": [], "observed_space_anchors": ["edge"],
                    "camera_start_framing_match": True, "space_match": True, "empty_establishing_frame": True}
        return validate_start_anchor_semantics(
            contract, unit_id=UNIT, first_reference={"path": str(tail), "sha256": _sha(tail)},
            first_prompt_spec={"cast": []}, camera_plan={"start_framing": None},
            required_space_anchors=["edge"], root=root)

    def test_evidence_alias_path_same_sha_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root, tail, key = _layout(d)
            out = self._validate(root, key, _sha(key), tail)
            self.assertEqual(out["reference_path"], str(tail))

    def test_evidence_alias_path_other_sha_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root, tail, key = _layout(d)
            with self.assertRaisesRegex(ValueError, "evidence reference path mismatch"):
                self._validate(root, key, "0" * 64, tail)

    def test_same_reference_needs_both_shas(self):
        self.assertTrue(same_reference("a", None, "a", None))
        self.assertFalse(same_reference("a", None, "b", None))
        self.assertFalse(same_reference("a", "", "b", ""))
        self.assertTrue(same_reference("a", "x", "b", "x"))
        self.assertFalse(same_reference("a", "x", "b", "y"))


class WriterCanonicalPathTests(unittest.TestCase):
    def test_derived_keyframe_canonicalises_to_tail(self):
        with tempfile.TemporaryDirectory() as d:
            _, tail, key = _layout(d)
            self.assertEqual(sfw.canonical_start_frame(str(key)), str(tail))

    def test_changed_bytes_keep_reviewed_path(self):
        with tempfile.TemporaryDirectory() as d:
            _, _, key = _layout(d, same_bytes=False)
            self.assertEqual(sfw.canonical_start_frame(str(key)), str(key))

    def test_own_keyframe_without_sidecar_is_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            own = Path(d) / "own.png"
            own.write_bytes(b"own")
            self.assertEqual(sfw.canonical_start_frame(str(own)), str(own))
            self.assertIsNone(sfw.canonical_start_frame(None))


if __name__ == "__main__":
    unittest.main()
