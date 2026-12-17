"""REQUIRED_ASPECT_RATIO_V1 / RESOLUTION_TIER_V1 (2026-12-15): HopsAPI's image router now requires
``input.aspect_ratio`` and takes ``input.resolution`` only as a square tier (1024x1024 / 2048x2048 / 4096x4096).

ROAN job_1cc5998c6a3d41ca250f (10.1.101.2) failed S3 with nine uncharged HTTP 400
"Unsupported aspect_ratio ''. Supported values: 21:9, 16:9, 3:2, 4:3, 5:4, 1:1, 4:5, 3:4, 2:3, 9:16, 9:21"
because build_image_request never sent the ratio; with the ratio sent, the same nine were refused with
"Unsupported resolution '1152x2048' for mode 'pro'. Supported values: 1024x1024, 2048x2048, 4096x4096".
Every image path must now POST a non-empty supported ratio plus a resolution tier.  No network: HopsAPI is mocked at ``hopsapi_video_client._http``.
"""
from __future__ import annotations

import os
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
from tools import isolate_rejected_reference as isolate  # noqa: E402
from tools import series_poster  # noqa: E402
from tools.tests import test_hopsapi_image_transport as transport  # noqa: E402

FakeHops, hops, make_png = transport.FakeHops, transport.hops, transport.make_png

TIERS = {"1024x1024", "2048x2048", "4096x4096"}
SUPPORTED = {"21:9", "16:9", "3:2", "4:3", "5:4", "1:1", "4:5", "3:4", "2:3", "9:16", "9:21"}


def ratio_of(size: str) -> float:
    width, height = (int(v) for v in size.split("x"))
    return width / height


def setUpModule():
    """These tests are about the request contract of gpt-image-2 (aspect ratio + tier, priced by references)."""
    for module in {id(m): m for m in (sys.modules.get("tools.hopsapi_image_client"), sys.modules.get("hopsapi_image_client")) if m}.values():
        module._SERVING = module.ASPECT_MODEL


def tearDownModule():
    for module in (sys.modules.get("tools.hopsapi_image_client"), sys.modules.get("hopsapi_image_client")):
        if module:
            module._SERVING = None


class SupportedListTests(unittest.TestCase):
    def test_list_matches_the_provider_error(self):
        self.assertEqual(set(images.SUPPORTED_ASPECT_RATIOS), SUPPORTED)
        self.assertEqual(images.DEFAULT_ASPECT_RATIO, "9:16")

    def test_never_empty_and_always_supported(self):
        for aspect, size in [("9:16", "1152x2048"), ("", "1152x2048"), (None, None), ("", None), ("16:9", None),
                             ("9x16", None), ("9：16", None), ("7:3", None), ("bogus", None),
                             ("9:16", "1024x1536"), (None, "1024x1024"), ("4:5", "1632x2048")]:
            ratio = images.provider_aspect_ratio(aspect, size)
            self.assertTrue(ratio, (aspect, size))
            self.assertIn(ratio, SUPPORTED, (aspect, size))

    def test_authored_ratio_wins_when_it_matches_the_size(self):
        self.assertEqual(images.provider_aspect_ratio("9:16", "1152x2048"), "9:16")
        self.assertEqual(images.provider_aspect_ratio("16:9", "2048x1152"), "16:9")
        self.assertEqual(images.provider_aspect_ratio("2:3", "1024x1536"), "2:3")
        self.assertEqual(images.provider_aspect_ratio(None, None), "9:16")
        # a size that contradicts the authored ratio: the ratio follows the pixels actually sent
        self.assertEqual(images.provider_aspect_ratio("9:16", "1024x1536"), "2:3")

    def test_every_mapped_size_round_trips_to_its_aspect(self):
        for aspect, size in images.SIZE_BY_ASPECT.items():
            self.assertEqual(images.provider_aspect_ratio(aspect, images.map_resolution(aspect, "2K")), aspect)


class ResolutionTierTests(unittest.TestCase):
    def test_tier_covers_the_planned_long_side(self):
        self.assertEqual(set(images.RESOLUTION_TIERS), TIERS)
        for size, tier in [("1152x2048", "2048x2048"), ("2048x1152", "2048x2048"), ("1024x1536", "2048x2048"),
                           ("1024x1024", "1024x1024"), ("2048x2048", "2048x2048"), ("1632x2048", "2048x2048"),
                           ("2160x3840", "4096x4096"), ("2048x2048", "2048x2048")]:
            self.assertEqual(images.provider_resolution(size), tier, size)

    def test_planned_size_and_ratio_are_kept_on_the_transaction(self):
        payload = images.build_image_request(prompt="p", image_urls=[], resolution="1152x2048")
        self.assertEqual(payload["input"]["resolution"], "2048x2048")
        self.assertEqual(payload["input"]["aspect_ratio"], "9:16")


class PayloadPathTests(transport.EnvCase):
    """Each engine path that creates a HopsAPI image sends a non-empty supported aspect_ratio + resolution."""

    def prepared(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "ref.png"
            ref.write_bytes(make_png(36, 64))
            kwargs.setdefault("reference_paths", [ref])
            with patch.object(hops, "_http", side_effect=FakeHops()):
                return images.prepare_request(prompt="p", **kwargs)

    def assert_ratio(self, prepared, expected):
        data = prepared["payload"]["input"]
        self.assertEqual(data["aspect_ratio"], expected)
        self.assertIn(data["aspect_ratio"], SUPPORTED)
        self.assertIn(data["resolution"], TIERS)
        planned = prepared["resolution"]  # the engine's planned pixel size (fingerprints / estimates)
        self.assertAlmostEqual(ratio_of(planned), ratio_of(expected.replace(":", "x")), delta=0.03)
        self.assertGreaterEqual(int(data["resolution"].split("x")[0]), max(int(v) for v in planned.split("x")))

    def test_s3_identity_and_prop_cards(self):  # submit_giggle_character_asset_plan (+ the #606 matte redo)
        self.assert_ratio(self.prepared(aspect_ratio="9:16", resolution="2K", task_key="CHAR-X"), "9:16")
        self.assert_ratio(self.prepared(aspect_ratio="9:16", resolution="1K", reference_paths=[]), "9:16")

    def test_s5_keyframes_with_task_aspect(self):  # submit_giggle_image_manifest
        self.assert_ratio(self.prepared(aspect_ratio="9:16", resolution="1K"), "9:16")
        self.assert_ratio(self.prepared(aspect_ratio="16:9", resolution="1K"), "16:9")

    def test_location_stills_portrait_and_landscape(self):  # scene_location_still
        self.assert_ratio(self.prepared(aspect_ratio="9:16", task_key="LOC"), "9:16")
        self.assert_ratio(self.prepared(aspect_ratio="16:9", task_key="LOC"), "16:9")

    def test_identity_refresh(self):  # identity_refresh._land (no resolution hint)
        self.assert_ratio(self.prepared(aspect_ratio="9:16", task_key="refresh"), "9:16")

    def test_series_poster(self):
        self.assert_ratio(self.prepared(aspect_ratio="9:16", resolution=series_poster.DEFAULT_ART_SIZE,
                                        quality="high"), "9:16")

    def test_isolate_probe_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "ref.png"
            ref.write_bytes(make_png(36, 64))
            with patch.object(hops, "_http", side_effect=FakeHops()):
                prepared = isolate.HopsapiProbeTransport().prepare(prompt="p", path=str(ref), key="probe")
        self.assert_ratio(prepared, "2:3")

    def test_health_probe(self):
        self.assert_ratio(images.health_probe_request(), "1:1")
        self.assertEqual(images.health_probe_request()["payload"]["input"]["resolution"], "1024x1024")

    def test_empty_authored_ratio_falls_back_to_vertical(self):
        self.assert_ratio(self.prepared(aspect_ratio="", resolution="1K"), "9:16")
        self.assert_ratio(self.prepared(aspect_ratio=None, resolution="1K"), "9:16")

    def test_ratio_is_recorded_on_the_transaction_input(self):
        prepared = self.prepared(aspect_ratio="9:16", resolution="2K")
        self.assertEqual(prepared["aspect_ratio"], "9:16")
        self.assertEqual(images.intent_fields(prepared)["provider_request_input"]["aspect_ratio"], "9:16")


class S3PostedPayloadTests(transport.CharacterPlanSubmitterTests):
    def test_posted_create_carries_aspect_ratio(self):
        fake = FakeHops()
        self.submit(fake)
        row = {**self.row, "id": "PROP-LAMP", "reference_images": [], "reference_image_sha256s": []}
        self.submit(fake, row)
        payloads = fake.created_payloads()
        self.assertEqual(len(payloads), 2)
        for payload in payloads:
            self.assertEqual(payload["input"]["aspect_ratio"], "9:16")
            self.assertEqual(payload["input"]["resolution"], "2048x2048")


class S5PostedPayloadTests(transport.ImageManifestSubmitterTests):
    def test_posted_create_carries_aspect_ratio(self):
        fake = FakeHops()
        self.post(fake)
        payload = fake.created_payloads()[0]
        self.assertEqual(payload["input"]["aspect_ratio"], "9:16")
        self.assertEqual(payload["input"]["resolution"], "2048x2048")


if __name__ == "__main__":
    unittest.main()
