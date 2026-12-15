#!/usr/bin/env python3
"""Spanish dialogue (dialogue_language "es", project.language "es-ES", 2026-12-14): the lang_profile entry, word
counting with accented letters, the accent-folding ASR normaliser, H3 tags, subtitles, voices, intake of a Korean
novel for a Spanish-dialogue series and a sample of the word-language branches.  zh / en / ja / ko keep their values
(asserted beside each es case)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for _path in (str(ROOT), str(NALU_TOOLS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def reuse(name: str):
    """The already-imported module (or a normal import): never a second copy that replaces another test's module."""
    return importlib.import_module(name)


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lang = load("lang_profile", NALU_TOOLS / "lang_profile.py")
gate = load("source_video_dialogue_gate", ROOT / "tools/source_video_dialogue_gate.py")
burnin = load("build_burnin_subtitles", NALU_TOOLS / "build_burnin_subtitles.py")
speech_rate = load("speech_rate_check", NALU_TOOLS / "speech_rate_check.py")
prompt_rules = load("nalu_prompt_rules", NALU_TOOLS / "nalu_prompt_rules.py")
title = load("nalu_opening_title", NALU_TOOLS / "nalu_opening_title.py")
media = load("nalu_media_tools", NALU_TOOLS / "nalu_media_tools.py")
voice_gender = reuse("voice_gender")
stm = reuse("subtitle_text_match")
bili = reuse("bili_adaptation_check")

from tools import dialogue_cut_safety, dialogue_register_gate, dialogue_tail_trim  # noqa: E402
from tools import final_cut_audience_detectors, h3_provider_english_contract, h3_provider_prompt_renderer  # noqa: E402
from tools import intake_source_text, multimodal_character_binding_guard, performance_cut, series_poster  # noqa: E402
from tools import visual_culture_contract, voice_over_narration, voice_reference_sample  # noqa: E402
from tools import lang_profile as tools_lang  # noqa: E402

ES = "¿Qué haces aquí? ¡También te esperé!"  # 6 words, accented letters inside words


class ProfileTests(unittest.TestCase):
    def test_spanish_profile_values(self) -> None:
        self.assertEqual(lang.LANGUAGES, ("zh", "en", "ja", "ko", "es"))
        es = lang.profile("es-ES")
        self.assertEqual((es.code, es.locale, es.unit, es.joiner, es.whisper, es.whisper_model, es.h3_tag),
                         ("es", "es-ES", "word", " ", "es", "small", "Spanish"))
        self.assertEqual(es.endcard, "CONTINUARÁ")
        self.assertEqual(lang.episode_label(3, "es"), "EPISODIO 03")
        self.assertTrue(2.8 <= es.rate <= 3.0)
        self.assertFalse(es.is_cjk)
        self.assertEqual(lang.profile("en").rate, 2.7)  # en unchanged

    def test_word_language_helpers(self) -> None:
        self.assertTrue(lang.is_word_language("es") and lang.is_word_language("en-US"))
        self.assertFalse(any(lang.is_word_language(c) for c in ("zh", "ja", "ko", None, "fr")))
        self.assertEqual(lang.WORD_LANGUAGES, ("en", "es"))
        self.assertEqual(lang.PROFILE_LANGUAGES, ("ja", "ko", "es"))
        self.assertEqual(tools_lang.profile("es").h3_tag, "Spanish")

    def test_word_count_keeps_accented_letters_inside_words(self) -> None:
        self.assertEqual(lang.speech_units(ES, "es"), 6)
        self.assertEqual(lang.speech_units("ÑANDÚ, Pingüino y l'agua", "es"), 4)
        self.assertEqual(lang.speech_units("también", "en"), 2)  # the English regex is untouched

    def test_normaliser_folds_accents_and_drops_inverted_marks(self) -> None:
        self.assertEqual(lang.normalise("¿QUÉ pasó, niño? ¡Está bien!", "es"), "que paso nino esta bien")
        self.assertEqual(lang.normalise("¿Qué?", "es"), lang.normalise("que", "es"))
        self.assertEqual(lang.normalise("I'm", "en"), "i am")  # en unchanged

    def test_calibration_sentences(self) -> None:
        es = lang.profile("es")
        for text in es.calibration:
            self.assertIn("¿", text)
            self.assertIn("¡", text)
            self.assertTrue(3 <= lang.speech_units(text, "es") / es.rate <= 10, text)
        self.assertTrue(es.reference_floor < es.reference_ceiling)
        self.assertEqual(lang.split_speaker("Lucía: " + ES, "es")[2].strip(), ES)

    def test_tables_that_mirror_the_profile_agree(self) -> None:
        self.assertEqual(h3_provider_prompt_renderer.DIALOGUE_LANGUAGE_TAGS,
                         {c: p.h3_tag for c, p in lang.PROFILES.items()})
        src = (NALU_TOOLS / "nalu_pipeline.py").read_text(encoding="utf-8")
        ns: dict = {}
        exec(src[src.index("DIALOGUE_LANGUAGES"):].split("\n", 1)[0], ns)
        exec(src[src.index("DIALOGUE_LANGUAGE_LOCALES"):].split("\n", 1)[0], ns)
        for name in ("_dialogue_language_code", "resolve_dialogue_language"):
            i = src.index(f"def {name}(")
            exec("from typing import Any\n" + src[i:src.index("\n\n\n", i)], ns)
        self.assertEqual(ns["DIALOGUE_LANGUAGES"], lang.LANGUAGES)
        self.assertEqual(ns["DIALOGUE_LANGUAGE_LOCALES"], {c: p.locale for c, p in lang.PROFILES.items()})
        resolve = ns["resolve_dialogue_language"]
        self.assertEqual(resolve({"dialogue_language": "es"}, None), "es")  # never coerced to zh
        self.assertEqual(resolve({}, {"project": {"language": "es-ES"}}), "es")


class AsrTests(unittest.TestCase):
    def test_recall_and_precision_are_word_based_and_accent_blind(self) -> None:
        self.assertEqual(gate.recall("¿Qué haces aquí?", "que haces aqui", "es"), 1.0)
        self.assertEqual(gate.spoken("¡También!", "es"), "tambien")
        report = gate.speech_precision("¿Qué haces aquí?", "Qué haces aquí", "es")
        self.assertEqual(report["verdict"], "CLEAN")
        report = gate.speech_precision("¿Qué haces aquí?", "Qué haces aquí debajo despacio", "es")
        self.assertEqual(report["verdict"], "EXTRA_SPEECH")
        self.assertEqual(gate.transcription_prompt("¿Qué  haces?", "es"), "¿Qué haces?")

    def test_language_neutral_codes(self) -> None:
        payload = {"streams": [{"codec_type": "video"}, {"codec_type": "audio"}], "format": {"duration": "4"}}
        out = gate.evaluate(Path("x.mp4"), [{"dia_id": "D1", "spoken_text": ES}], probe_payload=payload,
                            transcript="", segments=[], minimum_recall=0.55, language="es")
        self.assertIn("native_speech_missing", out["failures"])

    def test_cut_safety_and_timing_count_words(self) -> None:
        seconds = dialogue_cut_safety.estimated_spoken_seconds("Lucía: " + ES, language="es")
        self.assertAlmostEqual(seconds, round(6 / lang.profile("es").rate + 2 * 0.16, 3))
        self.assertEqual(prompt_rules.dialogue_timing_language(ES, "es-ES"), "es")
        self.assertIsNone(prompt_rules.dialogue_timing_language("Go now.", "en"))
        self.assertGreater(prompt_rules.dialogue_min_seconds("Lucía：" + ES, None, "es"), 2.0)
        self.assertEqual(multimodal_character_binding_guard._dialogue_length(ES, "es"), 6)

    def test_speech_rate_units(self) -> None:
        self.assertEqual(speech_rate.spoken_count(ES, "es"), 6)
        summary = speech_rate.episode_summary([{"spoken_chars": 20, "speech_seconds": 10, "measured_cps": 2.0}], "es")
        self.assertEqual(summary["rate_unit"], "words_per_second")
        self.assertTrue(summary["below_episode_min"])

    def test_readback_normalisation(self) -> None:
        norm = final_cut_audience_detectors.normalise_subtitle_text
        self.assertEqual(norm("¿Qué pasó?", "es"), norm("que paso", "es"))
        self.assertEqual(final_cut_audience_detectors.cue_similarity("quepaso", "quepaso", "es"), 1.0)

    def test_trim_tokens_fold_accents(self) -> None:
        self.assertEqual(dialogue_tail_trim._words("¡También pasó!"), ["tambien", "paso"])
        self.assertEqual(performance_cut.script_tokens(["Lucía：¿Qué pasó?"], False), ["que", "paso"])


class H3Tests(unittest.TestCase):
    BINDING = {"provider_entity_label": "Subject 1", "subject_token": "S1", "image_slot": "@Image1",
               "speaker_slot": "S1", "audio_slot": "@Audio1", "visible_speaker": True}

    def test_beat_emits_the_spanish_tag(self) -> None:
        translated = {"entry_state": "standing", "primary_action": "turns.", "exit_state": "still"}
        line, _evidence = h3_provider_prompt_renderer._beat(
            {"source_index": 1, "start_seconds": 0, "end_seconds": 3, "dialogue": "Lucía: " + ES}, translated,
            dialogue_binding=self.BINDING, language="es")
        self.assertIn(f"<d>[Spanish] {ES}</d>", line)

    def test_spanish_tag_passes_the_boundary_and_leaks_still_fail(self) -> None:
        ok = h3_provider_english_contract.validate_h3_provider_text_boundary(
            f"Subject 1 says <d>[Spanish] {ES}</d>.", source_id="U1")
        self.assertEqual(ok["status"], "PASS", ok["failures"])
        leak = h3_provider_english_contract.validate_h3_provider_text_boundary(
            f"김민준 says <d>[Spanish] {ES}</d>.", source_id="U1")
        self.assertIn("H3_CJK_OUTSIDE_DIALOGUE:U1", leak["failures"])

    def test_continuation_fragments_are_spaced(self) -> None:
        part = h3_provider_prompt_renderer._dialogue_partition
        self.assertEqual(part("Lucía: ¿Qué haces\nLucía: aquí?", "es")[2], "¿Qué haces aquí?")

    def test_visual_lock_is_the_authored_world(self) -> None:
        self.assertTrue(visual_culture_contract.is_authored_world(None, dialogue_language="es-ES", episode_number=60))

    def test_voice_over_contract_language(self) -> None:
        self.assertEqual(voice_over_narration.contract_language({"dialogue_language": "es-ES"}), "es")
        self.assertEqual(voice_over_narration.partition_line("Lucía: hola", "es")[0], "Lucía")


class SubtitleAndTitleTests(unittest.TestCase):
    def test_subtitle_speech_weight_and_wrap(self) -> None:
        self.assertEqual(burnin.speech("¿Qué pasó?", "es"), "que paso")
        self.assertEqual(burnin.weight(ES, "es"), 6)
        cues = burnin.split_cues("¿Qué haces aquí tan tarde? ¡También te esperé toda la noche!",
                                 lambda t: len(t) <= 30, "es")
        self.assertGreater(len(cues), 1)
        self.assertTrue(all(" " not in c[:1] for c in cues))

    def test_title_and_fonts(self) -> None:
        self.assertEqual(title.title_lines({"title": "La espera", "episode_title": "Reencuentro"}, "E03", "es"),
                         ("La espera", "EPISODIO 03 · Reencuentro"))
        with tempfile.TemporaryDirectory() as tmp:
            face = Path(tmp) / "latin.ttf"
            face.write_bytes(b"x")
            font, source = media.resolve_language_font("es", environ={"QINGSHAN_LATIN_FONT": str(face)})
            self.assertEqual(source, "QINGSHAN_LATIN_FONT")
        style = series_poster.style_for("romance", "", "es-ES")
        self.assertEqual(style["language"], "es")
        self.assertEqual(style["fonts"], series_poster.style_for("romance", "", "en")["fonts"])

    def test_ocr_match_folds_latin_accents_only(self) -> None:
        self.assertEqual(stm.strict_normalise("¿Qué pasó, niño?"), stm.strict_normalise("Que paso nino"))
        self.assertEqual(stm.fold_latin("が"), "が")  # kana dakuten is never decomposed
        self.assertEqual(stm.fold_latin("走吧"), "走吧")


class VoiceTests(unittest.TestCase):
    def test_spanish_system_voices_have_their_gender(self) -> None:
        table = voice_gender.SYSTEM_VOICE_GENDER
        self.assertEqual(table["Spanish_SereneWoman"], voice_gender.FEMALE)
        self.assertEqual(table["Spanish_ReservedYoungMan"], voice_gender.MALE)
        self.assertNotIn("Spanish_StrictBoss", table)  # gender not settled by the name
        pool = voice_gender.candidate_pool("es")
        self.assertTrue(pool and all(row["voice_id"].startswith("Spanish_") for row in pool))

    def test_recast_never_reaches_a_zh_or_en_catalog_voice(self) -> None:
        catalog = [{"voice_id": "zh_female_1", "gender": "female", "language": "zh"},
                   {"voice_id": "en_female_1", "gender": "female", "language": "en"},
                   {"voice_id": "untagged_female", "gender": "female"}]
        pick = voice_gender.pick_recast("female", "es", age=27, catalog=catalog)
        self.assertTrue(pick["voice_id"].startswith("Spanish_"))
        persona = reuse("voice_persona")
        self.assertEqual(persona.rank_voices(set(), catalog, gender="female", language="es"), [])

    def test_reference_sample(self) -> None:
        self.assertEqual(voice_reference_sample.CALIBRATION_SENTENCES["es"], lang.PROFILES["es"].calibration)
        out = voice_reference_sample.calibration_sample({"speed": 1.0}, [], "es")
        self.assertEqual(out["sample_text"], lang.PROFILES["es"].calibration[0])
        self.assertTrue(3 <= out["estimated_duration_seconds"] <= 10)
        self.assertEqual(voice_reference_sample._script_language("¿Dónde estás?"), "es")
        self.assertEqual(voice_reference_sample._script_language("Where are you?"), "en")


class IntakeTests(unittest.TestCase):
    KO_TEXT = "제1장 만남\n그는 오랫동안 기다렸다. 비가 내리는 거리에서 혼자.\n제2장 이별\n그리고 그녀는 오지 않았다.\n" * 3

    def test_dialogue_language_hint_never_overrides_a_korean_text(self) -> None:
        self.assertEqual(intake_source_text.source_language(self.KO_TEXT, "es"), "ko")
        self.assertEqual(intake_source_text.source_language(self.KO_TEXT, None), "ko")
        zh = "第一章 开始\n他在雨里等了很久。\n" * 5
        self.assertEqual(intake_source_text.source_language(zh, "en"), "en")  # historical en behaviour kept

    def test_cli_korean_source_spanish_dialogue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "novel.txt"
            src.write_text(self.KO_TEXT, encoding="utf-8")
            done = subprocess.run([sys.executable, str(ROOT / "tools/intake_source_text.py"), "--input", str(src),
                                   "--work", "w", "--out", tmp, "--language", "es", "--to-simplified"],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            index = json.loads((Path(tmp) / "w/SOURCE_INDEX.json").read_text(encoding="utf-8"))
            chapter = (Path(tmp) / "w/as_delivered/ch0001.md").read_text(encoding="utf-8")
        self.assertEqual((index["source_language"], index["language_hint"], index["simplified_copy"],
                          index["chapters_found"]), ("ko", "es", False, 2))
        self.assertIn("그는 오랫동안 기다렸다", chapter)


class WriterAndCraftTests(unittest.TestCase):
    def test_register_and_report_lexicon(self) -> None:
        policy = json.loads((ROOT / "configs/DIALOGUE_REGISTER_V1.json").read_text(encoding="utf-8"))
        self.assertEqual(dialogue_register_gate.verbatim_min_run_for("es-ES", policy), 30)
        self.assertEqual(dialogue_register_gate.verbatim_min_run_for("en", policy), 30)
        lexicon = bili.report_lexicon("es")
        self.assertIn("tú", lexicon["second_person"])
        self.assertEqual(bili.classify_line({"text": "¿Tú sabes dónde está?"}, "es", lexicon, []), "SPEECH")

    def test_screenplay_compile_rules(self) -> None:
        sc = reuse("screenplay_compile")
        self.assertTrue(sc._english("es-ES") and sc._english("en") and not sc._english("ko"))
        self.assertGreater(sc.line_fit_seconds(ES, "es"), sc.line_fit_seconds("¿Qué?", "es"))
        self.assertGreater(sc._cut_dialogue_seconds("Lucía：" + ES, "es"), 1.5)

    def test_writer_dispatch_note_only_for_spanish(self) -> None:
        writer = reuse("opus_screenplay_writer")
        self.assertIn("¿…? ¡…!", writer.DIALOGUE_LANGUAGE_WRITER_NOTES["es"])
        self.assertEqual(set(writer.DIALOGUE_LANGUAGE_WRITER_NOTES), {"es"})

    def test_bgm_family(self) -> None:
        bgm = reuse("nalu_bgm_default")
        self.assertEqual(bgm.detect_family({"dialogue_language": "es"})[0], "western_en")
        self.assertEqual(bgm.detect_family({"dialogue_language": "ko"})[0], "modern_urban")

    def test_review_prompt_names_spanish_only_for_spanish(self) -> None:
        review = reuse("gemini_review_passes")
        es = review.build_pass_prompt("C", duration=90, context={"dialogue_language": "es"})
        zh = review.build_pass_prompt("C", duration=90, context={})
        self.assertIn("西班牙语", es)
        self.assertNotIn("西班牙语", zh)

    def test_fixups_write_the_locale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "runtime").mkdir()
            subprocess.run([sys.executable, str(ROOT / "skills/nalu-claude-code/scripts/apply_runtime_fixups.py"),
                            "--runtime-root", tmp, "--language", "es"], check=True, capture_output=True)
            cfg = json.loads((Path(tmp) / "qingshan.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["project"]["language"], "es-ES")



class PlanCompileLanguageTests(unittest.TestCase):
    """El hombre de España E01 (2026-12-15): plan_compile.sh mapped every non-en language to zh, so S5's planning
    compile timed Spanish lines on the Chinese path (DIALOGUE_CANNOT_FIT_BEFORE_SAFE_CUT)."""

    def resolve(self, contract_lang, project_lang=None):
        script = (ROOT / "skills" / "nalu-claude-code" / "scripts" / "plan_compile.sh").read_text(encoding="utf-8")
        code = script.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            contract, cfg = Path(tmp) / "c.json", Path(tmp) / "q.json"
            contract.write_text(json.dumps({"dialogue_language": contract_lang} if contract_lang else {}))
            cfg.write_text(json.dumps({"project": {"language": project_lang}} if project_lang else {}))
            out = subprocess.run([sys.executable, "-c", code, str(contract), str(cfg)], capture_output=True, text=True)
        return out.stdout.strip()

    def test_every_supported_language_passes_through(self):
        self.assertEqual(self.resolve("es"), "es")
        self.assertEqual(self.resolve(None, "es-ES"), "es")
        self.assertEqual(self.resolve("ja_JP"), "ja")
        self.assertEqual(self.resolve("ko"), "ko")
        self.assertEqual(self.resolve("en-US"), "en")
        self.assertEqual(self.resolve(None, "zh-CN"), "zh")
        self.assertEqual(self.resolve("fr"), "zh")
        self.assertEqual(self.resolve(None), "zh")

if __name__ == "__main__":
    unittest.main()
