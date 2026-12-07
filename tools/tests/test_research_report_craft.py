"""Short-drama research report craft (intern's breakdown of 8 benchmark series; owner 2026-12-03 「研报那几条现在就加进去吧」).

Writer guidance in both writers (the Opus addendum + the engine docs it embeds, the Codex craft section, portrait and
landscape), and the compiler's recorded opening checkpoints.  The director-pass part is in test_director_pass.py
(ResearchCraftTest).  Nothing here is a gate.  Offline, no paid call."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (RT_TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_craft_standard as craft  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import screenplay_compile as spc  # noqa: E402


def _shot(sid: str, *, line: str = "", action: str = "", role: str = "", seconds: float = 4.0) -> dict:
    spec = {"dialogue": line, "beat_role": role,
            "action": {"primary_action": action, "source": spc.AUTHORED if action else spc.FALLBACK}}
    return {"shot_id": sid, "scene_id": "E01-S01", "target_seconds": seconds, "dialogue": line, "prompt_spec": spec}


class OpeningCheckpointsTest(unittest.TestCase):
    def test_checkpoints_and_the_first_conflict_are_recorded(self):
        shots = [_shot("E01-S01-01", action="阿禾把租契摔在柜台上。", line="房主：加价。前屋归你，后院我另有用处，你别打听。"),
                 _shot("E01-S01-02", line="阿禾：一次付清。", role="ATTACK"),
                 *[_shot(f"E01-S01-{n:02d}", line="阿七：是。") for n in range(3, 40)]]
        out = spc.opening_timeline(shots)
        self.assertEqual([c["at"] for c in out["checkpoints"]], [3.0, 10.0, 30.0])
        self.assertEqual(out["checkpoints"][0]["shot_id"], "E01-S01-01")
        self.assertTrue(out["checkpoints"][0]["authored_action"])
        self.assertEqual(out["first_conflict"]["shot_id"], "E01-S01-02")
        self.assertLess(out["first_conflict"]["at"], spc.OPENING_CONFLICT_MAX_SECONDS)
        report = spc.opening_check(shots, [])
        self.assertFalse([x for x in report["warnings"] if x.startswith("OPENING_CONFLICT_LATE")])

    def test_late_or_missing_conflict_is_a_warning_only(self):
        shots = [_shot(f"E01-S01-{n:02d}", line="阿七：是。") for n in range(1, 12)]
        self.assertIn("OPENING_CONFLICT_LATE:none", spc.opening_check(shots, [])["warnings"])
        shots[8]["prompt_spec"]["beat_role"] = "REVEAL"
        late = [x for x in spc.opening_check(shots, [])["warnings"] if x.startswith("OPENING_CONFLICT_LATE:")]
        self.assertEqual(len(late), 1)
        self.assertNotEqual(late[0], "OPENING_CONFLICT_LATE:none")


class WriterGuidanceTest(unittest.TestCase):
    RULES_ZH = ("开场三个时间点", "信息改变处切听者反应", "物证特写", "有意义的留白", "接住上一集最后一个画面")

    def test_opus_addendum_and_system_prompt_both_aspects(self):
        for needle in self.RULES_ZH + ("15–35%", "15–30%", "#插入", "@关键", "爽点仍然每 20–30 秒一个"):
            self.assertIn(needle, w.OPUS_ADDENDUM)
        self.assertTrue(w.OPUS_ADDENDUM.rstrip().splitlines()[-1].startswith("10. 只输出文件内容"))
        for aspect in ("9:16", "16:9"):
            prompt = w.system_prompt(ROOT, aspect)
            for needle in ("研报手艺（线主 2026-12-03", "Research-report craft (owner 2026-12-03",
                           "接住上一集最后一个画面"):
                self.assertIn(needle, prompt)
        self.assertIn("横屏给他过肩 MCU", w.system_prompt(ROOT, "16:9"))
        self.assertNotIn("横屏给他过肩 MCU", w.system_prompt(ROOT, "9:16"))

    def test_codex_section_carries_the_rules_untruncated_on_both_aspects(self):
        items = craft.load_items(ROOT)
        for aspect, key in (("9:16", "codex_compressed_zh_bili_v1"),
                            ("16:9", "codex_compressed_zh_bili_v1_landscape_16x9")):
            section = craft.codex_section(ROOT, craft_profile="BILI_V1", aspect=aspect)
            self.assertLessEqual(len(section), craft.MAX_CODEX_SECTION_CHARS)
            self.assertIn(items[key], section)
            for needle in ("信息改变处", "说完整句→切听者", "反应镜约15–35%", "3/10/30秒", "道具特写", "15–30%无台词",
                           "接上集最后一个画面"):
                self.assertIn(needle, section)

    def test_engine_docs_agree(self):
        fmt = (ROOT / "docs/knowledge/SCREENPLAY_FORMAT_V1.md").read_text(encoding="utf-8")
        for needle in ("Research-report craft", "OPENING_CONFLICT_LATE", "director.reaction_cut",
                       "director.evidence_insert", "NO_DIALOGUE_SHARE_LOW/HIGH"):
            self.assertIn(needle, fmt)
        land = (ROOT / "docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md").read_text(encoding="utf-8")
        self.assertIn("研报手艺（2026-12-03）", land)


if __name__ == "__main__":
    unittest.main()
