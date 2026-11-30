"""1205 E17 2026-11-29 (engine 17c0377, BILI_V1, OFFICIAL_REF_V1 + writer-authored performance): MiniMax-H3 SPOKE the
prompt's inner-state prose around the line ("Underneath we are sorry", "No. I am make the difference plain.
Underneath he how Gar trusted. Choice becomes the gift.") and one two-sentence line lost its second sentence.

1. both H3 renderers carry only visible, physical acting, away from the dialogue sentence, and say once that only
   the dialogue is spoken;
2. the S6 ASR check gains precision (extra words) -> q2_auto_redo ``extra_speech``; the final review measures extra
   speech / a missing sentence -> EXTRA_SPEECH paid redo + trigger of the fix round, never a release hold;
3. a dialogue unit holds the whole line: a line over the single-line maximum is split at a sentence boundary at
   S1, and an authored speaking shot shorter than its line is lengthened.  Zero credits."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import bili_carry  # noqa: E402
from tools import h3_official_ref_prompt as official  # noqa: E402
from tools import h3_director_prompt_v2 as v2  # noqa: E402
from tools import speaking_unit_duration as sud  # noqa: E402
from tools.h3_provider_prompt_renderer import render_h3_prompt  # noqa: E402
from tools.source_video_dialogue_gate import speech_precision  # noqa: E402

import final_fix_round as ffr  # noqa: E402
import nalu_qa_defect_checklist as qa  # noqa: E402
import q2_auto_redo as redo  # noqa: E402
import screenplay_compile as spc  # noqa: E402

LAB = ROOT / "tools" / "tests" / "fixtures" / "snippet_lab_e28"
INNER = ("wants", "Underneath", "holds back", "guard cracks", "What leaks out", "Holding back", "Wants right now")


def _lab_module():
    spec = importlib.util.spec_from_file_location("snippet_lab_no_babble", ROOT / "tools" / "lab" / "snippet_lab.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VisibleOnlyTest(unittest.TestCase):
    def test_inner_state_rows_never_reach_h3(self):
        action = {"performance": {"authored_en": {
            "want": "make the difference plain", "hide": "how much he wants to be trusted",
            "leak": "his eyes drop to the keys", "crack": "choice becomes the gift",
            "visible": "pushes the shopping bag toward her", "end": "hands off"}}}
        rows = dict(bili_carry.visible_performance_rows(action, "Bryson", "Matilda"))
        self.assertEqual(rows, {"leak": "his eyes drop to the keys", "visible": "pushes the shopping bag toward her",
                                "end": "hands off"})
        joined = "\n".join(bili_carry.authored_performance_lines(action, "Bryson", "Matilda"))
        for words in ("difference plain", "trusted", "gift", *INNER):
            self.assertNotIn(words, joined)

    def test_clauses_keep_the_body_and_drop_the_meaning(self):
        cases = {"his shoulders drop as he makes up his mind": "his shoulders drop",
                 "her chin tucks in, as if she has decided for herself": "her chin tucks in",
                 "lips pressed together, waiting for him to answer": "lips pressed together",
                 "the apology sounds too small": "", "terms replaces family": "",
                 "his eyes drop to the keys; then choice becomes the gift": "his eyes drop to the keys",
                 "stares at the notebook, not the family": "stares at the notebook"}
        for given, want in cases.items():
            self.assertEqual(bili_carry.visible_only(given), want, given)

    def test_stakes_drop_intention_clauses(self):
        spec = {"visual": {"stakes_en": "shopping bags fill the back seat; Bry leaves the choice in her hands"}}
        rows = dict(bili_carry.visual_sentences(spec, []))
        self.assertEqual(rows["STAKES"], "In the frame: shopping bags fill the back seat.")


class RenderedPromptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab = _lab_module()
        cls.eng = cls.lab.load_engine(ROOT)
        cls.out = cls.lab.compile_lab(LAB, cls.eng)

    def setUp(self):
        env = mock.patch.dict(os.environ, {official.ENV_SWITCH: ""})
        env.start()
        self.addCleanup(env.stop)

    def render(self, sid: str, fmt: str) -> str:
        cfg = json.loads((LAB / "LAB.json").read_text(encoding="utf-8"))
        for row in cfg["characters"].values():
            row["face"], row["voice"] = "face.png", "voice.wav"
        cfg["h3_prompt_format"] = fmt
        shot = next(s for s in self.out["contract"]["shots"] if s["shot_id"] == f"LAB-{sid}")
        unit, plan = self.lab.lab_unit(self.out["contract"], shot, cfg, self.eng["english_schema"], voice=True)
        text, receipt = render_h3_prompt(unit, plan)
        self.assertEqual(receipt["status"], "PASS")
        return text

    def test_official_prompt_has_no_inner_state_and_keeps_the_body_away_from_the_line(self):
        for sid in ("S01-01", "S01-03", "S01-05"):
            text = self.render(sid, official.FORMAT)
            for words in INNER:
                self.assertNotIn(words, text, sid)
            self.assertEqual(text.count("is the only speech"), 1, sid)
            body = text.split("[Shot 1] ", 1)[1]
            line_end = body.index("</d>")
            perf = body.find("acts only through the body")
            if perf >= 0:
                between = body[min(perf, line_end):max(perf, line_end)]
                self.assertGreaterEqual(len(re.findall(r"[.!?](?:\s|$)", between)), 1, sid)
            self.assertIn("</d> " + official.SPEECH_ONLY_ONE, text, sid)

    def test_v2_prompt_says_once_that_only_the_dialogue_is_spoken(self):
        text = self.render("S01-03", official.LEGACY_FORMAT)
        self.assertEqual(text.count(v2.SILENT_DIRECTION_V2), 1)
        for words in INNER:
            self.assertNotIn(words, text)


class SpeechPrecisionTest(unittest.TestCase):
    E17 = {  # planned line -> held-cut ASR (1205 E17, faster-whisper)
        "Matty, we are sorry. We made a terrible mistake.": "Underneath we are sorry. We made a terrible mistake.",
        "No. I am making sure you get a choice.":
            "No. I am make the difference plain. Underneath he how Gar trusted. Choice becomes the gift.",
        "The black dress, the jacket, and the boots. You choose what feels like you.":
            "to black dress, return the decision to her and the boots. You choose what feels like you.",
    }
    CLEAN = {
        "Tilly, breathe. You do not have to fight the whole room in here.":
            "Tilly breathe. You do not have to fight the whole room in here.",
        "I don't want it.": "I do not want it.",
        "Not today. I am not ready to let you touch me.": "Not today. I am not ready to let you touch me and ga...",
        "Bry, stop.": "Bree stop.",
    }

    def test_held_cut_extras_are_caught_and_mishearings_are_not(self):
        for planned, heard in self.E17.items():
            self.assertEqual(speech_precision(planned, heard, "en")["verdict"], "EXTRA_SPEECH", heard)
        for planned, heard in self.CLEAN.items():
            self.assertEqual(speech_precision(planned, heard, "en")["verdict"], "CLEAN", heard)
        self.assertIn("underneath", speech_precision(*next(iter(self.E17.items())), "en")["extra"])

    def test_missing_sentence(self):
        out = speech_precision("Sorry cannot give me my childhood back. Any relationship now is on my terms.",
                               "Sorry cannot give me my childhood back.", "en")
        self.assertEqual(out["verdict"], "LINE_INCOMPLETE")
        self.assertEqual(out["missing_sentences"], ["Any relationship now is on my terms."])

    def test_chinese_by_characters(self):
        self.assertEqual(speech_precision("青玄那里就有，我可以去找他。", "清玄那里就有，我可以去找他。", "zh")["verdict"], "CLEAN")
        self.assertEqual(speech_precision("别再琢磨了。先告诉我怎么救他。", "别再琢磨了。她想从东阳嘴里撬出实话。先告诉我怎么救他。",
                                          "zh")["verdict"], "EXTRA_SPEECH")


class S6ExtraSpeechTest(unittest.TestCase):
    def test_q2_check_fails_and_the_auto_redo_takes_it(self):
        import video_q2_builder as q2
        expectations = {"unit_id": "E17-VU-019",
                        "expected_dialogue": [{"spoken_text": "Bryson：No. I am making sure you get a choice."}]}
        heard = [{"text": "No. I am make the difference plain."}, {"text": "Underneath he how Gar trusted."}]
        with mock.patch.object(q2, "engine_module", side_effect=lambda name: {
                "nalu_pipeline": mock.Mock(resolve_dialogue_language=lambda c, d: "en"),
                "source_video_dialogue_gate": sys.modules["tools.source_video_dialogue_gate"]}[name]):
            row = q2.extra_speech_check("E17", expectations, Path("/x.mp4"), Path("/c.json"), contract={},
                                        asr=lambda: heard)
            clean = q2.extra_speech_check("E17", expectations, Path("/x.mp4"), Path("/c.json"), contract={},
                                          asr=lambda: [{"text": "No. I am making sure you get a choice."}])
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("underneath", row["extra"])
        self.assertEqual(clean["status"], "PASS")
        self.assertIsNone(q2.extra_speech_check("E17", {"expected_dialogue": []}, Path("/x.mp4"), Path("/c")))
        self.assertIn("extra_speech", redo.objective_failures({"extra_speech": row}))
        self.assertIn("extra_speech", redo.objective_failures({"extra_speech": row, "render_style": "anime"}))
        self.assertFalse(redo.needs_own_keyframe(["extra_speech"]))
        from tools.h3_provider_english_contract import redo_finding_sentences
        self.assertTrue(redo_finding_sentences({"h3_redo_findings": ["extra_speech"]}))


class FinalReviewExtraSpeechTest(unittest.TestCase):
    CONTRACT = {"dialogue_language": "en", "shots": [
        {"shot_id": "E17-S01-04", "dialogue": "Mr Wilson：Matty, we are sorry. We made a terrible mistake."},
        {"shot_id": "E17-S01-07",
         "dialogue": "Matilda：Sorry cannot give me my childhood back. Any relationship now is on my terms."},
        {"shot_id": "E17-S01-08", "dialogue": "Mr Wilson：Can I hug you?"}]}
    ASR = [{"start": 12.36, "end": 13.42, "unit_id": "E17-VU-004", "shot_id": "E17-S01-04",
            "text": "Underneath we are sorry."},
           {"start": 13.52, "end": 14.86, "unit_id": "E17-VU-004", "shot_id": "E17-S01-04",
            "text": "We made a terrible mistake."},
           {"start": 24.46, "end": 26.06, "unit_id": "E17-VU-007", "shot_id": "E17-S01-07",
            "text": "Sorry cannot give me my childhood back."},
           {"start": 26.5, "end": 27.44, "unit_id": "E17-VU-008", "shot_id": "E17-S01-08", "text": "Can I hug you?"}]

    def test_measured_finding_is_a_paid_redo_and_a_trigger_but_never_a_hold(self):
        measured = qa.measure_extra_speech(self.ASR, self.CONTRACT)
        units = {r["unit_id"]: r for r in measured["units"]}
        self.assertEqual(set(units), {"E17-VU-004", "E17-VU-007"})
        self.assertEqual(units["E17-VU-004"]["verdict"], "EXTRA_SPEECH")
        self.assertEqual(units["E17-VU-007"]["verdict"], "LINE_INCOMPLETE")
        record = qa.build_record({"items": {}}, {"extra_speech": measured}, episode="E17")
        self.assertEqual(record["items"]["QA-EXTRA-SPEECH"]["status"], "MEASURED_FLAG_UNREVIEWED")
        findings = ffr.collect_findings({}, record)
        segments = [{"unit_id": "E17-VU-004", "output_start": 12.153, "output_end": 14.93},
                    {"unit_id": "E17-VU-007", "output_start": 24.246, "output_end": 26.476}]
        mapped = ffr.map_findings(findings, segments)
        self.assertEqual({f["kind"] for f in mapped}, {"EXTRA_SPEECH"})
        self.assertEqual({f["class"] for f in mapped}, {ffr.PAID})
        self.assertTrue(ffr.triggered(False, mapped))
        self.assertTrue(ffr.needs_round(False, mapped))
        plan = ffr.plan_paid(mapped, budget=45, headroom=100, unit_cost=lambda uid: 5)
        self.assertEqual({r["unit_id"] for r in plan["selected"]}, {"E17-VU-004", "E17-VU-007"})
        self.assertIn("silent stage direction", ffr.redo_sentence(["EXTRA_SPEECH"]))
        self.assertNotIn("EXTRA_SPEECH", ffr.OBJECTIVE_CLASSES)
        self.assertEqual(ffr.classify("QA-EXTRA-SPEECH", "an extra phrase"), "EXTRA_SPEECH")


class UnitHoldsTheWholeLineTest(unittest.TestCase):
    def test_long_line_split_at_a_sentence_boundary(self):
        line = "Sorry cannot give me my childhood back. Any relationship now is on my terms."
        self.assertGreater(spc.line_fit_seconds(line, "en"), spc.SPLIT_LINE_MAX_SECONDS)
        self.assertEqual(spc.split_long_line(line, "en"),
                         ["Sorry cannot give me my childhood back.", "Any relationship now is on my terms."])
        self.assertEqual(spc.split_long_line("No. I am making sure you get a choice.", "en"),
                         ["No. I am making sure you get a choice."])
        one = "I was abandoned blamed and left to survive the years you took from me and never came back"
        self.assertEqual(spc.split_long_line(one, "en"), [one])  # one sentence: the unit is lengthened instead
        zh = "我等了整整三天，原来就为了这一句？你再说一遍！我不信你会这样对我，你告诉我为什么。"
        pieces = spc.split_long_line(zh, "zh")
        self.assertEqual(len(pieces), 2)
        self.assertEqual("".join(pieces), zh)

    def test_compile_splits_the_shot_and_both_halves_keep_the_acting(self):
        lab = _lab_module()
        eng = lab.load_engine(ROOT)
        with tempfile.TemporaryDirectory() as d:
            copy = Path(d) / "lab"
            shutil.copytree(LAB, copy)
            md = copy / "LAB_SCREENPLAY.md"
            text = md.read_text(encoding="utf-8").replace(
                "别再琢磨了。先告诉我怎么救他。", "别再琢磨了，你想的那些都不要紧。先告诉我怎么救他，现在就说，一刻都不能再等。")
            md.write_text(text, encoding="utf-8")
            out = lab.compile_lab(copy, eng)
        shots = [s for s in out["contract"]["shots"] if "救他" in (s.get("dialogue") or "")
                 or "琢磨" in (s.get("dialogue") or "")]
        self.assertEqual(len(shots), 2)
        self.assertTrue(shots[0]["dialogue"].endswith("不要紧。"))
        self.assertTrue(shots[1]["dialogue"].split("：", 1)[1].startswith("先告诉我怎么救他"))
        head, tail = (shot["prompt_spec"]["action"]["performance"]["authored"] for shot in shots)
        self.assertTrue(head.get("leak") and head.get("want"))
        self.assertFalse(head.get("end"))
        self.assertTrue(tail.get("crack") and tail.get("end") and tail.get("want"))
        self.assertFalse(tail.get("leak"))

    def test_authored_shot_shorter_than_its_line_is_lengthened(self):
        row = sud.speaking_duration(4, ["A: one two three four five six seven eight nine ten eleven twelve "
                                        "thirteen fourteen fifteen"], "en")
        self.assertEqual(row["action"], "WRITER_SPLIT_REQUIRED_LENGTHENED")
        self.assertGreaterEqual(row["duration_seconds"], row["target_seconds"])


if __name__ == "__main__":
    unittest.main()
