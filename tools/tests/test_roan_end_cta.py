"""ROAN SD-END-CTA-1 (roan_ad.py + qr_code.py): the end ad's 「进直播间 领 $3 购物额度」 / "Watch live, claim $3"
button, the room number + roan.life/<room>, and a QR code of
``https://roan.life/<room>?src=drama&quote_id=<q>&ep=<NN>&placement=end`` (no quote_id -> left out) that decodes back
from the rendered frame and from the encoded video, laid out below the host's face in both orientations."""
from __future__ import annotations

import os
import random
import shutil
import string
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

import qr_code  # noqa: E402
import roan_ad as ra  # noqa: E402
import roan_job as rj  # noqa: E402

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
try:
    import cv2  # noqa: F401
    import numpy as np  # noqa: F401
    HAVE_CV2 = hasattr(cv2, "QRCodeDetector")
except ImportError:
    HAVE_CV2 = False
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
URL = "https://roan.life/1092?src=drama&quote_id=q_test123&ep=03&placement=end"


def _decode(img) -> str:
    import cv2
    import numpy as np
    arr = np.array(img.convert("RGB"))[:, :, ::-1] if hasattr(img, "convert") else img
    arr = np.ascontiguousarray(arr)
    for make in (cv2.QRCodeDetector, getattr(cv2, "QRCodeDetectorAruco", None)):  # the classic one misses ~3 %
        text = make().detectAndDecode(arr)[0] if make else ""
        if text:
            return text
    return ""


def _photo(path: Path) -> Path:
    from PIL import Image
    Image.new("RGB", (600, 800), (200, 180, 170)).save(path)
    return path


class LinkTest(unittest.TestCase):
    def test_url_format_and_quote_id_fallback(self):
        self.assertEqual(ra.cta_url("1092", "q_test123", 3), URL)
        self.assertEqual(ra.cta_url("1092", None, 3), "https://roan.life/1092?src=drama&ep=03&placement=end")
        self.assertEqual(ra.cta_url("1092", "", 12), "https://roan.life/1092?src=drama&ep=12&placement=end")
        self.assertEqual(ra.cta_url("1092", "q_1", 120).split("&ep=")[1], "120&placement=end")

    def test_values_are_percent_encoded(self):
        self.assertEqual(ra.cta_url("ab_1", "dq:2e3d.01-x", 1),
                         "https://roan.life/ab_1?src=drama&quote_id=dq%3A2e3d.01-x&ep=01&placement=end")
        self.assertIn("quote_id=a%26b%3Dc%20d", ra.cta_url("1", "a&b=c d", 1))

    def test_quote_id_from_the_order(self):
        self.assertEqual(ra.quote_id({"quote_id": "quo_test_roan_001"}), "quo_test_roan_001")
        for bad in (None, "", "abc", "x" * 81, "q id", "q/1"):
            self.assertIsNone(ra.quote_id({"quote_id": bad}), bad)
        self.assertEqual(rj.order_extras({"quote_id": "dq_sandbox_49659047"})["quote_id"], "dq_sandbox_49659047")
        self.assertNotIn("quote_id", rj.order_extras({"quote_id": "bad id!"}))
        self.assertNotIn("quote_id", rj.order_extras({}))

    def test_copy_has_the_button_and_link_and_no_learn_more(self):
        zh = ra.copy_for("zh", "end", 3, False, "T", "Ella", "1092", "")
        en = ra.copy_for("en", "end", 3, True, "T", "Ella", "1092", "")
        self.assertEqual((zh["cta"], zh["link"]), ("进直播间 领 $3 购物额度", "roan.life/1092"))
        self.assertEqual((en["cta"], en["link"]), ("Watch live, claim $3", "roan.life/1092"))
        self.assertNotIn("cta", ra.copy_for("zh", "mid", 3, False, "T", "Ella", "1092", ""))
        for texts in (zh, en):
            blob = " ".join(texts.values())
            self.assertNotIn("了解更多", blob)
            self.assertNotIn("learn more", blob.lower())

    def test_voice_take_key_ignores_the_cta(self):
        """A card change never re-buys an SD-AD-4 take: the take key is the pre-CTA spec hash."""
        job = {"title": "T", "language": "en", "episodes": 3, "quote_id": "q_test123"}
        seg = {"placements": ["end", "mid"], "room_code": "1092"}
        old = ra.spec_hash(seg, {"title": "T", "last": False, "language": "en", "n": 1})
        self.assertEqual(ra.voice_key(job, "E01", seg), old)
        self.assertNotEqual(ra._spec(job, "E01", seg)[0], old)
        self.assertNotEqual(ra._spec({**job, "quote_id": "q_other1"}, "E01", seg)[0], ra._spec(job, "E01", seg)[0])


@unittest.skipUnless(HAVE_PIL and HAVE_CV2, "Pillow / OpenCV not installed")
class QrTest(unittest.TestCase):
    def test_encoder_reads_back_across_versions(self):
        rnd = random.Random(7)
        for n in (8, 20, 40, 62, 72, 84, 106, 122, 152, 180, 213):
            text = "https://roan.life/" + "".join(rnd.choice(string.ascii_letters + "_-.") for _ in range(n - 18))
            self.assertEqual(_decode(qr_code.image(text, 640)), text, n)

    def test_longest_link_fits(self):
        url = ra.cta_url("A" * 20, "q" * 80, 120)
        self.assertLessEqual(qr_code.choose_version(len(url), "M"), 10)
        self.assertEqual(_decode(qr_code.image(url, 640)), url)

    def test_quiet_zone_and_whole_pixel_modules(self):
        img = qr_code.image(URL, 230)
        mods = len(qr_code.matrix(URL))
        px = 230 // (mods + 8)
        self.assertGreaterEqual(px, 4)
        off = (230 - px * (mods + 8)) // 2
        border = [img.getpixel((x, y)) for x in range(230) for y in range(off + 4 * px)]
        self.assertEqual(set(border), {255})


@unittest.skipUnless(HAVE_PIL and HAVE_CV2, "Pillow / OpenCV not installed")
class CardTest(unittest.TestCase):
    def test_both_orientations_decode_and_keep_the_face_clear(self):
        with tempfile.TemporaryDirectory() as d:
            photo, sku = _photo(Path(d) / "h.png"), _photo(Path(d) / "s.png")
            for lang in ("zh", "en"):
                for size in ((720, 1280), (768, 1344), (1280, 720)):
                    for product in ("", "宠物益生菌"):
                        texts = ra.copy_for(lang, "end", 3, False, "T", "Ella", "1092", product)
                        card = ra.render_card(texts, photo, sku if product else None, *size, kind="end",
                                              language=lang, progress=0.96, qr_url=URL)
                        qr = card["qr"]
                        self.assertEqual(_decode(card["still"]), URL, (lang, size, product))
                        self.assertGreaterEqual(qr["width_ratio"], 0.22)
                        self.assertEqual(qr["ecl"], "M")
                        w, h = size
                        x0, y0, x1, y1 = qr["box"]
                        self.assertTrue(x1 <= w and y1 <= h)
                        if w > h:   # the host photo / video is the left column
                            self.assertGreaterEqual(x0, card["box"][2])
                        else:       # below the headline / subtitle slot
                            self.assertGreaterEqual(y0, int(h * 0.6))
                        drawn = {line["what"]: line for line in card["lines"]}
                        self.assertEqual(drawn["cta"]["drawn"], texts["cta"])            # "$3" kept, no tofu
                        self.assertEqual(drawn["cta"]["font"], "NotoSansSC-Black-GB2312.ttf")
                        self.assertEqual((drawn["room"]["drawn"], drawn["link"]["drawn"]), ("1092", "roan.life/1092"))
                        self.assertNotIn("foot", drawn)
                        self.assertEqual("sku_name" in drawn, bool(product))

    def test_no_url_no_code(self):
        with tempfile.TemporaryDirectory() as d:
            texts = ra.copy_for("zh", "end", 3, False, "T", "Ella", "1092", "")
            card = ra.render_card(texts, _photo(Path(d) / "h.png"), None, 720, 1280, kind="end", language="zh",
                                  progress=0.96)
            self.assertIsNone(card["qr"])
            self.assertEqual(_decode(card["still"]), "")
            self.assertIn("cta", {line["what"] for line in card["lines"]})


@unittest.skipUnless(HAVE_PIL and HAVE_CV2 and HAVE_FFMPEG, "Pillow / OpenCV / ffmpeg not installed")
class RenderTest(unittest.TestCase):
    """A synthetic 17 s episode: the end ad's QR reads back from the delivered video, with and without quote_id."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self.engine, self.runtime, self.work = d / "engine", d / "runtime", d / "work"
        self.engine.mkdir()
        self.cut = d / "story.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=720x1280:r=24:d=14",
                        "-f", "lavfi", "-i", "color=c=0x0e0c0a:s=720x1280:r=24:d=3", "-f", "lavfi", "-i",
                        "sine=f=440:r=48000:d=17", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map",
                        "[v]", "-map", "2:a", "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-shortest", str(self.cut)], check=True, capture_output=True)
        photo = _photo(d / "host.png")
        self.job = {"job_id": "job_abcdefabcdef", "title": "T", "language": "zh", "episodes": 5,
                    "quote_id": "q_test123", "cast_files": [{"order": 1, "file": str(photo), "is_host": True}],
                    "ad": {"placements": ["end"], "host_name": "Ella",
                           "segments_by_episode": {"E03": {"room_code": "1092", "sku": None}}}}
        self.cp = SimpleNamespace(roots=lambda: (self.engine, self.runtime))

    def tearDown(self):
        self._tmp.cleanup()

    def _frame(self, video: Path, at: float):
        import cv2
        png = Path(self._tmp.name) / "frame.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video), "-frames:v", "1",
                        str(png)], check=True, capture_output=True)
        return cv2.imread(str(png))

    def test_qr_reads_back_from_the_delivered_video(self):
        with mock.patch.dict(os.environ, {"NALU_WORK_ROOT": str(self.work)}):
            rec = ra.render(self.cp, self.job, "E03", self.cut)
            self.assertEqual(rec["status"], "APPLIED", rec.get("error"))
            self.assertEqual((rec["cta"]["url"], rec["cta"]["decoded"]), (URL, URL))
            self.assertEqual(rec["cta"]["text"], "进直播间 领 $3 购物额度")
            self.assertEqual(_decode(self._frame(Path(rec["out"]), rec["drama_seconds"] + 2.5)), URL)
            self.job.pop("quote_id")
            rec2 = ra.render(self.cp, self.job, "E03", self.cut)   # a new spec: re-rendered, not the cached one
            self.assertFalse(rec2.get("cached"))
            bare = "https://roan.life/1092?src=drama&ep=03&placement=end"
            self.assertEqual((rec2["cta"]["url"], rec2["cta"]["decoded"], rec2["cta"]["quote_id"]), (bare, bare, None))


if __name__ == "__main__":
    unittest.main()
