"""Ruling B (line owner 2026-12-09, Mac line L01 E02 junlilchen): a RESPONSE_LOST Giggle audio request whose
window has no charge row in the provider's credit statement is reconciled as not charged -- only on positive
evidence (statement fetched, window fully covered, no possible audio charge row)."""
from __future__ import annotations

import importlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "tools", ROOT / "lines" / "nalu" / "runtime" / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
P = importlib.import_module("storyclaw_audio_provider")
B = importlib.import_module("nalu_budget_ledger")

NOW = datetime(2026, 12, 9, 19, 0, 0, tzinfo=timezone.utc)


def row(at: str, event: str = "Pay", desc: str = "SingleGenerateAudio", credit: int = -3) -> dict:
    return {"created_at": at, "event_type": event, "event_description": desc, "credit": credit}


OLDER = row("2026-12-09 08:00:00", desc="SingleGenerateVideo")


class ResponseLostStatementTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "giggle_audio_transactions" / "SCOPE" / "E02" / "speech"
        self.dir.mkdir(parents=True)
        self.calls: list[datetime] = []

    def _tx(self, name: str = "junlilchen.json", state: str = "RESPONSE_LOST", **extra) -> Path:
        path = self.dir / name
        path.write_text(json.dumps({
            "schema": P.SCHEMA, "transaction_id": f"tx-{name}", "state": state, "capability": P.SPEECH_CAPABILITY,
            "intent_recorded_at": "2026-12-09T09:15:40Z", "response_lost_at": "2026-12-09T09:15:41Z",
            "transport_error_type": "MISSING_TASK_ID", "provider_post_count": 1, **extra}), encoding="utf-8")
        return path

    def _reader(self, rows: list[dict], complete: bool = True):
        def fetch(start: datetime) -> dict:
            self.calls.append(start)
            return {"rows": rows, "complete": complete, "pages": 1}
        return fetch

    def test_no_charge_row_in_window_settles_not_charged_with_evidence(self) -> None:
        path = self._tx()
        rows = P.settle_unbound_speech([path], now=NOW, statement=self._reader(
            [row("2026-12-09 17:38:55"), row("2026-12-09 09:40:00", desc="SingleGenerateImage"), OLDER]))
        self.assertEqual([r["status"] for r in rows], [P.NOT_CHARGED_STATE])
        self.assertFalse(path.exists())
        archive = self.dir / "junlilchen.not_charged_1.json"
        record = json.loads(archive.read_text())
        ev = record["reconciled_not_charged"]
        self.assertEqual(record["state"], "RECONCILED_NOT_CHARGED")
        self.assertEqual(ev["rule_id"], P.NOT_CHARGED_RULE_ID)
        self.assertEqual(ev["statement_window_utc"], {"start": "2026-12-09T09:14:40Z", "end": "2026-12-09T09:25:41Z"})
        self.assertEqual(ev["charged_credits"], 0)
        self.assertEqual(ev["audio_charge_rows_in_window"], 0)

    def test_second_loss_after_a_ruling_a_write_off_is_settled_too(self) -> None:
        path = self._tx()
        (self.dir / "junlilchen.written_off_1.json").write_text(json.dumps(
            {"schema": P.SCHEMA, "transaction_id": "earlier", "state": P.WRITTEN_OFF_STATE,
             "capability": P.SPEECH_CAPABILITY}), encoding="utf-8")
        rows = P.settle_unbound_speech([path], now=NOW, statement=self._reader([OLDER]))
        self.assertEqual(rows[0]["status"], P.NOT_CHARGED_STATE)

    def test_audio_charge_row_in_window_is_not_settled_by_rule_b(self) -> None:
        path = self._tx()
        (self.dir / "junlilchen.written_off_1.json").write_text(json.dumps(
            {"transaction_id": "earlier", "state": P.WRITTEN_OFF_STATE}), encoding="utf-8")
        rows = P.settle_unbound_speech([path], now=NOW, statement=self._reader(
            [row("2026-12-09 09:15:45"), OLDER]))
        self.assertEqual(rows[0]["status"], "ALREADY_WRITTEN_OFF_ONCE")
        self.assertEqual(rows[0]["statement_check"], "NO_PROOF_OF_NO_CHARGE")
        self.assertTrue(path.exists())

    def test_unknown_event_in_window_blocks(self) -> None:
        path = self._tx()
        (self.dir / "junlilchen.written_off_1.json").write_text(json.dumps({"transaction_id": "x"}), encoding="utf-8")
        P.settle_unbound_speech([path], now=NOW, statement=self._reader(
            [row("2026-12-09 09:20:00", desc="SomethingNew"), OLDER]))
        self.assertTrue(path.exists())

    def test_incomplete_or_unavailable_statement_never_settles(self) -> None:
        path = self._tx()
        (self.dir / "junlilchen.written_off_1.json").write_text(json.dumps({"transaction_id": "x"}), encoding="utf-8")
        P.settle_unbound_speech([path], now=NOW, statement=self._reader([], complete=False))
        self.assertTrue(path.exists())

        def broken(start):
            raise P.AudioProviderError("down")
        P.settle_unbound_speech([path], now=NOW, statement=broken)
        self.assertTrue(path.exists())
        self.assertFalse((self.dir / "junlilchen.not_charged_1.json").exists())

    def test_window_still_open_waits(self) -> None:
        path = self._tx()
        rows = P.settle_unbound_speech([path], now=datetime(2026, 12, 9, 9, 20, tzinfo=timezone.utc),
                                       statement=self._reader([OLDER]))
        self.assertEqual(rows[0]["status"], "PENDING_GRACE")
        self.assertEqual(self.calls, [])

    def test_intent_recorded_is_not_covered_by_rule_b(self) -> None:
        path = self._tx(state="INTENT_RECORDED")
        rows = P.settle_unbound_speech([path], now=NOW, statement=self._reader([OLDER]))
        self.assertEqual(rows[0]["status"], "WRITTEN_OFF_RETRY_OPEN")  # ruling A, unchanged

    def test_without_a_reader_ruling_a_is_unchanged(self) -> None:
        path = self._tx()
        rows = P.settle_unbound_speech([path], now=NOW)
        self.assertEqual(rows[0]["status"], "WRITTEN_OFF_RETRY_OPEN")

    def test_ledger_counts_nothing_and_does_not_block(self) -> None:
        path = self._tx()
        P.settle_unbound_speech([path], now=NOW, statement=self._reader([OLDER]))
        spend = B.scan_audio_spend([self.dir.parent], statement_net={}, attempt_credits={})
        self.assertEqual(spend["unresolved_transactions"], [])
        self.assertEqual(spend["task_count"], 0)

    def test_reader_needs_a_key_and_honours_the_kill_switch(self) -> None:
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"GIGGLE_API_KEY": "k"}, clear=False):
            self.assertIs(P.statement_reader(), P.fetch_statement_rows)
            with mock.patch.dict(os.environ, {"NALU_AUDIO_STATEMENT_RECONCILE": "0"}):
                self.assertIsNone(P.statement_reader())
        with mock.patch.dict(os.environ, {"GIGGLE_API_KEY": ""}, clear=False):
            self.assertIsNone(P.statement_reader())

    def test_fetch_pages_back_past_the_window(self) -> None:
        from unittest import mock
        pages = {1: [row("2026-12-09 17:00:00")] * 100, 2: [row("2026-12-09 10:00:00"), OLDER]}
        with mock.patch.object(P, "_get", side_effect=lambda path, q: {"code": 200, "data": {"list": pages[q["page"]]}}):
            got = P.fetch_statement_rows(datetime(2026, 12, 9, 9, 14, tzinfo=timezone.utc))
        self.assertTrue(got["complete"])
        self.assertEqual(got["pages"], 2)
        with mock.patch.object(P, "_get", side_effect=lambda path, q: {"code": 500}):
            with self.assertRaises(P.AudioProviderError):
                P.fetch_statement_rows(datetime(2026, 12, 9, 9, 14, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()
