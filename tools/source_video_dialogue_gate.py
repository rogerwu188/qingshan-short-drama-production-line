#!/usr/bin/env python3
"""Verify native dialogue (Mandarin by default, or English / Japanese / Korean / Spanish) and audio presence in one
harvested source clip."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

from tools.portable_runtime import language_whisper_model, resolve_media_binary, resolve_whisper_model
from tools import lang_profile as _lang
from tools.basic_dialogue_qa_policy import evaluate_dialogue_findings


ROOT = Path(__file__).resolve().parents[1]


def chinese(value: str) -> str:
    # Traditional -> Simplified on every comparison (unprimed whisper often answers in Traditional: 0899 E20
    # 2026-11-30 heard 「痛才剛起頭」 vs plan 「痛才刚起头」 and counted 剛/頭 as extra speech)
    return "".join(re.findall(r"[\u4e00-\u9fff]", _lang.t2s(value)))


def english_words(value: str) -> list[str]:
    # contractions compare as their expansion ("don't" == ASR "do not"; 1205 E17 2026-11-29)
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)*", _lang.expand_en_contractions(value.lower()))


#: languages normalised by lang_profile (kana -> hiragana / Hangul kept, Spanish accents folded); zh / en keep their
#: historical rules
PROFILE_LANGUAGES = ("ja", "ko", "es")


def words(value: str, language: str) -> list[str]:
    """Word tokens of a word language (en: contractions expanded; es: lower-case, accents folded, ¿¡ dropped)."""
    if language == "en":
        return english_words(value)
    return _lang.normalise(value, language).split()


def spoken(value: str, language: str = "zh") -> str:
    """Language-specific normalized speech text ("" means no speech)."""
    if language == "en":
        return " ".join(english_words(value))
    if language in PROFILE_LANGUAGES:
        return _lang.normalise(value, language)
    return chinese(value)


def recall(expected: str, actual: str, language: str = "zh") -> float:
    if _lang.is_word_language(language):
        expected_words, actual_words = words(expected, language), words(actual, language)
        if not expected_words:
            return 1.0
        matched = sum(
            block.size
            for block in SequenceMatcher(
                None, expected_words, actual_words, autojunk=False
            ).get_matching_blocks()
        )
        return matched / len(expected_words)
    if language in PROFILE_LANGUAGES:
        # character recall (ja: kana/kanji after katakana -> hiragana; ko: Hangul syllables, spaces dropped)
        expected_text, actual_text = spoken(expected, language), spoken(actual, language)
        if not expected_text:
            return 1.0
        if expected_text in actual_text:
            return 1.0
        matched = sum(block.size for block in SequenceMatcher(
            None, expected_text, actual_text, autojunk=False).get_matching_blocks())
        return matched / len(expected_text)
    expected_text, actual_text = chinese(expected), chinese(actual)
    if not expected_text:
        return 1.0
    if expected_text in actual_text:
        return 1.0
    matched = sum(
        block.size
        for block in SequenceMatcher(
            None, expected_text, actual_text
        ).get_matching_blocks()
    )
    return matched / len(expected_text)


# --------------------------------------------------------------------------- precision (1205 E17 2026-11-29)
#: H3 SPOKE prompt prose around the line ("Underneath we are sorry", "No. I am make the difference plain.
#: Underneath he how Gar trusted. Choice becomes the gift."); recall alone (were the planned words heard?) stayed
#: ~0.9.  Precision: the content words / characters heard BEYOND the planned line.  A 1:1 substitution of a similar
#: word is an ASR mishearing (Tilly / Telly), never "extra"; function words and fillers never count.
EN_FUNCTION_WORDS = frozenset((
    "a an the and or but so if then than to of in on at by for with from as into onto off up down out over is am are "
    "was were be been being do does did have has had will would shall should can could may might must not no yes "
    "oh uh um ah er hm hmm mm yeah okay ok well just i me my mine you your yours he him his she her hers it its we "
    "us our they them their this that these those there here what who whom which when where why how all some any "
    "very too also now let lets s").split())
#: Spanish function words / fillers, accent-folded like the normaliser ("si" = si / sí, "que" = que / qué)
ES_FUNCTION_WORDS = frozenset((
    "a al ante bajo con contra de del desde en entre hacia hasta para por segun sin sobre tras el la lo los las un "
    "una unos unas y e o u ni pero sino que si no ya muy mas menos tan tambien yo tu te me mi mis tus su sus nos "
    "os vos usted ustedes nosotros nosotras vosotros ellos ellas ella ello le les se este esta esto estos estas ese "
    "esa eso esos esas aqui ahi alli quien como donde cuando cual es soy eres somos sois son era fue ser estoy estas "
    "estamos estan he ha has han hemos habia hay ay oh eh ah uh um mm bueno vale pues").split())
ZH_FILLERS = frozenset("啊呃嗯哦噢呢吧呀嘛哈唉哎诶喔啦呐的了")
#: extra content words / characters (zh, ja, ko) above which a take carries unscripted speech
EXTRA_WORDS_TOLERANCE = 0
EXTRA_CHARS_TOLERANCE = 3
#: a planned sentence heard below this recall is missing from the take (LINE_INCOMPLETE)
SENTENCE_RECALL_MIN = 0.5
_SENTENCES = re.compile(r"(?<=[.!?。！？])\s*")


def _tokens(value: str, language: str) -> list[str]:
    if _lang.is_word_language(language):
        return words(value, language)
    return list(spoken(value, language))


def _similar(a: list[str], b: list[str], language: str) -> bool:
    word_language = _lang.is_word_language(language)
    joiner = " " if word_language else ""
    x, y = joiner.join(a), joiner.join(b)
    if not x or not y:
        return False
    return SequenceMatcher(None, x, y, autojunk=False).ratio() >= (0.6 if word_language else 0.5)


#: ASR fuzzy pinyin: initials / finals Mandarin speakers and Whisper confuse (zh/z, ch/c, sh/s, n/l, -n/-ng)
_FUZZY_INITIALS = (("zh", "z"), ("ch", "c"), ("sh", "s"), ("l", "n"))
_FUZZY_FINALS = (("ang", "an"), ("eng", "en"), ("ing", "in"))


def _fuzzy_pinyin(syllable: str) -> str:
    for long, short in _FUZZY_INITIALS:
        if syllable.startswith(long):
            syllable = short + syllable[len(long):]
            break
    for long, short in _FUZZY_FINALS:
        if syllable.endswith(long):
            return syllable[: -len(long)] + short
    return syllable


def homophone(planned: str, heard: str) -> bool:
    """Whether two Chinese characters sound alike (tone-less pinyin, any reading, fuzzy initials / finals) -- an ASR
    mishearing of the planned character, never unscripted speech.  False without pypinyin (the engine venv ships
    it; pyproject ``asr`` extra), so the old strict count stays."""
    if planned == heard:
        return True
    try:
        from pypinyin import Style, pinyin
    except ModuleNotFoundError:  # pragma: no cover - pypinyin ships with the engine venv
        return False
    def readings(char: str) -> set[str]:
        rows = pinyin(char, style=Style.NORMAL, heteronym=True, errors="ignore")
        return {_fuzzy_pinyin(r) for r in rows[0]} if rows else set()
    return bool(readings(planned) & readings(heard))


def _content(tokens: list[str], language: str) -> list[str]:
    if _lang.is_word_language(language):
        function_words = EN_FUNCTION_WORDS if language == "en" else ES_FUNCTION_WORDS
        return [t for t in tokens if t not in function_words and not t.isdigit()]
    return [t for t in tokens if t not in ZH_FILLERS]


def speech_precision(expected: str, actual: str, language: str = "zh") -> dict:
    """Extra speech beyond the planned line(s) and planned sentences that are missing, measured on one ASR transcript.

    ``extra``: heard content tokens matched by no planned token (inserted, or replacing a planned token they do not
    resemble); ``missing_sentences``: planned sentences whose own recall is below SENTENCE_RECALL_MIN.  ``verdict``
    EXTRA_SPEECH when extra content exceeds the tolerance (English: any unplanned content word of 3+ letters that is
    no echo of a planned word; zh / ja / ko: more than EXTRA_CHARS_TOLERANCE characters), LINE_INCOMPLETE when a
    planned sentence is missing, else CLEAN.  Pure."""
    language = str(language or "zh").lower()[:2]
    word_language = _lang.is_word_language(language)  # en / es: word tokens, the English rules below
    exp, got = _tokens(expected, language), _tokens(actual, language)
    out = {"language": language, "expected_tokens": len(exp), "heard_tokens": len(got), "extra": [],
           "missing_sentences": [], "verdict": "CLEAN"}
    if not exp or not got:
        return out
    extra: list[str] = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, exp, got, autojunk=False).get_opcodes():
        if op == "insert":
            extra.extend(got[j1:j2])
        elif op == "replace" and not _similar(exp[i1:i2], got[j1:j2], language):
            if word_language and i2 - i1 == j2 - j1 == 1:
                # one word for one word is a mishearing unless the heard word is far longer ("Matty" ->
                # "Underneath": a prompt word spoken in its place)
                if len(got[j1]) < max(len(exp[i1]) * 1.6, len(exp[i1]) + 4):
                    continue
            if not word_language and i2 - i1 == j2 - j1 == 1:
                # zh / ja / ko: one character heard in place of one planned character is a near-homophone
                # mishearing (佛珠 -> 符珠, 谈好 -> 躺好; 0899 E20 2026-11-30), never unscripted speech
                continue
            if language == "zh" and i2 - i1 == j2 - j1:
                # a run of characters heard in place of as many planned ones: only the characters that do not sound
                # like their planned counterpart can be unscripted (焚骨宴 E08 VU-005 2026-12-10: 搪塞 -> 糖色 and
                # 数记经手 -> 树寄精手 counted 5 "extra" characters and bought a paid redo of a clean take)
                extra.extend(h for p, h in zip(exp[i1:i2], got[j1:j2]) if not homophone(p, h))
                continue
            extra.extend(got[j1:j2])
    extra = _content(extra, language)
    if word_language:  # a cut-off fragment ("ga...") or an ASR echo of a planned word is not unscripted speech
        planned = set(exp)
        extra = [t for t in extra if len(t) >= 3 and t not in planned and not any(t in w for w in planned)]
    if word_language:
        limit = EXTRA_WORDS_TOLERANCE
    else:
        limit = EXTRA_CHARS_TOLERANCE
    missing = []
    sentences = [x for x in _SENTENCES.split(str(expected or "")) if _tokens(x, language)]
    if len(sentences) > 1:
        heard_like = _sound_recalls(sentences, actual) if language == "zh" else [0.0] * len(sentences)
        for sentence, by_sound in zip(sentences, heard_like):
            # HOMOPHONE_LINE_MATCH_V1: a sentence the ASR wrote in same-sounding characters (按府规 -> 案服归) was
            # spoken; only a sentence missing in both counts is missing
            if recall(sentence, actual, language) < SENTENCE_RECALL_MIN and by_sound < SENTENCE_RECALL_MIN:
                missing.append(sentence.strip())
    out.update(extra=extra, extra_count=len(extra), tolerance=limit, missing_sentences=missing,
               verdict="EXTRA_SPEECH" if len(extra) > limit else "LINE_INCOMPLETE" if missing else "CLEAN")
    return out


def _sound_recalls(sentences: list[str], actual: str) -> list[float]:
    """Each planned sentence's recall in one same-sound alignment against the transcript (tools/zh_homophone);
    zeros when the helper is unavailable (the strict count stays)."""
    try:
        try:
            from tools import zh_homophone as _zh  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover - flat sys.path
            import zh_homophone as _zh  # type: ignore  # noqa: PLC0415
        return _zh.sentence_recalls(sentences, actual)
    except Exception:  # noqa: BLE001 - a measurement helper never breaks the gate
        return [0.0] * len(sentences)


def transcription_prompt(expected: str, language: str = "zh") -> str:
    """Keep punctuation-only cues from turning into Whisper hallucinations."""
    if _lang.is_word_language(language):  # en / es: the authored words, accents and ¿¡ kept
        return " ".join(expected.split())
    if language in PROFILE_LANGUAGES:
        # the authored text itself (kana/kanji or Hangul with its spaces), punctuation stripped
        return " ".join(re.sub(r"[^\w\s]", " ", expected).split())
    return chinese(expected)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dialogue_rows(payload: object) -> list[dict]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("dialogue") or payload.get("rows") or payload.get("lines") or []
    else:
        rows = []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("dialogue rows must be an array of objects")
    return rows


def probe(video: Path, ffprobe: Path) -> dict:
    process = subprocess.run(
        [
            str(ffprobe),
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(video),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(process.stdout)


def evaluate(
    video: Path,
    rows: list[dict],
    *,
    probe_payload: dict,
    transcript: str,
    segments: list[dict],
    minimum_recall: float,
    require_no_dialogue: bool = False,
    language: str = "zh",
) -> dict:
    failures: list[str] = []
    english = _lang.is_word_language(language)  # en / es: words joined by spaces
    # ja / ko / es report the language-neutral codes English uses ("mandarin" would be wrong)
    neutral_codes = english or language in PROFILE_LANGUAGES
    streams = probe_payload.get("streams") or []
    video_stream = any(row.get("codec_type") == "video" for row in streams)
    audio_stream = any(row.get("codec_type") == "audio" for row in streams)
    duration = float((probe_payload.get("format") or {}).get("duration") or 0)
    if not video_stream:
        failures.append("video_stream_missing")
    if not audio_stream:
        failures.append("audio_stream_missing")
    expected_ids = [
        str(row.get("dia_id") or row.get("dialogue_id") or "").strip()
        for row in rows
    ]
    expected_texts = [
        str(row.get("spoken_text") or row.get("text") or "").strip()
        for row in rows
    ]
    if rows and (any(not value for value in expected_ids) or len(set(expected_ids)) != len(expected_ids)):
        failures.append("dialogue_ids_missing_or_duplicate")
    if rows and any(not spoken(value, language) for value in expected_texts):
        failures.append("expected_text_missing" if neutral_codes else "expected_mandarin_text_missing")
    expected = (" " if english else _lang.profile(language).joiner if language in PROFILE_LANGUAGES
                else "").join(expected_texts)
    score = recall(expected, transcript, language)
    if rows and not spoken(transcript, language):
        failures.append("native_speech_missing" if neutral_codes else "native_mandarin_speech_missing")
    elif rows and score < minimum_recall:
        failures.append(f"dialogue_recall_below_threshold:{score:.3f}")
    if require_no_dialogue and spoken(transcript, language):
        failures.append(
            "unexpected_native_speech_present"
            if neutral_codes
            else "unexpected_native_mandarin_speech_present"
        )
    if rows and segments and float(segments[-1].get("end") or 0) >= duration - 0.05:
        failures.append("dialogue_tail_clipped_or_unverified")
    return {
        "status": "PASS" if not failures else "FAIL",
        "video_stream": video_stream,
        "audio_stream": audio_stream,
        "duration_seconds": round(duration, 3),
        "dialogue_required": bool(rows),
        "no_dialogue_required": require_no_dialogue,
        "dialogue_ids": expected_ids,
        "expected_text": expected,
        "transcript": transcript,
        "segments": segments,
        "recall_score": round(score, 3),
        "minimum_recall": minimum_recall,
        "dialogue_difference_policy": evaluate_dialogue_findings(
            ["ASR_TEXT_MISMATCH"]
            if rows
            and spoken(transcript, language)
            and spoken(expected, language) != spoken(transcript, language)
            else []
        ),
        "language": language,
        "asr_recall_is_diagnostic_not_phonetic_proof": True,
        "automatic_regeneration_from_asr_alone_allowed": False,
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--dialogue-json", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model")
    parser.add_argument("--ffprobe")
    parser.add_argument("--minimum-recall", type=float, default=0.55)
    parser.add_argument("--require-no-dialogue", action="store_true")
    parser.add_argument("--language", choices=_lang.LANGUAGES, default="zh")
    args = parser.parse_args()
    video = args.video.expanduser().resolve()
    if not video.is_file():
        raise SystemExit(f"video not found: {video}")
    payload = json.loads(args.dialogue_json.read_text(encoding="utf-8"))
    rows = dialogue_rows(payload)
    ffprobe, ffprobe_source = resolve_media_binary(
        "ffprobe", explicit=args.ffprobe, root=ROOT
    )
    probe_payload = probe(video, ffprobe)
    transcript = ""
    segments_payload: list[dict] = []
    model_source = "not_required"
    model_ref = None
    if (rows or args.require_no_dialogue) and any(
        row.get("codec_type") == "audio" for row in probe_payload.get("streams") or []
    ):
        # ja prefers a locally installed "medium" (owner 2026-11-18); zh / en / ko resolve exactly as before
        model_ref, model_source = (language_whisper_model(args.language, args.model)
                                   if args.language in PROFILE_LANGUAGES else resolve_whisper_model(args.model))
        from faster_whisper import WhisperModel

        model = WhisperModel(model_ref, device="cpu", compute_type="int8")
        joiner = " " if _lang.is_word_language(args.language) else _lang.profile(args.language).joiner
        expected = joiner.join(
            str(row.get("spoken_text") or row.get("text") or "") for row in rows
        )
        segments, _ = model.transcribe(
            str(video),
            language=args.language,
            vad_filter=True,
            beam_size=5,
            initial_prompt=transcription_prompt(expected, args.language),
        )
        segments_payload = [
            {
                "start": round(segment.start, 3),
                "end": round(segment.end, 3),
                "text": segment.text.strip(),
            }
            for segment in segments
        ]
        transcript = joiner.join(row["text"] for row in segments_payload)
    report = evaluate(
        video,
        rows,
        probe_payload=probe_payload,
        transcript=transcript,
        segments=segments_payload,
        minimum_recall=args.minimum_recall,
        require_no_dialogue=args.require_no_dialogue,
        language=args.language,
    )
    report.update(
        {
            "schema": "qingshan.source_video_native_dialogue_gate.v1",
            "video": str(video),
            "video_sha256": sha256(video),
            "dialogue_contract": str(args.dialogue_json.expanduser().resolve()),
            "runtime": {
                "ffprobe": str(ffprobe),
                "ffprobe_source": ffprobe_source,
                "whisper_model": model_ref,
                "whisper_model_source": model_source,
            },
        }
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"status": report["status"], "out": str(args.out)}, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    try:  # low-memory boxes (nalu_lowmem): one heavy QA process at a time; never blocks a tool from running
        import sys as _s
        _s.path.append(str(Path(__file__).resolve().parents[1] / "lines/nalu/runtime/tools"))
        import nalu_lowmem as _lowmem
        _lowmem.hold_for_process("source_video_dialogue_gate")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
