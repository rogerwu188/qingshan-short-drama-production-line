"""KEYFRAME_REDO_ENGINE_RECEIPTS (ROAN order E01, device 0430, 2026-12-16): many keyframes rejected at once can all be
redone: a prompt that is the reviewed one plus exactly the engine's Q1 corrections needs no second review round."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO / "lines" / "nalu" / "runtime" / "tools", REPO / "tools", REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as pipe  # noqa: E402
import redo_prompt_revision as rev  # noqa: E402

PROMPT = "镜头：近景。\n人物站在桌边。\n"
FIX = [{"finding": "camera_framing_and_axis_match", "sentence": "本版必须：景别严格按本镜的摄影描述。"}]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class EngineReceipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pre = Path(tmp.name)
        (self.pre / "keyframe_prompt_batch_planned").mkdir()
        (self.pre / "keyframe_prompt_batch_planned" / f"{sha(PROMPT)}.txt").write_text(PROMPT, encoding="utf-8")
        self.batch = self.pre / "E01_PROMPT_BATCH_V1.json"
        self.batch.write_text(json.dumps({"rows": [
            {"unit_id": f"E01-VU-00{n}", "keyframe_prompt": {"shot_id": f"E01-S01-0{n}", "sha256": sha(PROMPT)}}
            for n in (1, 2, 3)]}))
        (self.pre / "keyframe_redo_revisions.json").write_text(json.dumps({"shots": {
            "E01-S01-01": {"corrections": FIX}, "E01-S01-02": {"corrections": FIX}}}))
        self.ctx = SimpleNamespace(episode="E01", p=SimpleNamespace(preprod=self.pre), say=lambda *_a: None)

    def task(self, n: int, text: str) -> dict:
        return {"task_key": f"E01-S01-0{n}-KEYFRAME-V1", "shot_id": f"E01-S01-0{n}", "prompt_sha256": sha(text)}

    def test_only_the_exact_engine_revision_qualifies(self):
        revised = rev.revise(PROMPT, FIX, head=rev.HEAD_ZH)["text"]
        self.assertNotEqual(revised, PROMPT)
        got = pipe.s5_redo_revision_tasks(self.ctx, self.batch, [
            self.task(1, revised), self.task(2, revised + "another change\n"), self.task(3, PROMPT)])
        self.assertEqual(got, ["E01-S01-01-KEYFRAME-V1"])

    def test_missing_files_never_raise(self):
        self.assertEqual(pipe.s5_redo_revision_tasks(self.ctx, self.pre / "none.json", [self.task(1, "x")]), [])


if __name__ == "__main__":
    unittest.main()
