"""WORN_CLOTHES_REFERENCE_V1 (0430 E01, 2026-12-16): the sheet showed the raincoat she had taken off, and H3 put its long
sleeves on her; such a unit gets a face-and-hair crop instead.  Offline."""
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


class FaceHairCrop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.kf, self.sheet, self.head, self.room = (
            self.dir / n for n in ("S1-keyframe-v1.png", "sheet.png", "head.png", "room.png"))
        for path in (self.kf, self.sheet, self.head, self.room):
            cv2.imwrite(str(path), np.full((1000, 600, 3), 90, np.uint8))

    def pictures(self, *, worn=None, scale="CLOSE_UP", chunk=False, face=(200, 300, 200, 200)) -> list[Path]:
        ed = {"scene_location_lock": {}, "shots": [{"shot_id": "S1", "scene_id": "SC", "prompt_spec": {
            "camera_plan": {"shot_scale": scale}, "space": {"location": "ROOM"}, "dialogue": "",
            "wardrobe_state_overrides": worn or {}, "cast": [{"character": "Ann", "character_id": "CHAR-A"}]}}]}
        unit = {"unit_id": "U", "editorial_shot_ids": ["S1"]}
        if chunk:
            unit["scene_chunk"] = {"shot_ids": ["S1"]}
        plan = {"units": [unit]}
        anchor = {"units": [{"unit_id": "U", "reference_image_paths": [str(self.kf)]}]}
        with mock.patch.object(bnp, "_h3_reference_plate", return_value=self.sheet), \
                mock.patch.object(bnp, "_locked_identity_plate", return_value=self.head), \
                mock.patch.object(bnp, "_locked_scene_plate", return_value=self.room), \
                mock.patch.object(bnp._np, "RUNTIME_ROOT", str(self.dir / "rt")), \
                mock.patch.object(identity_sheen, "largest_face_box", return_value=face):
            bnp.append_h3_identity_plates(anchor, plan, ed, episode="E01")
            if not chunk:
                bnp.append_h3_scene_location_references(anchor, plan, ed, episode="E01")
        return [Path(p) for p in anchor["units"][0]["reference_image_paths"]]

    def test_clothes_taken_off_are_not_in_any_picture(self):
        opening, face, room = self.pictures(worn={"CHAR-A": "cream shirt; the raincoat is off"})
        self.assertEqual((opening, room), (self.kf, self.room))
        self.assertIn("head__FACE_HAIR_CROP", face.name)
        self.assertEqual(cv2.imread(str(face)).shape[:2], (310, 328))  # ends just under the chin: no clothes

    def test_every_other_unit_keeps_its_sheet_and_the_whole_room(self):
        self.assertEqual(self.pictures(), [self.kf, self.sheet, self.room])  # a close-up is no reason any more
        self.assertEqual(self.pictures(worn={"CHAR-B": "wet"}), [self.kf, self.sheet, self.room])
        self.assertEqual(self.pictures(worn={"CHAR-A": "wet"}, chunk=True)[1], self.sheet)

    def test_no_face_found_keeps_the_sheet(self):
        self.assertEqual(self.pictures(worn={"CHAR-A": "wet"}, face=None)[1], self.sheet)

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
