"""SD-TEST-1 (ROAN 2026-12-03): props and costumes carry no readable text or brand marks on a ROAN job (prompt-only;
plain_props_policy.py).  The keyframe visual-culture block carries the zh rule only while a ROAN job is active."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_keyframe_manifest as bkm  # noqa: E402
from tools import plain_props_policy as pp  # noqa: E402

CONTRACT = {"profile_id": "MODERN", "story_world": "modern city", "production_design": "office", "palette_system": {},
            "lighting_language": "soft", "image_texture": "film", "era_lock": "AUTHORED_WORLD"}


class PlainPropsTest(unittest.TestCase):
    def test_active_only_for_a_roan_job_or_the_explicit_switch(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            self.assertFalse(pp.active(rt))
            (rt / "series").mkdir()
            (rt / "series" / "ROAN_JOB.json").write_text(json.dumps({"status": "STOPPED"}), "utf-8")
            self.assertFalse(pp.active(rt))
            (rt / "qingshan.json").write_text(json.dumps({"generation": {"plain_props": True}}), "utf-8")
            self.assertTrue(pp.active(rt))
            (rt / "qingshan.json").unlink()
            (rt / "series" / "ROAN_JOB.json").write_text(json.dumps({"status": "ACTIVE"}), "utf-8")
            self.assertTrue(pp.active(rt))
            # REDELIVERY_SCOPE_V1: a finished job's open remake keeps the rule; a closed one does not
            red = {"status": "STOPPED", "redelivery": {"episode": "E01", "status": "OPEN"}}
            (rt / "series" / "ROAN_JOB.json").write_text(json.dumps(red), "utf-8")
            self.assertTrue(pp.active(rt))
            red["redelivery"]["status"] = "DELIVERED"
            (rt / "series" / "ROAN_JOB.json").write_text(json.dumps(red), "utf-8")
            self.assertFalse(pp.active(rt))

    def test_keyframe_block_carries_the_rule_on_a_roan_job(self):
        self.assertNotIn(pp.KEYFRAME_ZH, bkm.visual_culture_block(CONTRACT))
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "series").mkdir()
            (Path(d) / "series" / "ROAN_JOB.json").write_text(json.dumps({"status": "ACTIVE"}), "utf-8")
            with mock.patch.object(bkm._np, "RUNTIME_ROOT", Path(d)):
                self.assertIn(pp.KEYFRAME_ZH, bkm.visual_culture_block(CONTRACT))


if __name__ == "__main__":
    unittest.main()
