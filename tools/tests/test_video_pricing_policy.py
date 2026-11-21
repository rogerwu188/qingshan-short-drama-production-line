"""Offline price estimates do not alter authorization, requests, or ledger spend."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.video_pricing_policy import quote


class PricingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "runtime").mkdir()
        self.task = dict(episode="E99", model="MiniMax-H3", resolution="768p",
                         duration_seconds=5, aspect_ratio="9:16", reference_images=["a.png"])
        report = {"inference": {"credits_per_requested_second": 1.7},
                  "samples": [{"fixture": True}] * 3}
        raw = json.dumps(report).encode()
        (self.root / "evidence.json").write_bytes(raw)
        self.cfg = dict(schema="qingshan.video_pricing_policy.v1", episodes=["E99"],
                        model="MiniMax-H3", resolution="768p", aspect_ratio="9:16", max_reference_images=5,
                        min_seconds=3, max_seconds=10, valid_until="2099-01-01T00:00:00Z",
                        reserve_credits_per_second=2,
                        evidence={"path": "evidence.json", "sha256": hashlib.sha256(raw).hexdigest()})

    def install(self):
        (self.root / "runtime/video_pricing_policy.json").write_text(json.dumps(self.cfg))

    def test_missing_policy_preserves_legacy(self):
        self.assertEqual(quote(self.task, runtime_root=self.root)["reserved_credits"], 76)

    def test_observation_margin_and_no_mutation(self):
        self.install()
        original = dict(self.task)
        result = quote(self.task, runtime_root=self.root)
        self.assertEqual(result["reserved_credits"], 10)
        self.assertEqual(result["estimated_credits"], "8.5")
        self.assertEqual(original, self.task)

    def test_other_episode_and_resolution_unaffected(self):
        self.install()
        for changes in ({"episode": "E98"}, {"resolution": "480p"}, {"aspect_ratio": "16:9"}):
            self.assertEqual(quote({**self.task, **changes}, runtime_root=self.root)["reserved_credits"], 76)

    def test_expiry_tampering_unsupported_routes_fail(self):
        self.install()
        for changes in ({"reference_video_urls": ["url"]},
                        {"reference_images": ["a"] * 6}, {"duration_seconds": 15}):
            with self.assertRaises(ValueError):
                quote({**self.task, **changes}, runtime_root=self.root)
        self.cfg["valid_until"] = "2000-01-01T00:00:00Z"
        self.install()
        with self.assertRaisesRegex(ValueError, "EXPIRED"):
            quote(self.task, runtime_root=self.root)
        self.cfg["valid_until"] = "2099-01-01T00:00:00Z"
        self.install()
        (self.root / "evidence.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "EVIDENCE_CHANGED"):
            quote(self.task, runtime_root=self.root)

    def test_reserve_cannot_be_less_than_observed(self):
        self.cfg["reserve_credits_per_second"] = 1
        self.install()
        with self.assertRaisesRegex(ValueError, "RESERVE_NOT_SUPPORTED"):
            quote(self.task, runtime_root=self.root)

    def test_authorizer_and_submitter_use_same_quote(self):
        self.install()
        runtime_tools = Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"
        sys.path.insert(0, str(runtime_tools))
        import materialize_paid_authorization as auth
        from tools.submit_giggle_video_manifest_v2 import estimated_video_credits
        with patch.dict(os.environ, {"NALU_RUNTIME_ROOT": str(self.root)}):
            result = auth.price([self.task], video=True, image_credits=2,
                                video_credits_per_second=20, video_model="MiniMax-H3")
            self.assertEqual(result["planned_credits"], 10)
            self.assertEqual(estimated_video_credits(self.task), 10)


if __name__ == "__main__":
    unittest.main()
