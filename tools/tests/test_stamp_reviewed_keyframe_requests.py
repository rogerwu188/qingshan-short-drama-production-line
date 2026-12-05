"""The review-binding stamp: only a prompt the registered batch reviewed is stamped, and a reviewed change to an
already-submitted task declares the supersede the duplicate-POST guard asks for (E14 S5, 2026-11-02)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_spec = importlib.util.spec_from_file_location(
    "stamp_tool", ROOT / "lines/nalu/runtime/tools/stamp_reviewed_keyframe_requests.py")
stamp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stamp)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _StampFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.original_engine = stamp.ENGINE
        stamp.ENGINE = self.tmp
        self.addCleanup(setattr, stamp, "ENGINE", self.original_engine)
        self.tasks = []
        self.rows = []
        for shot, text in (("E99-S01-01", "reviewed prompt"), ("E99-S01-02", "prompt changed after review")):
            path = self.tmp / f"{shot}.txt"
            path.write_text(text, encoding="utf-8")
            self.tasks.append({"task_key": f"{shot}-KEYFRAME-V1", "shot_id": shot, "episode": "E99",
                               "prompt_file": str(path), "prompt_sha256": _sha(text),
                               "model": "m", "reference_images": [], "reference_bindings": []})
            reviewed = text if shot == "E99-S01-01" else "the text the reviewer saw"
            self.rows.append({"keyframe_prompt": {"shot_id": shot, "sha256": _sha(reviewed)}})

    def _run(self, status="PASS"):
        manifest = self.tmp / "manifest.json"
        manifest.write_text(json.dumps({"tasks": self.tasks}), encoding="utf-8")
        batch = self.tmp / "batch.json"
        batch.write_text(json.dumps({"execution_id": "X", "rows": self.rows}), encoding="utf-8")
        report = self.tmp / "report.json"
        report.write_text(json.dumps({"status": status, "execution_id": "X"}), encoding="utf-8")
        rc = stamp.main(["--episode", "E99", "--manifest", str(manifest), "--batch-manifest", str(batch),
                         "--register-report", str(report)])
        return rc, json.loads(manifest.read_text(encoding="utf-8"))["tasks"]


class StampTests(_StampFixture):
    def test_only_the_reviewed_prompt_is_stamped(self):
        rc, tasks = self._run()
        self.assertEqual(rc, 0)
        self.assertTrue(tasks[0].get("reviewed_request_sha256"))
        self.assertNotIn("reviewed_request_sha256", tasks[1])

    def test_nothing_is_stamped_when_the_batch_is_not_registered_pass(self):
        rc, tasks = self._run(status="HOLD")
        self.assertEqual(rc, 2)
        self.assertNotIn("reviewed_request_sha256", tasks[0])

    def test_a_reviewed_change_to_a_submitted_task_declares_the_supersede(self):
        old = self.tmp / "workflow/tasks/giggle_submit_transactions/E99"
        old.mkdir(parents=True)
        (old / "E99-S01-01-KEYFRAME-V1__oldoldoldoldoldo.json").write_text(
            json.dumps({"submission_fingerprint": "f" * 64, "state": "SUBMITTED_TASK_ID_BOUND",
                        "task_id": "t"}), encoding="utf-8")
        _, tasks = self._run()
        self.assertEqual(tasks[0]["supersedes_submission_fingerprints"], ["f" * 64])
        self.assertNotIn("supersedes_submission_fingerprints", tasks[1])   # unreviewed: still refused


class LegacyEpisodeFinalizationTests(_StampFixture):
    """Before E14 nothing is stamped, but the submitter's batch gate still needs a reviewed finalization receipt for a
    prompt that is not the batch-reviewed text (S6 own keyframe of a switched hard continuation, 焚骨宴 E02 2026-12-05:
    FINAL_PROMPT_NOT_BOUND_TO_BATCH at the paid submit, no review ever asked)."""

    def setUp(self):
        super().setUp()
        self._binding = stamp.prd.binding_required
        stamp.prd.binding_required = lambda _task: False
        self.addCleanup(setattr, stamp.prd, "binding_required", self._binding)
        # the submitter's batch gate refuses the changed prompt (FINAL_PROMPT_NOT_BOUND_TO_BATCH), not the reviewed one
        self._gate = stamp.batch_gate_needs_finalization
        stamp.batch_gate_needs_finalization = lambda task: task["shot_id"] == "E99-S01-02"
        self.addCleanup(setattr, stamp, "batch_gate_needs_finalization", self._gate)

    def test_the_decision_is_the_submitters_own_gate(self):
        from unittest import mock
        import tools.episode_prompt_batch_gate as epg
        task = dict(self.tasks[1], prompt_batch_finalization={"path": "x", "sha256": "y"})
        seen = []
        def refuse(t, root, artifact_kind):
            seen.append((dict(t), artifact_kind))
            raise ValueError("WHOLE_BATCH_PROMPT_QA_REQUIRED:FINAL_PROMPT_NOT_BOUND_TO_BATCH")
        with mock.patch.object(epg, "require_generation_batch", refuse):
            self.assertTrue(self._gate(task))
        self.assertNotIn("prompt_batch_finalization", seen[0][0], "probed without a stale receipt")
        self.assertEqual(seen[0][1], "keyframe_prompt")
        with mock.patch.object(epg, "require_generation_batch",
                               side_effect=ValueError("WHOLE_BATCH_PROMPT_QA_REQUIRED:EXECUTION_NOT_REGISTERED")):
            self.assertFalse(self._gate(task))
        with mock.patch.object(epg, "require_generation_batch", return_value={"status": "PASS"}):
            self.assertFalse(self._gate(task))

    def test_unreviewed_own_keyframe_prompt_is_reported_so_s5_asks_for_the_review(self):
        rc, tasks = self._run()
        self.assertEqual(rc, 0)
        self.assertNotIn("reviewed_request_sha256", tasks[0])
        self.assertNotIn("prompt_batch_finalization", tasks[1])
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self._run()
        out = json.loads(buf.getvalue())
        reasons = {row["task_key"]: row["reason"] for row in out["left_unstamped"]}
        self.assertEqual(reasons["E99-S01-01-KEYFRAME-V1"], "BINDING_NOT_REQUIRED")
        self.assertEqual(reasons["E99-S01-02-KEYFRAME-V1"], "PROMPT_NOT_THE_REVIEWED_ONE")

    def test_reviewed_receipt_is_attached_without_a_request_stamp(self):
        receipts = self.tmp / "keyframe_prompt_batch_finalization"
        receipts.mkdir()
        (receipts / "E99-S01-02-KEYFRAME-V1.json").write_text(json.dumps({
            "status": "PASS", "artifact_kind": "keyframe_prompt", "scope": "INCREMENTAL_EXACT_MATERIALIZATION_QA",
            "execution_id": "X", "task_key": "E99-S01-02-KEYFRAME-V1",
            "final_prompt_sha256": _sha("prompt changed after review"),
            "planned_prompt_sha256": _sha("the text the reviewer saw")}), encoding="utf-8")
        _, tasks = self._run()
        self.assertEqual(tasks[1]["prompt_batch_finalization"]["path"],
                         "keyframe_prompt_batch_finalization/E99-S01-02-KEYFRAME-V1.json")
        self.assertNotIn("reviewed_request_sha256", tasks[1])


if __name__ == "__main__":
    unittest.main()
