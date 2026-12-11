"""S1 stops an over-long script while a rewrite is still free (line owner 2026-11-09, field device …1324 E03)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402


class ScriptLengthCheckTest(unittest.TestCase):
    def check(self, seconds: list[float], target: float | None, stamped: bool = True):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            contract = d / "contract.json"
            contract.write_text(json.dumps({"shots": [{"target_seconds": s} for s in seconds]}), encoding="utf-8")
            (d / "briefs").mkdir()
            if target is not None:
                (d / "briefs" / "E03_PRODUCTION_BRIEF.json").write_text(json.dumps({"target_seconds": target}))
            ctx = SimpleNamespace(episode="E03", p=SimpleNamespace(contract=contract))
            with mock.patch.object(npl, "RUNTIME", d), mock.patch.object(npl, "_camera_grammar_on", lambda _c: stamped):
                return npl.script_length_check(ctx)

    def test_over_long_script_blocks_with_rewrite_instruction(self):
        out = self.check([4.0] * 60, 110)  # 240 s
        self.assertEqual(out["status"], npl.BLOCKED)
        self.assertTrue(out["blocker"].startswith("SCRIPT_TOO_LONG:240.0s>143.0s"))

    def test_within_limit_passes_and_default_target(self):
        self.assertEqual(self.check([4.0] * 30, 110)["status"], npl.PASS)  # 120 s
        # EPISODE_90S_V1 (owner 2026-12-11): the engine default is 90 s -> 1.3 x 90
        self.assertEqual(self.check([4.0] * 35, None)["limit_seconds"], 117.0)

    def test_unstamped_or_switched_off_is_not_checked(self):
        self.assertEqual(self.check([4.0] * 60, 110, stamped=False)["status"], "NOT_APPLICABLE")
        with mock.patch.dict("os.environ", {"NALU_SCRIPT_LENGTH_CHECK": "off"}):
            self.assertEqual(self.check([4.0] * 60, 110)["status"], "NOT_APPLICABLE")


def _beat(of: int, index: int, source: str = "engine_split") -> dict:
    return {"target_seconds": 3.0, "prompt_spec": {"action": {"action_beat": {"of": of, "index": index,
                                                                              "source": source}}}}


class ExchangeSharedLengthTest(unittest.TestCase):
    """MOVEMENT_EXCHANGE_V1 (Mac line L02 E03): split beats of one fight line share one 4 s call."""

    def check_chunk(self, shots: list[dict], target: float, model: str = "SCENE_CHUNK"):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            contract = d / "contract.json"
            contract.write_text(json.dumps({"shots": shots}), encoding="utf-8")
            (d / "briefs").mkdir()
            (d / "briefs" / "E03_PRODUCTION_BRIEF.json").write_text(json.dumps({"target_seconds": target}))
            ctx = SimpleNamespace(episode="E03", p=SimpleNamespace(contract=contract))
            with mock.patch.object(npl, "RUNTIME", d), mock.patch.object(npl, "_camera_grammar_on", lambda _c: True), \
                    mock.patch.object(npl, "s1_unit_model", lambda _c, _k: model):
                return npl.script_length_check(ctx)

    def l02_like(self) -> list[dict]:
        # 6 plain shots (dialogue / writer beats) of 4 s + three split lines: 2 + 3 + 3 beats written at 3 s each
        plain = [{"target_seconds": 4.0} for _ in range(6)]
        split = [_beat(2, i) for i in (1, 2)] + [_beat(3, i) for i in (1, 2, 3)] + [_beat(3, i) for i in (1, 2, 3)]
        # written 48.0 s, rendered 24 + 4 + 2 x (4 + 3) = 42.0 s (2026-12-09: <= 2 beats, one contact, per 4 s
        # exchange; the third beat of a line is an exchange of its own and keeps its written 3 s)
        return plain + split

    def test_split_beats_count_their_shared_exchange(self):
        out = self.check_chunk(self.l02_like(), 35)  # limit 45.5
        self.assertEqual(out["authored_seconds"], 48.0)
        self.assertEqual(out["exchange_shared_seconds"], 42.0)
        self.assertEqual(out["status"], npl.PASS)

    def test_line_unit_and_switched_off_keep_written_sum(self):
        self.assertEqual(self.check_chunk(self.l02_like(), 35, model="LINE_UNIT")["status"], npl.BLOCKED)
        with mock.patch.dict("os.environ", {"NALU_H3_MOVEMENT_EXCHANGE": "off"}):
            out = self.check_chunk(self.l02_like(), 35)
        self.assertEqual(out["status"], npl.BLOCKED)
        self.assertTrue(out["blocker"].startswith("SCRIPT_TOO_LONG:48.0s>45.5s"))

    def test_still_too_long_reports_rendered_seconds(self):
        out = self.check_chunk(self.l02_like() * 2, 35)  # rendered 84 s
        self.assertEqual(out["status"], npl.BLOCKED)
        self.assertTrue(out["blocker"].startswith("SCRIPT_TOO_LONG:84.0s>45.5s"))

    def test_writer_beats_keep_their_time(self):
        out = self.check_chunk([_beat(1, 1, "writer") for _ in range(16)], 35)  # 48 s, no split
        self.assertEqual(out["status"], npl.BLOCKED)


if __name__ == "__main__":
    unittest.main()
