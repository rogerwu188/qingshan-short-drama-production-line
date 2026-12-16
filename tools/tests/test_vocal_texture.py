"""Vocal texture tags (owner 2026-12-04, lab 「特殊声音质感」, 焚骨宴 E01 春杏).

The writer's ``@演 声=`` may open with a fixed tag (哭腔 / 发抖 / 气声 OK, 含着食物 sparing, 嘟囔 remapped to a soft,
low, under-the-breath line).  The compiler leads the line's English Delivery with the tag's fixed sentence of the
physical act (only the free description after the tag is translated), records ``performance.vocal_texture`` with
the visible action the renderers add (not when the line already shows it) and counts the tags in the report (no
gate).  A 哭腔 line is a director-pass single, ahead of the 9:16 coverage mix.  Offline, 0 credits.
"""
from __future__ import annotations

import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import director_pass as dp  # noqa: E402
import opus_screenplay_writer as osw  # noqa: E402
import performance_timeline as ptl  # noqa: E402
import screenplay_compile as spc  # noqa: E402
import vocal_texture as vt  # noqa: E402
from tools import h3_director_prompt_v2 as v2  # noqa: E402
from tools.tests.test_e27_prompt_round import scene_contract  # noqa: E402

FIXTURE = ROOT / "tools" / "tests" / "fixtures" / "screenplay_e25"


class TagTest(unittest.TestCase):
    def test_split_tag(self):
        self.assertEqual(vt.split_tag("哭腔：越说越碎，最后半句只剩气"), ("哭腔", "越说越碎，最后半句只剩气"))
        self.assertEqual(vt.split_tag("哭腔"), ("哭腔", ""))
        self.assertEqual(vt.split_tag("「哭腔」越说越碎"), ("哭腔", "越说越碎"))
        self.assertEqual(vt.split_tag("气声，很轻"), ("气声", "很轻"))
        self.assertEqual(vt.split_tag("嘀咕 小声抱怨"), ("嘟囔", "小声抱怨"))
        self.assertEqual(vt.split_tag("含着东西，边嚼边说"), ("含着食物", "边嚼边说"))
        self.assertEqual(vt.split_tag("Sobbing, low")[0], "哭腔")
        # prose that only mentions a texture is not a tag
        self.assertEqual(vt.split_tag("一开口就带哭腔"), ("", "一开口就带哭腔"))
        self.assertEqual(vt.split_tag("哭着说完"), ("", "哭着说完"))
        self.assertEqual(vt.split_tag(""), ("", ""))

    def test_levels(self):
        self.assertEqual({t: r["level"] for t, r in vt.TEXTURES.items()},
                         {"哭腔": vt.OK, "发抖": vt.OK, "气声": vt.OK, "含着食物": vt.SPARING, "嘟囔": vt.REMAPPED})
        self.assertEqual([t for t, r in vt.TEXTURES.items() if r["single"]], ["哭腔"])
        self.assertIn("every word still clear", vt.TEXTURES["嘟囔"]["delivery_en"])

    def test_pipe_after_a_bare_tag_keeps_the_description(self):
        self.assertEqual(ptl.parse_authored("要=求饶 | 声=哭腔｜越说越碎 | 做=跪着"),
                         {"want": "求饶", "voice": "哭腔：越说越碎", "visible": "跪着"})
        self.assertEqual(ptl.parse_authored("声=低沉 | 废话"), {"voice": "低沉"})

    def test_delivery_leads_with_the_fixed_sentence_once(self):
        out = vt.delivery_en("哭腔", "Breaking apart more and more", "女")
        self.assertTrue(out.startswith("crying as she speaks, sniffling, the breath catching in a sob"))
        self.assertTrue(out.endswith("; breaking apart more and more"))
        self.assertIn("crying as he speaks", vt.delivery_en("哭腔", "", "male"))
        self.assertIn("crying as they speak", vt.delivery_en("哭腔", "", ""))
        # the line's own direction already says it: not repeated
        self.assertEqual(vt.delivery_en("哭腔", "sobbing hard, low", "女"), "sobbing hard, low")
        self.assertEqual(vt.delivery_en("气声", "a quick whisper", ""), "a quick whisper")
        self.assertEqual(vt.delivery_en("未知", "calm", ""), "calm")

    def test_fixed_sentences_survive_the_delivery_filters(self):
        for tag, row in vt.TEXTURES.items():
            text, _redo = v2.stamped_delivery({"delivery_en": vt.gendered(row["delivery_en"], "female"),
                                               "authored_en": {"visible": "x"}, "emotion": "哀"})
            body = text.removeprefix("Delivery: ").rstrip(".")
            self.assertEqual(body.lower(), vt.gendered(row["delivery_en"], "female").lower(), tag)
            self.assertLessEqual(len(row["delivery_en"]), 140, tag)  # room for the writer's own words (240 cap)

    def test_visible_action_only_when_not_shown(self):
        self.assertTrue(vt.action_needed("哭腔", "她跪着求饶", "kneeling"))
        self.assertFalse(vt.action_needed("哭腔", "眼泪往下掉"))
        self.assertFalse(vt.action_needed("哭腔", "", "tears roll down"))
        self.assertFalse(vt.action_needed("发抖", "手一直在抖"))
        self.assertFalse(vt.action_needed("含着食物", "咬了一口馍"))
        self.assertFalse(vt.action_needed("气声", "", "leans in close"))


def _compile_tagged(voice: str, *, visible: str = "") -> dict:
    d = Path(tempfile.mkdtemp())
    try:
        for f in FIXTURE.iterdir():
            if f.name != "E25_SCREENPLAY_EN.json":
                shutil.copy(f, d / f.name)
        md = (d / "E25_SCREENPLAY.md").read_text(encoding="utf-8")
        line = "白桃（狐疑）：你笑什么？"
        perf = f"@演 要=问出个究竟 | 做={visible or '眼睛盯着他'} | 声={voice}"
        assert md.count(line) == 1
        (d / "E25_SCREENPLAY.md").write_text(md.replace(line, f"{line}\n{perf}"), encoding="utf-8")
        return spc.compile_files(d, "E25", en_fallback=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _tagged_shot(out: dict) -> dict:
    return next(s for s in out["contract"]["shots"]
                if (s["prompt_spec"]["action"].get("performance") or {}).get("vocal_texture"))


class CompileTest(unittest.TestCase):
    def test_tag_reaches_delivery_and_report(self):
        out = _compile_tagged("哭腔：越说越碎")
        shot = _tagged_shot(out)
        perf = shot["prompt_spec"]["action"]["performance"]
        tex = perf["vocal_texture"]
        self.assertEqual(tex["tag"], "哭腔")
        self.assertTrue(tex["single"])
        self.assertIn("tears running down the cheeks", tex["action_en"])
        self.assertTrue(perf["delivery_en"].startswith("crying as she speaks"), perf["delivery_en"])
        # only the free description goes to the translator; the tag never does
        rows = [r["zh"] for r in out["en_request"]["rows"] if r["field"] == "delivery"]
        self.assertTrue(any(z.startswith("越说越碎") for z in rows))
        self.assertFalse(any("哭腔" in z for z in rows))
        report = out["report"]["performance"]["vocal_texture"]
        self.assertEqual(report, {"哭腔": {"count": 1, "shots": [shot["shot_id"]]}})
        self.assertEqual(out["report"]["status"] in ("PASS", "NEEDS_EN"), True)
        self.assertFalse([w for w in out["report"]["warnings"] if "TEXTURE" in w])  # recorded, never a gate

    def test_bare_tag_is_the_whole_delivery_and_counts_as_voice(self):
        out = _compile_tagged("发抖")
        perf = _tagged_shot(out)["prompt_spec"]["action"]["performance"]
        self.assertEqual(perf["delivery_en"], vt.gendered(vt.TEXTURES["发抖"]["delivery_en"], "女"))
        self.assertEqual(_tagged_shot(out)["prompt_spec"]["action"]["field_sources"]["delivery_en"], "vocal_texture")

    def test_action_already_written_is_not_added(self):
        tex = _tagged_shot(_compile_tagged("哭腔", visible="眼泪一颗颗往下掉"))["prompt_spec"]["action"][
            "performance"]["vocal_texture"]
        self.assertNotIn("action_en", tex)
        self.assertIn("action_kept", tex)

    def test_writer_guidance(self):
        brief = osw.system_prompt(ROOT)
        for word in ("`哭腔：`", "`发抖：`", "`气声：`", "含着食物", "嘟囔"):
            self.assertIn(word, brief)
        for text in ((ROOT / "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md").read_text(encoding="utf-8"),
                     (ROOT / "agent_factory/storyclaw_portable/WRITER_CONTRACT.md").read_text(encoding="utf-8"),
                     (ROOT / "docs/knowledge/SCREENPLAY_FORMAT_V1.md").read_text(encoding="utf-8")):
            for word in ("声=哭腔：", "嘟囔", "含着食物"):
                self.assertIn(word, text)


def _mark_sob(shot: dict) -> None:
    perf = shot["prompt_spec"]["action"].setdefault("performance", {})
    perf["vocal_texture"] = {"tag": "哭腔", "level": "OK", "single": True}


class DirectorTest(unittest.TestCase):
    def test_sob_line_wins_over_the_coverage_mix(self):
        base = scene_contract(8)
        plain, report = dp.direct(copy.deepcopy(base), force=True)
        two = [a.split(":")[1] for a in report["applied"] if a.startswith("COVERAGE_TWO_SHOT:")]
        self.assertTrue(two)
        marked = copy.deepcopy(base)
        for shot in marked["shots"]:
            if shot["shot_id"] in two:
                _mark_sob(shot)
        out, report2 = dp.direct(marked, force=True)
        self.assertEqual(report2["status"], "PASS")
        for shot in out["shots"]:
            if shot["shot_id"] in two:
                self.assertEqual(dp.render_kind(shot), "SINGLE", shot["shot_id"])
                self.assertIn("哭腔", shot["prompt_spec"]["director"]["shot_grammar"]["reason"])
                self.assertNotIn("coverage_two_shot", shot["prompt_spec"]["director"])

    def test_texture_single_reads_the_record(self):
        shot = copy.deepcopy(scene_contract(4)["shots"][1])
        self.assertFalse(dp.texture_single(shot))
        _mark_sob(shot)
        self.assertEqual(dp.texture_single(shot), dp.speaking(shot))


class RenderTest(unittest.TestCase):
    def test_scene_chunk_and_line_unit_add_the_action(self):
        src = (ROOT / "tools" / "h3_scene_chunk.py").read_text(encoding="utf-8")
        self.assertIn('texture.get("action_en")', src)
        self.assertEqual(vt.action_sentence("Chunxing", {"vocal_texture": {"tag": "哭腔", "action_en": "tears"}}),
                         "Chunxing: tears.")
        self.assertEqual(vt.action_sentence("Chunxing", {"vocal_texture": {"tag": "哭腔", "action_en": "tears"}},
                                            already="tears roll down"), "")


if __name__ == "__main__":
    unittest.main()
