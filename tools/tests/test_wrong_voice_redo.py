"""WRONG_VOICE_REDO_V1 (owner 2026-12-08): 焚骨宴 E07 spent 55 cr on five S6 wrong-voice re-rolls and fixed none.

A wrong-voice redo now revises the prompt: each line the line QA heard in another speaker's voice is bound to its
own voice -- gender / age / persona words and its <Audio N> -- whatever the chunk's genders; the chunk gets at most
its one paid redo, and a voice still wrong after it is kept and queued in series/REDO_BACKLOG.json.

The F0 rule that decides "wrong voice" was re-checked against resemblyzer on 92 multi-speaker lines (E06 and E07
before / after the persona fix, ~/nalu_lab/voicemap_e06, ~/nalu_lab/persona_redo): 0 false positives; the 2 true
positives are E06 S01-11 (the Marquis's 「住手。」 in Lady Liu's voice).  Offline."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import redo_prompt_revision as rev  # noqa: E402
import h3_scene_chunk as hsc  # noqa: E402


class RevisionTest(unittest.TestCase):
    def state(self, findings):
        return {"s6_burn_retry": {"E07-VU-004": {"attempts": [{"retry": 1, "line_qa_findings": findings}]}}}

    def test_wrong_voice_lines_ride_on_the_revision(self):
        out = rev.s6_unit_revision(self.state(["LINE_WRONG_VOICE:E07-S01-06:CHAR-ASHI",
                                                "LINE_MISSING:E07-S01-07"]), "E07-VU-004")
        self.assertEqual(out["voice_lines"], [{"shot_id": "E07-S01-06", "heard": "CHAR-ASHI"}])
        self.assertIn("LINE_WRONG_VOICE", out["findings"])

    def test_no_voice_lines_without_a_wrong_voice(self):
        out = rev.s6_unit_revision(self.state(["LINE_MISSING:E07-S01-07"]), "E07-VU-004")
        self.assertNotIn("voice_lines", out)
        q2 = {"q2_auto_redo": {"U": {"prompt_revision": {"status": rev.CHANGED,
                                                         "corrections": [{"finding": "oily", "sentence": "x"}]}}}}
        self.assertNotIn("voice_lines", rev.s6_unit_revision(q2, "U"))


class SentenceTest(unittest.TestCase):
    def test_binding_names_voice_audio_and_the_wrong_one(self):
        s = hsc.wrong_voice_lock_sentence("Lady Liu", 2, "a 24-to-28-year-old woman's voice, bright and sharp",
                                          "Ashi")
        self.assertEqual(s, "Lady Liu's line is spoken in Lady Liu's own voice -- a 24-to-28-year-old woman's voice, "
                            "bright and sharp, from <Audio 2>, never in Ashi's voice")
        self.assertEqual(hsc.wrong_voice_lock_sentence("Ashi", 1, ""), "Ashi's line is spoken in Ashi's own voice, "
                                                                       "from <Audio 1>")

    def test_renderer_reads_the_revision(self):
        src = (ROOT / "tools" / "h3_scene_chunk.py").read_text(encoding="utf-8")
        body = src[src.index("def render_unit("):]
        self.assertIn('(unit.get("h3_redo_revision") or {}).get("voice_lines")', body)
        self.assertIn("wrong_voice_lock_sentence(labels[sid], audio, voice_words(unit, sid)", body)


class RenderTest(unittest.TestCase):
    def test_production_renderer_binds_the_wrong_line(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_h3_scene_chunk as t  # noqa: PLC0415 -- the e20 fixture
        out = t.compiled()
        eng = out["eng"]
        cfg = t.sl.arm_config(t.FIXTURE, t.FIXTURE / "none")
        chunk = next(c for c in hsc.plan_chunks(out["contract"]["shots"]) if c["lines"])
        unit, plan_row, _inputs = t.sl.lab_chunk_unit(out["contract"], chunk, cfg, eng["english_schema"])
        before, _ = eng["renderer"].render_h3_prompt(unit, plan_row)
        line = chunk["lines"][0]
        unit = {**unit, "h3_redo_revision": {"findings": ["LINE_WRONG_VOICE"],
                                             "sentences": [rev.LINE_QA_RULES_EN["LINE_WRONG_VOICE"]],
                                             "voice_lines": [{"shot_id": line["shot_id"], "heard": ""}]}}
        text, receipt = eng["renderer"].render_h3_prompt(unit, plan_row)
        self.assertEqual(receipt["status"], "PASS")
        self.assertNotIn("'s line is spoken in ", before)
        self.assertEqual(text.count("'s line is spoken in "), 1)
        self.assertIn(rev.LINE_QA_RULES_EN["LINE_WRONG_VOICE"], text)


class BacklogTest(unittest.TestCase):
    def test_still_wrong_after_the_redo_is_queued(self):
        import nalu_pipeline as npl
        tmp = Path(tempfile.mkdtemp())
        said: list[str] = []
        old = npl.RUNTIME
        npl.RUNTIME = tmp
        try:
            path = npl.series_voice_redo_backlog(SimpleNamespace(episode="E07", say=said.append), "E07-VU-012",
                                                 ["LINE_WRONG_VOICE:E07-S04-02:CHAR-ZHUMU", "LINE_MISSING:X"], "abc")
        finally:
            npl.RUNTIME = old
        row = json.loads(path.read_text(encoding="utf-8"))["voice_units"]["E07"]["E07-VU-012"]
        self.assertEqual((row["status"], row["findings"], row["kept_take_sha256"]),
                         ("REDO_CANDIDATE", ["LINE_WRONG_VOICE:E07-S04-02:CHAR-ZHUMU"], "abc"))
        self.assertIn("S6_WRONG_VOICE_TO_BACKLOG unit=E07-VU-012", said[0])

    def test_wiring(self):
        src = (ROOT / "lines/nalu/runtime/tools/nalu_pipeline.py").read_text(encoding="utf-8")
        self.assertIn('decision["voice_backlog"] = str(series_voice_redo_backlog(', src)


class ThresholdTest(unittest.TestCase):
    """The resemblyzer-checked cases that set the F0 rule (values from the lab measure files)."""

    def test_same_gender_is_never_a_paid_wrong_voice(self):
        anchors = {"CHAR-LIUYINIANG": 317.82, "CHAR-ASHI": 256.74}      # 1.24x apart: not separable
        self.assertEqual(hsc.voice_owner_verdict(252.8, "CHAR-LIUYINIANG", anchors)[1], "AMBIGUOUS")   # E07 S01-06
        anchors = {"CHAR-ASHI": 256.74, "CHAR-ZHUMU": 267.98}
        self.assertEqual(hsc.voice_owner_verdict(239.9, "CHAR-ASHI", anchors)[1], "OK")                # E07 S04-02

    def test_cross_gender_wrong_voice_still_found(self):
        anchors = {"CHAR-HOUYE": 146.56, "CHAR-LIUYINIANG": 317.82}
        self.assertEqual(hsc.voice_owner_verdict(304.6, "CHAR-HOUYE", anchors), ("CHAR-LIUYINIANG", "WRONG"))


if __name__ == "__main__":
    unittest.main()
