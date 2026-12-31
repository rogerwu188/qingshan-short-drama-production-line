"""ROAN ad segments (SD-AD-3, roan_ad.py): the approved copy, the mid insertion point (shot cut, never inside a
line), the host photo rule, glyph-safe cards, the 5 s segments spliced into the episode and the delivery fields
(drama_seconds billed, ad_seconds carried; a failed render delivers the cut without ads)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import codex_production as cpm  # noqa: E402
import roan_ad as ra  # noqa: E402
import roan_job as rj  # noqa: E402

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def ad(**over):
    a = {"placements": ["end", "mid"], "mid_at": 0.6, "host_name": "Ella",
         "segments_by_episode": {"E01": {"room_code": "1092", "room_id": "r1", "sku": None}}}
    a.update(over)
    return a


class CopyTest(unittest.TestCase):
    def test_zh_copy_matches_the_approved_card(self):
        mid = ra.copy_for("zh", "mid", 6, False, "剧名", "Ella", "1092", "投影加湿器")
        self.assertEqual((mid["tag"], mid["timer"], mid["hl1"], mid["hl2"]),
                         ("广告", "5s · 剧情马上继续", "剧里的我，", "现在就在直播间"))
        self.assertEqual(mid["who"], "本剧主角 Ella")
        self.assertEqual(mid["foot"], "打开 roan.life，输入房间号 1092")
        self.assertEqual(mid["sku_sub"], "本集绑定商品 · 直播间同款在售")
        self.assertNotIn("episode", mid)
        end = ra.copy_for("zh", "end", 6, False, "剧名", "Ella", "1092", "")
        self.assertEqual((end["episode"], end["hl1"] + end["hl2"]), ("《剧名》第 6 集 · 未完待续", "第 7 集之前，来直播间找我"))
        last = ra.copy_for("zh", "end", 30, True, "剧名", "Ella", "1092", "")
        self.assertEqual(last["hl1"] + last["hl2"], "全剧完，来直播间找我")
        self.assertTrue(last["episode"].endswith("全剧完"))

    def test_en_copy_and_no_buttons(self):
        mid = ra.copy_for("en", "mid", 1, False, "The Night Guard", "Ella", "1092", "x")
        self.assertEqual(mid["timer"], "5s · Back to the story")
        self.assertEqual(mid["hl1"] + " " + mid["hl2"], "The me you just watched is live now")
        self.assertEqual(mid["sku_sub"], "Featured in this episode · Live in the room")
        self.assertEqual(mid["foot"], "Open roan.life, enter room 1092")
        end = ra.copy_for("en", "end", 1, False, "The Night Guard", "Ella", "1092", "")
        self.assertEqual(end["episode"], "The Night Guard · Episode 1 · To be continued")
        self.assertEqual(end["hl1"] + " " + end["hl2"], "Before episode 2, find me live")
        last = ra.copy_for("en", "end", 3, True, "T", "Ella", "1092", "")
        self.assertEqual(last["hl1"] + " " + last["hl2"], "The end — find me live")
        for texts in (mid, end, last, ra.copy_for("zh", "end", 1, False, "T", "E", "1", "s")):
            blob = " ".join(texts.values()).lower()
            self.assertNotIn("click", blob)
            self.assertNotIn("点击", blob)


class PlanTest(unittest.TestCase):
    def test_mid_snaps_to_the_nearest_cut_outside_every_line(self):
        speech = [(46.0, 48.5), (50.0, 52.0)]
        at, how = ra.choose_mid(48.0, 80.0, [47.9, 49.2, 55.0], speech, 24.0)
        self.assertEqual((at, how), (49.2083, "SHOT_CUT"))   # 47.9 is inside a line; 49.2 snapped to a frame
        at, how = ra.choose_mid(48.0, 80.0, [47.0, 51.0], [(46.0, 48.5), (48.6, 52.0)], 24.0)
        self.assertEqual((at, how), (48.5417, "LINE_END"))    # no clean cut, no pause: right after a line
        self.assertEqual(ra.choose_mid(48.0, 80.0, [], [], 24.0), (48.0, "TARGET"))
        at, how = ra.choose_mid(48.0, 80.0, [47.0], [(40.0, 47.5), (48.6, 52.0)], 24.0)
        self.assertEqual(how, "PAUSE_BETWEEN_LINES")
        self.assertAlmostEqual(at, 48.04, delta=0.05)

    def test_scene_change_wins_over_a_unit_join_next_to_it(self):
        self.assertEqual(ra.merge_cuts([47.919, 60.0], [47.875, 70.0]), [47.875, 60.0, 70.0])

    def test_speech_windows_from_the_burnin_report(self):
        with tempfile.TemporaryDirectory() as d:
            _write(Path(d) / "E01_BURNIN_SUBTITLES.json", json.dumps(
                {"rows": [{"start": 1.5, "end": 4.2, "text": "a"}, {"start": 5.0, "end": 6.0}]}))
            rows, src = ra.speech_windows(Path(d), "E01")
        self.assertEqual((rows, src), ([(1.5, 4.2), (5.0, 6.0)], "E01_BURNIN_SUBTITLES.json"))

    def test_ad_segment_only_for_listed_episodes(self):
        job = {"ad": ad(placements=["mid", "end", "bogus"], host_name="  Ella\n")}
        seg = ra.ad_segment(job, "E01")
        self.assertEqual((seg["placements"], seg["host_name"], seg["room_code"]), (["end", "mid"], "Ella", "1092"))
        self.assertIsNone(ra.ad_segment(job, "E02"))
        self.assertIsNone(ra.ad_segment({}, "E01"))
        self.assertIsNone(ra.ad_segment({"ad": ad(placements=[])}, "E01"))
        with mock.patch.dict(os.environ, {"NALU_ROAN_AD": "0"}):
            self.assertIsNone(ra.ad_segment(job, "E01"))

    def test_sku_by_placement_gives_each_ad_its_own_product(self):
        mid_sku, end_sku = {"name": "宠物梳"}, {"name": "加湿器"}
        seg = {"room_code": "1092", "sku": end_sku, "sku_by_placement": {"mid": mid_sku, "end": end_sku}}
        s = ra.ad_segment({"ad": ad(segments_by_episode={"E01": seg})}, "E01")
        self.assertEqual((ra.placement_sku(s, "mid"), ra.placement_sku(s, "end")), (mid_sku, end_sku))
        # null = that ad has no product card; a placement it does not list falls back to sku
        seg = {"room_code": "1092", "sku": end_sku, "sku_by_placement": {"mid": None}}
        s = ra.ad_segment({"ad": ad(segments_by_episode={"E01": seg})}, "E01")
        self.assertEqual((ra.placement_sku(s, "mid"), ra.placement_sku(s, "end")), (None, end_sku))
        seg = {"room_code": "1092", "sku": None, "sku_by_placement": {"mid": mid_sku, "end": None}}
        s = ra.ad_segment({"ad": ad(segments_by_episode={"E01": seg})}, "E01")
        self.assertEqual((ra.placement_sku(s, "mid"), ra.placement_sku(s, "end")), (mid_sku, None))
        # the old sku alone: both ads (SD-AD-3), and the spec of an SD-AD-3 order is unchanged
        seg = {"room_code": "1092", "sku": end_sku}
        s = ra.ad_segment({"ad": ad(segments_by_episode={"E01": seg})}, "E01")
        self.assertEqual((ra.placement_sku(s, "mid"), ra.placement_sku(s, "end")), (end_sku, end_sku))
        self.assertNotIn("sku_by_placement", s)

    def test_big_ad_payload_is_kept(self):
        seg = {"room_code": "1092", "room_id": "room-" + "a" * 36,
               "sku": {"name": "圆柄宠物梳" * 4, "image": {"url": "https://x.test/" + "a" * 200, "sha256": "a" * 64,
                                                      "ext": "webp"}},
               "lines": {"mid": "想" * 30, "end": "第 7 集之前，来直播间找我。" * 2}}
        seg["sku_by_placement"] = {"mid": seg["sku"], "end": seg["sku"]}
        big = ad(ad_version=3, segments_by_episode={f"E{n:02d}": seg for n in range(1, 121)})
        self.assertEqual(rj.order_extras({"ad": big})["ad"], big)

    def test_host_photo_is_the_host_never_anyone_else(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = _write(Path(d) / "a.jpg"), _write(Path(d) / "b.jpg")
            self.assertIsNone(ra.host_photo({"cast_files": [{"order": 1, "file": str(a)}]}))
            job = {"cast_files": [{"order": 2, "file": str(a)}, {"order": 1, "file": str(b), "is_host": True}]}
            self.assertEqual(ra.host_photo(job), b)

    def test_bundled_fonts_match_their_pins(self):
        for weight, (path, pin) in ra.FONTS.items():
            self.assertTrue(path.is_file(), path)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), pin, weight)


def _photo(path: Path, colour=(200, 180, 170)) -> Path:
    from PIL import Image
    Image.new("RGB", (600, 800), colour).save(path)
    return path


@unittest.skipUnless(HAVE_PIL, "Pillow not installed")
class CardTest(unittest.TestCase):
    def test_cards_render_both_orientations_without_tofu(self):
        with tempfile.TemporaryDirectory() as d:
            photo = _photo(Path(d) / "host.png")
            sku = _photo(Path(d) / "sku.png", (240, 200, 220))
            for lang in ("zh", "en"):
                texts = ra.copy_for(lang, "end", 1, False, "守夜人老高 🌙", "Ella", "1092", "投影加湿器")
                for size in ((720, 1280), (1280, 720)):
                    card = ra.render_card(texts, photo, sku, *size, kind="end", language=lang, progress=0.96)
                    self.assertEqual(card["still"].size, size)
                    drawn = {line["what"]: line for line in card["lines"]}
                    self.assertNotIn("🌙", drawn["episode"]["drawn"])           # stripped, never tofu
                    self.assertTrue(any("GLYPH_MISSING_STRIPPED" in w for w in card["warnings"]))
                    self.assertEqual(drawn["room"]["drawn"], "1092")
                    self.assertEqual(drawn["room"]["font"], "SpaceGrotesk-Bold.ttf")
                    self.assertEqual(drawn["headline_1"]["font"], "NotoSansSC-Black-GB2312.ttf")

    def test_no_sku_no_product_card(self):
        with tempfile.TemporaryDirectory() as d:
            texts = ra.copy_for("zh", "mid", 1, False, "T", "Ella", "1092", "")
            card = ra.render_card(texts, _photo(Path(d) / "h.png"), None, 720, 1280, kind="mid", language="zh",
                                  progress=0.6)
            self.assertNotIn("sku_name", {line["what"] for line in card["lines"]})


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, capture_output=True)


@unittest.skipUnless(HAVE_PIL and HAVE_FFMPEG, "Pillow / ffmpeg not installed")
class RenderTest(unittest.TestCase):
    """A synthetic 17 s episode (two shots + the flat 3 s studio card) gets a mid and an end ad."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self.engine, self.runtime, self.work = d / "engine", d / "runtime", d / "work"
        self.engine.mkdir()
        story = d / "story.mp4"
        _ffmpeg("-f", "lavfi", "-i", "color=c=red:s=360x640:r=24:d=7", "-f", "lavfi", "-i",
                "color=c=blue:s=360x640:r=24:d=7", "-f", "lavfi", "-i", "color=c=0x0e0c0a:s=360x640:r=24:d=3",
                "-f", "lavfi", "-i", "sine=f=440:r=48000:d=17", "-filter_complex",
                "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a", "-ac", "2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(story))
        self.cut = story
        asm = self.work / "E01" / "assembly"
        _write(asm / "E01_release_timeline.json", json.dumps({"segments": [
            {"unit_id": "U1", "output_start": 0.0, "output_end": 7.0},
            {"unit_id": "U2", "output_start": 7.0, "output_end": 14.0}]}))
        _write(asm / "E01_BURNIN_SUBTITLES.json", json.dumps({"rows": [{"start": 1.0, "end": 6.5}]}))
        photo = _photo(d / "host.png")
        self.job = {"job_id": "job_abcdefabcdef", "title": "T", "display_title": "The Test", "language": "en",
                    "episodes": 1, "cast_files": [{"order": 1, "file": str(photo), "is_host": True}], "ad": ad()}
        self.cp = SimpleNamespace(roots=lambda: (self.engine, self.runtime))

    def tearDown(self):
        self._tmp.cleanup()

    def test_mid_and_end_ads_spliced_and_cached(self):
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.work)}):
            rec = ra.render(self.cp, self.job, "E01", self.cut)
            self.assertEqual(rec["status"], "APPLIED", rec.get("error"))
            self.assertEqual(rec["ad_seconds"], 10.0)
            self.assertAlmostEqual(rec["seconds"], rec["drama_seconds"] + 10.0, delta=0.35)
            self.assertAlmostEqual(rec["mid"]["at"], 7.0, delta=0.05)     # the shot cut, outside the line
            self.assertAlmostEqual(rec["story_end"], 14.0, delta=0.1)
            self.assertIn("last_card", rec)                                # the job's last episode: THE END card
            media = ra.probe(Path(rec["out"]))
            self.assertEqual((media["width"], media["height"], media["fps_text"]), (360, 640, "24/1"))
            again = ra.render(self.cp, self.job, "E01", self.cut)
            self.assertTrue(again.get("cached"))
            self.assertEqual(ra.cached(self.cp, self.job, "E01", self.cut)["out"], rec["out"])

    def test_mid_and_end_ads_show_their_own_products(self):
        img = _photo(Path(self._tmp.name) / "sku.png").read_bytes()
        image = {"url": "https://x.test/s.png", "sha256": hashlib.sha256(img).hexdigest(), "ext": "png"}
        self.job["ad"] = ad(segments_by_episode={"E01": {
            "room_code": "1092", "sku": {"name": "End Lamp", "image": image},
            "sku_by_placement": {"mid": {"name": "Mid Comb", "image": image}, "end": None}}})
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.work)}):
            rec = ra.render(self.cp, self.job, "E01", self.cut, opener=lambda url, cap: img)
        self.assertEqual(rec["status"], "APPLIED", rec.get("error"))
        self.assertEqual((rec["mid"]["sku"], rec["end"]["sku"]), ("Mid Comb", None))
        self.assertEqual(rec["copy"]["mid"]["texts"]["sku"], "Mid Comb")
        self.assertEqual(rec["copy"]["end"]["texts"]["sku"], "")

    def test_no_host_photo_fails_without_raising(self):
        self.job["cast_files"] = [{"order": 1, "file": "/nope.png"}]
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.work)}):
            rec = ra.render(self.cp, self.job, "E01", self.cut)
        self.assertEqual((rec["status"], rec["error"]), ("FAILED", "RuntimeError:AD_NO_HOST_PHOTO"))

    def test_sku_image_is_sha_checked(self):
        img = _photo(Path(self._tmp.name) / "sku.png").read_bytes()
        good = {"name": "x", "image": {"url": "https://x.test/s.png", "sha256": hashlib.sha256(img).hexdigest(),
                                       "ext": "png"}}
        warnings: list[str] = []
        path = ra.sku_image(self.runtime, self.job, good, warnings, opener=lambda url, cap: img)
        self.assertEqual(path.read_bytes(), img)
        bad = {"name": "x", "image": {**good["image"], "sha256": "0" * 64}}
        self.assertIsNone(ra.sku_image(self.runtime, self.job, bad, warnings, opener=lambda url, cap: img))
        self.assertIn("AD_SKU_IMAGE_SHA256_MISMATCH", warnings)


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self.engine, self.runtime = d / "engine", d / "runtime"
        self.engine.mkdir()
        rj.write_json(rj.job_path(self.runtime), {"schema": rj.SCHEMA, "job_id": "job_abcdefabcdef", "status": "ACTIVE",
                                                  "episodes": 2, "released_through": 1, "received": [],
                                                  "deliveries": {}, "ad": ad()})
        log = _write(d / "E01.jsonl", json.dumps(
            {"type": "result", "result": 'NALU_STATUS: {"episode":"E01","state":"FINAL_CUT_READY"}'}) + "\n")
        _write(self.runtime / "claude_code" / "E01" / "session.json", json.dumps({"engine": "codex", "log": str(log)}))
        self.cut = _write(self.runtime / "deliverables" / "E01" / "E01_final_9x16.mp4", "story")
        self.with_ads = _write(d / "E01_final_9x16_roan_ad.mp4", "story+ads")
        self.cp = SimpleNamespace(roots=lambda: (self.engine, self.runtime), alive=lambda pid: False,
                                  parse_log=cpm.parse_log, release_hold=lambda ep: "")
        self.uploads: list[str] = []

    def tearDown(self):
        self._tmp.cleanup()

    def up(self, cp, path, name):
        self.uploads.append(path.name)
        return {"url": f"https://files.test/{name}", "expires_at": "2099-01-01T00:00:00Z"}

    def durations(self, path):
        return {"E01_final_9x16.mp4": 83.14, "E01_final_9x16_roan_ad.mp4": 93.14}.get(Path(path).name)

    def test_delivers_the_cut_with_ads_and_bills_the_story(self):
        def renderer(cp, job, ep, cut):
            return {"status": "APPLIED", "out": str(self.with_ads), "ad_seconds": 10.0, "placements": ["end", "mid"]}
        with mock.patch.object(rj, "_duration", self.durations):
            rj.deliver_tick(self.cp, uploader=self.up, repairer=False, ad_renderer=renderer)
        row = rj.load_job(self.runtime)["deliveries"]["E01"]
        self.assertEqual(self.uploads, ["E01_final_9x16_roan_ad.mp4"])
        self.assertEqual((row["seconds"], row["drama_seconds"], row["ad_seconds"]), (93.14, 83.14, 10.0))
        self.assertEqual(row["sha256"], hashlib.sha256(b"story+ads").hexdigest())
        self.assertIn("ROAN 交付 E01", (self.runtime / "series" / "STATUS.md").read_text(encoding="utf-8"))

    def test_row_carries_each_placements_seconds(self):
        def renderer(cp, job, ep, cut):  # AD-STATS-1: mid and end lengths next to the total
            return {"status": "APPLIED", "out": str(self.with_ads), "ad_seconds": 13.0, "placements": ["end", "mid"],
                    "mid": {"at": 49.08, "seconds": 8.0}, "end": {"seconds": 5.0}}
        with mock.patch.object(rj, "_duration", self.durations):
            rj.deliver_tick(self.cp, uploader=self.up, repairer=False, ad_renderer=renderer)
        row = rj.load_job(self.runtime)["deliveries"]["E01"]
        self.assertEqual((row["ad_mid_seconds"], row["ad_end_seconds"]), (8.0, 5.0))

    def test_failed_ad_render_delivers_the_story_with_zero_ad_seconds(self):
        def renderer(cp, job, ep, cut):
            return {"status": "FAILED", "error": "RuntimeError:AD_NO_HOST_PHOTO"}
        with mock.patch.object(rj, "_duration", self.durations):
            rj.deliver_tick(self.cp, uploader=self.up, repairer=False, ad_renderer=renderer)
        row = rj.load_job(self.runtime)["deliveries"]["E01"]
        self.assertEqual(self.uploads, ["E01_final_9x16.mp4"])
        self.assertEqual((row["seconds"], row["drama_seconds"], row["ad_seconds"]), (83.14, 83.14, 0.0))
        self.assertIn("广告段合成失败", (self.runtime / "series" / "STATUS.md").read_text(encoding="utf-8"))

    def test_episode_delivered_before_ads_keeps_its_shape(self):
        job = rj.load_job(self.runtime)
        job["deliveries"]["E01"] = {"url": "https://files.test/old", "sha256": "0" * 64,
                                    "expires_at": "2099-01-01T00:00:00Z"}
        rj.write_json(rj.job_path(self.runtime), job)
        calls = []
        rj.deliver_tick(self.cp, uploader=self.up, repairer=False,
                        ad_renderer=lambda *a: calls.append(a) or {"status": "FAILED"})
        self.assertEqual(calls, [])
        self.assertNotIn("ad_seconds", rj.load_job(self.runtime)["deliveries"]["E01"])

    def test_no_ad_entry_for_the_episode_no_ads(self):
        job = rj.load_job(self.runtime)
        job["ad"] = ad(segments_by_episode={"E02": {"room_code": "1"}})
        rj.write_json(rj.job_path(self.runtime), job)
        rj.deliver_tick(self.cp, uploader=self.up, repairer=False,
                        ad_renderer=lambda *a: self.fail("no ad for E01"))
        self.assertNotIn("drama_seconds", rj.load_job(self.runtime)["deliveries"]["E01"])


if __name__ == "__main__":
    unittest.main()
