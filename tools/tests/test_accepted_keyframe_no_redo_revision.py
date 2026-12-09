"""A Q1-rejected still the line owner accepted keeps its reviewed prompt bytes (Mac line L03 E03 S6, 2026-12-09):
the correction block was added before the acceptance overlay ran, the prompt sha moved, and every later keyframe
submit failed the whole-batch gate (MISSING_OR_STALE_ARTIFACT)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
sys.path.insert(0, str(ROOT / "tools"))

import nalu_pipeline as npl  # noqa: E402


class AcceptedKeyframeNoRevision(unittest.TestCase):
    def test_an_accepted_still_gets_no_correction_block_and_loses_an_old_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            index_path = tmp / "q1_index.json"
            index = {"results": [{"item_id": "E03-S01-03", "status": "FAIL", "asset_sha256": "abc"}]}
            index_path.write_text(json.dumps(index), encoding="utf-8")
            (tmp / "keyframe_redo_revisions.json").write_text(json.dumps({"schema": "x", "shots": {
                "E03-S01-03": {"round": 1, "image_sha256": "abc", "corrections": [{"sentence": "本版必须：…"}]}}}),
                encoding="utf-8")
            ctx = SimpleNamespace(p=SimpleNamespace(preprod=tmp, keyframe_manifest=tmp / "none.json"),
                                  say=lambda *_a, **_k: None)

            def accept(_ctx, idx, _path):
                for row in idx["results"]:
                    npl.accept_q1_row(row, {"order": 156}, ["SCENE-AUTHORITY-LOCK"])
                return {"accepted_unit_ids": ["E03-VU-002"]}

            with mock.patch.object(npl, "apply_line_owner_q1_acceptance", side_effect=accept):
                out = npl.s5_keyframe_redo_revisions(ctx, index_path)
            self.assertEqual(out, {})
            data = json.loads((tmp / "keyframe_redo_revisions.json").read_text(encoding="utf-8"))
            self.assertNotIn("E03-S01-03", data["shots"])

    def test_a_still_nobody_accepted_still_gets_its_corrections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            index_path = tmp / "q1_index.json"
            index_path.write_text(json.dumps({"results": [{"item_id": "E03-S01-07", "status": "FAIL",
                                                           "asset_sha256": "def"}]}), encoding="utf-8")
            ctx = SimpleNamespace(p=SimpleNamespace(preprod=tmp, keyframe_manifest=tmp / "none.json"),
                                  say=lambda *_a, **_k: None)
            with mock.patch.object(npl, "apply_line_owner_q1_acceptance", return_value={"accepted_unit_ids": []}):
                out = npl.s5_keyframe_redo_revisions(ctx, index_path)
            self.assertIn("E03-S01-07", out)


if __name__ == "__main__":
    unittest.main()
