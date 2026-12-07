"""焚骨宴 E06 (box .11, 2026-12-07): LINE_WRONG_VOICE re-rolls that no re-roll could fix.

VU-007 / VU-008 / VU-003 each spent their one paid H3 redo on "a line in Matron Liu's voice" and came back with the
same finding (51 cr with VU-009).  Matron Liu's reference was not even attached to VU-007 / VU-008.  Before a wrong
voice may spend a paid redo, S6 checks the chunk's speaker -> voice reference mapping for free; a mapping defect is
kept and recorded, never re-rolled.  Offline.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

import nalu_pipeline as pipeline  # noqa: E402

UID = "E06-VU-007"
LINES = [{"shot_id": "E06-S02-01", "speaker_id": "CHAR-SHENYAN"}, {"shot_id": "E06-S02-02", "speaker_id": "CHAR-ASHI"}]


class S6VoiceMappingCheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        task = {"unit_id": UID, "reference_audio_urls": ["https://x/shenyan.wav", "https://x/ashi.wav"],
                "speaker_voice_contract": {"bindings": [
                    {"character_id": "CHAR-SHENYAN", "voice_reference_url": "https://x/shenyan.wav",
                     "voice_reference_sha256": "s", "audio_slot": "@音频1"},
                    {"character_id": "CHAR-ASHI", "voice_reference_url": "https://x/ashi.wav",
                     "voice_reference_sha256": "a", "audio_slot": "@音频2"}]}}
        tx = root / "tx.json"
        tx.write_text(json.dumps({"tasks": [task]}), encoding="utf-8")
        cast = root / "voice_cast.json"
        cast.write_text(json.dumps({"characters": {"CHAR-ASHI": {"reference_sha256": "a", "reference_f0_hz": 256.7},
                                                   "CHAR-SHENYAN": {"reference_sha256": "s"}}}), encoding="utf-8")
        self.ctx = SimpleNamespace(p=SimpleNamespace(video_transaction=tx, scope={"voice_cast": str(cast)}))

    def test_owner_not_attached_to_the_chunk_is_a_mapping_defect(self):
        out = pipeline.s6_voice_mapping_check(self.ctx, UID, {"lines": LINES},
                                              ["LINE_WRONG_VOICE:E06-S02-02:CHAR-LIUMAMA"])
        self.assertEqual(out["status"], "MAPPING_DEFECT")
        self.assertEqual(out["defects"], ["WRONG_VOICE_OWNER_NOT_IN_CHUNK:E06-S02-02:CHAR-LIUMAMA"])

    def test_verified_mapping_leaves_the_one_redo_to_a_confident_finding(self):
        out = pipeline.s6_voice_mapping_check(self.ctx, UID, {"lines": LINES},
                                              ["LINE_WRONG_VOICE:E06-S02-02:CHAR-SHENYAN"])
        self.assertEqual(out["status"], "OK")

    def test_missing_line_alone_is_not_a_mapping_question(self):
        out = pipeline.s6_voice_mapping_check(self.ctx, UID, {"lines": LINES}, ["LINE_MISSING:E06-S02-02"])
        self.assertEqual(out["status"], "NOT_APPLICABLE")

    def test_s6_keeps_a_mapping_defect_without_a_paid_redo(self):
        src = Path(pipeline.__file__).read_text(encoding="utf-8")
        branch = src.index('"SCENE_CHUNK_VOICE_MAPPING_DEFECT:"')
        retry = src.index('"reason": "SCENE_CHUNK_LINE_QA:"')
        self.assertLess(branch, retry)  # the mapping branch is decided before the paid line-QA redo
        self.assertIn('decision = {"action": "KEEP", "reason": "SCENE_CHUNK_VOICE_MAPPING_DEFECT:"', src)


if __name__ == "__main__":
    unittest.main()
