"""Landscape 16:9 support, P0: the frame aspect is fixed per SERIES and recorded per episode (owner 2026-12-02:
「做横屏支持，当然默认还是竖屏」).

Portrait stays the default and a portrait episode's lock keeps its historical bytes (no ``aspect_ratio`` field).
A landscape series records ``aspect_ratio: 16:9`` in each episode lock at the first S2 build; a later qingshan.json
that names another aspect fails closed (VIDEO_ASPECT_SERIES_LOCKED).
"""
from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_nalu_h3_video_model import (  # noqa: E402
    H3_ID, SD2_ID, capture_request_payload, nalu_manifest, nalu_roots, write_editorial, write_lock,
)


def h3_config(**generation):
    return {"generation": {"video_model": H3_ID, **generation}}


class SeriesAspectLockTests(unittest.TestCase):
    def test_default_is_portrait_and_lock_bytes_have_no_aspect_field(self):
        with nalu_roots(qingshan=h3_config()) as (tmp, runtime, work, vm, bnp):
            self.assertIsNone(vm.configured_aspect_ratio())
            contract = bnp.select_video_model("E01")
            self.assertEqual(contract["aspect_ratio"], "9:16")
            self.assertIsNone(contract["native_raster"])  # 480p portrait: unchanged rule
            lock = json.loads(vm.record_path("E01").read_text())
            self.assertNotIn("aspect_ratio", lock)
            self.assertEqual(set(lock), {"episode", "video_model", "resolution", "chosen_at"})
            self.assertEqual(vm.episode_aspect_ratio("E01"), "9:16")

    def test_landscape_series_records_16x9_and_native_raster(self):
        with nalu_roots(qingshan=h3_config(aspect_ratio="16:9")) as (tmp, runtime, work, vm, bnp):
            contract = bnp.select_video_model("E01")
            self.assertEqual((contract["aspect_ratio"], contract["native_raster"]), ("16:9", "1344x768"))
            self.assertEqual(json.loads(vm.record_path("E01").read_text())["aspect_ratio"], "16:9")
            contract = bnp.select_video_model("E01")  # an S2 rebuild keeps it
            self.assertEqual(contract["aspect_ratio"], "16:9")
            # the next episode follows the series even when the key is removed from the config
            (runtime / "qingshan.json").write_text(json.dumps(h3_config()), encoding="utf-8")
            self.assertEqual(vm.episode_aspect_ratio("E02"), "16:9")

    def test_768p_landscape_raster(self):
        with nalu_roots(qingshan=h3_config(aspect_ratio="16x9", h3_resolution="768p")) as (tmp, runtime, work, vm,
                                                                                            bnp):
            contract = bnp.select_video_model("E01")
            self.assertEqual((contract["resolution"], contract["native_raster"]), ("768p", "1344x768"))

    def test_conflicting_config_for_next_episode_fails_closed(self):
        with nalu_roots(qingshan=h3_config()) as (tmp, runtime, work, vm, bnp):
            bnp.select_video_model("E01")  # a portrait series
            (runtime / "qingshan.json").write_text(json.dumps(h3_config(aspect_ratio="16:9")), encoding="utf-8")
            with self.assertRaises(vm.VideoModelSelectionError) as caught:
                vm.episode_aspect_ratio("E02")
            self.assertEqual(caught.exception.code, "VIDEO_ASPECT_SERIES_LOCKED")
            self.assertIn("new series runtime", str(caught.exception))
            with self.assertRaises(SystemExit) as stopped:
                bnp.select_video_model("E02")
            self.assertIn("VIDEO_ASPECT_SERIES_LOCKED", str(stopped.exception))
            self.assertFalse(vm.record_path("E02").exists(), "no lock is written for a refused episode")
            self.assertEqual(vm.episode_aspect_ratio("E01"), "9:16")  # the started episode is untouched

    def test_legacy_lock_and_manifest_are_portrait(self):
        with nalu_roots(qingshan=h3_config(aspect_ratio="16:9")) as (tmp, runtime, work, vm, bnp):
            write_lock(runtime, "E05", H3_ID)
            self.assertEqual(vm.episode_aspect_ratio("E05"), "9:16")
            write_editorial(work, "E06", H3_ID)
            self.assertEqual(vm.recorded_aspect_ratio("E06"), "9:16")
            # a series with portrait episodes refuses a 16:9 config for a new episode
            with self.assertRaises(vm.VideoModelSelectionError):
                vm.episode_aspect_ratio("E07")

    def test_records_conflict_and_invalid_values(self):
        with nalu_roots(qingshan=h3_config(aspect_ratio="4:3")) as (tmp, runtime, work, vm, bnp):
            with self.assertRaises(vm.VideoModelSelectionError) as caught:
                vm.configured_aspect_ratio()
            self.assertEqual(caught.exception.code, "VIDEO_ASPECT_CONFIG_INVALID")
        with nalu_roots(qingshan=h3_config()) as (tmp, runtime, work, vm, bnp):
            lock = runtime / "preproduction" / "E09" / "video_model.json"
            lock.parent.mkdir(parents=True)
            lock.write_text(json.dumps({"episode": "E09", "video_model": H3_ID, "aspect_ratio": "16:9"}))
            path = write_editorial(work, "E09", H3_ID)
            doc = json.loads(path.read_text())
            doc["model_contract"]["aspect_ratio"] = "9:16"
            path.write_text(json.dumps(doc))
            with self.assertRaises(vm.VideoModelSelectionError) as caught:
                vm.episode_aspect_ratio("E09")
            self.assertEqual(caught.exception.code, "VIDEO_ASPECT_RECORDS_CONFLICT")

    def test_sd2_cannot_be_landscape(self):
        with nalu_roots(qingshan={"generation": {"video_model": SD2_ID, "aspect_ratio": "16:9"}}) as (
                tmp, runtime, work, vm, bnp):
            with self.assertRaises(SystemExit) as stopped:
                bnp.select_video_model("E01")
            self.assertIn("VIDEO_ASPECT_MODEL_UNSUPPORTED", str(stopped.exception))

    def test_unreadable_sibling_lock_does_not_stop_a_new_episode(self):
        with nalu_roots(qingshan=h3_config()) as (tmp, runtime, work, vm, bnp):
            bad = runtime / "preproduction" / "E03" / "video_model.json"
            bad.parent.mkdir(parents=True)
            bad.write_text("{not json")
            self.assertEqual(vm.episode_aspect_ratio("E04"), "9:16")

    def test_submit_refuses_task_aspect_other_than_episode(self):
        with nalu_roots(qingshan=h3_config(aspect_ratio="16:9")) as (tmp, runtime, work, vm, bnp):
            contract = bnp.select_video_model("E01")
            manifest = nalu_manifest("E01", H3_ID, h3_resolution=contract["resolution"])
            from tools import submit_giggle_video_manifest_v2 as video
            with self.assertRaises(vm.VideoModelSelectionError) as caught:
                video.require_episode_video_model(manifest, tmp / "m.json")  # rows say 9:16
            self.assertEqual(caught.exception.code, "VIDEO_ASPECT_MISMATCH")
            for task in manifest["tasks"]:
                task["aspect_ratio"] = "16:9"
            video.require_episode_video_model(manifest, tmp / "m.json")
            prompt = tmp / "E01-VU-001.txt"
            prompt.write_text("subject_definitions:\n@Image1: h3\n", encoding="utf-8")
            task = {**manifest["tasks"][0], "prompt_file": str(prompt)}
            self.assertEqual(capture_request_payload(video, task, tmp)["aspect_ratio"], "16:9")


class LandscapeCropTests(unittest.TestCase):
    @staticmethod
    def _png(size):
        from PIL import Image
        out = io.BytesIO()
        Image.new("RGB", size, (90, 90, 90)).save(out, format="PNG")
        return out.getvalue()

    def test_aspect_bytes_landscape(self):
        from tools import hopsapi_image_client as hic
        data, note = hic.aspect_bytes(self._png((1752, 897)), "16:9")  # probe 2026-12-02 (quality low)
        self.assertEqual((note["status"], note["method"]), ("CROPPED", "CENTRE_CROP_SIDES"))
        self.assertEqual(note["size"], [1594, 897])
        data, note = hic.aspect_bytes(self._png((1536, 1024)), "16:9")  # a 3:2 answer
        self.assertEqual((note["method"], note["size"]), ("UPPER_BIASED_CROP_TOP_BOTTOM", [1536, 864]))
        self.assertEqual(note["crop_box"][1], 40)  # a quarter of the 160 excess rows from the top
        same, note = hic.aspect_bytes(self._png((1280, 720)), "16:9")
        self.assertEqual(note["status"], "UNCHANGED")
        _, note = hic.aspect_bytes(self._png((768, 1344)), "16:9")
        self.assertEqual(note["status"], "CROPPED")  # portrait into 16:9: top/bottom crop (never sideways)

    def test_portrait_wrappers_unchanged(self):
        from tools import hopsapi_image_client as hic
        for size in ((1024, 1536), (864, 1536), (1536, 864), (1000, 2000)):
            self.assertEqual(hic.portrait_9_16_bytes(self._png(size)), hic.aspect_bytes(self._png(size), "9:16"))

    def test_normalise_to_aspect_file(self):
        import tempfile
        from tools import hopsapi_image_client as hic
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "kf.png"
            path.write_bytes(self._png((1752, 897)))
            result = hic.normalise_to_aspect(path, "16:9")
            self.assertEqual(result["status"], "CROPPED")
            with Image.open(path) as image:
                self.assertEqual(image.size, (1594, 897))
            self.assertEqual(hic.normalise_to_aspect(path, "16:9")["status"], "UNCHANGED")

    def test_start_frame_follows_task_aspect(self):
        from tools import submit_giggle_video_manifest_v2 as video
        _, note = video._start_frame_for_task({"aspect_ratio": "16:9"}, self._png((1752, 897)))
        self.assertEqual(note["target_aspect"], "16:9")
        _, note = video._start_frame_for_task({}, self._png((1024, 1536)))
        self.assertEqual((note["target_aspect"], note["size"]), ("9:16", [864, 1536]))


class FrameAspectGeometryTests(unittest.TestCase):
    def test_geometry(self):
        from tools import frame_aspect as fa
        self.assertEqual(fa.frame_size("9:16"), (720, 1280))
        self.assertEqual(fa.frame_size("16x9"), (1280, 720))
        self.assertEqual(fa.frame_size(None), (720, 1280))
        self.assertEqual(fa.scaled_size("16:9", 480), (854, 480))
        self.assertEqual(fa.h3_native_raster("480p", "16:9"), "1344x768")
        self.assertIsNone(fa.h3_native_raster("480p", "9:16"))
        self.assertEqual(fa.image_size("landscape"), "2048x1152")
        with self.assertRaises(fa.AspectError):
            fa.normalise("4:3")

    def test_episode_reader_never_raises(self):
        import tempfile
        from tools import frame_aspect as fa
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(fa.episode_aspect_ratio("E01", runtime_root=root), "9:16")
            lock = root / "preproduction" / "E01" / "video_model.json"
            lock.parent.mkdir(parents=True)
            lock.write_text(json.dumps({"aspect_ratio": "16:9"}))
            self.assertEqual(fa.episode_aspect_ratio("E01", runtime_root=root), "16:9")
            lock.write_text("{")
            self.assertEqual(fa.episode_aspect_ratio("E01", runtime_root=root), "9:16")

    def test_registries_allow_landscape(self):
        video = json.loads((ROOT / "configs/VIDEO_MODEL_CAPABILITY_REGISTRY_v1.json").read_text())
        h3 = next(p for p in video["profiles"] if p.get("profile_id") == "MINIMAX_H3_GIGGLE")
        self.assertIn("16:9", h3["provider_limits"]["aspect_ratio_values"])
        image = json.loads((ROOT / "configs/IMAGE_MODEL_CAPABILITY_REGISTRY_v1.json").read_text())
        for profile in image["profiles"]:
            if str(profile.get("provider_model_id") or "").startswith("gpt-image-2"):
                self.assertEqual(profile["provider_limits"]["aspect_ratio_values"], ["9:16", "16:9"])


if __name__ == "__main__":
    unittest.main()
