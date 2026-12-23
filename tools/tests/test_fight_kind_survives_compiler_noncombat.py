"""screenplay_compile writes action_kind NON_COMBAT on EVERY shot (a constant, not the writer's declaration), so the
H3 kind sentences must not key on it (#716 reverted, 2026-12-23): on the real L03 E02 gunfight it dropped the gun,
thrown-knife and close-combat sentences from 7 of 10 fight shots.  The bell slap / key return of ROAN E01 are kept
out by the classifier itself (NONCOMBAT_HAND_BUSINESS_V1)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "h3_movement_l03_e02"


def rows(shot: dict) -> list[str]:
    spec = shot.get("prompt_spec") or {}
    action = spec.get("action") or {}
    return hc._action_kind_rows(spec, action, spec.get("performance") or {}, action.get("business_en") or "", "", [],
                                set(), "platform", False)


class FightKindSurvivesCompilerTest(unittest.TestCase):
    def test_real_gunfight_keeps_its_kind_sentences(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name in ("E02_SCREENPLAY.md", "E02_CAST_PROPS.yaml"):
                shutil.copy(FIX / name, Path(d) / name)
            env = {**os.environ, "NALU_FLEET_URL": "off"}
            subprocess.run([sys.executable, str(ROOT / "lines/nalu/runtime/tools/screenplay_compile.py"), "E02",
                            "--scripts-dir", d, "--en-fallback"], env=env, capture_output=True, timeout=300)
            shots = json.loads((Path(d) / "E02_GENERATION_CONTRACT_v1.json").read_text(encoding="utf-8"))["shots"]
        self.assertTrue(all((s["prompt_spec"]["action"] or {}).get("action_kind") == "NON_COMBAT" for s in shots))
        text = " ".join(r for s in shots for r in rows(s))
        for head in ("Gun action", "Thrown weapon", "Close combat"):
            self.assertIn(head, text)

    def test_bell_slap_and_key_return_get_none(self) -> None:
        for zh in ("布拉姆从尼拉身侧越过去，伸手把她压在纸单上的手背拨到一边，一掌拍上服务铃，铃响了一声。",
                   "领班把钥匙串按回艾尔摊开的手掌，艾尔五指合上，把钥匙串攥进手里。"):
            shot = {"prompt_spec": {"dialogue": "Bram：You start tonight?",
                                    "action": {"action_kind": "NON_COMBAT", "primary_action": zh}}}
            self.assertEqual(rows(shot), [])


if __name__ == "__main__":
    unittest.main()
