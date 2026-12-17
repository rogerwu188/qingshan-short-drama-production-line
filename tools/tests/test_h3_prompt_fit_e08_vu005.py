"""焚骨宴 E08 VU-005 (cluster-2 .11, 2026-12-10): S6 blocked on one unit.

1. A Q2 auto-redo (extra_speech) put the redo-finding sentence into a three-speaker SCENE_CHUNK unit; the final H3
   prompt came out over the provider's 10 000-rune limit, the redo revision was skipped "for length" and the final
   render still raised PROVIDER_PROMPT_RUNE_LIMIT_EXCEEDED (4.5 / video preflight / submit preflight BLOCKED).
   Every H3 render now ends in a boilerplate trim (tools/h3_prompt_fit) that never touches story, dialogue, delivery
   or identity, and an added correction is judged against the trimmed length.
2. The redo itself was bought by a false extra_speech: the ASR heard 搪塞 -> 糖色 and 数记经手 -> 树寄精手 (homophone
   misreads of the scripted line) and counted 5 "extra" characters.  Equal-length substitutions now count only the
   characters that do not sound like their planned counterpart.

Fixtures are the real unit, copied read-only from the box: the finalized task (E08_VU005_TASK.json) and the
over-limit render it produced on main a8a5300f (E08_VU005_SCENE_CHUNK_10034.txt)."""
from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_prompt_fit  # noqa: E402
from tools import h3_provider_prompt_renderer as renderer  # noqa: E402
from tools.source_video_dialogue_gate import homophone, speech_precision  # noqa: E402

FIXTURES = ROOT / "tools" / "tests" / "fixtures" / "h3_prompt_fit"
OVER = (FIXTURES / "E08_VU005_SCENE_CHUNK_10034.txt").read_text(encoding="utf-8")
REDO_SENTENCE = ("Only the dialogue is heard in this clip: every other sentence here is silent stage direction that "
                 "nobody reads aloud, and nothing is said before, between or after the dialogue.")
PLANNED = "院里烧的什么？谁让点的火？不过几张废纸，侯爷何必追着问？别拿废纸搪塞，把缺的数记经手！"
HEARD = "院里烧的什么?谁让点的火? 不过几张废纸,侯爷何必追着问? 别拿废纸糖色,把缺的树寄精手。"


def _story(text: str) -> list[str]:
    """Everything a trim must keep: dialogue spans, binding tokens, subject definitions, delivery / action rows."""
    keep = re.findall(r"<d>.*?</d>|<(?:Audio|Picture|Subject) \d+>|\[Shot \d+\]", text, flags=re.S)
    defs = text.split("summary:")[0]
    actions = re.findall(r"(?:Delivery: [^.]+\.|While [^.]+\.|By the end of [^.]+\.)", text)
    return keep + [defs] + actions


class PromptFitTest(unittest.TestCase):
    def test_real_vu005_prompt_fits_and_keeps_the_story(self):
        self.assertEqual(len(OVER), 10034)
        fitted, trims = h3_prompt_fit.fit_to_limit(OVER)
        self.assertLessEqual(len(fitted), h3_prompt_fit.PROVIDER_RUNE_LIMIT)
        self.assertTrue(trims)
        for piece in _story(OVER):
            self.assertIn(piece, fitted)
        self.assertEqual(fitted.count("<d>"), OVER.count("<d>"))
        self.assertIn(REDO_SENTENCE, fitted)

    def test_within_limit_is_byte_identical(self):
        short = OVER[:9000]
        self.assertEqual(h3_prompt_fit.fit_to_limit(short), (short, []))

    def test_priority_order_stops_once_it_fits(self):
        _, trims = h3_prompt_fit.fit_to_limit(OVER)
        self.assertEqual(trims, ["AUDIO_RETENTION_COMPACT"])
        # a longer text (e.g. a redo block and a final-fix sentence on top) spends the next trims in order
        longer = OVER + "\n" + "x" * 350
        fitted, trims = h3_prompt_fit.fit_to_limit(longer)
        self.assertLessEqual(len(fitted), h3_prompt_fit.PROVIDER_RUNE_LIMIT)
        names = [n for n, _ in h3_prompt_fit.TRIMS]
        self.assertEqual(trims, names[:len(trims)])
        self.assertGreater(len(trims), 1)

    def test_same_room_repeat_only_with_one_plate(self):
        two = OVER.replace("Every shot is in the same room as <Picture 5>;",
                           "Every shot is in the same room as <Picture 5> and <Picture 6>;")
        self.assertEqual(h3_prompt_fit._shot_same_room(two), two)
        one = h3_prompt_fit._shot_same_room(OVER)
        self.assertNotIn(", the same room as <Picture 5>.", one)
        self.assertIn("Every shot is in the same room as <Picture 5>;", one)


class RendererChainTest(unittest.TestCase):
    PLAN = {"unit_id": "E08-VU-005"}

    def test_redo_revision_already_present_is_not_skipped_and_final_fits(self):
        unit = {"h3_redo_revision": {"findings": ["extra_speech"], "sentences": [REDO_SENTENCE]}}
        text, receipt = renderer._with_burn_retry(unit, self.PLAN, OVER, {})
        self.assertLessEqual(len(text), 10_000)
        self.assertEqual(receipt["h3_redo_revision"]["mode"], "ALREADY_PRESENT")
        # ADDITION_RESERVE_V1: the base is fitted to the reserve budget before any addition
        self.assertEqual(receipt["h3_addition_reserve"]["runes_before"], 10034)
        self.assertLessEqual(receipt["h3_addition_reserve"]["runes_after"], h3_prompt_fit.first_take_budget())
        self.assertNotIn("Corrections from the review", text)

    def test_new_correction_is_added_instead_of_skipped_for_length(self):
        sentence = "Every shot keeps the desk between Ashi and Shen Che from the first frame to the last."
        unit = {"h3_redo_revision": {"findings": ["beat_missing"], "sentences": [sentence]}}
        text, receipt = renderer._with_burn_retry(unit, self.PLAN, OVER, {})
        self.assertLessEqual(len(text), 10_000)
        self.assertIn(sentence, text)
        self.assertNotEqual(receipt["h3_redo_revision"].get("status"), "SKIPPED")

    def test_final_fix_sentence_rides_on_the_trim(self):
        unit = {"h3_final_fix": {"kind": "burned_text", "round": 1,
                                 "sentence": "The picture stays clean: no captions, subtitles or text anywhere."}}
        text, receipt = renderer._with_burn_retry(unit, self.PLAN, OVER, {})
        self.assertLessEqual(len(text), 10_000)
        self.assertEqual(receipt["h3_final_fix"]["sentence"], unit["h3_final_fix"]["sentence"])

    def test_unchanged_unit_under_limit_is_byte_identical(self):
        short = OVER.replace(REDO_SENTENCE + "\n", "\n").replace(" " + REDO_SENTENCE, "")
        short = short[:h3_prompt_fit.first_take_budget() - 100]
        self.assertEqual(renderer._with_burn_retry({}, self.PLAN, short, {}), (short, {}))


class RealTaskCompileTest(unittest.TestCase):
    def test_vu005_task_compiles_within_the_provider_limit(self):
        from tools.submit_giggle_video_manifest_v2 import provider_prompt_unit
        from tools.video_prompt_compiler import COMPILE_RECEIPTS, compile_model_prompt
        task = json.loads((FIXTURES / "E08_VU005_TASK.json").read_text(encoding="utf-8"))
        text = compile_model_prompt(provider_prompt_unit(copy.deepcopy(task)))
        self.assertLessEqual(len(text), 10_000)
        for line in ("院里烧的什么？谁让点的火？", "不过几张废纸，侯爷何必追着问？", "别拿废纸搪塞，把缺的数记经手！"):
            self.assertIn(line, text)
        receipt = COMPILE_RECEIPTS["E08-VU-005"]
        self.assertEqual(receipt["provider_prompt_rune_limit"]["status"], "PASS")
        # ADDITION_RESERVE_V1: the real render is compiled to the reserve budget (9 400).  VOICE_LOCK_LAST_V1: the
        # render keeps its three voice locks and full eyeline clauses (10 295 raw; 10 040 when they were deleted on
        # the raw length) -- the restatement trims alone make the room
        # ONE_BODY_PER_SHOT_V1 (2026-12-15): + the 126-rune one-body sentence and its space (10 295 before)
        # VOICE_ACCENT_V1 (2026-12-17): + "accent" in three voice tails and the two-women sentence (10 422 before)
        self.assertEqual(receipt["h3_addition_reserve"]["runes_before"], 10593)
        for lock in ("Shen Che's line is in a man's voice, from <Audio 1>.",
                     "Lady Liu's line is in a woman's voice, from <Audio 2>.",
                     "Ashi's line is in a woman's voice, from <Audio 3>."):
            self.assertIn(lock, text)
        self.assertLessEqual(len(text), h3_prompt_fit.first_take_budget())
        # deterministic: the paid boundary re-renders the same text
        self.assertEqual(compile_model_prompt(provider_prompt_unit(copy.deepcopy(task))), text)


class ExtraSpeechHomophoneTest(unittest.TestCase):
    def test_vu005_take_is_clean(self):
        out = speech_precision(PLANNED, HEARD, "zh")
        self.assertEqual(out["extra"], [])
        self.assertEqual(out["verdict"], "CLEAN")

    def test_homophones(self):
        for a, b in (("搪", "糖"), ("塞", "色"), ("数", "树"), ("记", "寄"), ("经", "精")):
            self.assertTrue(homophone(a, b), (a, b))
        self.assertFalse(homophone("走", "吃"))

    def test_real_extra_speech_still_fails(self):
        self.assertEqual(speech_precision(PLANNED, HEARD + "她转身看向侯爷说这账不对", "zh")["verdict"], "EXTRA_SPEECH")
        # an equal-length run of unrelated characters in place of the line is still counted
        out = speech_precision("把缺的数记经手", "把缺的天地玄黄", "zh")
        self.assertEqual(out["verdict"], "EXTRA_SPEECH")


if __name__ == "__main__":
    unittest.main()
