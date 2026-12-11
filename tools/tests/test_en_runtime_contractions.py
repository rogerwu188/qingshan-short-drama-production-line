"""English runtime + contractions (device 1205, E17 2026-11-29: RELEASE_HELD:RUNTIME_SHORT 92.6 s / 110 s; E16 75.7 s).

1. The S1 cut-runtime revision uses the target the release check holds against (the brief's, else the engine default
   110 s) -- an episode with no declared target still gets the one deepen-the-scenes revision.
2. The cut estimate times English lines by what S7 keeps (~3.1 words/s + 0.25 s per unit, measured on E17's release
   timeline), not by the 2.7 words/s writer floor that estimated E17's 92.6 s cut at 114.5 s.
3. English contractions: compared expanded on both sides (ASR recall, subtitle matching, the register gate's
   source-verbatim run), counted as one word, and kept verbatim through the compile and the H3 <d>[English] tag.
Zero credits.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import lang_profile  # noqa: E402
import nalu_pipeline as npl  # noqa: E402
import screenplay_compile as spc  # noqa: E402
from tools import dialogue_register_gate as drg  # noqa: E402
from tools import source_video_dialogue_gate as svg  # noqa: E402

FIXTURE = ROOT / "tools" / "tests" / "fixtures" / "screenplay_en_e25"

#: E17's 24 spoken lines (contract) and 2 silent units; the release timeline cut them to 83.7 s + 8.9 s = 92.6 s
E17_LINES = [
    "I want the pain to stop owning my life. I want them to hear what they did.", "What did they take from you?",
    "I was abandoned, blamed, and left to survive the years you took from me.",
    "Matty, we are sorry. We made a terrible mistake.", "Do not call it a mistake. A mistake does not last four years.",
    "I wanted someone to blame. You were the easiest target. I was wrong.",
    "Sorry cannot give me my childhood back. Any relationship now is on my terms.", "Can I hug you?",
    "Not today. I am not ready to let you touch me.", "I needed to hit something before I said something worse.",
    "Tilly, breathe. You do not have to fight the whole room in here.",
    "I wanted a dad to help me get ready. I got a family that hurt me instead.",
    "Then let me do one useful thing. We are buying your date outfit.", "I have to save for university.",
    "You can save and still have one night that belongs to you.",
    "The black dress, the jacket, and the boots. You choose what feels like you.", "You are not choosing for me?",
    "No. I am making sure you get a choice.", "Then I will wear this one.", "You look like yourself, only louder.",
    "I want tonight to be simple.", "Then let it be simple. You do not owe anyone a performance.",
    "You look gorgeous. Do you want to go?", "Yes. But we go at my pace.",
]
E17_MEASURED_CUT = 92.6


def _e17_shots() -> list[dict]:
    shots = [{"target_seconds": 5.0, "prompt_spec": {"dialogue": f"Matilda：{line}", "beat_role": "LINE"}}
             for line in E17_LINES]
    shots[9:9] = [{"target_seconds": 4.0, "prompt_spec": {"beat_role": "PAYOFF"}}]
    shots.append({"target_seconds": 4.0, "prompt_spec": {"beat_role": "REVEAL"}})
    return shots


class EnglishCutEstimate(unittest.TestCase):
    def test_e17_estimate_matches_the_measured_cut_and_warns(self):
        # E17 was a 110 s episode (the default then; EPISODE_90S_V1 made the default 90 s)
        est = spc.cut_runtime_estimate(_e17_shots(), language="en")
        self.assertEqual(est["target_seconds"], 90.0)
        est = spc.cut_runtime_estimate(_e17_shots(), language="en", target=110, target_declared=False)
        self.assertAlmostEqual(est["estimated_cut_seconds"], E17_MEASURED_CUT, delta=2.5)
        self.assertTrue(est["warning"].startswith("RUNTIME_ESTIMATE_SHORT:"))   # 0.83 x 110 s
        self.assertFalse(est["target_declared"])

    def test_english_line_by_words_contraction_is_one_word(self):
        a = spc._cut_dialogue_seconds("Mara：Don't call it a mistake.", "en")
        b = spc._cut_dialogue_seconds("Mara：Do not call it a mistake.", "en")
        self.assertAlmostEqual(a, 5 / spc.CUT_EN_WORDS_PER_SECOND + spc.CUT_EN_LINE_PAD_SECONDS, places=2)
        self.assertLess(a, b)

    def test_chinese_estimate_unchanged(self):
        line = "甲：东西认得主人。你还说他偷？"
        self.assertEqual(spc._cut_dialogue_seconds(line, "zh"), spc._dialogue_seconds(line, "zh"))


class S1RevisionUsesTheReleaseTarget(unittest.TestCase):
    def _check(self, brief: dict | None) -> dict:
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            contract = d / "contract.json"
            contract.write_text(json.dumps({"dialogue_language": "en", "shots": _e17_shots()}), encoding="utf-8")
            (d / "briefs").mkdir()
            if brief is not None:
                (d / "briefs" / "E17_PRODUCTION_BRIEF.json").write_text(json.dumps(brief))
            ctx = SimpleNamespace(episode="E17", p=SimpleNamespace(contract=contract))
            # E17 ran under the 110 s default (EPISODE_90S_V1 made it 90 s); the behaviour under test is the default
            with mock.patch.object(npl, "RUNTIME", d), mock.patch.object(npl, "_camera_grammar_on", lambda _c: True), \
                    mock.patch.object(npl, "SCRIPT_DEFAULT_TARGET_SECONDS", 110.0):
                return npl.script_length_check(ctx)

    def test_no_declared_target_still_gets_the_revision(self):
        out = self._check(None)
        self.assertFalse(out["target_declared"])
        self.assertEqual(out["target_seconds"], 110.0)   # the (patched) engine default
        self.assertTrue(out["advisory"].startswith("RUNTIME_ESTIMATE_SHORT:"), out)
        self.assertNotIn("integrity_blocker", out)          # the hard short floor still needs a declared target
        with tempfile.TemporaryDirectory() as logs:
            fb = npl.s1_runtime_feedback(SimpleNamespace(logs=Path(logs)), {"a": "1"}, out)
        self.assertTrue(fb.startswith(npl.S1_INTEGRITY_PREFIXES))

    def test_declared_target_unchanged(self):
        self.assertTrue(self._check({"target_seconds": 110})["advisory"].startswith("RUNTIME_ESTIMATE_SHORT"))
        self.assertNotIn("advisory", self._check({"target_seconds": 90}))


class Contractions(unittest.TestCase):
    def test_expand(self):
        self.assertEqual(lang_profile.expand_en_contractions("I'm sure you won’t. Don't. Let's go, it's late."),
                         "I am sure you will not. Do not. let us go, it is late.")
        self.assertEqual(lang_profile.expand_en_contractions("Rhys's eyes"), "Rhys's eyes")

    def test_asr_recall_contraction_equals_expansion(self):
        self.assertEqual(svg.recall("Don't call it a mistake.", "do not call it a mistake", "en"), 1.0)
        self.assertEqual(svg.recall("I am not ready.", "I'm not ready", "en"), 1.0)
        self.assertEqual(lang_profile.normalise("You're here", "en"), lang_profile.normalise("you are here", "en"))

    def test_expanding_is_no_way_past_the_source_verbatim_run(self):
        source = "She looked at him. \"Don't call it a mistake, because a mistake doesn't last four years,\" she said."
        written = "Do not call it a mistake, because a mistake does not last four years."
        run = drg.longest_common_run(written, source)
        self.assertGreaterEqual(len(run), drg.verbatim_min_run_for("en"))

    def test_word_counts_treat_a_contraction_as_one_word(self):
        import nalu_prompt_rules as npr
        self.assertEqual(npr._spoken_words("Don't you dare, I'm fine."), 5)
        from tools import final_cut_audience_detectors as fcad
        self.assertEqual(fcad.speech_rate_cps("Don't you dare", 1.0), 3.0)

    def test_apostrophes_survive_the_compile(self):
        contract = spc.compile_files(FIXTURE, "E25", brief={"series_dialogue_language": "en"})["contract"]
        lines = [s["prompt_spec"]["dialogue"] for s in contract["shots"] if (s.get("prompt_spec") or {}).get("dialogue")]
        self.assertIn("Doyle：We haven't found him. Give us two more days, my lady.", lines)
        self.assertTrue(any("let's" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
