"""ONE_BODY_PER_SHOT_V1 + ERA_SCOPED_PERIOD_LOCK_V1 (2026-12-15).

1. Red Chief E01 (us_tv_cartoon) final review: the driver twice in one frame at 71.5 s, a hat that came and went, an
   eye injury reset between shots.  A compact prompt rule (no gate) for every render style: the scene-chunk H3 prompt,
   the V2 / V1 line-unit Never lines and the keyframe prompt say each person is in frame at most once (no twin) and
   props / garments / injuries set up earlier persist.  The prompt fit compacts the chunk sentence before a base
   prompt ever reaches into the 600-rune addition reserve.
2. El hombre de España E01 (modern Barcelona): PERIOD-ANACHRONISM-LOCK fired on a contemporary series.  Anachronism
   rules apply only to a period / ancient world: a contemporary era (era_lock CONTEMPORARY / MODERN_URBAN ..., or a
   modern world in the writer's words, also in Spanish) is never pre-modern, gets the contract's own forbidden set,
   and its in-world signage outside the subtitle band fails no Q1 / Q2 period check.  A period series is unchanged.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_director_prompt_v2 as v2  # noqa: E402
from tools import h3_prompt_fit as fit  # noqa: E402
from tools import h3_scene_chunk as chunk  # noqa: E402
from tools import visual_culture_contract as vcc  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402
import keyframe_q1_builder as q1  # noqa: E402
import nalu_qa_common  # noqa: E402
import video_q2_builder as q2  # noqa: E402

BARCELONA = {"era_lock": "CONTEMPORARY", "story_world": "Barcelona contemporánea, un taller y la Rambla",
             "production_design": "calles de Barcelona, coches, hotel", "profile_id": "ES_URBAN",
             "forbidden_influences": ["armadura medieval"]}
SONG = {"era_lock": "EAST_ASIAN_PERIOD", "story_world": "北宋末年东方历史武侠世界",
        "production_design": "宋代木构", "profile_id": "QINGSHAN_NORTHERN_SONG_EASTERN_CINEMATIC"}


class OneBodyChunkTest(unittest.TestCase):
    def _prompt(self, subjects=True) -> str:
        cp = chunk.ChunkPrompt(duration=12, look="2D TV-cartoon vertical sitcom", setting="a dirt road",
                               time_light="Noon sun", language="en", anime=True, anime_kind="2D cartoon")
        if subjects:
            cp.subjects.append({"cid": "CHAR-A", "label": "Bill", "picture": 2, "wardrobe": ""})
        cp.holds.append(chunk.OPEN_NO_NEW_OBJECTS)
        cp.shots.append({"start": 0.0, "framing": "medium shot", "people": ["CHAR-A"] if subjects else [],
                         "body": []})
        cp.start_note = "Bill at the wheel"
        return cp.render()

    def test_every_chunk_with_people_says_one_body_and_persistence(self):
        text = self._prompt()
        self.assertIn(chunk.ONE_BODY_SENTENCE, text)
        self.assertIn("never twinned", chunk.ONE_BODY_SENTENCE)
        self.assertIn("injury shown earlier in the scene stays", chunk.ONE_BODY_SENTENCE)
        self.assertLessEqual(len(chunk.ONE_BODY_SENTENCE), 130)  # prompts are tight

    def test_a_chunk_without_people_is_not_told_about_people(self):
        self.assertNotIn(chunk.ONE_BODY_SENTENCE, self._prompt(subjects=False))

    def test_fit_compacts_it_only_after_every_restatement(self):
        self.assertEqual(fit._ONE_BODY, chunk.ONE_BODY_SENTENCE)
        self.assertEqual(fit.TRIMS[-1][0], "ONE_BODY_COMPACT")
        text = "x" * 9_500 + " " + chunk.ONE_BODY_SENTENCE
        out, applied = fit.fit_to_budget(text)
        self.assertIn("ONE_BODY_COMPACT", applied)
        self.assertIn(fit._ONE_BODY_SHORT, out)
        self.assertEqual(len(text) - len(out), len(chunk.ONE_BODY_SENTENCE) - len(fit._ONE_BODY_SHORT))
        short = "y" * 100 + " " + chunk.ONE_BODY_SENTENCE  # within budget: byte-identical
        self.assertEqual(fit.fit_to_budget(short), (short, []))


class OneBodyLineUnitAndKeyframeTest(unittest.TestCase):
    def test_v2_never_line_names_persistence(self):
        self.assertIn("a second copy of anyone", v2.NEVER_V2)
        self.assertIn("injury vanishing or resetting", v2.PERSIST_NEVER_V2)

    def test_keyframe_cast_clause_has_no_twin_and_persistence(self):
        self.assertIn("无分身", bkm.ONE_BODY_ZH)
        self.assertIn("伤势仍在原处", bkm.ONE_BODY_ZH)
        self.assertIsNone(bkm.has_forbidden_word(bkm.ONE_BODY_ZH))  # entry-only contract: no 保持 / 持续
        source = Path(bkm.__file__).read_text(encoding="utf-8")
        self.assertIn("+ ONE_BODY_ZH", source)


class EraScopeContractTest(unittest.TestCase):
    def test_contemporary_era_is_never_premodern(self):
        self.assertTrue(vcc.is_contemporary_era(BARCELONA))
        self.assertTrue(vcc.is_contemporary_era({"era_lock": "modern_urban"}))
        self.assertFalse(vcc.is_premodern_period(BARCELONA, dialogue_language="es"))
        # an old-town "imperial" word does not make a declared contemporary world pre-modern
        self.assertFalse(vcc.is_premodern_period({**BARCELONA, "production_design": "imperial old town"}))

    def test_spanish_modern_words_read_as_modern(self):
        self.assertFalse(vcc.is_premodern_period({"story_world": "la Barcelona moderna, imperio de un taller"}))

    def test_period_series_is_unchanged(self):
        self.assertTrue(vcc.is_premodern_period(SONG))
        self.assertFalse(vcc.is_contemporary_era(SONG))
        self.assertTrue(vcc.is_premodern_period({"story_world": "Joseon dynasty court"}))

    def test_keyframe_period_ban_shares_the_era_set(self):
        for era in vcc.CONTEMPORARY_ERA_LOCKS:
            self.assertIn(era, bkm._NO_PERIOD_BAN_ERAS)
        self.assertNotIn("EAST_ASIAN_PERIOD", bkm._NO_PERIOD_BAN_ERAS)

    def test_v2_period_lines_follow_the_era(self):
        self.assertFalse(v2.period_setting({"visual_culture_contract": BARCELONA, "dialogue_language": "es"}))
        self.assertTrue(v2.period_setting({"visual_culture_contract": SONG}))

    def test_q2_expectation_and_forbidden_set(self):
        from types import SimpleNamespace
        self.assertTrue(nalu_qa_common.contemporary_world({"visual_culture_contract": BARCELONA}))
        self.assertFalse(nalu_qa_common.contemporary_world({"visual_culture_contract": SONG}))
        self.assertFalse(nalu_qa_common.contemporary_world({}))
        terms = nalu_qa_common.Expectations.forbidden_terms(
            SimpleNamespace(contract={"visual_culture_contract": {**BARCELONA, "era_lock": "MODERN_URBAN"}},
                            shots={}))
        self.assertNotIn("汽车", terms)
        self.assertIn("armadura medieval", terms)
        song = nalu_qa_common.Expectations.forbidden_terms(
            SimpleNamespace(contract={"visual_culture_contract": SONG}, shots={}))
        self.assertIn("汽车", song)


def _rec(text, y, latin=True, forbidden=()):
    return {"text": text, "confidence": 0.95, "y_centre": y, "latin_chars": sum(c.isalpha() for c in text) if latin
            else 0, "forbidden_tokens": list(forbidden), "allowed": False}


class EraScopedQ2Test(unittest.TestCase):
    def _run(self, recognitions, contemporary, observed=()):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "f1.json"
            report.write_text(json.dumps({
                "recognitions": recognitions, "status": "FAIL" if recognitions else "PASS",
                "latin_chars": sum(r["latin_chars"] for r in recognitions),
                "critical_text_failures": sum(1 for r in recognitions if r["latin_chars"] or r["forbidden_tokens"])}))
            item = {"answers": {"no_anachronism_from_closed_set": "PASS", "no_burned_in_text_or_subtitle": "PASS",
                                "no_modern_object_in_period_world": "NOT_APPLICABLE"},
                    "observed": {"observed_text_strings": list(observed)}}
            rows = [{"frame": "f1.png", "report_path": str(report), "exit_code": 1}]
            return q2.build_period_verification(item, {}, rows, [], contemporary=contemporary)

    def test_contemporary_signage_fails_nothing(self):
        v, failures = self._run([_rec("HOTEL ROMA", 0.2), _rec("B 4821 KX", 0.45)], contemporary=True)
        self.assertEqual(failures, [])
        self.assertEqual(v["decision"], "PASS")
        self.assertEqual([r["text"] for r in v["scene_text_contemporary"]], ["HOTEL ROMA", "B 4821 KX"])

    def test_contemporary_subtitle_band_text_still_fails(self):
        _v, failures = self._run([_rec("HOTEL ROMA", 0.2), _rec("No me mires", 0.8)], contemporary=True)
        self.assertTrue(any("OCR_LATIN_CHARACTERS_PRESENT" in f for f in failures))
        self.assertTrue(any("OCR_BURNED_TEXT_IN_SUBTITLE_BAND" in f for f in failures))

    def test_contemporary_forbidden_term_still_fails(self):
        _v, failures = self._run([_rec("armadura medieval", 0.2, forbidden=("armadura medieval",))],
                                 contemporary=True)
        self.assertTrue(any("OCR_FORBIDDEN_TERM_VISIBLE" in f for f in failures))

    def test_period_series_signage_still_fails(self):
        _v, failures = self._run([_rec("HOTEL ROMA", 0.2)], contemporary=False)
        self.assertTrue(any("OCR_LATIN_CHARACTERS_PRESENT" in f for f in failures))


class EraScopedQ1Test(unittest.TestCase):
    def _run(self, recognitions, contemporary):
        report = {"recognitions": recognitions, "status": "FAIL" if recognitions else "PASS"}
        ocr = {"report": report, "exit_code": 1, "report_path": "r.json", "report_sha256": "0"}
        item = {"answers": {"no_anachronism_from_closed_set": "PASS", "no_burned_in_text_or_subtitle": "PASS"},
                "observed": {"observed_text_strings": []}}
        return q1.build_period_verification(item, {}, ocr, [], contemporary=contemporary)

    def test_contemporary_keyframe_signage_fails_nothing(self):
        v, failures = self._run([_rec("FARMACIA", 0.15)], contemporary=True)
        self.assertEqual(failures, [])
        self.assertEqual(v["scene_text_contemporary"][0]["text"], "FARMACIA")

    def test_contemporary_keyframe_band_text_still_fails(self):
        _v, failures = self._run([_rec("FARMACIA", 0.8)], contemporary=True)
        self.assertTrue(any("OCR_LATIN_CHARACTERS_PRESENT" in f for f in failures))

    def test_period_keyframe_signage_still_fails(self):
        _v, failures = self._run([_rec("FARMACIA", 0.15)], contemporary=False)
        self.assertTrue(any("OCR_LATIN_CHARACTERS_PRESENT" in f for f in failures))
        self.assertTrue(any("OCR_TEXT_NOT_REPORTED_BY_REVIEWER" in f for f in failures))


if __name__ == "__main__":
    unittest.main()
