"""SQUARE_UNSTRETCH_V1 (ROAN E01 S3 on 10.1.101.2, 2026-12-15).

Some square answers to a 9:16 request are the whole 9:16 picture scaled sideways to a square (6 of 18 plates: faces
wider than tall).  Such an answer is scaled back, cards and frames alike; a true square keeps the crop / card rules.
No network; the pictures are synthetic isotropic textures and faces are patched.
"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for _path in (str(ROOT), str(ROOT / "tools"), str(ROOT / "lines" / "nalu" / "runtime" / "tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tools import hopsapi_image_client as images  # noqa: E402

try:
    import numpy as np
    from PIL import Image
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


def texture(width: int, height: int) -> "Image.Image":
    """An isotropic picture-like texture (amplitude falls with frequency, soft cutoff, as a generated photo)."""
    rng = np.random.default_rng(7)
    noise = np.fft.fft2(rng.normal(size=(height, width)))
    fy, fx = np.meshgrid(np.fft.fftfreq(height), np.fft.fftfreq(width), indexing="ij")
    radius = np.hypot(fx, fy)
    noise *= np.exp(-(radius / 0.12) ** 2) / (radius + 0.01)
    values = np.real(np.fft.ifft2(noise))
    values = (values - values.min()) / (values.max() - values.min()) * 255
    return Image.fromarray(values.astype("uint8")).convert("RGB")


def no_faces():
    return patch.object(images, "_detect_faces", return_value=[])


@unittest.skipUnless(HAVE, "numpy + Pillow")
class UnstretchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.true_square = texture(1024, 1024)
        cls.portrait_stretched = texture(576, 1024).resize((1024, 1024), Image.LANCZOS)
        cls.landscape_stretched = texture(1024, 576).resize((1024, 1024), Image.LANCZOS)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def save(self, image, name="x.png"):
        path = self.dir / name
        image.save(path)
        return path

    def test_stretched_frame_is_scaled_back_whole_not_cropped(self):
        path = self.save(self.portrait_stretched)
        with no_faces():
            note = images.normalise_portrait_9_16(path, square_cover=True)
        self.assertEqual(note["status"], "UNSTRETCHED")
        self.assertNotIn("crop_box", note)
        with Image.open(path) as image:
            self.assertEqual(image.size, (576, 1024))

    def test_stretched_card_is_scaled_back_too(self):
        path = self.save(self.portrait_stretched)
        with no_faces():
            self.assertEqual(images.normalise_portrait_9_16(path)["status"], "UNSTRETCHED")

    def test_true_square_keeps_the_crop_and_the_card(self):
        path = self.save(self.true_square)
        with no_faces():
            self.assertNotIn(images.normalise_portrait_9_16(path)["status"], ("UNSTRETCHED", "CROPPED"))
            self.assertEqual(images.unstretch_square_file(path)["status"], "UNCHANGED")
            self.assertEqual(images.normalise_portrait_9_16(path, square_cover=True)["status"], "CROPPED")

    def test_landscape_is_scaled_back_vertically(self):
        path = self.save(self.landscape_stretched)
        with no_faces():
            self.assertEqual(images.normalise_to_aspect(path, "16:9", square_cover=True)["status"], "UNSTRETCHED")
        with Image.open(path) as image:
            self.assertEqual(image.size, (1024, 576))

    def test_start_frame_at_send_time(self):
        buffer = io.BytesIO()
        self.portrait_stretched.save(buffer, format="PNG")
        with no_faces():
            data, note = images.aspect_bytes(buffer.getvalue(), "9:16")
        self.assertEqual(note["status"], "UNSTRETCHED")
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.size, (576, 1024))

    def test_faces_veto_and_decide(self):
        with patch.object(images, "stretch_spectrum_margin", return_value=0.1):
            self.assertFalse(images.stretched_square(None, "9:16", [(0, 0, 70, 100)])[0])  # normal upright face
            self.assertTrue(images.stretched_square(None, "9:16", [(0, 0, 130, 100)])[0])
        with patch.object(images, "stretch_spectrum_margin", return_value=-0.3):
            self.assertFalse(images.stretched_square(None, "9:16", [(0, 0, 130, 100)])[0])  # a lying person
        with patch.object(images, "stretch_spectrum_margin", return_value=None):
            self.assertTrue(images.stretched_square(None, "9:16", [(0, 0, 130, 100)])[0])
            self.assertFalse(images.stretched_square(None, "9:16", [])[0])
            self.assertTrue(images.stretched_square(None, "16:9", [(0, 0, 40, 100)])[0])
            self.assertFalse(images.stretched_square(None, "16:9", [(0, 0, 70, 100)])[0])

    def test_landed_unlocked_cards_are_repaired_once(self):
        import nalu_pipeline as pipeline
        plates = self.dir / "plates"
        plates.mkdir()
        for name in ("E01_CHAR-JO_tsk_abcdefgh1.png", "E01_CHAR-OLD_tsk_abcdefgh2.png"):
            self.portrait_stretched.save(plates / name)
        ctx = SimpleNamespace(episode="E01", say=lambda *_: None,
                              p=SimpleNamespace(identity_harvest_dir=plates, identity=self.dir))
        with no_faces(), patch.object(pipeline, "_image_client", return_value=images):
            first = pipeline.s3_unstretch_landed_cards(ctx, {"CHAR-OLD": {}})
            second = pipeline.s3_unstretch_landed_cards(ctx, {"CHAR-OLD": {}})
        self.assertEqual([row.get("plate") for row in first], ["E01_CHAR-JO_tsk_abcdefgh1.png"])
        self.assertEqual(second, [])
        with Image.open(plates / "E01_CHAR-OLD_tsk_abcdefgh2.png") as image:
            self.assertEqual(image.size, (1024, 1024))  # a LOCKED card is never touched


class CardQuestionTests(unittest.TestCase):
    def test_a_card_is_not_judged_on_shape_or_scene_light(self):
        import vlm_review_protocol as protocol
        questions = protocol.QUESTIONNAIRES["identity"]
        self.assertIn("pixel shape", questions["framing_and_aspect_ratio_correct"]["question"])
        self.assertIn("never expected on a card",
                      questions["palette_and_lighting_match_visual_culture"]["question"])


if __name__ == "__main__":
    unittest.main()
