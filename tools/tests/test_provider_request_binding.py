"""Plan §7 / §10 items 9, 10, 11: the review binds the request that is actually sent.

Free and offline.  Every provider call is replaced with a mock that fails the
test if it is reached, so "refused" provably means zero POSTs.
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tools.provider_request_digest as prd
from tools.provider_request_digest import (
    bound_under_other_fingerprint,
    request_digest,
    require_no_silent_resubmission,
    require_reviewed_request,
)


def _digest(**overrides):
    base = dict(prompt_text="P", model="MiniMax-H3", duration=6, aspect_ratio="9:16",
                resolution="768p", reference_sha256=["a" * 64, "b" * 64], audio=["url:x"])
    base.update(overrides)
    return request_digest(**base)


class DigestCoversWhatIsSentTest(unittest.TestCase):
    """§10.9: changing prompt, reference order or a parameter changes the digest."""

    def test_each_sent_field_moves_the_digest(self):
        base = _digest()
        for change in (
            {"prompt_text": "P2"},
            {"reference_sha256": ["b" * 64, "a" * 64]},   # order only
            {"duration": 8},
            {"model": "seedance-2.0-pro"},
            {"resolution": "720p"},
            {"audio": ["url:y"]},
        ):
            self.assertNotEqual(_digest(**change), base, change)

    def test_identical_request_has_identical_digest(self):
        self.assertEqual(_digest(), _digest())


class ReviewBindingTest(unittest.TestCase):
    def test_mismatch_is_refused_even_without_the_policy(self):
        with self.assertRaisesRegex(ValueError, "REVIEWED_REQUEST_MISMATCH"):
            require_reviewed_request({"task_key": "T", "reviewed_request_sha256": "x" * 64}, "y" * 64)

    def test_match_passes(self):
        report = require_reviewed_request({"task_key": "T", "reviewed_request_sha256": "x" * 64}, "x" * 64)
        self.assertEqual(report["status"], "MATCH")

    def test_unbound_task_on_an_unenabled_episode_is_unaffected(self):
        # The send is not stopped, but the record says UNENFORCED.  "NOT_REQUIRED"
        # read as a pass in a receipt; line owner 2026-11-01 item 3 asks for a
        # status that cannot be mistaken for one.
        report = require_reviewed_request({"task_key": "T", "episode": "E12"}, "y" * 64)
        self.assertEqual(report["status"], "UNENFORCED")
        self.assertFalse(report["binding_required"])
        self.assertIn("UNENFORCED", report["note"])

    def test_enabled_episode_requires_a_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = Path(tmp) / "p.json"
            policy.write_text(json.dumps({"enabled_episodes": ["E99"]}), encoding="utf-8")
            with mock.patch.object(prd, "POLICY", policy):
                with self.assertRaisesRegex(ValueError, "REVIEWED_REQUEST_NOT_BOUND"):
                    require_reviewed_request({"task_key": "T", "episode": "E99"}, "y" * 64)


class RestoreExplicitReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "prompt.txt").write_text("Ava waits.")
        (self.root / "ref.png").write_bytes(b"synthetic-image")
        (self.root / "qa.json").write_text('{"fixture": true}')
        self.task = {"task_key": "E99-VU001", "episode": "E99", "model": "MiniMax-H3",
                     "duration_seconds": 4, "resolution": "768p", "prompt_file": "prompt.txt",
                     "reference_images": ["ref.png"]}
        self.digest = prd.task_request_digest(
            self.task, prompt_text="Ava waits.", reference_paths=[self.root / "ref.png"],
            duration=4, audio=[])["request_sha256"]
        self.receipt = {"schema": "qingshan.provider_request_review.v1", "task_key": "E99-VU001",
                        "episode": "E99", "verdict": "PASS", "reviewer": "fixture-reviewer",
                        "review_method": "SYNTHETIC_TEST", "reviewed_at": "2026-11-02T00:00:00Z",
                        "observation": "Synthetic complete-request review only.",
                        "request_sha256": self.digest,
                        "evidence": [{"path": "qa.json", "sha256": prd.sha256_file(self.root / "qa.json")}]}
        self.patch = mock.patch.object(prd, "binding_required", return_value=True)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def restore(self, write_receipt=True):
        if write_receipt:
            (self.root / "E99-VU001.json").write_text(json.dumps(self.receipt))
        return prd.restore_reviewed_requests([self.task], root=self.root, receipt_dir=self.root)

    def test_exact_review_survives_recompile_without_mutating_input(self):
        restored, issues = self.restore()
        self.assertEqual(issues, [])
        self.assertEqual(restored[0]["reviewed_request_sha256"], self.digest)
        self.assertNotIn("reviewed_request_sha256", self.task)
        self.assertEqual(prd.require_reviewed_request(restored[0], self.digest)["status"], "MATCH")

    def test_missing_receipt_does_not_invent_review(self):
        restored, issues = self.restore(False)
        self.assertEqual(len(issues), 1)
        self.assertNotIn("reviewed_request_sha256", restored[0])

    def test_changed_request_is_not_restamped(self):
        self.task["duration_seconds"] = 5
        restored, issues = self.restore()
        self.assertEqual(issues[0]["reason"], "REQUEST_CHANGED_SINCE_REVIEW")
        self.assertNotIn("reviewed_request_sha256", restored[0])

    def test_evidence_drift_is_not_approved(self):
        (self.root / "qa.json").write_text('{"changed": true}')
        _, issues = self.restore()
        self.assertEqual(issues[0]["reason"], "REQUEST_REVIEW_EVIDENCE_CHANGED_OR_MISSING")

    def test_wrong_episode_or_fail_receipt_is_refused(self):
        for field, value in (("episode", "E98"), ("verdict", "FAIL")):
            original = self.receipt[field]
            self.receipt[field] = value
            _, issues = self.restore()
            self.assertEqual(issues[0]["reason"], "REQUEST_REVIEW_RECEIPT_INVALID")
            self.receipt[field] = original

    def test_empty_reviewer_is_refused(self):
        self.receipt["reviewer"] = ""
        _, issues = self.restore()
        self.assertEqual(issues[0]["reason"], "REQUEST_REVIEW_REVIEWER_MISSING")

    def test_stale_inline_digest_cannot_be_overwritten_by_new_receipt(self):
        self.task["reviewed_request_sha256"] = "f" * 64
        _, issues = self.restore()
        self.assertIn("REVIEWED_REQUEST_MISMATCH", issues[0]["reason"])



class RefundedDurationRetryTest(unittest.TestCase):
    restore = RestoreExplicitReviewTest.restore

    def setUp(self):
        RestoreExplicitReviewTest.setUp(self)
        self.task["prompt_sha256"] = hashlib.sha256(b"Ava waits.").hexdigest()
        self.txdir = self.root / "workflow/tasks/giggle_video_submit_transactions/E99"
        self.txdir.mkdir(parents=True)
        self.txpath = self.txdir / "E99-VU001__aaaaaaaaaaaaaaaa.json"
        self.tx = {"task_key":"E99-VU001","model":"MiniMax-H3","task_id":"failed-1",
                   "state":"SUBMITTED_TASK_ID_BOUND","prompt_sha256":"b"*64,
                   "submission_fingerprint":"a"*64}
        self.audit = {"results":[
            {"unit_id":"E99-VU001","task_id":"failed-1","duration_seconds":3,"provider_status":"failed",
             "provider_error":"duration 3 not supported by model MiniMax-H3",
             "credit":{"task_id":"failed-1","method":"EXACT_PROJECT_ID_PAY_MINUS_REFUND",
                       "status":"PASS_ZERO_REFUNDED","invalid_credit_rows":0,"net_charged_credits":0,
                       "statement_rows":[
                           {"project_id":"failed-1","model":"MiniMax-H3","event_type":"Pay","credit":"-5.1"},
                           {"project_id":"failed-1","model":"MiniMax-H3","event_type":"Refund","credit":"+5.1"}]}},
            {"unit_id":"E99-VU002","task_id":"good-1","duration_seconds":4,"provider_status":"completed",
             "credit":{"statement_rows":[{"model":"MiniMax-H3"}]}}]}
        self.resolution={"episode":"E99","model":"MiniMax-H3","status":"VERIFIED_RESOLVED",
                         "rejected_duration_seconds":3,"replacement_duration_seconds":4,
                         "reviewer":"test-reviewer","basis":"Synthetic exact rejection and successful duration evidence."}
        self.refresh_retry()

    def refresh_retry(self):
        entries={}
        for name, path, data in (("transaction",self.txpath,self.tx),
                                ("audit",self.root/"audit.json",self.audit),
                                ("resolution",self.root/"resolution.json",self.resolution)):
            path.write_text(json.dumps(data))
            entries[name]={"path":str(path),"sha256":prd.sha256_file(path)}
        self.receipt["refunded_duration_retry"]={
            "schema":"qingshan.refunded_duration_retry.v1",**entries,
            "material_change":"Duration corrected from rejected 3s to demonstrated 4s; natural-speed handles."}

    def test_explicit_refunded_retry_restores_history_not_authority(self):
        from tools.retry_cap_gate import validate_submission_attempt
        tasks,issues=self.restore()
        self.assertEqual(issues,[])
        self.assertEqual(tasks[0]["retry_attempt"],2)
        self.assertEqual(tasks[0]["creative_attempt_ordinal"],1)
        self.assertEqual(tasks[0]["supersedes_submission_fingerprints"],["a"*64])
        self.assertEqual(validate_submission_attempt(tasks[0]),[])
        self.assertNotIn("paid_requests_allowed",tasks[0])
        self.assertEqual(self.task.get("retry_attempt"),None)

    def test_partial_refund_refused(self):
        self.audit["results"][0]["credit"]["statement_rows"][1]["credit"]="+2"
        self.refresh_retry()
        tasks,issues=self.restore()
        self.assertIn("NOT_FULLY_REFUNDED",issues[0]["reason"])
        self.assertNotIn("supersedes_submission_fingerprints",tasks[0])

    def test_live_completed_or_creative_failure_cannot_be_superseded(self):
        for status,error in (("running","duration 3 not supported by model MiniMax-H3"),
                             ("completed","duration 3 not supported by model MiniMax-H3"),
                             ("failed","content policy rejected")):
            self.audit["results"][0].update(provider_status=status,provider_error=error)
            self.refresh_retry()
            self.assertIn("NOT_PARAMETER_REJECTION",self.restore()[1][0]["reason"])

    def test_history_cannot_be_reset(self):
        (self.txdir/"E99-VU001__cccccccccccccccc.json").write_text("{}")
        self.assertIn("SINGLE_PRIOR_TRANSACTION",self.restore()[1][0]["reason"])

    def test_drifted_evidence_rejected(self):
        (self.root/"audit.json").write_text("{}")
        self.assertIn("EVIDENCE_CHANGED",self.restore()[1][0]["reason"])

    def test_foreign_transaction_and_foreign_billing_rejected(self):
        self.tx["task_key"]="E98-VU001"
        self.refresh_retry()
        self.assertIn("TRANSACTION_SCOPE",self.restore()[1][0]["reason"])
        self.tx["task_key"]="E99-VU001"
        self.audit["results"][0]["credit"]["statement_rows"][1]["project_id"]="foreign"
        self.refresh_retry()
        self.assertIn("FOREIGN_LEDGER",self.restore()[1][0]["reason"])

    def test_unsupported_replacement_duration_rejected(self):
        self.audit["results"][1]["duration_seconds"]=5
        self.refresh_retry()
        self.assertIn("NEW_DURATION_UNPROVEN",self.restore()[1][0]["reason"])

    def test_ambiguous_evidence_and_wrong_episode_resolution_rejected(self):
        self.audit["results"].append(self.audit["results"][0].copy())
        self.refresh_retry()
        self.assertIn("AUDIT_TASK_AMBIGUOUS",self.restore()[1][0]["reason"])
        self.audit["results"].pop()
        self.resolution["episode"]="E98"
        self.refresh_retry()
        self.assertIn("RESOLUTION_INVALID",self.restore()[1][0]["reason"])


class SilentResubmissionTest(unittest.TestCase):
    """§10.11: a task already bound under another fingerprint is not re-POSTed silently."""

    def _store(self, tmp):
        (Path(tmp) / "T__aaaaaaaaaaaaaaaa.json").write_text(json.dumps(
            {"task_key": "T", "submission_fingerprint": "a" * 64,
             "state": "SUBMITTED_TASK_ID_BOUND", "task_id": "tid-1"}), encoding="utf-8")

    def test_detects_a_bound_record_under_another_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._store(tmp)
            self.assertEqual(bound_under_other_fingerprint(Path(tmp), "T", "b" * 64), ["a" * 64])
            self.assertEqual(bound_under_other_fingerprint(Path(tmp), "T", "a" * 64), [])

    def test_enabled_episode_requires_an_explicit_supersede(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._store(tmp)
            policy = Path(tmp) / "p.json"
            policy.write_text(json.dumps({"enabled_episodes": ["E99"]}), encoding="utf-8")
            with mock.patch.object(prd, "POLICY", policy):
                with self.assertRaisesRegex(ValueError, "BOUND_UNDER_OTHER_FINGERPRINT"):
                    require_no_silent_resubmission({"task_key": "T", "episode": "E99"}, Path(tmp), "b" * 64)
                require_no_silent_resubmission(
                    {"task_key": "T", "episode": "E99", "supersedes_submission_fingerprints": ["a" * 64]},
                    Path(tmp), "b" * 64)

    def test_unenabled_episode_keeps_todays_reroll_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._store(tmp)
            require_no_silent_resubmission({"task_key": "T", "episode": "E12"}, Path(tmp), "b" * 64)


class VideoSubmitterZeroPostTest(unittest.TestCase):
    """§10.10: a binding failure at the real entrypoint makes zero POSTs and no intent record."""

    def test_mismatch_refuses_before_intent_and_before_post(self):
        import tools.submit_giggle_video_manifest_v2 as submitter
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prompt = tmp / "p.txt"; prompt.write_text("PROMPT", encoding="utf-8")
            ref = tmp / "r.png"; ref.write_bytes(b"ref")
            task = {
                "task_key": "E99-VU-001", "episode": "E99", "model": "MiniMax-H3",
                "duration_seconds": 6, "resolution": "768p", "aspect_ratio": "9:16",
                "prompt_file": str(prompt), "prompt_sha256": hashlib.sha256(b"PROMPT").hexdigest(),
                "reference_images": [str(ref)], "reference_sha256": [hashlib.sha256(b"ref").hexdigest()],
                "reviewed_request_sha256": "0" * 64,
            }
            def forbidden(*_a, **_k):
                raise AssertionError("provider POST reached")
            with mock.patch.object(submitter, "_request", forbidden), \
                 mock.patch("tools.episode_prompt_batch_gate.require_generation_batch", lambda *a, **k: None), \
                 mock.patch.object(submitter, "prompt_scope_gate_active", lambda _t: False), \
                 mock.patch.object(submitter, "_reference_image_transport",
                                   lambda _t: ([{"base64": "cmVm"}], [])), \
                 mock.patch.object(submitter, "task_fingerprint", lambda _t: "f" * 64):
                with self.assertRaisesRegex(ValueError, "REVIEWED_REQUEST_MISMATCH"):
                    submitter.submit_one(task, tmp / "receipts", tmp / "tx")
            self.assertFalse((tmp / "tx").exists() and any((tmp / "tx").glob("*.json")),
                             "a refused request must leave no intent record")

    def test_matching_binding_reaches_the_provider(self):
        import tools.submit_giggle_video_manifest_v2 as submitter
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prompt = tmp / "p.txt"; prompt.write_text("PROMPT", encoding="utf-8")
            ref = tmp / "r.png"; ref.write_bytes(b"ref")
            task = {
                "task_key": "E99-VU-002", "episode": "E99", "model": "MiniMax-H3",
                "duration_seconds": 6, "resolution": "768p", "aspect_ratio": "9:16",
                "prompt_file": str(prompt), "prompt_sha256": hashlib.sha256(b"PROMPT").hexdigest(),
                "reference_images": [str(ref)], "reference_sha256": [hashlib.sha256(b"ref").hexdigest()],
            }
            task["reviewed_request_sha256"] = prd.task_request_digest(
                task, prompt_text="PROMPT", reference_paths=[ref], duration=6, audio=[])["request_sha256"]
            reached = []
            def fake_request(*_a, **_k):
                reached.append(1)
                raise RuntimeError("stop after the POST attempt")
            with mock.patch.object(submitter, "_request", fake_request), \
                 mock.patch("tools.episode_prompt_batch_gate.require_generation_batch", lambda *a, **k: None), \
                 mock.patch.object(submitter, "prompt_scope_gate_active", lambda _t: False), \
                 mock.patch.object(submitter, "_reference_image_transport",
                                   lambda _t: ([{"base64": "cmVm"}], [])), \
                 mock.patch.object(submitter, "task_fingerprint", lambda _t: "f" * 64), \
                 mock.patch.object(submitter, "paid_video_submission_context", mock.MagicMock()):
                try:
                    submitter.submit_one(task, tmp / "receipts", tmp / "tx")
                except Exception:
                    pass
            self.assertEqual(reached, [1], "a matching review must not block the request")
            intent = json.loads(next((tmp / "tx").glob("*.json")).read_text(encoding="utf-8"))
            self.assertEqual(intent["request_binding"]["status"], "MATCH")
            self.assertEqual(intent["sent_reference_sha256"], [hashlib.sha256(b"ref").hexdigest()])


if __name__ == "__main__":
    unittest.main()
