"""BGM_PROVIDER_TWICE_FAILED_V1 (Mac line L01 E01, 2026-12-08): the line-default music cue failed at the provider
twice; S6 stopped SELECTIVE_BGM_GENERATION_FAILED on every re-entry."""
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
    sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402


class BgmDefaultFailedTwice(unittest.TestCase):
    def _setup(self, tmp: Path, *, parked: bool, state: str = "TERMINAL_FAILED"):
        tx = tmp / "tx" / "KEY.json"
        tx.parent.mkdir(parents=True)
        tx.write_text(json.dumps({"state": state, "task_id": "t2", "last_remote_status": "failed"}))
        if parked:
            (tmp / "tx" / "KEY.failed_1.json").write_text("{}")
        pending = {"status": "BLOCKED", "blocked": [{
            "source_key": "KEY", "transaction": str(tx),
            "failures": ["TRANSACTION_STATE_TERMINAL_FAILED_REQUIRES_RECONCILIATION"]}]}
        return SimpleNamespace(episode="E01", p=SimpleNamespace(contract=tmp / "contract.json")), pending

    def test_default_dropped_after_two_failures(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            ctx, pending = self._setup(tmp, parked=True)
            with mock.patch.object(npl, "bgm_work_dir", lambda _c: tmp / "bgm"):
                (tmp / "bgm").mkdir()
                rec = npl.bgm_default_failed_twice(ctx, {"source": "LINE_DEFAULT"}, pending)
                self.assertTrue(rec and rec.is_file())
                with mock.patch.object(npl, "bgm_contract", lambda _c: {"source": "LINE_DEFAULT",
                                                                        "contract": str(tmp / "derived.json")}):
                    info = npl.s7_bgm_contract(ctx)
                self.assertEqual(info["source"], "LINE_DEFAULT_SKIPPED")
                self.assertEqual(info["contract"], str(ctx.p.contract))

    def test_first_failure_or_authored_bgm_is_not_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            ctx, pending = self._setup(tmp, parked=False)
            with mock.patch.object(npl, "bgm_work_dir", lambda _c: tmp / "bgm"):
                (tmp / "bgm").mkdir()
                self.assertIsNone(npl.bgm_default_failed_twice(ctx, {"source": "LINE_DEFAULT"}, pending))
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            ctx, pending = self._setup(tmp, parked=True)
            with mock.patch.object(npl, "bgm_work_dir", lambda _c: tmp / "bgm"):
                (tmp / "bgm").mkdir()
                self.assertIsNone(npl.bgm_default_failed_twice(ctx, {"source": "AUTHORED"}, pending))


if __name__ == "__main__":
    unittest.main()
