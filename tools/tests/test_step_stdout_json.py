"""ctx.run steps keep ``stdout_tail`` only; the stamp readers used ``step.get("stdout")`` (Mac line L03 E03 S6,
2026-12-09).  The S5 own-keyframe incremental review therefore never fired and the paid submit failed closed with
FINAL_PROMPT_NOT_BOUND_TO_BATCH."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
sys.path.insert(0, str(ROOT / "tools"))

import nalu_pipeline as np_  # noqa: E402


class StepStdoutJson(unittest.TestCase):
    def test_reads_the_full_stdout_from_the_step_log(self) -> None:
        payload = {"stamped": 0, "left_unstamped": [{"task_key": "E03-S01-03-KEYFRAME-V1",
                                                     "reason": "PROMPT_NOT_THE_REVIEWED_ONE"}] * 200}
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "step.log"
            log.write_text("# exit=0\n--- stdout ---\n" + json.dumps(payload) + "\n\n--- stderr ---\n\n",
                           encoding="utf-8")
            step = {"log": str(log), "stdout_tail": np_.tail(json.dumps(payload))}
            self.assertEqual(np_.step_stdout_json(step), payload)

    def test_falls_back_to_the_tail_and_never_raises(self) -> None:
        self.assertEqual(np_.step_stdout_json({"stdout_tail": '{"status": "PARTIAL"}'}), {"status": "PARTIAL"})
        self.assertEqual(np_.step_stdout_json({"log": "/nonexistent", "stdout_tail": "not json"}), {})

    def test_no_reader_asks_a_step_for_stdout(self) -> None:
        src = (ROOT / "lines" / "nalu" / "runtime" / "tools" / "nalu_pipeline.py").read_text(encoding="utf-8")
        self.assertNotIn('step.get("stdout") or "{}"', src)
        self.assertNotIn('stamp.get("stdout")', src)


if __name__ == "__main__":
    unittest.main()
