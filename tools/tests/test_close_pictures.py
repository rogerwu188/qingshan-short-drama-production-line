"""CLOSE_PICTURES_V1 (0430 E01, 2026-12-16): the full-body sheet and the empty room pulled one-person close-ups out to
full-body shots; such a unit gets its keyframe, a face-and-hair crop and the room at head height.  Offline."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "lines" / "nalu" / "runtime" / "tools"), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_nalu_preproduction as bnp  # noqa: E402
import identity_sheen  # noqa: E402
import submit_giggle_video_manifest_v2 as submit  # noqa: E402


class ClosePictures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.kf, self.sheet, self.head, self.room = (
            self.dir / n for n in ("S1-keyframe-v1.png", "sheet.png", "head.png", "room.png"))
        for path in (self.kf, self.sheet, self.head, self.room):
            cv2.imwrite(str(path), np.full((1000, 600, 3), 90, np.uint8))

    def pictures(self, *, scale="CLOSE_UP", cast=("CHAR-A",), derived=False, face=(200, 300, 200, 200)) -> list[Path]:
        marker = self.kf.with_suffix(".derived.json")
        marker.write_text("{}") if derived else marker.unlink(missing_ok=True)
        ed = {"scene_location_lock": {}, "shots": [{"shot_id": "S1", "scene_id": "SC", "prompt_spec": {
            "camera_plan": {"shot_scale": scale}, "space": {"location": "ROOM"}, "dialogue": "",
            "cast": [{"character": c, "character_id": c} for c in cast]}}]}
        plan = {"units": [{"unit_id": "U", "editorial_shot_ids": ["S1"]}]}
        anchor = {"units": [{"unit_id": "U", "reference_image_paths": [str(self.kf)]}]}
        with mock.patch.object(bnp, "_h3_reference_plate", return_value=self.sheet), \
                mock.patch.object(bnp, "_locked_identity_plate", return_value=self.head), \
                mock.patch.object(bnp, "_locked_scene_plate", return_value=self.room), \
                mock.patch.object(bnp, "_close_pictures_dir", return_value=self.dir / "out"), \
                mock.patch.object(identity_sheen, "largest_face_box", return_value=face):
            bnp.append_h3_identity_plates(anchor, plan, ed, episode="E01")
            bnp.append_h3_scene_location_references(anchor, plan, ed, episode="E01")
        return [Path(p) for p in anchor["units"][0]["reference_image_paths"]]

    def test_a_one_person_close_up_gets_close_pictures(self):
        opening, face, room = self.pictures()
        self.assertEqual(opening, self.kf)
        self.assertIn("head__FACE_HAIR_CROP", face.name)
        self.assertEqual(cv2.imread(str(face)).shape[:2], (310, 328))  # ends just under the chin: no clothes
        self.assertIn("room__HEAD_HEIGHT_CROP", room.name)
        self.assertEqual(cv2.imread(str(room)).shape[:2], (380, 372))

    def test_every_other_unit_is_unchanged(self):
        wide = [self.kf, self.sheet, self.room]
        self.assertEqual(self.pictures(scale="MEDIUM"), wide)
        self.assertEqual(self.pictures(cast=("CHAR-A", "CHAR-B")), wide)
        self.assertEqual(self.pictures(derived=True), wide)

    def test_no_face_found_keeps_the_sheet(self):
        self.assertEqual(self.pictures(face=None)[1], self.sheet)

    def test_the_crop_locks_the_face_and_not_the_clothes(self):
        task = {"episode": "E01", "model": "MiniMax-H3", "reference_images": ["/x/a.png", "/x/h__FACE_HAIR_CROP_1.png"]}
        with mock.patch("tools.original_identity_authority.episode_pixel_crop_transport_paths", return_value=set()):
            self.assertEqual(submit._face_crop_references(task), ["/x/h__FACE_HAIR_CROP_1.png"])

    def test_clothes_come_from_the_opening_picture_that_shows_her(self):
        import h3_provider_prompt_renderer as v1
        unit = {"start_frame_semantic_contract": {"required_visible_characters": ["the lead"]}}
        refs = [{"path": "kf.png"}, {"path": "crop.png", "entity_id": "CHAR-LEAD"}]
        self.assertEqual(v1.face_crop_wardrobe_source(unit, refs, 2, "CHAR-LEAD", "Lead", {"crop.png"}), "@Image1")
        unit = {"start_frame_semantic_contract": {"required_visible_characters": ["the farmer"]}}
        self.assertEqual(v1.face_crop_wardrobe_source(unit, refs, 2, "CHAR-LEAD", "Lead", {"crop.png"}), "")


if __name__ == "__main__":
    unittest.main()
