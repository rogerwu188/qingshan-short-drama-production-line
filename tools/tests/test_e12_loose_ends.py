"""焚骨宴 E12 loose ends (.11, 2026-12-14).

a. EPISODE_SCOPE_V1: configs/LOCKED_DIALOGUE_CAMERA_V1.json listed bare 「E12」 from the 2026-10-30 review of another
   series, so every series' E12 came under the locked-dialogue camera policy.
b. RECAST_OVERWRITE_SAFE_V1: after a voice gender recast S4 hit "audio output exists" on the old reference and BLOCKED.
c. CHILD_VOICE_V1: 陈七 (28, male) was recast to 「奶气萌娃」 (catalog: male, age "children"), then -- the voice id's digits
   read as an age of 402 -- to 「老爷子」.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from tools import locked_dialogue_camera_policy as ldc  # noqa: E402
import voice_gender as vg  # noqa: E402
import nalu_pipeline as pipe  # noqa: E402

CATALOG = [
    {"voice_id": "clone_20260210_085056_710624", "voice_name": "奶气萌娃", "style": "奶气萌娃", "gender": "male",
     "age": "children", "language": "zh"},
    {"voice_id": "clone_20251023_071601_594968", "voice_name": "老爷子", "style": "沧桑沙哑", "gender": "male",
     "age": "elderly", "language": "zh"},
    {"voice_id": "clone_20251218_021114_208440", "voice_name": "醇厚嗓音", "style": "", "gender": "male",
     "age": "middle-aged", "language": "zh"},
    {"voice_id": "clone_20251021_073804_725352", "voice_name": "清润女声", "style": "", "gender": "female",
     "age": "youth", "language": "zh"},
]


class EpisodeScope(unittest.TestCase):
    def test_bare_episode_is_the_legacy_series_only(self):
        self.assertTrue(ldc.active({"episode": "E12"}))                                  # no project id: legacy
        self.assertTrue(ldc.active({"episode": "E12", "project_id": "NALU-YEWUJIANG"}))
        self.assertFalse(ldc.active({"episode": "E12", "project_id": "NALU-FENGUYAN"}))   # another series' E12
        self.assertFalse(ldc.active(None, episode="E12", project_id="NALU-FENGUYAN"))
        self.assertTrue(ldc.active({"episode": "E12", "project_id": "NALU-FENGUYAN",
                                    "locked_dialogue_camera_policy": "LOCKED_DIALOGUE_CAMERA_V1"}))

    def test_project_scoped_entry(self):
        policy = {"enabled_episodes": ["NALU-FENGUYAN:E14", "E12"], "enabled_project_ids": ["NALU-YEWUJIANG"]}
        self.assertTrue(ldc.listed(policy, "E14", "NALU-FENGUYAN"))
        self.assertFalse(ldc.listed(policy, "E14", "NALU-YEWUJIANG"))
        self.assertFalse(ldc.listed(policy, "E12", "NALU-FENGUYAN"))
        self.assertTrue(ldc.listed(policy, "E12", None))

    def test_config_names_its_series(self):
        cfg = json.loads((ROOT / "configs/LOCKED_DIALOGUE_CAMERA_V1.json").read_text("utf-8"))
        self.assertEqual(cfg["enabled_project_ids"], ["NALU-YEWUJIANG"])


class ChildVoice(unittest.TestCase):
    def test_age_class(self):
        self.assertEqual(vg.age_class("children"), "child")
        self.assertEqual(vg.age_class("奶气萌娃"), "child")
        self.assertEqual(vg.age_class("clone_20260210_085056_710624"), "adult")   # an id is not an age
        self.assertEqual(vg.age_class("28"), "adult")
        self.assertEqual(vg.age_class("16-17"), "youth")
        self.assertEqual(vg.age_class("elderly"), "senior")

    def test_adult_man_never_gets_a_child_or_an_old_voice(self):
        pick = vg.pick_recast("male", "zh", age="28", previous_voice_id="clone_20251011_070900_090090",
                              catalog=CATALOG)
        self.assertEqual(pick["voice_id"], "clone_20251218_021114_208440")
        # the reference recast now passes the character's age: away from the child voice to an adult, not 老爷子
        pick = vg.pick_recast("male", "zh", age="28", previous_voice_id="clone_20260210_085056_710624",
                              catalog=CATALOG)
        self.assertEqual(pick["voice_id"], "clone_20251218_021114_208440")

    def test_child_gets_a_child_voice(self):
        pick = vg.pick_recast("male", "zh", age="8", catalog=CATALOG)
        self.assertEqual(pick["voice_id"], "clone_20260210_085056_710624")


class RecastOverwriteSafe(unittest.TestCase):
    def test_stale_reference_moves_aside_and_recorded_one_stays(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp, "references/chenqi")
            ref.mkdir(parents=True)
            mp3, wav = ref / "VOICE-chenqi-portable-v1.mp3", ref / "VOICE-chenqi-portable-v1.wav"
            txn = Path(tmp, "chenqi.json")
            mp3.write_bytes(b"old voice")
            wav.write_bytes(b"old wav")
            moved = pipe.stale_reference_aside(mp3, wav, txn)          # no transaction: the file is stale
            self.assertEqual(len(moved), 2)
            self.assertFalse(mp3.exists())
            self.assertTrue(all(Path(m).parent.name == "_superseded" for m in moved))
            mp3.write_bytes(b"new voice")
            txn.write_text(json.dumps({"downloaded_files": [{"path": str(mp3), "sha256": pipe.sha256_file(mp3)}]}))
            self.assertEqual(pipe.stale_reference_aside(mp3, wav, txn), [])   # the resume case keeps it
            self.assertTrue(mp3.exists())
            txn.write_text(json.dumps({"downloaded_files": [{"path": str(mp3), "sha256": "0" * 64}]}))
            self.assertTrue(pipe.stale_reference_aside(mp3, wav, txn))        # bytes differ: stale again

    def test_missing_file_is_a_no_op(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(pipe.stale_reference_aside(Path(tmp, "a.mp3"), Path(tmp, "a.wav"), Path(tmp, "t.json")), [])


if __name__ == "__main__":
    unittest.main()
