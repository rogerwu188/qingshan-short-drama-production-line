#!/usr/bin/env python3
"""One profile per spoken-dialogue language (zh / en / ja / ko / es).

Before 2026-11-18 every language-aware site was an ``== "en"`` / else-Chinese binary and
``nalu_pipeline.resolve_dialogue_language`` silently coerced any other language to zh, so a Japanese
or Korean series counted 0 spoken units (Korean) or only its kanji (Japanese), normalised ASR text
to Han only (Korean expected text became "" and failed everywhere), and drew 第N集 on its title card.

This module is the single source for what a language needs:
  * the speech-character regex and the counting unit (``char`` = one character / syllable,
    ``word`` = one Latin word),
  * a speech rate (units per second) for timing estimates and reference reads,
  * the speaker separator(s) of ``speaker：line``, the joiner between fragments,
  * an ASR normaliser, the Whisper language code and the preferred Whisper model,
  * the H3 ``<d>[Tag]`` dialogue tag, the episode label, the end-card text,
    the voice-locale text and calibration sentences for reference reads.

Existing zh / en call sites keep their own historical regexes (they differ slightly per site and the
zh / en output must stay byte-identical); ja / ko and every new site route through here.
Pure data and functions: no I/O at import, no third-party imports.
"""
from __future__ import annotations

import importlib.util as _importlib_util
import re
import sys as _sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path as _Path
from typing import Any, Callable

#: every dialogue language the production path supports ("zh" is the historical default)
LANGUAGES = ("zh", "en", "ja", "ko", "es")
DEFAULT_LANGUAGE = "zh"

# --------------------------------------------------------------------------- character classes
HAN = "㐀-䶿一-鿿豈-﫿"
#: hiragana (no ゛゜ combining marks), katakana incl. ー (spoken: lengthens the vowel), 々 iteration mark,
#: half-width katakana; ・ (U+30FB, the name middle dot) is punctuation and excluded
KANA = "ぁ-ゖゝ-ゟァ-ヺー-ヿㇰ-ㇿｦ-ﾝ"
HANGUL = "가-힣ᄀ-ᇿㄱ-ㆎ"

#: any CJK speech character (Han, kana, Hangul): the "is this East-Asian script" test that the zh-only
#: ``[一-鿿]`` checks used to be
CJK_SPEECH_RE = re.compile(f"[{HAN}{KANA}々{HANGUL}]")
HAN_RE = re.compile(f"[{HAN}]")
KANA_RE = re.compile(f"[{KANA}]")
HANGUL_RE = re.compile(f"[{HANGUL}]")
EN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*")
#: Latin letters incl. the Latin-1 accented ones (á é í ó ú ü ñ ç à è ... upper and lower case; × ÷ excluded)
LATIN_LETTERS = "A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff"
#: one Latin word, accented letters included ("también", "Ñandú", "l'amour"): the Spanish speech unit
LATIN_WORD_RE = re.compile(f"[{LATIN_LETTERS}0-9]+(?:['’][{LATIN_LETTERS}0-9]+)*")


def _katakana_to_hiragana(text: str) -> str:
    return "".join(chr(ord(ch) - 0x60) if "ァ" <= ch <= "ヶ" else ch for ch in text)


# --------------------------------------------------------------------------- Traditional -> Simplified
def _load_t2s():
    """The vendored character table (``zh_t2s.py`` next to this file), loaded by path: this module is itself
    loaded by path under two names (``lang_profile`` / ``nalu_lang_profile_impl``), so no sys.path assumption."""
    name = "nalu_zh_t2s_table"
    module = _sys.modules.get(name)
    if module is None:
        spec = _importlib_util.spec_from_file_location(name, _Path(__file__).resolve().with_name("zh_t2s.py"))
        module = _importlib_util.module_from_spec(spec)
        _sys.modules[name] = module
        spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module.t2s


_T2S: Callable[[Any], str] | None = None  # loaded on first use (no I/O at import)


def t2s(text: Any) -> str:
    """Traditional -> Simplified, one character for one character (vendored OpenCC table; no third-party import).
    For COMPARISON only: unprimed faster-whisper often answers Mandarin in Traditional characters (0899 E20
    2026-11-30: heard 「痛才剛起頭」 vs plan 「痛才刚起头」 counted 剛/頭 as unscripted speech).  Fold both sides."""
    global _T2S
    if _T2S is None:
        _T2S = _load_t2s()
    return _T2S(text)


# --------------------------------------------------------------------------- normalisers (ASR comparison)
def _norm_zh(text: str) -> str:
    return "".join(re.findall(r"[一-鿿]", t2s(text)))


#: English contractions, expanded for COMPARISON only (1205 E17 2026-11-29: the writer spelled every contraction out --
#: "Do not call it a mistake", "I am not ready" -- and the dialogue reads stiff).  A written "don't" and an ASR "do
#: not" (or the reverse) are the same words, and expanding a contraction must never be a way past the source-verbatim
#: check.  The spoken / displayed text keeps its apostrophes; only comparison forms call this.
_EN_CONTRACTIONS = (
    (re.compile(r"\b(won)'t\b", re.I), "will not"), (re.compile(r"\b(shan)'t\b", re.I), "shall not"),
    (re.compile(r"\b(ca)n't\b", re.I), "can not"), (re.compile(r"\bcannot\b", re.I), "can not"),
    (re.compile(r"\b(ai)n't\b", re.I), "is not"), (re.compile(r"\blet's\b", re.I), "let us"),
    (re.compile(r"n't\b", re.I), " not"), (re.compile(r"'re\b", re.I), " are"), (re.compile(r"'m\b", re.I), " am"),
    (re.compile(r"'ll\b", re.I), " will"), (re.compile(r"'ve\b", re.I), " have"), (re.compile(r"'d\b", re.I), " would"),
    (re.compile(r"\b(it|that|what|there|here|he|she|who|where|how|this)'s\b", re.I), r"\1 is"),
)


def expand_en_contractions(text: Any) -> str:
    """``"I'm sure you won't"`` -> ``"I am sure you will not"`` (curly apostrophes too).  Comparison only."""
    value = str(text or "").replace("\u2019", "'")
    for pattern, repl in _EN_CONTRACTIONS:
        value = pattern.sub(repl, value)
    return value


def _norm_en(text: str) -> str:
    value = expand_en_contractions(str(text or "").lower())
    return " ".join(re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)*", value))


def fold_accents(text: Any) -> str:
    """NFKD and drop the combining marks: "¿Qué pasó, niño?" -> "¿Que paso, nino?" (ñ -> n, ü -> u)."""
    value = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in value if not unicodedata.combining(ch))


def _norm_es(text: str) -> str:
    """Lower-case, accents / diacritics folded (Whisper and writers disagree on tildes: "esta" / "está",
    "solo" / "sólo"), ¿ ¡ and every punctuation mark dropped, words space-joined."""
    value = fold_accents(str(text or "").replace("\u2019", "'").lower())
    return " ".join(re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)*", value))


def _norm_ja(text: str) -> str:
    """NFKC (half-width kana / full-width digits), katakana -> hiragana (Whisper writes the same word in
    either script), keep kana + kanji + 々 + ASCII alnum; punctuation and spaces dropped."""
    value = _katakana_to_hiragana(unicodedata.normalize("NFKC", str(text or "")).lower())
    return "".join(re.findall(f"[{HAN}ぁ-ゖゝ-ゟー々a-z0-9]", value))


def _norm_ko(text: str) -> str:
    """NFKC, keep Hangul syllables + ASCII alnum; spaces dropped (Whisper and writers space Korean
    differently, so word spacing must not cost recall)."""
    value = unicodedata.normalize("NFKC", str(text or "")).lower()
    return "".join(re.findall(r"[가-힣a-z0-9]", value))


# --------------------------------------------------------------------------- profile
@dataclass(frozen=True)
class LangProfile:
    code: str
    locale: str
    name: str                       # English language name
    unit: str                       # "char" (one character / syllable) or "word"
    speech_re: re.Pattern[str]      # one match = one counted speech unit
    rate: float                     # speech units per second (natural dialogue / reference read)
    separators: tuple[str, ...]     # speaker／line separators, tried in order
    joiner: str                     # between line fragments / ASR segments
    whisper: str                    # faster-whisper language code
    whisper_model: str              # preferred faster-whisper model (falls back to "small" when absent)
    h3_tag: str                     # <d>[Tag] words</d>
    endcard: str
    voice_locale_text: str
    calibration: tuple[str, ...]
    normalise: Callable[[str], str] = field(repr=False, compare=False, default=_norm_zh)
    reference_floor: int = 12       # reference-read sample window in units (~3 s .. ~10 s)
    reference_ceiling: int = 42
    line_units: tuple[int, int] = (10, 14)  # craft-standard spoken units of one ~3.5 s line
    verbatim_run: int = 16          # DR1: longest run of source text a line may copy verbatim
    episode_label: str = "第{n}集"   # {n} = display number ({cn} = Chinese numeral for zh)

    @property
    def is_cjk(self) -> bool:
        return self.unit == "char"


PROFILES: dict[str, LangProfile] = {
    "zh": LangProfile(
        code="zh", locale="zh-CN", name="Chinese", unit="char",
        speech_re=re.compile(r"[㐀-鿿]"), rate=4.2, separators=("：",), joiner="",
        whisper="zh", whisper_model="small", h3_tag="Chinese", endcard="未完待续",
        voice_locale_text="zh-CN Mandarin, no accent processing, no pitch shifting",
        calibration=("真的吗？你再说一遍！我等了整整三天，原来就为了这一句？", "怎么会这样？刚才还好好的，现在全都变了！"),
        normalise=_norm_zh, reference_floor=12, reference_ceiling=42, line_units=(10, 14), verbatim_run=16,
        episode_label="第{cn}集"),
    "en": LangProfile(
        code="en", locale="en-US", name="English", unit="word",
        speech_re=EN_WORD_RE, rate=2.7, separators=("：", ":"), joiner=" ",
        whisper="en", whisper_model="small", h3_tag="English", endcard="TO BE CONTINUED",
        voice_locale_text="en-US English, no accent processing, no pitch shifting",
        calibration=("What? Say that again! Three whole days I waited, and this is all you bring me?",
                     "How could this happen? A minute ago it was fine, and now everything has changed!"),
        normalise=_norm_en, reference_floor=8, reference_ceiling=27, line_units=(8, 10), verbatim_run=8,
        episode_label="EPISODE {n:02d}"),
    "ja": LangProfile(
        code="ja", locale="ja-JP", name="Japanese", unit="char",
        speech_re=re.compile(f"[{HAN}{KANA}々A-Za-z0-9０-９]"), rate=6.0,
        separators=("：", ":"), joiner="",
        # owner 2026-11-18: Japanese ASR uses a bigger Whisper model rather than a lower recall floor
        whisper="ja", whisper_model="small",  # medium is opt-in (NALU_WHISPER_JA_MODEL; device …1485 2026-11-19)
        h3_tag="Japanese", endcard="つづく",
        voice_locale_text="ja-JP Japanese, standard Tokyo accent, no accent processing, no pitch shifting",
        calibration=("えっ、本当に？もう一度言って！三日も待ったのに、それだけなの？",
                     "どうしてこうなったの？さっきまで普通だったのに、全部変わっちゃった！"),
        normalise=_norm_ja, reference_floor=18, reference_ceiling=60, line_units=(18, 22), verbatim_run=12,
        episode_label="第{n}話"),
    "ko": LangProfile(
        code="ko", locale="ko-KR", name="Korean", unit="char",
        speech_re=re.compile(f"[가-힣A-Za-z0-9]"), rate=5.0,
        separators=("：", ":"), joiner=" ",
        whisper="ko", whisper_model="small", h3_tag="Korean", endcard="다음 화에 계속",
        voice_locale_text="ko-KR Korean, standard Seoul accent, no accent processing, no pitch shifting",
        calibration=("뭐라고? 다시 말해 봐! 사흘이나 기다렸는데, 고작 이 말 하려고?",
                     "어떻게 이럴 수가 있어? 조금 전까지 멀쩡했는데, 지금은 다 변했잖아!"),
        normalise=_norm_ko, reference_floor=15, reference_ceiling=50, line_units=(14, 18), verbatim_run=10,
        episode_label="제{n}화"),
    # Spanish (Spain / neutral Castilian).  Counted in words like English; ~2.9 words/s: at the same pace a
    # Spanish line carries more, shorter words than its English twin (articles, clitics: "se lo", "de la"),
    # so the word rate sits a little above English 2.7 (natural Castilian ~7 syllables/s, ~2.3 per word,
    # slowed for drama).  Windows / line lengths scale from English by that ratio.
    "es": LangProfile(
        code="es", locale="es-ES", name="Spanish", unit="word",
        speech_re=LATIN_WORD_RE, rate=2.9, separators=("：", ":"), joiner=" ",
        whisper="es", whisper_model="small", h3_tag="Spanish", endcard="CONTINUARÁ",
        voice_locale_text="es-ES Spanish (neutral Castilian), no accent processing, no pitch shifting",
        calibration=("¿Qué? ¡Repítelo! Tres días enteros esperando, ¿y esto es todo lo que me traes?",
                     "¿Cómo ha podido pasar esto? Hace un minuto todo estaba bien, ¡y ahora todo ha cambiado!"),
        normalise=_norm_es, reference_floor=9, reference_ceiling=29, line_units=(9, 11), verbatim_run=8,
        episode_label="EPISODIO {n:02d}"),
}

#: languages written with spaces between words and counted in words (en, es): the "English path" of the
#: word-language sites; every other language is a character / syllable language (zh / ja / ko)
WORD_LANGUAGES = tuple(code for code, prof in PROFILES.items() if prof.unit == "word")
#: languages whose sites route through this profile instead of a historical zh / en code path
PROFILE_LANGUAGES = tuple(code for code in LANGUAGES if code not in ("zh", "en"))


def language_code(value: Any) -> str | None:
    """"zh" / "zh-CN" / "ja_JP" / "KO" -> the 2-letter code; anything unsupported -> None."""
    text = str(value or "").strip().lower().replace("_", "-")
    for code in LANGUAGES:
        if text == code or text.startswith(code + "-"):
            return code
    return None


def profile(language: Any = None) -> LangProfile:
    """The profile for ``language`` (code or locale); unknown / empty is the historical zh line."""
    return PROFILES[language_code(language) or DEFAULT_LANGUAGE]


def speech_units(text: Any, language: Any = None) -> int:
    """Spoken units: zh/ja characters, ko syllables, en words."""
    return len(profile(language).speech_re.findall(str(text or "")))


def speech_seconds(text: Any, language: Any = None, rate: float | None = None) -> float:
    prof = profile(language)
    return speech_units(text, language) / float(rate or prof.rate)


def split_speaker(raw: Any, language: Any = None) -> tuple[str, str, str]:
    """``speaker：words`` -> (speaker, separator, words), trying each separator of the language."""
    text = str(raw or "")
    for separator in profile(language).separators:
        speaker, sep, words = text.partition(separator)
        if sep:
            return speaker, sep, words
    return text, "", ""


def normalise(text: Any, language: Any = None) -> str:
    """ASR comparison text: only what is spoken, in one canonical script."""
    return profile(language).normalise(str(text or ""))


def episode_label(number: int, language: Any = None) -> str:
    prof = profile(language)
    if "{cn}" in prof.episode_label:
        return prof.episode_label.format(cn=zh_numeral(number))
    return prof.episode_label.format(n=int(number))


def zh_numeral(number: int) -> str:
    digits = "零一二三四五六七八九"
    n = int(number)
    if n < 0:
        return str(n)
    if n < 10:
        return digits[n]
    if n < 20:
        return "十" + (digits[n % 10] if n % 10 else "")
    if n < 100:
        return digits[n // 10] + "十" + (digits[n % 10] if n % 10 else "")
    return str(n)


def has_speech(text: Any, language: Any = None) -> bool:
    return bool(profile(language).speech_re.search(str(text or "")))


def is_word_language(language: Any) -> bool:
    """en / es: words separated by spaces, one word is one timing unit, Latin script.  Unknown -> False (zh)."""
    return language_code(language) in WORD_LANGUAGES


def is_latin_language(language: Any) -> bool:
    """Dialogue written in the Latin alphabet (en / es): Latin glyphs on screen, Latin OCR, Latin fonts."""
    return is_word_language(language)


def is_cjk_language(language: Any) -> bool:
    """zh / ja / ko: no spaces between words is not a fault, one character is one timing unit."""
    return profile(language).is_cjk


#: one alignment token per character: the historical zh range (U+4E00-U+9FFF) plus kana and Hangul syllables
CJK_TOKEN_RE = re.compile("[\u4e00-\u9fff\u3041-\u3096\u30a1-\u30fa\uac00-\ud7a3]")


def cjk_tokens(text: Any) -> list[str]:
    """Character tokens for ASR / script alignment (head / tail trim, performance cut): Han as before, kana
    folded to hiragana, Hangul syllables.  A Chinese text yields the historical Han-only tokens, Traditional
    characters folded to Simplified (:func:`t2s`; ASR often answers in Traditional, 0899 E20 2026-11-30)."""
    return [_katakana_to_hiragana(ch) for ch in CJK_TOKEN_RE.findall(t2s(text))]


def is_cjk_token(ch: str) -> bool:
    return bool(CJK_TOKEN_RE.fullmatch(ch or ""))


def whisper_model_for(language: Any = None) -> str:
    return profile(language).whisper_model


__all__ = [
    "CJK_SPEECH_RE", "CJK_TOKEN_RE", "DEFAULT_LANGUAGE", "cjk_tokens", "expand_en_contractions", "is_cjk_token", "EN_WORD_RE", "HAN", "HANGUL", "HANGUL_RE", "HAN_RE", "KANA",
    "KANA_RE", "LANGUAGES", "LATIN_LETTERS", "LATIN_WORD_RE", "LangProfile", "PROFILES", "PROFILE_LANGUAGES",
    "WORD_LANGUAGES", "episode_label", "fold_accents", "has_speech", "is_cjk_language", "is_latin_language",
    "is_word_language",
    "language_code", "normalise", "profile", "speech_seconds", "speech_units", "split_speaker",
    "t2s", "whisper_model_for", "zh_numeral",
]
