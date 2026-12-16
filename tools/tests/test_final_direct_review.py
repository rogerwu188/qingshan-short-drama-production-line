"""quality.final_review_model: the one-call review, and its fall-back to the default reviewer (2026-12-16)."""
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
sys.path.insert(0, str(TOOLS))

import final_audience_review as far  # noqa: E402
import final_direct_review as fdr  # noqa: E402
import final_fix_round as ffr  # noqa: E402
import llm_spend  # noqa: E402

REFUSED = (400, '{"error":{"message":"unsupported message type"}}'.encode())


def stream(text, *, tin=1000, tout=100, status="completed"):
    rows = [{"type": "response.output_text.delta", "delta": text},
            {"type": f"response.{status}", "response": {"status": status, "usage": {
                "input_tokens": tin, "output_tokens": tout, "input_tokens_details": {"cached_tokens": 0}}}}]
    return 200, "".join(f"event: x\ndata: {json.dumps(r)}\n\n" for r in rows).encode()


def answers():
    return {"viewing_passes": {k: {"completed": True, "observation": f"{k}: a separate note that is long enough to count"}
                               for k in far.VIEWING_PASSES},
            "shots": [{"shot_index": 0, "note": "A man puts a glass on the table and looks up."},
                      {"shot_index": 1, "note": "A woman opens the door and the hat is gone now."}],
            "dimensions": {k: {"score": 2, "reason": "the hat disappears at 7.0 s"} for k in far.DIMENSIONS},
            "overall": {"score": 2, "reason": "the hat disappears in the middle of the shot"},
            "checks": {k: {"value": True, "observation": "seen on the frames at 1.0 s"} for k in far.SUBJECTIVE_CHECKS},
            "events": [{"shot_index": 0, "t": 7.0, "what": "the hat disappears from his head"},   # wrong shot
                       {"shot_index": 0, "t": 1.0, "what": "door"},                               # too short
                       {"shot_index": 1, "t": 99.0, "what": "an event after the end of the film"}],
            "problems": [{"severity": "P1", "shot_index": 0, "at_seconds": 7.0, "qa_item": "OTHER",
                          "issue": "the hat disappears, an extra copy stays in his hand",
                          "fix": "redo the shot with one single hat"}]}


class DirectReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(env)))
        os.environ[llm_spend.DISABLE_ENV] = "off"
        video = self.root / "cut.mp4"
        video.write_bytes(b"cut")
        self.request = self.root / "request.json"
        self.request.write_text(json.dumps({
            "episode": "E01", "producer_process_id": "producer", "media": {
                "path": str(video), "sha256": hashlib.sha256(b"cut").hexdigest()},
            "evidence": {"subtitle_burnin": {"value": True}}, "objective_summary": {"duration_seconds": 12.0},
            "shots": [{"shot_index": 0, "start_seconds": 0.0, "end_seconds": 6.0},
                      {"shot_index": 1, "start_seconds": 6.0, "end_seconds": 12.0}]}), encoding="utf-8")
        for name, fake in (("build_sheets", self.sheet), ("build_audio", self.sound),
                           ("context_parts", lambda *_a: [])):
            real = getattr(fdr, name)
            setattr(fdr, name, fake)
            self.addCleanup(setattr, fdr, name, real)

    def sheet(self, _video, _work):
        p = self.root / "s.jpg"
        p.write_bytes(b"jpg")
        return [p]

    def sound(self, _video, _work):
        p = self.root / "s.mp3"
        p.write_bytes(b"mp3")
        return p

    def run_review(self, replies):
        self.bodies = []
        queue = list(replies)

        def post(_url, body, _headers, _timeout):
            self.bodies.append(json.loads(body))
            return queue.pop(0)
        self.caller = fdr.Caller(key="sk-test", base_url="https://relay.example/v1", model="gpt-6.3-astra", episode="E01",
                                 raw_dir=self.root / "raw", post=post, sleep=lambda _s: None)
        return fdr.review(request_path=self.request, model="gpt-6.3-astra", process_id="direct-1", step3="3. 逐镜",
                          caller=self.caller, work=self.root)

    def kinds(self, n):
        return [p["type"] for p in self.bodies[n]["input"][0]["content"]]

    def test_refused_audio_is_retried_under_another_leading_id(self):
        out, reason = self.run_review([REFUSED, REFUSED, stream(json.dumps(answers()))])
        self.assertEqual(reason, "OK")
        first = [b["input"][0]["content"][0]["text"] for b in self.bodies]
        self.assertEqual(len(set(first)), 3)
        self.assertIn("input_audio", self.kinds(2))
        self.assertEqual(len(list((self.root / "raw").glob("*.raw"))), 3)   # refused replies are kept too
        self.assertEqual(self.caller.calls[0]["credits"], 0)
        self.assertAlmostEqual(self.caller.calls[2]["credits"], (1000 * 48 + 100 * 240) / 1e6, places=4)
        # the event is put on the shot its time falls in; unusable rows are dropped, never a failed review
        self.assertEqual([(e["shot_index"], e["t"]) for e in out["events"]], [(1, 7.0)])
        self.assertEqual(out["problems"][0]["shot_index"], 1)
        self.assertEqual(out["reviewer"]["model"], "hopsapi/gpt-6.3-astra")

    def test_sound_is_heard_in_its_own_call_when_no_channel_takes_both(self):
        notes = json.dumps({"heard": True, "lines": [], "problems": [{"at": 1, "issue": "voice changes"}]})
        out, reason = self.run_review([REFUSED] * fdr.AUDIO_TRIES + [REFUSED, stream(notes), stream(json.dumps(answers()))])
        self.assertEqual(reason, "OK")
        self.assertNotIn("input_audio", self.kinds(-1))
        self.assertIn("voice changes", self.bodies[-1]["input"][0]["content"][-1]["text"])

    def test_a_cut_nobody_heard_is_not_reviewed(self):
        out, reason = self.run_review([REFUSED] * (fdr.AUDIO_TRIES + fdr.LISTEN_TRIES))
        self.assertIsNone(out)
        self.assertEqual(reason, "SOUND_NOT_HEARD")

    def test_paid_but_unusable_reply_is_not_bought_twice(self):
        for reply, want in ((stream("not json"), "UNPARSEABLE_REPLY"),
                            (stream("{}", status="incomplete"), "NO_COMPLETE_REPLY")):
            out, reason = self.run_review([reply])
            self.assertIsNone(out)
            self.assertEqual((reason, len(self.bodies)), (want, 1))

    def test_another_file_at_the_path_is_refused(self):
        (self.root / "cut.mp4").write_bytes(b"another cut")
        self.assertEqual(self.run_review([])[1], "VIDEO_NOT_THE_REQUESTED_ONE")

    def paid(self, **problem):
        row = {"severity": "P1", "at_seconds": 43.0, "issue": "进库房后换了一张留胡子的脸", "fix": "重做这一段",
               "qa_item": "QA-IDENTITY-MISMATCH", **problem}
        checklist = {"items": {"QA-IDENTITY-MISMATCH": {"status": "DEFECT", "reviewer_findings": [
            {"window": [43.0, 43.4], "note": "换了一张脸"}]}}}
        segments = [{"unit_id": "VU-004", "output_start": 29.0, "output_end": 42.95},
                    {"unit_id": "VU-005", "output_start": 42.95, "output_end": 57.0}]
        mapped = ffr.dedupe(ffr.map_findings(ffr.collect_findings({"problems": [row]}, checklist), segments))
        plan = ffr.plan_paid(mapped, budget=45, headroom=None, unit_cost=lambda _u: 15)
        return [(u["unit_id"], u["severity"]) for u in plan["selected"]]

    def test_only_a_clearly_noticed_serious_fault_is_bought(self):
        self.assertEqual(self.paid(viewer_notice="clear"), [("VU-005", "P1")])
        self.assertEqual(self.paid(viewer_notice="clear", severity="P0"), [("VU-005", "P0")])
        self.assertEqual(self.paid(viewer_notice="slight"), [])
        self.assertEqual(self.paid(), [])                                  # not said = not bought
        self.assertEqual(self.paid(viewer_notice="clear", severity="P2"), [])

    def test_a_face_already_wrong_in_the_start_frame_is_not_bought_again(self):
        segments = [{"unit_id": "VU-005", "output_start": 42.95, "output_end": 57.0}]

        def skipped(at, kind="FACE_DRIFT", opens=True):
            mapped = ffr.map_findings([{"source": "REVIEW_PROBLEM", "severity": "P1", "text": "换脸", "kind_hint": kind,
                                        "viewer_notice": "clear", "window": [at, at]}], segments)
            return [r["reason"] for r in ffr.redo_value(mapped, env={}, opens_on_start_frame=opens)]
        self.assertEqual(skipped(43.0), [ffr.IN_START_FRAME])
        self.assertEqual(skipped(48.0), [])                  # drifts inside the take: a redo can fix it
        self.assertEqual(skipped(43.0, opens=False), [])     # takes that do not open on their start frame
        self.assertEqual(skipped(43.0, kind="PLAN_MISMATCH"), [])

    def test_owner_rules_and_older_reviews_are_untouched(self):
        burned = {"severity": "P2", "at_seconds": 1.0, "issue": "画面里烧进一行乱码", "fix": "重做", "qa_item": "QA-BURNED-TEXT",
                  "viewer_notice": "slight"}
        self.assertEqual(ffr.map_findings(ffr.collect_findings({"problems": [burned]}, {}), [])[0]["class"], ffr.PAID)
        old = {"items": {"QA-HAND-ARTIFACT": {"status": "DEFECT", "reviewer_findings": [{"note": "六根手指"}]}}}
        finding = ffr.collect_findings({"problems": [{"severity": "P2", "issue": "x" * 12, "fix": "y" * 12}]}, old)[0]
        self.assertNotIn("viewer_notice", finding)
        self.assertEqual(ffr.map_findings([finding], [])[0]["class"], ffr.PAID)

    def test_named_qa_item_decides_the_fix_not_the_wording(self):
        text = {"severity": "P1", "at_seconds": 1.0, "issue": "多出一句多余的话一样的纸", "fix": "重做这一段"}
        finding = ffr.collect_findings({"problems": [{**text, "qa_item": "OTHER"}]}, {})
        self.assertEqual(ffr.map_findings(finding, [])[0]["class"], ffr.RECORD)
        named = ffr.collect_findings({"problems": [{**text, "qa_item": "QA-HAND-ARTIFACT", "viewer_notice": "clear"}]}, {})
        self.assertEqual(ffr.map_findings(named, [])[0]["kind"], "HAND_ARTIFACT")
        plain = ffr.collect_findings({"problems": [text]}, {})[0]   # a default review is read exactly as before
        self.assertNotIn("kind_hint", plain)
        self.assertIsNone(plain["item"])


@unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow")
class SheetTests(unittest.TestCase):
    def test_every_frame_is_on_a_sheet(self):
        import shutil
        import subprocess
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "c.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=180x320:rate=25:duration=5",
                            "-f", "lavfi", "-i", "sine=duration=5", "-pix_fmt", "yuv420p", str(clip)], check=True)
            real = fdr._ffmpeg
            fdr._ffmpeg = lambda: "ffmpeg"
            try:
                sheets = fdr.build_sheets(clip, Path(tmp))
                self.assertGreater(fdr.build_audio(clip, Path(tmp)).stat().st_size, 1000)
            finally:
                fdr._ffmpeg = real
            self.assertEqual(len(sheets), 2)   # 25 frames, 18 on a sheet

    def test_a_cell_shows_what_is_on_screen_at_its_time(self):
        import shutil
        import subprocess
        from PIL import Image
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            clip, real = Path(tmp) / "c.mp4", fdr._ffmpeg   # black, then white from 1.12 s on
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=180x320:r=25:d=1.12", "-f", "lavfi",
                            "-i", "color=white:s=180x320:r=25:d=1", "-filter_complex", "[0][1]concat", "-pix_fmt", "yuv420p",
                            str(clip)], check=True)
            fdr._ffmpeg = lambda: "ffmpeg"
            try:
                fdr.build_sheets(clip, Path(tmp))
            finally:
                fdr._ffmpeg = real
            light = [Image.open(p).convert("L").getpixel((120, 200)) > 128
                     for p in sorted((Path(tmp) / "frames").glob("*.jpg"))]
            self.assertEqual(light[:8], [False] * 6 + [True] * 2)   # 1.0 s is still black, 1.2 s is white


if __name__ == "__main__":
    unittest.main()
