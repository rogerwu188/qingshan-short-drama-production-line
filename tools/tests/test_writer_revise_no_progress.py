"""焚骨宴 E11 (.11, 2026-12-13) writer cost: 4 Opus revise rounds, 77.4 cr. The last round (9.6 cr) was spent on a
lone REPORT_LINES_OVER:24% (5 report lines of 21, one over the 20 % cap) and came back at 25 %.

- REPORT_LINES_ONE_OVER_V1: one line over the cap in a script of 10+ spoken lines is advisory.
- NO_PROGRESS_V1: a pacing round whose finding codes equal the previous failing round's and whose numbers did not
  improve is admitted instead of revised again.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import bili_adaptation_check as bili  # noqa: E402
import script_pacing_check as sp  # noqa: E402


class ReportLinesOneOverTest(unittest.TestCase):
    def test_one_line_over_is_advisory(self):
        self.assertEqual(bili.report_lines_finding({"lines": 21, "report_lines": 5, "share": 0.238}),
                         (False, "REPORT_LINES_ONE_OVER:24%"))
        self.assertEqual(bili.report_lines_finding({"lines": 21, "report_lines": 8, "share": 0.381}),
                         (True, "REPORT_LINES_OVER:38%"))
        self.assertEqual(bili.report_lines_finding({"lines": 6, "report_lines": 2, "share": 0.333}),
                         (True, "REPORT_LINES_OVER:33%"))     # short scripts keep the plain rule


class NoProgressTest(unittest.TestCase):
    def _decide(self, rows, failures, sha):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rounds.json"
            path.write_text(json.dumps({"rounds": rows}))
            return sp.decide({"active": True, "status": "FAIL", "failures": failures}, sha, path, max_revisions=4)

    def test_same_codes_no_better_numbers_admits(self):
        rows = [{"contract_sha256": "a", "status": "FAIL", "failures": ["TURN_GAP_TOO_LONG:36.0s@9-45",
                                                                          "REPORT_LINES_OVER:39%"]},
                {"contract_sha256": "b", "status": "FAIL", "failures": ["REPORT_LINES_OVER:34%"]}]
        out = self._decide(rows[:1], ["REPORT_LINES_OVER:34%"], "b")
        self.assertEqual(out["decision"], "REVISE")                     # a code went away: progress
        out = self._decide(rows, ["REPORT_LINES_OVER:35%"], "c")
        self.assertEqual((out["decision"], out.get("reason")), ("ADMITTED_AFTER_REVISIONS", "NO_PROGRESS"))
        self.assertEqual(self._decide(rows, ["REPORT_LINES_OVER:28%"], "c")["decision"], "REVISE")
        self.assertEqual(self._decide(rows[:1], ["TOO_FEW_TURNS:1<4"], "b")["decision"], "REVISE")

    def test_turn_counts_improve_upward(self):
        rows = [{"contract_sha256": "a", "status": "FAIL", "failures": ["TOO_FEW_TURNS:1<4"]}]
        self.assertEqual(self._decide(rows, ["TOO_FEW_TURNS:2<4"], "b")["decision"], "REVISE")
        self.assertEqual(self._decide(rows, ["TOO_FEW_TURNS:1<4"], "b")["decision"], "ADMITTED_AFTER_REVISIONS")


if __name__ == "__main__":
    unittest.main()
