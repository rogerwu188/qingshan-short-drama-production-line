"""Stale budget reservations must not double count spend the durable stores already hold.

Lab E02, 2026-10-24: the CLI's stdout verdict never carried ``reservation_result``, so
``nalu_pipeline.paid_step`` never learned the reservation id and never released it.  Spend 1069
plus 244 of reservations for already-bound units (VU-005 160, VU-008 76, BGM 8) left a 1500 cap
with 203 headroom instead of 431, and the quality redos were skipped.
"""
from __future__ import annotations

import importlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
TOOL = TOOLS / "nalu_budget_ledger.py"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
B = importlib.import_module("nalu_budget_ledger")
EP = "E97"


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


class SettleTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patcher = mock.patch.object(B, "ENGINE_ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ledger = B.reservation_ledger_path(EP)
        self.ledger.parent.mkdir(parents=True)

    def _reserve(self, rid: str, credits: int, at: str, **owner) -> None:
        row = {"reservation_id": rid, "episode": EP, "credits": credits,
               "reserved_at": at, "released_at": None, **owner}
        with self.ledger.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def _video(self, key: str, at: str, credits: int, state: str = "SUBMITTED_TASK_ID_BOUND") -> None:
        d = self.root / "workflow" / "tasks" / B.VIDEO_TRANSACTION_DIRNAME / EP
        d.mkdir(parents=True, exist_ok=True)
        payload = {"task_key": key, "state": state, "intent_recorded_at": at, "estimated_credits": credits}
        if state == "SUBMITTED_TASK_ID_BOUND":
            payload["task_id"] = f"t-{key}"
        (d / f"{key}.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_legacy_reservation_covered_by_bound_unit_is_settled(self) -> None:
        self._reserve("a", 76, "2026-10-24T09:42:16Z")
        self._reserve("b", 160, "2026-10-24T09:59:22Z")
        self._video("VU-008", "2026-10-24T09:42:17Z", 76)
        self._video("VU-005", "2026-10-24T09:59:23Z", 160)
        scan = B.scan_reservations(EP)
        self.assertEqual(scan["active_credits"], 0)
        self.assertEqual({r["settle_reason"] for r in scan["settled_reservations"]},
                         {"COVERED_BY_RECORDED_SPEND"})

    def test_legacy_reservation_with_in_flight_intent_is_held(self) -> None:
        self._reserve("a", 160, "2026-10-24T09:59:22Z")
        self._video("VU-005", "2026-10-24T09:59:23Z", 160, state="INTENT_RECORDED")
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 160)

    def test_legacy_reservation_not_yet_covered_is_held(self) -> None:
        self._reserve("a", 236, "2026-10-24T09:59:22Z")
        self._video("VU-005", "2026-10-24T09:59:23Z", 160)  # second unit not submitted yet
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 236)

    def test_earlier_spend_never_covers_a_later_reservation(self) -> None:
        self._video("VU-001", "2026-10-24T09:00:00Z", 400)
        self._reserve("a", 160, "2026-10-24T09:59:22Z")
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 160)

    def test_live_owner_keeps_its_reservation_even_when_covered(self) -> None:
        self._reserve("a", 160, "2026-10-24T09:59:22Z", owner_pid=os.getpid(),
                      owner_host=__import__("socket").gethostname())
        self._video("VU-005", "2026-10-24T09:59:23Z", 160)
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 160)

    def test_ended_owner_settles_unless_a_post_may_be_in_flight(self) -> None:
        host = __import__("socket").gethostname()
        self._reserve("a", 160, "2026-10-24T09:59:22Z", owner_pid=_dead_pid(), owner_host=host)
        scan = B.scan_reservations(EP)
        self.assertEqual(scan["active_credits"], 0)  # step ended without charging
        self.assertEqual(scan["settled_reservations"][0]["settle_reason"], "OWNER_ENDED")
        self._video("VU-005", "2026-10-24T09:59:23Z", 160, state="INTENT_RECORDED")
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 160)

    def test_other_host_owner_is_held(self) -> None:
        self._reserve("a", 160, "2026-10-24T09:59:22Z", owner_pid=_dead_pid(), owner_host="elsewhere")
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 160)

    def test_release_is_append_only_and_carries_reason(self) -> None:
        self._reserve("a", 76, "2026-10-24T09:42:16Z")
        before = self.ledger.read_text(encoding="utf-8")
        B.release_reservation(EP, "a", reason="COVERED_BY_RECORDED_SPEND", evidence={"covered_credits": 76})
        after = self.ledger.read_text(encoding="utf-8")
        self.assertTrue(after.startswith(before))
        row = json.loads(after.splitlines()[-1])
        self.assertEqual((row["release_reason"], row["auto_release"]), ("COVERED_BY_RECORDED_SPEND", True))
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 0)

    def test_new_reservation_records_its_owner(self) -> None:
        with mock.patch.dict(os.environ, {B.RESERVATION_OWNER_ENV: "4242"}):
            owner = B._reservation_owner()
        self.assertEqual(owner["owner_pid"], 4242)
        self.assertTrue(owner["owner_host"])
        self.assertEqual(Decimal(0), Decimal(str(B.scan_reservations(EP)["active_credits"])))


class AtomicBudgetJsonTests(unittest.TestCase):
    """Concurrent report writers need private temporary files, not one ledger.json.part."""

    def test_parallel_writers_use_distinct_temporary_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "ledger.json"
            payloads = [{"writer": number, "entries": [number] * 1000} for number in (1, 2)]
            ready_to_replace = Barrier(2)
            original_replace = os.replace

            def replace_after_both_writes(source, destination):
                # Force the old shared-.part race rather than relying on timing.
                ready_to_replace.wait(timeout=5)
                return original_replace(source, destination)

            with mock.patch.object(B.os, "replace", side_effect=replace_after_both_writes) as replace:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(B.atomic_json, target, payload) for payload in payloads]
                    for future in futures:
                        future.result(timeout=10)
            temporaries = [Path(call.args[0]) for call in replace.call_args_list]
            self.assertEqual(len(set(temporaries)), 2)
            self.assertTrue(all(path.parent == target.parent for path in temporaries))
            self.assertIn(json.loads(target.read_text(encoding="utf-8")), payloads)
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_failed_replace_preserves_target_and_removes_private_temporary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "ledger.json"
            target.write_text('{"original": true}\n', encoding="utf-8")
            before = target.read_bytes()
            with mock.patch.object(B.os, "replace", side_effect=OSError("replace failed")):
                with self.assertRaisesRegex(OSError, "replace failed"):
                    B.atomic_json(target, {"new": True})
            self.assertEqual(target.read_bytes(), before)
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_serialization_failure_removes_private_temporary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "ledger.json"
            with self.assertRaises(TypeError):
                B.atomic_json(target, {"unserializable": object()})
            self.assertEqual(list(target.parent.iterdir()), [])


class CliVerdictCarriesReservationId(unittest.TestCase):
    """nalu_pipeline.paid_step parses the stdout line; the id must be on it or it never releases."""

    def test_stdout_has_reservation_id(self) -> None:
        episode = "E98"
        resv = ROOT / "workflow" / "nalu" / episode
        self.addCleanup(shutil.rmtree, resv, True)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ledger = Path(tmp.name) / "ledger.json"
        proc = subprocess.run(
            [sys.executable, "-I", str(TOOL), "--check", "--episode", episode, "--planned-credits", "10",
             "--cap", "8000", "--ledger", str(ledger), "--reserve"],
            capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        verdict = json.loads(proc.stdout.strip().splitlines()[-1])
        rid = (verdict.get("reservation_result") or {}).get("reservation_id")
        self.assertTrue(rid, verdict)
        row = json.loads((resv / "BUDGET_RESERVATION.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["reservation_id"], rid)
        self.assertEqual(row["owner_pid"], os.getpid())  # the caller owns it, and it is alive


class PortableSpeechSpendTests(unittest.TestCase):
    """A completed S4 task must survive reservation release as exact or pending spend."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for patcher in (mock.patch.object(B, "ENGINE_ROOT", self.root),
                        mock.patch.dict(os.environ, {"NALU_SERIES_SCOPE_ID": "QINGSHAN"}),
                        mock.patch("tools.episode_video_generation_guard.evaluate_episode_credit_gate",
                                   return_value={"status": "PASS", "actual_total_complete": True,
                                                 "actual_charged_credits_known_total": 0})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _audio(self, name="a", *, scope="QINGSHAN", state="TERMINAL_COMPLETED", task_id=None):
        directory = self.root / "workflow/tasks" / B.AUDIO_TRANSACTION_DIRNAME
        directory = directory / scope / EP if scope else directory / EP
        directory = directory / "speech"
        directory.mkdir(parents=True, exist_ok=True)
        row = {"schema": "qingshan.storyclaw_audio_transaction.v1", "transaction_id": name,
               "capability": "AGENTCUT-SPEECH-001", "state": state,
               "request_fingerprint_sha256": "request-" + name, "provider_post_count": 1,
               "intent_recorded_at": "2026-10-31T10:00:01Z"}
        if state not in {"INTENT_RECORDED", "RESPONSE_LOST"}:
            row["task_id"] = task_id or "task-" + name
        path = directory / (name + ".json")
        path.write_text(json.dumps(row), encoding="utf-8")
        return path

    def _statement(self, name, *, task_id="task-a", paid=2, refund=0, extra_rows=()):
        rows = [{"project_id": task_id, "event_type": "Pay", "event_description": "SingleGenerateAudio",
                 "credit": str(-Decimal(str(paid))), "created_at": "2026-10-31T10:00:02Z"}]
        if refund:
            rows.append({**rows[0], "event_type": "Refund", "credit": refund,
                         "created_at": "2026-10-31T10:01:00Z"})
        rows.extend(extra_rows)
        path = self.root / (name + "_credit_statement.json")
        path.write_text(json.dumps({"episode": EP, "event_description": "SingleGenerateAudio",
                                    "charged_credits": paid, "statement_rows": rows}), encoding="utf-8")
        return path

    def _report(self, cap=100, planned=0):
        return B.build_report(episode=EP, cap=cap, planned=Decimal(planned), balance=None,
                              voice_registry=None, strict=False)

    def test_three_completed_without_statements_are_six_pending_not_actual(self):
        for name in ("a", "b", "c"):
            self._audio(name)
        report = self._report(cap=5)
        self.assertEqual(report["spend"]["recorded_total_credits"], 0)
        self.assertEqual(report["spend"]["pending_exposure_credits"], 6)
        self.assertFalse(report["spend"]["accounting_complete"])
        self.assertEqual(report["status"], "BLOCKED")

    def test_twenty_six_image_tasks_cannot_swallow_audio_in_max_subtotal(self):
        directory = self.root / "workflow/tasks" / B.IMAGE_TRANSACTION_DIRNAME / EP
        directory.mkdir(parents=True)
        for n in range(26):
            (directory / f"{n}.json").write_text(json.dumps(
                {"state": "SUBMITTED_TASK_ID_BOUND", "task_id": f"image-{n}"}))
        for name in ("a", "b", "c"):
            self._audio(name)
        with mock.patch.object(B, "image_hard_upper_credits", return_value=2):
            report = self._report(cap=57)
        self.assertEqual(report["spend"]["recorded_total_credits"], 52)
        self.assertEqual(report["spend"]["pending_exposure_credits"], 6)
        self.assertEqual(report["spend"]["projected_total_credits"], 58)
        self.assertEqual(report["status"], "BLOCKED")

    def test_exact_statement_replaces_provisional_once_and_duplicate_archive_is_not_paid_twice(self):
        self._audio()
        self._statement("first")
        self._statement("copy")
        report = self._report()
        self.assertEqual(report["spend"]["recorded_total_credits"], 2)
        self.assertEqual(report["spend"]["pending_exposure_credits"], 0)
        self.assertTrue(report["spend"]["accounting_complete"])

    def test_refund_is_net_cost_not_completed_means_zero(self):
        self._audio(state="TERMINAL_FAILED")
        self.assertEqual(self._report()["status"], "BLOCKED")
        self._statement("refunded", refund=2)
        report = self._report()
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["spend"]["recorded_total_credits"], 0)
        self.assertEqual(report["spend"]["pending_exposure_credits"], 0)

    def test_scoped_and_legacy_same_task_are_deduplicated_other_series_not_counted(self):
        self._audio()
        self._audio(scope="")
        self._audio("foreign", scope="OTHER")
        self.assertEqual(self._report()["spend"]["pending_exposure_credits"], 2)

    def test_legacy_without_scope_still_counted_but_missing_scope_for_scoped_store_blocks(self):
        self._audio(scope="")
        with mock.patch.dict(os.environ, {"NALU_SERIES_SCOPE_ID": ""}):
            self.assertEqual(self._report()["spend"]["pending_exposure_credits"], 2)
            self._audio()
            self.assertEqual(self._report()["status"], "BLOCKED")

    def test_reservation_release_does_not_erase_completed_speech(self):
        self._audio()
        result = B.reserve_credits(EP, Decimal(2), "next", Decimal(10))
        self.assertTrue(result["reserved"])
        B.release_reservation(EP, "next")
        report = self._report()
        self.assertEqual(report["spend"]["active_reserved_credits"], 0)
        self.assertEqual(report["spend"]["pending_exposure_credits"], 2)

    def test_response_lost_holds_exposure_and_blocks_new_reservation(self):
        self._audio(state="RESPONSE_LOST")
        report = self._report()
        self.assertEqual(report["spend"]["pending_exposure_credits"], 2)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertFalse(B.reserve_credits(EP, Decimal(1), "next", Decimal(100))["reserved"])

    def test_active_post_intent_keeps_full_pending_price_without_blocking_peers(self):
        path = self._audio(state="INTENT_RECORDED")
        with path.with_name(path.name + ".lock").open("a") as worker_lock:
            fcntl.flock(worker_lock.fileno(), fcntl.LOCK_EX)
            report = self._report(cap=4, planned=2)
            self.assertEqual(report["status"], "PASS", report["failures"])
            self.assertEqual(report["spend"]["pending_exposure_credits"], 2)
            self.assertFalse(report["spend"]["accounting_complete"])
            speech_row = report["non_video_spend"]["speech"]["rows"][0]
            self.assertTrue(speech_row["active_intent_lock_held"])
            self.assertFalse(speech_row["settled"])
            self.assertTrue(B.reserve_credits(EP, Decimal(2), "peer", Decimal(4))["reserved"])
            denied = B.reserve_credits(EP, Decimal(2), "over-cap", Decimal(4))
            self.assertFalse(denied["reserved"])
            self.assertEqual(denied["reason"], "EPISODE_CREDIT_CAP_WOULD_BE_EXCEEDED")
            self.assertEqual(denied["pending_exposure"], 2)
            self.assertEqual(denied["active_reserved"], 2)
        # Same INTENT after the provider exits is not safe to resubmit or ignore.
        self.assertEqual(self._report()["status"], "BLOCKED")

    def test_locked_response_lost_is_still_unresolved(self):
        path = self._audio(state="RESPONSE_LOST")
        with path.with_name(path.name + ".lock").open("a") as worker_lock:
            fcntl.flock(worker_lock.fileno(), fcntl.LOCK_EX)
            report = self._report()
            self.assertEqual(report["status"], "BLOCKED")
            self.assertEqual(report["spend"]["pending_exposure_credits"], 2)
            self.assertFalse(B.reserve_credits(EP, Decimal(2), "peer", Decimal(100))["reserved"])

    def test_missing_or_symlink_lock_cannot_admit_an_intent(self):
        path = self._audio(state="INTENT_RECORDED")
        lock = path.with_name(path.name + ".lock")
        self.assertEqual(self._report()["status"], "BLOCKED")
        self.assertFalse(lock.exists(), "budget scan must not create provider locks")
        target = self.root / "unrelated.lock"
        with target.open("a") as worker_lock:
            fcntl.flock(worker_lock.fileno(), fcntl.LOCK_EX)
            lock.symlink_to(target)
            self.assertEqual(self._report()["status"], "BLOCKED")

    def test_report_uses_atomic_snapshot_after_a_parallel_reservation(self):
        original_reserve = B.reserve_credits
        for cap in (4, 3):
            with self.subTest(cap=cap):
                def raced_reserve(episode, planned, rid, limit):
                    self.assertTrue(original_reserve(episode, Decimal(2), "peer", limit)["reserved"])
                    return original_reserve(episode, planned, rid, limit)
                with mock.patch.object(B, "reserve_credits", side_effect=raced_reserve):
                    report = B.build_report(episode=EP, cap=cap, planned=Decimal(2), balance=None,
                                            voice_registry=None, strict=False,
                                            reserve_if_pass=True, reservation_id="self")
                self.assertEqual(report["spend"]["active_reserved_credits"], 2)
                self.assertEqual(report["budget_reservations"]["active_credits"], 2)
                self.assertEqual(report["spend"]["projected_total_credits"], 4)
                self.assertEqual(report["spend"]["snapshot_basis"],
                                 "ATOMIC_RESERVATION_CHECK_BEFORE_NEW_RESERVATION")
                self.assertEqual(report["status"], "PASS" if cap == 4 else "BLOCKED")
                B.release_reservation(EP, "peer")
                B.release_reservation(EP, "self")

    def test_dead_parent_cannot_release_unseen_audio_intent(self):
        self._audio(state="INTENT_RECORDED")
        ledger = B.reservation_ledger_path(EP)
        ledger.parent.mkdir(parents=True)
        ledger.write_text(json.dumps({"reservation_id": "inflight", "episode": EP, "credits": 2,
                                     "reserved_at": "2026-10-31T10:00:00Z", "owner_pid": _dead_pid(),
                                     "owner_host": __import__("socket").gethostname()}) + "\n")
        self.assertEqual(B.scan_reservations(EP)["active_credits"], 2)

    def test_parallel_reservations_respect_speech_pending_headroom(self):
        self._audio()
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda rid: B.reserve_credits(EP, Decimal(2), rid, Decimal(4)),
                                     ("r1", "r2")))
        self.assertEqual(sum(row["reserved"] for row in outcomes), 1)

    def test_mixed_statement_partitions_audio_from_image(self):
        self._audio()
        image = {"project_id": "image-task", "event_type": "Pay", "event_description": "SingleGenerateImage",
                 "credit": -4, "created_at": "2026-10-31T10:00:00Z"}
        self._statement("mixed", extra_rows=[image])
        report = self._report()
        self.assertEqual(report["spend"]["recorded_total_credits"], 6)
        self.assertEqual(report["spend"]["pending_exposure_credits"], 0)

    def test_invalid_statement_does_not_zero_pending(self):
        self._audio()
        self._statement("invalid", paid="NaN")
        report = self._report()
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["spend"]["pending_exposure_credits"], 2)


if __name__ == "__main__":
    unittest.main()
