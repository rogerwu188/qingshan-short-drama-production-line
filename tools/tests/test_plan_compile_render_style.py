"""RENDER_STYLE_PLAN_COMPILE_V1 (The Ransom of Red Chief E01, 2026-12-15): the S5 planning compile
(plan_compile.sh) resolves the render style like S2 / S6 (contract -> brief -> runtime qingshan.json) and passes
--render-style anime; before, an anime / us_tv_cartoon series whose contract did not repeat render_style planned
live-action prompts."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skills" / "nalu-claude-code" / "scripts" / "plan_compile.sh"


def resolver() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    block = [part.split("\nPY\n", 1)[0] for part in text.split("<<'PY'\n")[1:]]
    return next(b for b in block if "render_style" in b)


class PlanCompileRenderStyleTests(unittest.TestCase):
    def run_with(self, project: dict, contract: dict | None) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp) / "rt"
            rt.mkdir()
            (rt / "qingshan.json").write_text(json.dumps({"project": project}))
            cpath = Path(tmp) / "contract.json"
            if contract is not None:
                cpath.write_text(json.dumps(contract))
            out = subprocess.run([sys.executable, "-c", resolver(), str(ROOT), str(rt), "E01", str(cpath)],
                                 capture_output=True, text=True)
        return out.stdout.strip()

    def test_runtime_config_anime_reaches_the_planning_compile(self):
        self.assertEqual(self.run_with({"render_style": "anime", "anime_look": "us_tv_cartoon"}, {"shots": []}),
                         "anime")
        self.assertEqual(self.run_with({}, {"visual_culture_contract": {"render_style": "anime"}}), "anime")

    def test_live_action_passes_nothing(self):
        self.assertEqual(self.run_with({"language": "es-ES"}, {"shots": []}), "")
        self.assertEqual(self.run_with({}, None), "")

    def test_the_compile_line_passes_it(self):
        self.assertIn('${STYLE_ARG:+--render-style "$STYLE_ARG"}', SCRIPT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
