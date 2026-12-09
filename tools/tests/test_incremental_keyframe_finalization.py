"""INCREMENTAL_KEYFRAME_FINALIZATION (Mac line L03 E03, 2026-12-09).

A registered keyframe prompt is re-materialised IN PLACE (Q1 redo revision, own keyframe, scene still binding).
That used to stale every row of the batch (WHOLE_BATCH_PROMPT_QA_REQUIRED:MISSING_OR_STALE_ARTIFACT x11): the
keyframe submit could never reach the incremental finalization review (FINAL_PROMPT_NOT_BOUND_TO_BATCH), the attach
tool had no planned bytes to diff against, and every video submit of the episode stayed blocked until a whole
prepare + re-review Codex round (L03 E03: 4 rounds, ~25 credits).

Now: the batch keeps the reviewed planned bytes (content-addressed snapshot), the keyframe task's own change goes
through the existing incremental receipt, and a receipted change keeps the batch valid for every other unit.  An
unreviewed change is still refused.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import attach_keyframe_prompt_batch_finalization as attach  # noqa: E402
from tools.episode_prompt_batch_gate import (POLICY_RELPATH, planned_snapshot_path,  # noqa: E402
                                             require_generation_batch)

_spec = importlib.util.spec_from_file_location(
    "prompt_batch_register_ikf", ROOT / "lines/nalu/runtime/tools/prompt_batch_register.py")
register = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(register)
_spec2 = importlib.util.spec_from_file_location(
    "stamp_tool_ikf", ROOT / "lines/nalu/runtime/tools/stamp_reviewed_keyframe_requests.py")
stamp = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(stamp)

EXE = "E03-PROMPT-BATCH-V1"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Layout:
    """Two units with their own reviewed keyframes; S01-06 is later rewritten in place (Q1 redo revision)."""

    def __init__(self, base: Path):
        self.engine = base / "engine"
        self.pre = self.engine / "workflow/nalu/E03/preproduction"
        prompts = self.pre / "prompts/keyframes"
        prompts.mkdir(parents=True)
        self.kf1 = prompts / "E03-S01-01-KEYFRAME-V1.txt"
        self.kf1.write_text("reviewed keyframe S01-01", encoding="utf-8")
        self.kf6 = prompts / "E03-S01-06-KEYFRAME-V1.txt"
        self.kf6.write_text("reviewed keyframe S01-06", encoding="utf-8")
        rows, qa_dir = [], self.pre / "prompt_qa"
        qa_dir.mkdir()
        for uid, kf, shot in (("E03-VU-001", self.kf1, "E03-S01-01"), ("E03-VU-004", self.kf6, "E03-S01-06")):
            vp = self.pre / f"{uid}.video.txt"
            vp.write_text(f"planned video prompt {uid}", encoding="utf-8")
            row = {"unit_id": uid,
                   "keyframe_prompt": {"path": str(kf.relative_to(self.engine)), "sha256": _sha(kf), "shot_id": shot},
                   "video_prompt": {"path": str(vp.relative_to(self.engine)), "sha256": _sha(vp)}}
            qa = {"execution_id": EXE, "unit_id": uid, "status": "PASS",
                  "scope": "PLANNED_PROMPTS_AND_CROSS_UNIT_CONTINUITY", "cross_unit_continuity_checked": True,
                  "keyframe_prompt_sha256": row["keyframe_prompt"]["sha256"],
                  "video_prompt_sha256": row["video_prompt"]["sha256"]}
            qp = qa_dir / f"{uid}.json"
            qp.write_text(json.dumps(qa), encoding="utf-8")
            row["prompt_qa"] = {"path": str(qp.relative_to(self.engine)), "sha256": _sha(qp)}
            rows.append(row)
        self.rows = rows
        self.batch = self.pre / "E03_PROMPT_BATCH_V1.json"
        self.batch.write_text(json.dumps({"execution_id": EXE, "episode": "E03", "rows": rows}), encoding="utf-8")
        policy = self.engine / POLICY_RELPATH
        policy.parent.mkdir(parents=True)
        policy.write_text(json.dumps({"executions": {EXE: {
            "required": True, "manifest_ref": str(self.batch.relative_to(self.engine)),
            "unit_ids": ["E03-VU-001", "E03-VU-004"],
            "unit_aliases": {"E03-S01-01": "E03-VU-001", "E03-S01-06": "E03-VU-004"}}},
            "task_key_execution_prefixes": {"E03-": EXE}}), encoding="utf-8")
        self.manifest = self.pre / "E03_KEYFRAME_IMAGE_MANIFEST_V1.json"
        self.receipts = self.pre / "keyframe_prompt_batch_finalization"

    def snapshot(self) -> None:
        with patch.object(register, "ENGINE", self.engine):
            register.snapshot_planned_keyframe_prompts(self.batch, self.rows)

    def keyframe_task(self) -> dict:
        return {"task_key": "E03-S01-06-KEYFRAME-V1", "shot_id": "E03-S01-06", "episode": "E03",
                "prompt_file": str(self.kf6.relative_to(self.engine)), "prompt_sha256": _sha(self.kf6)}

    def video_task(self) -> dict:
        vp = self.pre / "E03-VU-001.video.txt"
        return {"task_key": "E03-VU-001", "unit_id": "E03-VU-001", "episode": "E03", "prompt_sha256": _sha(vp)}

    def write_manifest(self) -> None:
        self.manifest.write_text(json.dumps({"episode": "E03", "tasks": [self.keyframe_task()]}), encoding="utf-8")

    def attach(self, *extra: str) -> int:
        return attach.main(["--engine-root", str(self.engine), "--manifest", str(self.manifest),
                            "--execution-id", EXE, *extra])


class IncrementalKeyframeFinalizationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Layout(Path(tmp.name))
        env = {k: v for k, v in os.environ.items() if k not in ("NALU_RUNTIME_ROOT",)}
        env["NALU_IGNORE_DEPLOYMENT_PIN"] = "1"
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rewrite_in_place(self) -> None:
        self.d.kf6.write_text("reviewed keyframe S01-06\n【返工修正】knife stays in the door frame", encoding="utf-8")

    def test_register_snapshots_the_reviewed_bytes(self):
        self.d.snapshot()
        for row in self.d.rows:
            snap = planned_snapshot_path(self.d.batch, row["keyframe_prompt"]["sha256"])
            self.assertTrue(snap.is_file())
            self.assertEqual(_sha(snap), row["keyframe_prompt"]["sha256"])

    def test_unreviewed_in_place_change_reaches_the_incremental_review_not_batch_staleness(self):
        self.d.snapshot()
        self.rewrite_in_place()
        # the keyframe task itself: the finalization-receipt answer, not MISSING_OR_STALE_ARTIFACT for every row
        with self.assertRaisesRegex(ValueError, "FINAL_PROMPT_NOT_BOUND_TO_BATCH"):
            require_generation_batch(self.d.keyframe_task(), self.d.engine, artifact_kind="keyframe_prompt")
        # another unit's video submit: an UNREVIEWED change still stales the batch (no weakening)
        with self.assertRaisesRegex(ValueError, "MISSING_OR_STALE_ARTIFACT:E03-VU-004:keyframe_prompt"):
            require_generation_batch(self.d.video_task(), self.d.engine, artifact_kind="video_prompt")

    def test_s5_stamp_asks_for_the_incremental_review(self):
        # stamp_reviewed_keyframe_requests used to read the whole-batch staleness as "not my business"
        # (BINDING_NOT_REQUIRED) and the paid submit failed; now S5 gets PROMPT_NOT_THE_REVIEWED_ONE -> diff review
        self.d.snapshot()
        self.rewrite_in_place()
        with patch.object(stamp, "ENGINE", self.d.engine):
            self.assertTrue(stamp.batch_gate_needs_finalization(self.d.keyframe_task()))

    def test_reviewed_change_keeps_the_batch_valid_for_every_unit(self):
        self.d.snapshot()
        self.rewrite_in_place()
        self.d.write_manifest()
        digest = self.d.pre / "digest.json"
        self.assertEqual(self.d.attach("--diff-out", str(digest)), 0)   # the diff is readable: planned = snapshot
        rows = json.loads(digest.read_text(encoding="utf-8"))["rows"]
        self.assertEqual(rows[0]["changed_lines"], ["+【返工修正】knife stays in the door frame"])
        self.assertEqual(self.d.attach("--reviewer", "codex", "--review-note", "diff read: correction block only",
                                       "--receipt-dir", str(self.d.receipts),
                                       "--report", str(self.d.pre / "fin_report.json")), 0)
        task = json.loads(self.d.manifest.read_text(encoding="utf-8"))["tasks"][0]
        self.assertEqual(require_generation_batch(task, self.d.engine, artifact_kind="keyframe_prompt")["status"],
                         "PASS")
        self.assertEqual(require_generation_batch(self.d.video_task(), self.d.engine,
                                                  artifact_kind="video_prompt")["status"], "PASS")

    def test_receipt_for_other_bytes_does_not_cover_a_further_change(self):
        self.d.snapshot()
        self.rewrite_in_place()
        self.d.write_manifest()
        self.d.attach("--reviewer", "codex", "--review-note", "ok", "--receipt-dir", str(self.d.receipts),
                      "--report", str(self.d.pre / "fin_report.json"))
        self.d.kf6.write_text("a third, unreviewed version", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "MISSING_OR_STALE_ARTIFACT:E03-VU-004:keyframe_prompt"):
            require_generation_batch(self.d.video_task(), self.d.engine, artifact_kind="video_prompt")

    def test_without_a_snapshot_the_attach_tool_still_refuses(self):
        self.rewrite_in_place()   # a batch registered before the snapshot existed: the old behaviour
        self.d.write_manifest()
        with self.assertRaisesRegex(SystemExit, "registered planned prompt is missing or stale"):
            self.d.attach("--diff-out", str(self.d.pre / "digest.json"))


if __name__ == "__main__":
    unittest.main()
