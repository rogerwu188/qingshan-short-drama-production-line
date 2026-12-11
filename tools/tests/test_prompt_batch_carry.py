"""焚骨宴 E09 (2026-12-10): after 4 keyframe Q1 redos the producer re-read the whole 10-unit prompt batch twice (~34 cr).
A unit whose keyframe and video prompt bytes are unchanged carries its earlier PASS receipt; only the changed units
are read again."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

import prompt_batch_qa as pbq  # noqa: E402


def _row(uid, kf="k1", vp="v1"):
    return {"unit_id": uid, "keyframe_prompt": {"sha256": kf}, "video_prompt": {"sha256": vp}}


class CarryTest(unittest.TestCase):
    def test_only_an_unchanged_pass_carries(self):
        with tempfile.TemporaryDirectory() as tmp:
            carry = Path(tmp)
            rec = {"status": "PASS", "reviewer_verdict": "PASS", "keyframe_prompt_sha256": "k1",
                   "video_prompt_sha256": "v1", "reviewed_at": "2026-12-10T22:07:00Z"}
            (carry / "VU-1.json").write_text(json.dumps(rec))
            self.assertIsNotNone(pbq.carried_receipt(carry, _row("VU-1")))
            self.assertIsNone(pbq.carried_receipt(carry, _row("VU-1", kf="k2")))    # keyframe prompt revised
            self.assertIsNone(pbq.carried_receipt(carry, _row("VU-1", vp="v2")))
            self.assertIsNone(pbq.carried_receipt(carry, _row("VU-2")))
            (carry / "VU-1.json").write_text(json.dumps({**rec, "status": "FAIL"}))
            self.assertIsNone(pbq.carried_receipt(carry, _row("VU-1")))

    def test_prepare_keeps_pass_receipts_before_clearing(self):
        text = (ROOT / "skills/nalu-claude-code/scripts/prompt_batch_prepare.sh").read_text()
        self.assertLess(text.index("prompt_batch_qa_carry/"), text.index("rm -f $REP/prompt_batch_qa/*.json"))


if __name__ == "__main__":
    unittest.main()
