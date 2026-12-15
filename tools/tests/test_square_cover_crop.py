"""SQUARE_COVER_CROP_V1 (2026-12-15): HopsAPI answered 9:16 requests at the 2048x2048 tier with true squares.

A square answer to a non-square request is recorded (IMAGE_ASPECT_SQUARE_RETURNED).  Keyframes, start frames and
location stills are cover-cropped to the requested ratio around the detected faces (else the centre) so a square
never reaches H3; identity / prop cards keep the square.  No network, no detector download: faces are patched.
"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for _path in (str(ROOT), str(ROOT / "tools"), str(ROOT / "lines" / "nalu" / "runtime" / "tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tools import hopsapi_image_client as images  # noqa: E402
from tools import harvest_giggle_image_batch as harvester  # noqa: E402

try:
    from PIL import Image
    HAVE_PIL = True
except ImportError:  # pragma: no cover
    HAVE_PIL = False


def square_png(path: Path, size: int = 512) -> Path:
    Image.new("RGB", (size, size), (120, 90, 60)).save(path, format="PNG")
    return path


@unittest.skipUnless(HAVE_PIL, "Pillow")
class NormaliseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_square_keyframe_is_cover_cropped_to_true_9_16_around_the_face(self):
        path = square_png(self.dir / "kf.png")
        with patch.object(images, "_detect_faces", return_value=[(40, 100, 60, 60)]):  # face near the left edge
            note = images.normalise_portrait_9_16(path, square_cover=True)
        self.assertEqual(note["finding"], images.SQUARE_RETURNED)
        self.assertEqual(note["status"], "CROPPED")
        self.assertEqual(note["method"], "SUBJECT_COVER_CROP")
        with Image.open(path) as image:
            width, height = image.size
        self.assertEqual(height, 512)
        self.assertAlmostEqual(width / height, 9 / 16, delta=0.01)
        left, _, right, _ = note["crop_box"]
        self.assertEqual(left, 0)  # clamped: the face (x 40..100) stays in frame
        self.assertGreaterEqual(right, 100)

    def test_no_face_falls_back_to_the_centre(self):
        path = square_png(self.dir / "kf.png")
        with patch.object(images, "_detect_faces", return_value=[]):
            note = images.normalise_portrait_9_16(path, square_cover=True)
        self.assertEqual(note["method"], "CENTRE_COVER_CROP")
        left, _, right, _ = note["crop_box"]
        self.assertLessEqual(abs((left + right) / 2 - 256), 1)

    def test_square_card_is_recorded_but_kept_square(self):
        path = square_png(self.dir / "card.png")
        note = images.normalise_portrait_9_16(path)
        self.assertEqual(note["finding"], images.SQUARE_RETURNED)
        self.assertNotEqual(note["status"], "CROPPED")
        with Image.open(path) as image:
            self.assertEqual(image.size, (512, 512))

    def test_square_landscape_still_becomes_16_9(self):
        path = square_png(self.dir / "still.png")
        with patch.object(images, "_detect_faces", return_value=[]):
            note = images.normalise_to_aspect(path, "16:9", square_cover=True)
        self.assertEqual(note["finding"], images.SQUARE_RETURNED)
        with Image.open(path) as image:
            self.assertAlmostEqual(image.size[0] / image.size[1], 16 / 9, delta=0.01)

    def test_a_2_3_answer_keeps_the_old_side_crop(self):
        path = self.dir / "kf.png"
        Image.new("RGB", (512, 768), (1, 2, 3)).save(path, format="PNG")
        note = images.normalise_portrait_9_16(path, square_cover=True)
        self.assertNotIn("finding", note)
        self.assertEqual(note["method"], "CENTRE_CROP_SIDES")


@unittest.skipUnless(HAVE_PIL, "Pillow")
class StartFrameTests(unittest.TestCase):
    def test_square_start_frame_never_reaches_h3_square(self):
        buffer = io.BytesIO()
        Image.new("RGB", (640, 640), (9, 9, 9)).save(buffer, format="PNG")
        with patch.object(images, "_detect_faces", return_value=[(500, 50, 100, 100)]):
            data, note = images.aspect_bytes(buffer.getvalue(), "9:16")
        self.assertEqual(note["finding"], images.SQUARE_RETURNED)
        self.assertEqual(note["status"], "CROPPED")
        with Image.open(io.BytesIO(data)) as image:
            self.assertAlmostEqual(image.size[0] / image.size[1], 9 / 16, delta=0.01)
        left, _, right, _ = note["crop_box"]
        self.assertEqual(right, 640)  # clamped to keep the right-hand face
        self.assertLessEqual(left, 500)


class HarvestRoutingTests(unittest.TestCase):
    def test_cards_keep_square_and_frames_are_covered(self):
        for key in ("CHAR-JO__FRONT_NEUTRAL_HEADSHOT", "PROP-COAT", "LOC-PIER", "SET-HALL", "E01_CHAR-JO"):
            self.assertFalse(harvester.square_cover({"task_key": key}), key)
        for key in ("E09-S02-04-KEYFRAME-V1", "E01-VU-003-START-FRAME", "scene_location_still__PIER"):
            self.assertTrue(harvester.square_cover({"task_key": key}), key)

    def test_subject_box_union_of_faces(self):
        box, method = images.subject_cover_box(1000, 1000, "9:16", [(300, 100, 50, 50), (600, 120, 50, 50)])
        self.assertEqual(method, "SUBJECT_COVER_CROP")
        left, _, right, _ = box
        self.assertLessEqual(left, 300)
        self.assertGreaterEqual(right, 650)


if __name__ == "__main__":
    unittest.main()
