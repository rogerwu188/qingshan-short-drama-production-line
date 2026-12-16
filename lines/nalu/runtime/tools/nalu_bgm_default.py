"""Background music default ON for the nalu line (line owner 2026-10-22: 「背景音乐开吧」).

The writer still owns the creative decision in ``audio_contract.bgm`` of the generation contract:

* an authored SELECTIVE / REQUIRED declaration is used exactly as written;
* an explicit opt-out — a string starting with ``NONE`` (``NONE``, ``NONE_WHOLE_EPISODE`` ...),
  ``FORBIDDEN``, or an object whose ``mode`` is ``NONE``/``FORBIDDEN`` or that sets ``"opt_out": true`` —
  still disables music;
* anything else (``bgm`` missing/empty, ``NO_BGM`` — the value writers used while BGM was a separate
  paid category — or an object without a mode) is treated as "not decided" and gets the line default:
  ``SELECTIVE_NARRATIVE_CUES`` with one ending cue under the trailing shots of the last scene
  (CAMERA_GRAMMAR_V1 contracts: one restrained bed over the trailing shots across scenes, entering on a
  scene cut after the opening hook and running to the end, with 2.0 s / 1.5 s fades).

The writer-sealed contract is never modified.  When the default applies, the pipeline writes a derived
copy (identical except ``audio_contract.bgm``) and hands only that copy to the selective-BGM tool (S6
source plan / S7 plan-QA-mix) and to the S7 AgentCut builder (so audio_profile_binding resolves
NATIVE_MULTIMODAL_SELECTIVE_BGM and stays sha-bound to the copy).  Video prompt compilation keeps the
original contract, so native video generation is untouched.  Loudness/ducking parameters are the
selective-BGM tool's own defaults (volume 0.14, dialogue duck -10 dB; BILI_V1: volume 0.24, see
bgm_cue_shaping.bed_volume).

WP5-C mood cues (craft_profile BILI_V1 + ``bgm_mood_cues: true``; ``~/nalu_lab/bili_work/CHANGE_SPEC.md``): when the
default applies and the writer marked scene moods (``pacing.scene_plan[].mood`` / ``pacing_scene_plan`` /
``scene_states[].mood``; any label -- ``map_mood`` maps it to the nearest mood of ``configs/BGM_MOOD_PALETTE_V2.json``
by id / alias / compound / keywords, else the palette fallback, never a silent inherit), the default is 2-3 mood cues
instead of the one episode bed (``mood_cues``): consecutive scenes of one mood are one cue, at most
``MAX_MOOD_CUES``; a scene-card ``music_stop`` (true = the scene's PUNCHLINE shot, else its last shot; or a shot id;
or a shot's own ``music_stop``) ends the music on that shot's start (the shot and the rest of its scene stay
unscored).  The declaration carries ``series_cache: true`` (each mood is paid once per series) and
``hard_stop_shots``.  Without marked moods, or with the switch off (every LEGACY series), nothing changes.

Palette V2 (owner 2026-12-01 「BGM的选择有些奇怪」): briefs come per style family (``ancient_cn``, ``modern_urban``,
``suspense_dark``, ``fantasy_xianxia``, ``western_en``) x mood, 2-3 variants each.  The family is resolved once per
series (``resolve_style_family``: override ``bgm_style_family`` in contract / brief / qingshan.json ``project`` >
the series lock ``<RUNTIME>/sources/<scope>/bgm/STYLE_FAMILY.json`` > detection from era lock / period lock / genre /
language, then locked); the variant rotates by episode number ((N - 1) % variants).  Every distinct brief is one
series-cached source, so each variant is paid once per series.  With mood cues on but no scene mood marked, the
episode bed takes the family's ``episode_bed`` brief (western_en keeps the historical one).

Family for every series (owner 2026-12-04, cluster-2 焚骨宴 E01 「西方式弦乐+钢琴的悬疑/阴暗音效」): the family used to be
resolved only with mood cues on, so every other series -- a 侯府 palace drama included -- got the hard-coded Western
strings + piano bed.  Now every line default resolves it: ancient_cn / fantasy_xianxia (palette ``line_default_bed``)
take their own bed and every brief of theirs carries the family ``instrument_rules`` (no piano, no Western orchestral
strings as lead); modern / suspense / western keep the historical bed byte for byte.  Detection also reads the
production brief (style / synopsis / locations / wardrobe) and, in a pipeline run, the series adaptation plan, series
card / bible and project title / style.  suspense_dark never overrides an ancient setting (override folded, lock
corrected).  Without a series scope the pipeline keeps the lock in ``<RUNTIME>/series/bgm/STYLE_FAMILY.json``;
``nalu_bgm_default.py lock`` writes it at series start.  ``audit_brief`` records (never blocks) a brief that asks a
Chinese-period series for Western leads (``<EP>_BGM_INSTRUMENT_AUDIT.json``).  A derived contract an S6 source plan is
already bound to is kept as is, so an engine update between S6 and S7 never drops the music.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[4] / "tools") not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parents[4] / "tools"))
import camera_grammar_policy as _cg

try:
    from tools import craft_profile as _cp
except ModuleNotFoundError:  # pragma: no cover - runtime tools dir only
    import craft_profile as _cp

MOOD_POLICY_ID = "NALU_BGM_MOOD_CUES_BILI_V1_20261123"
MOOD_PALETTE_ID = "BGM_MOOD_PALETTE_V2"
MOOD_PALETTE_PATH = Path(__file__).resolve().parents[1] / "configs" / f"{MOOD_PALETTE_ID}.json"
MAX_MOOD_CUES = 3
MIN_MOOD_CUE_SECONDS = 12.0   # bgm_cue_shaping.MIN_CUE_SECONDS: a shorter mood run joins its neighbour

DEFAULT_POLICY_ID = "NALU_BGM_DEFAULT_ON_20261022"
DEFAULT_MODE = "SELECTIVE_NARRATIVE_CUES"
DEFAULT_CUE_ID = "DEFAULT_EPISODE_ENDING"
DEFAULT_NARRATIVE_FUNCTION = "EPISODE_ENDING_CLIFFHANGER"
DEFAULT_BRIEF = ("restrained cinematic instrumental underscore for the closing moments of a short-drama "
                 "episode: low sustained strings, a soft piano pulse and a slow build of tension toward a "
                 "cliffhanger; no vocals, no lyrics, no drum hits")
#: CAMERA_GRAMMAR_V1 contracts (lab Holmes E01: the last-scene cue entered abruptly on a scene cut at 37 s):
#: one restrained bed from just after the opening hook to the end, entering on a scene cut, longer fades.
EPISODE_BRIEF = ("restrained cinematic instrumental underscore for a whole short-drama episode: low sustained "
                 "strings and a soft piano pulse that stay under the dialogue, slowly building tension toward "
                 "the closing cliffhanger; no vocals, no lyrics, no drum hits")
SCENE_CUT_SNAP_SECONDS = 3.0
EPISODE_FADE_IN_S, EPISODE_FADE_OUT_S = 2.0, 1.5
#: Margins under nalu_selective_bgm's coverage policy (<= 85 % coverage, >= 8 s ambience-only), so the
#: rendered-window plan (proportional unit windows) cannot tip a default cue over the limits.
MAX_DEFAULT_COVERAGE_RATIO = 0.80
MIN_DEFAULT_AMBIENCE_SECONDS = 9.0

SELECTIVE_MODES = {"SELECTIVE", "SELECTIVE_NARRATIVE_CUES"}
REQUIRED_MODES = {"REQUIRED", "WHOLE_EPISODE", "LAYERED"}
OPT_OUT_MODES = {"NONE", "FORBIDDEN"}


def _mode(declaration: Any) -> str:
    if isinstance(declaration, dict):
        return str(declaration.get("mode") or declaration.get("usage_mode") or "").strip().upper()
    return str(declaration or "").strip().upper()


def is_explicit_opt_out(declaration: Any) -> bool:
    if isinstance(declaration, dict):
        if declaration.get("opt_out") is True:
            return True
        mode = _mode(declaration)
        return mode in OPT_OUT_MODES or mode.startswith("NONE")
    mode = _mode(declaration)
    return mode in OPT_OUT_MODES or mode.startswith("NONE")


def is_authored_music(declaration: Any) -> bool:
    """An authored decision that already asks for music (selective cues / windows or required)."""
    if isinstance(declaration, dict):
        mode = _mode(declaration)
        if mode in SELECTIVE_MODES or mode in REQUIRED_MODES:
            return True
        return declaration.get("used") is True and bool(declaration.get("windows"))
    if declaration is None:
        return False
    text = str(declaration).strip()
    upper = text.upper()
    if not text or upper == "NO_BGM" or is_explicit_opt_out(declaration):
        return False
    return True  # authored prose (e.g. "LAST_SCENE_ONLY_LOW_SUSTAIN") stays with audio_profile_binding


def default_cues(contract: dict[str, Any]) -> list[dict[str, Any]]:
    """One ending cue over the trailing shots of the last scene, inside the coverage margins; [] if the
    contract is too short or has no usable shots."""
    shots = [row for row in (contract.get("shots") or []) if isinstance(row, dict)
             and str(row.get("shot_id") or "") and float(row.get("target_seconds") or 0) > 0]
    if not shots:
        return []
    total = sum(float(row["target_seconds"]) for row in shots)
    limit = min(total * MAX_DEFAULT_COVERAGE_RATIO, total - MIN_DEFAULT_AMBIENCE_SECONDS)
    if limit <= 0:
        return []
    if _cg.active(contract):
        return _episode_cues(shots, limit)
    last_scene = str(shots[-1].get("scene_id") or "")
    picked: list[str] = []
    seconds = 0.0
    for row in reversed(shots):
        if str(row.get("scene_id") or "") != last_scene:
            break
        if seconds + float(row["target_seconds"]) > limit:
            break
        picked.insert(0, str(row["shot_id"]))
        seconds += float(row["target_seconds"])
    if not picked:
        return []
    return [{"cue_id": DEFAULT_CUE_ID, "shots": picked, "narrative_function": DEFAULT_NARRATIVE_FUNCTION,
             "brief": DEFAULT_BRIEF}]


def _episode_cues(shots: list[dict[str, Any]], limit: float) -> list[dict[str, Any]]:
    """Trailing shots across scenes, from the end backwards up to the coverage limit; the start moves
    forward to a scene cut when one lies within SCENE_CUT_SNAP_SECONDS of it (never earlier: limits hold)."""
    seconds = 0.0
    first = len(shots)
    for index in range(len(shots) - 1, -1, -1):
        if seconds + float(shots[index]["target_seconds"]) > limit:
            break
        seconds += float(shots[index]["target_seconds"])
        first = index
    if first >= len(shots):
        return []
    starts = [0.0]
    for row in shots:
        starts.append(starts[-1] + float(row["target_seconds"]))
    for index in range(first, len(shots)):
        if starts[index] - starts[first] > SCENE_CUT_SNAP_SECONDS + 1e-9:
            break
        if index == 0 or str(shots[index].get("scene_id") or "") != str(shots[index - 1].get("scene_id") or ""):
            first = index
            break
    return [{"cue_id": DEFAULT_CUE_ID, "shots": [str(row["shot_id"]) for row in shots[first:]],
             "narrative_function": DEFAULT_NARRATIVE_FUNCTION, "brief": EPISODE_BRIEF,
             "fade_in_s": EPISODE_FADE_IN_S, "fade_out_s": EPISODE_FADE_OUT_S}]


# --------------------------------------------------------------------------------------------- WP5-C mood cues
def load_palette(path: Path | None = None) -> dict[str, Any]:
    return json.loads(Path(path or MOOD_PALETTE_PATH).read_text(encoding="utf-8"))


def _norm(value: Any) -> str:
    return re.sub(r"[\s\-]+", "_", str(value or "").strip().lower()).strip("_")


def _is_cjk(text: str) -> bool:
    return any(ord(ch) > 0x2E7F for ch in text)


def _exact_mood(text: str, palette: dict[str, Any]) -> str | None:
    moods = palette.get("moods") or {}
    if text in moods:
        return text
    for key, row in moods.items():
        if text in {_norm(a) for a in row.get("aliases") or []}:
            return key
    return None


def _keyword_hits(text: str, palette: dict[str, Any]) -> list[tuple[int, str]]:
    """(end position, mood) of every alias / keyword found in ``text`` (CJK: substring; latin: token prefix)."""
    hits: list[tuple[int, str]] = []
    tokens = [(m.end(), m.group()) for m in re.finditer(r"[a-z]+", text)]
    for key, row in (palette.get("moods") or {}).items():
        for word in list(row.get("aliases") or []) + list(row.get("keywords") or []) + [key]:
            word = _norm(word)
            if not word:
                continue
            if _is_cjk(word):
                pos = text.rfind(word)
                if pos >= 0:
                    hits.append((pos + len(word), key))
            elif "_" in word:
                pos = text.rfind(word)
                if pos >= 0:
                    hits.append((pos + len(word), key))
            else:
                for end, tok in tokens:
                    if tok == word or (len(word) >= 4 and tok.startswith(word)):
                        hits.append((end, key))
    return hits


def _combine(moods: list[str], palette: dict[str, Any]) -> tuple[str, str]:
    """Distinct moods in label order -> (mood, how): a palette compound of two, else the head (the last one)."""
    compounds = palette.get("compounds") or {}
    distinct = list(dict.fromkeys(moods))
    if len(distinct) >= 2:
        for i in range(len(distinct) - 1, 0, -1):
            pair = "+".join(sorted((distinct[i - 1], distinct[i])))
            if pair in compounds and compounds[pair] in (palette.get("moods") or {}):
                return compounds[pair], "COMPOUND"
    return distinct[-1], ("COMPOUND_HEAD" if len(distinct) > 1 else "TOKEN")


def map_mood(value: Any, palette: dict[str, Any] | None = None) -> tuple[str | None, str]:
    """A writer mood label -> (palette mood id, how).  how: ID | ALIAS | COMPOUND | COMPOUND_HEAD | TOKEN |
    LOW_ENERGY | KEYWORD | FALLBACK | EMPTY.  Never None for a non-empty label (FALLBACK = palette fallback_mood)."""
    palette = palette or load_palette()
    text = _norm(value)
    if not text:
        return None, "EMPTY"
    exact = _exact_mood(text, palette)
    if exact:
        return exact, ("ID" if exact == text else "ALIAS")
    low = palette.get("low_energy") or {}
    modifiers = {_norm(m) for m in low.get("modifiers") or []}
    parts = [x for x in re.split(r"[_/+&|,，、·;；]+|(?:\band\b)|与|和|又|而", text) if x]
    found = [m for m in (_exact_mood(x, palette) for x in parts) if m]
    if len(parts) > 1 and found:
        mood, how = _combine(found, palette)
        if any(x in modifiers for x in parts) and mood in (low.get("map") or {}):
            return low["map"][mood], "LOW_ENERGY"
        return mood, how
    hits = sorted(_keyword_hits(text, palette))
    if hits:
        mood, how = _combine([m for _, m in hits], palette)
        if any(x in modifiers for x in parts) and mood in (low.get("map") or {}):
            return low["map"][mood], "LOW_ENERGY"
        return mood, ("KEYWORD" if how in ("TOKEN", "COMPOUND_HEAD") else how)
    return str(palette.get("fallback_mood") or "tension"), "FALLBACK"


def _mood_key(value: Any, palette: dict[str, Any]) -> str | None:
    """Back-compat: the palette mood of a label (None only for an empty one)."""
    return map_mood(value, palette)[0]


# ------------------------------------------------------------------------------------- style family (per series)
STYLE_FAMILY_KEY = "bgm_style_family"
STYLE_FAMILY_LOCK = "STYLE_FAMILY.json"
_FAMILY_ALIASES = {
    "ancient_cn": "ancient_cn", "ancient": "ancient_cn", "guofeng": "ancient_cn", "period_cn": "ancient_cn",
    "chinese_period": "ancient_cn", "古风": "ancient_cn", "古装": "ancient_cn", "宫廷": "ancient_cn",
    "modern_urban": "modern_urban", "modern": "modern_urban", "urban": "modern_urban", "都市": "modern_urban",
    "现代": "modern_urban",
    "suspense_dark": "suspense_dark", "suspense": "suspense_dark", "dark": "suspense_dark", "thriller": "suspense_dark",
    "horror": "suspense_dark", "悬疑": "suspense_dark", "惊悚": "suspense_dark",
    "fantasy_xianxia": "fantasy_xianxia", "xianxia": "fantasy_xianxia", "fantasy": "fantasy_xianxia",
    "仙侠": "fantasy_xianxia", "玄幻": "fantasy_xianxia",
    "western_en": "western_en", "western": "western_en", "en": "western_en", "cinematic": "western_en",
}
_XIANXIA_WORDS = ("xianxia", "cultivat", "immortal", "celestial", "demon realm", "仙侠", "修仙", "修真", "玄幻", "仙门",
                  "宗门", "妖族", "妖皇", "灵根", "渡劫", "飞升", "灵力", "仙尊")
#: ancient / period China (2026-12-04 cluster-2 焚骨宴: 古装权谋 / 侯府 / 深宅 / 通房 / 主母 all mean ancient_cn).  No
#: word a modern CEO drama uses as slang (太子爷, 公主抱) -- a keyword hit may only correct a suspense lock.
_ANCIENT_WORDS = ("east-asian period visual lock", "ancient china", "ancient chinese", "imperial court", "dynasty",
                  "palace intrigue", "concubine", "hanfu", "wuxia", "宫廷", "宫斗", "王府", "侯府", "公府", "深宅", "内宅",
                  "皇帝", "皇后", "后宫", "朝堂", "古代", "古装", "古风", "宅斗", "权谋", "嫡女", "庶女", "嫡母", "王爷",
                  "县衙", "通房", "姨娘", "主母", "侯爷", "世子", "郡主", "朝廷", "科举", "武侠", "江湖", "将军府", "丫鬟",
                  "架空王朝", "王朝")
_SUSPENSE_WORDS = ("thriller", "horror", "crime", "murder", "detective", "serial killer", "悬疑", "惊悚", "恐怖", "罪案",
                   "凶杀", "刑侦", "探案", "灵异")
_EAST_ASIAN_LANGUAGES = ("zh", "ja", "ko", "cn")
_MODERN_CITY_WORDS = ("ceo", "billionaire", "penthouse", "skyscraper", "corporate", "smartphone", "modern city",
                      "contemporary", "present-day", "modern-day", "office", "apartment", "nightclub", "rascacielos",
                      "oficina", "apartamento", "empresa", "ciudad moderna", "escritório", "bureau")
#: families whose instrumentation a Western strings + piano bed contradicts (palette ``line_default_bed``)
_CULTURAL_FAMILIES = ("ancient_cn", "fantasy_xianxia")
_STRONG_ANCIENT = ("ERA_LOCK:", "PERIOD_KEYWORD:")
#: runtime series files read for genre / period signals (series_dir given = a pipeline run, never a unit test)
_RUNTIME_SERIES_FILES = ("series/ADAPTATION_PLAN.json", "series/SERIES_BIBLE.json", "series/SERIES_CARD.yaml",
                         "series/SERIES_CARD.json")
_ENGINE_SERIES_FILES = ("workflow/claude_writer_agent/scripts/SERIES_CARD.yaml",
                        "workflow/claude_writer_agent/scripts/SERIES_BIBLE.md")
_BRIEF_KEYS = ("genre", "series_genre", "series_title", "title", "episode_title", "logline", "premise", "render_style",
               "style", "synopsis", "setting", "era", "story_world", "world")


def normalise_family(value: Any) -> str | None:
    return _FAMILY_ALIASES.get(_norm(value))


def _family_override(contract: dict[str, Any], brief: Any, config: Any) -> tuple[str | None, str]:
    project = config.get("project") if isinstance(config, dict) else None
    for where, source in (("CONTRACT", contract), ("BRIEF", brief), ("QINGSHAN_JSON", project)):
        if not isinstance(source, dict):
            continue
        block = source.get("craft") if isinstance(source.get("craft"), dict) else {}
        for value in (source.get(STYLE_FAMILY_KEY), block.get(STYLE_FAMILY_KEY)):
            family = normalise_family(value)
            if family:
                return family, f"OVERRIDE_{where}"
    return None, ""


def _strip_forbidden(value: Any) -> Any:
    """``value`` without any key naming a forbidden / negative list (a 「禁止仙侠」 list is not a xianxia signal)."""
    if isinstance(value, dict):
        return {k: _strip_forbidden(v) for k, v in value.items()
                if not any(w in str(k).lower() for w in ("forbidden", "banned", "avoid", "negative", "禁"))}
    if isinstance(value, list):
        return [_strip_forbidden(v) for v in value]
    return value


def _brief_text(brief: Any) -> list[str]:
    """Genre / period text of a production brief: the title / style / synopsis fields + its locations and wardrobe."""
    if not isinstance(brief, dict):
        return []
    parts = [str(brief.get(k) or "") for k in _BRIEF_KEYS]
    for key in ("locations", "characters"):
        for row in brief.get(key) or []:
            if isinstance(row, dict):
                parts += [str(row.get(k) or "") for k in ("name", "set_pieces", "wardrobe", "appearance")]
    return parts


def runtime_series_text(config: Any, *, runtime_root: Path | str | None = None,
                        engine_root: Path | str | None = None) -> str:
    """Series-level genre / period text beside a readable runtime ``qingshan.json`` (``config``): the project title /
    style, the series adaptation plan (arc, assumptions), series card / bible; '' without a config."""
    if not isinstance(config, dict):
        return ""
    project = config.get("project") if isinstance(config.get("project"), dict) else {}
    parts = [str(project.get(k) or "") for k in ("title", "style", "genre", "logline", "premise")]
    roots: list[tuple[Path | None, tuple[str, ...]]] = []
    try:
        rt = Path(runtime_root) if runtime_root else _cp.default_runtime_root()
    except Exception:  # noqa: BLE001
        rt = None
    try:
        if engine_root:
            eng = Path(engine_root)
        else:
            import nalu_paths as _np  # noqa: PLC0415 - runtime tools dir
            eng = Path(f"{_np.ENGINE_ROOT}")
    except Exception:  # noqa: BLE001
        eng = None
    roots = [(rt, _RUNTIME_SERIES_FILES), (eng, _ENGINE_SERIES_FILES)]
    for root, names in roots:
        if root is None:
            continue
        for name in names:
            path = Path(root) / name
            try:
                if not path.is_file() or path.stat().st_size > 2_000_000:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if path.suffix == ".json":
                try:
                    data = _strip_forbidden(json.loads(text))
                    if isinstance(data, dict):
                        data.pop("episodes", None)   # the series arc, not every episode's beat list
                    text = json.dumps(data, ensure_ascii=False)
                except ValueError:
                    pass
            parts.append(text[:20000])
    return " ".join(parts)


def _signal_text(contract: dict[str, Any], brief: Any, extra: str = "") -> str:
    """Genre / period text of a contract + brief (the visual culture contract minus its forbidden lists, the series
    card premise / engine / setting, titles, genre / style / synopsis fields, render style, locations) + ``extra``
    (runtime series text); lower-cased."""
    parts: list[str] = []
    vcc = contract.get("visual_culture_contract") if isinstance(contract.get("visual_culture_contract"), dict) else {}
    parts += [str(v) for k, v in vcc.items() if "forbidden" not in k and isinstance(v, (str, int, float))]
    card = contract.get("series_card") if isinstance(contract.get("series_card"), dict) else {}
    parts += [str(card.get(k) or "") for k in ("premise", "engine", "genre", "logline", "title", "setting", "era",
                                               "story_world")]
    parts += [str(contract.get(k) or "") for k in _BRIEF_KEYS]
    parts += _brief_text(brief)
    blob = json.dumps(contract, ensure_ascii=False)
    if "EAST-ASIAN PERIOD VISUAL LOCK" in blob:
        parts.append("EAST-ASIAN PERIOD VISUAL LOCK")
    if extra:
        parts.append(extra)
    return " ".join(parts).lower()


def detect_family(contract: dict[str, Any], brief: Any = None, *, extra_text: str = "") -> tuple[str, str]:
    """(family, reason) from the contract's / brief's / series' genre / period signals; xianxia > ancient (era lock,
    then period keywords) > suspense > language.  Suspense never beats an ancient setting: it is a mood there."""
    vcc = contract.get("visual_culture_contract") if isinstance(contract.get("visual_culture_contract"), dict) else {}
    era = str(vcc.get("era_lock") or "").upper()
    text = _signal_text(contract, brief, extra_text)
    language = str(contract.get("dialogue_language")
                   or (brief.get("dialogue_language") if isinstance(brief, dict) else "") or "").lower()
    hit = next((w for w in _XIANXIA_WORDS if w in text), None)
    if hit:
        return "fantasy_xianxia", f"XIANXIA_KEYWORD:{hit}"
    if era == "EAST_ASIAN_PERIOD":
        return "ancient_cn", "ERA_LOCK:EAST_ASIAN_PERIOD"
    hit = next((w for w in _ANCIENT_WORDS if w in text), None)
    if hit:
        return "ancient_cn", f"PERIOD_KEYWORD:{hit}"
    hit = next((w for w in _SUSPENSE_WORDS if w in text), None)
    if hit:
        return "suspense_dark", f"GENRE_KEYWORD:{hit}"
    if language.startswith("en"):
        return "western_en", "DIALOGUE_LANGUAGE:en"
    if not language or language[:2] in _EAST_ASIAN_LANGUAGES:
        return "modern_urban", f"DIALOGUE_LANGUAGE:{language or 'unknown'}"
    # any other language (Spanish, Portuguese, French ...) is scored by its setting: a present-day city story gets the
    # modern palette, everything else the western cinematic one
    hits = [w for w in _MODERN_CITY_WORDS if w in text]
    if len(hits) >= 2:
        return "modern_urban", "SETTING_KEYWORD:" + "+".join(hits[:2])
    return "western_en", f"DIALOGUE_LANGUAGE:{language[:2]}"


def _ancient_beats(family: str, detected: tuple[str, str]) -> bool:
    """A resolved ``family`` that an ancient / xianxia setting must replace: suspense_dark on any strong period signal
    (era lock or period keyword); modern_urban / western_en only on the era lock (keywords are too weak there)."""
    det_family, reason = detected
    if det_family not in _CULTURAL_FAMILIES or family in _CULTURAL_FAMILIES:
        return False
    if family == "suspense_dark":
        return det_family == "fantasy_xianxia" or reason.startswith(_STRONG_ANCIENT)
    return reason.startswith("ERA_LOCK:")


def _series_title(config: Any) -> str:
    project = config.get("project") if isinstance(config, dict) and isinstance(config.get("project"), dict) else {}
    return str(project.get("title") or "")


def write_lock(lock: Path, family: str, reason: str, *, episode: str | None, palette: dict[str, Any],
               title: str = "", extra: dict[str, Any] | None = None) -> None:
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"schema": "nalu.bgm_style_family_lock.v1", "family": family, "reason": reason,
                                    "decided_on_episode": episode, "palette": palette.get("palette_id"),
                                    **({"series_title": title} if title else {}), **(extra or {})},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def resolve_style_family(contract: dict[str, Any], *, series_dir: Path | str | None = None,
                         palette: dict[str, Any] | None = None) -> dict[str, Any]:
    """{"family", "source", "reason"}: override (contract / brief / qingshan.json ``project.bgm_style_family``) >
    the series lock (``<series_dir>/STYLE_FAMILY.json``) > detection, which is then locked for the series.

    With ``series_dir`` (a pipeline run) detection also reads the runtime series files (adaptation plan, series card /
    bible, project title / style).  An ancient / xianxia setting is never overridden by suspense_dark (override or lock)
    nor locked as modern / western against an EAST_ASIAN_PERIOD era lock: the lock is corrected (``corrected_from``).
    A lock written for another series title is ignored."""
    palette = palette or load_palette()
    families = palette.get("families") or {}
    episode = str(contract.get("episode") or "") or None
    try:
        brief, config = _cp.runtime_sources(episode)
    except Exception:  # noqa: BLE001 -- runtime lookups never break the default
        brief, config = None, None
    extra = runtime_series_text(config) if series_dir else ""
    detected = detect_family(contract, brief, extra_text=extra)
    title = _series_title(config)
    family, source = _family_override(contract, brief, config)
    if family in families:
        if family == "suspense_dark" and _ancient_beats(family, detected):
            return {"family": detected[0], "source": f"{source}_FOLDED",
                    "reason": f"{STYLE_FAMILY_KEY}=suspense_dark is a mood inside {detected[0]} ({detected[1]})"}
        return {"family": family, "source": source, "reason": STYLE_FAMILY_KEY}
    lock = Path(series_dir) / STYLE_FAMILY_LOCK if series_dir else None
    if lock is not None and lock.is_file():
        try:
            locked = json.loads(lock.read_text(encoding="utf-8"))
            other_series = bool(title and locked.get("series_title") and locked.get("series_title") != title)
            if locked.get("family") in families and not other_series:
                if _ancient_beats(locked["family"], detected):
                    write_lock(lock, detected[0], detected[1], episode=episode, palette=palette, title=title,
                               extra={"corrected_from": locked["family"], "corrected_on_episode": episode})
                    return {"family": detected[0], "source": "SERIES_LOCK_CORRECTED",
                            "reason": f"{locked['family']} -> {detected[0]} ({detected[1]})"}
                return {"family": locked["family"], "source": "SERIES_LOCK", "reason": str(locked.get("reason") or "")}
        except (OSError, ValueError, AttributeError):
            pass
    family, reason = detected
    if family not in families:
        family, reason = next(iter(families)), f"UNKNOWN_FAMILY:{family}"
    if lock is not None:
        write_lock(lock, family, reason, episode=episode, palette=palette, title=title)
    return {"family": family, "source": "DETECTED", "reason": reason}


def family_rules(palette: dict[str, Any], family: str) -> str:
    return str(((palette.get("families") or {}).get(family) or {}).get("instrument_rules") or "")


def apply_family_rules(brief: str, palette: dict[str, Any], family: str) -> str:
    """``brief`` + the family's instrument rules (ancient_cn / xianxia: no piano, no Western orchestral strings as
    lead); unchanged for a family without rules or a brief that already carries them."""
    rules = family_rules(palette, family)
    if not rules or rules in brief:
        return brief
    return f"{brief.rstrip().rstrip(';')}; {rules}"


#: lead instruments that contradict a Chinese-period family when a brief asks for them (not after a "no ")
#: (bare "strings" is not one: "scraped low guzheng strings" is Chinese)
_WESTERN_LEADS = ("piano", "violin", "cello", "orchestral strings", "sustained strings", "low strings", "lush strings",
                  "string section", "string ensemble", "string pad", "tremolo strings", "string clusters", "synth",
                  "brass", "electric guitar")
_CHINESE_LEADS = ("guzheng", "guqin", "erhu", "pipa", "xiao", "dizi", "bianzhong", "ruan", "yangqin", "liuqin",
                  "tanggu", "muyu", "clapper", "gong", "temple bell", "suona", "sheng", "chinese")


def audit_brief(brief: str, family: str) -> list[str]:
    """Instrumentation warnings of a music brief for a Chinese-period family (free, text only; never a gate):
    ``WESTERN_LEAD:<word>`` for a Western lead the brief asks for (a "no <word>" negation is fine) and
    ``NO_CHINESE_INSTRUMENT`` when it names none."""
    if family not in _CULTURAL_FAMILIES:
        return []
    text = str(brief or "").lower()
    out: list[str] = []
    for word in _WESTERN_LEADS:
        for match in re.finditer(re.escape(word), text):
            clause = text[max(0, text.rfind(";", 0, match.start()) + 1, text.rfind(",", 0, match.start()) + 1):
                          match.start()]
            if re.search(r"\b(no|without|never|not|nor)\b", clause):
                continue
            out.append(f"WESTERN_LEAD:{word}")
            break
    if not any(word in text for word in _CHINESE_LEADS):
        out.append("NO_CHINESE_INSTRUMENT")
    return out


def episode_number(contract: dict[str, Any]) -> int:
    match = re.search(r"(\d+)", str(contract.get("episode") or ""))
    return int(match.group(1)) if match else 1


def mood_brief(palette: dict[str, Any], family: str, mood: str, episode: int) -> tuple[str, int]:
    """(brief, variant index) for (family, mood), rotating by episode number: variant (episode - 1) % n."""
    variants = [str(b) for b in ((palette.get("families") or {}).get(family, {}).get("moods") or {}).get(mood) or [] if b]
    if not variants:
        raise KeyError(f"palette has no {family}/{mood} brief")
    index = (max(episode, 1) - 1) % len(variants)
    return apply_family_rules(variants[index], palette, family), index


def _scene_cards(contract: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """scene_id -> merged scene card fields (pacing.scene_plan > pacing_scene_plan > scene_states)."""
    pacing = contract.get("pacing") if isinstance(contract.get("pacing"), dict) else {}
    cards: dict[str, dict[str, Any]] = {}
    for rows in (contract.get("scene_states"), contract.get("pacing_scene_plan"), pacing.get("scene_plan")):
        for row in rows or []:
            if isinstance(row, dict) and str(row.get("scene_id") or ""):
                cards.setdefault(str(row["scene_id"]), {}).update({k: v for k, v in row.items() if v not in (None, "")})
    return cards


def _beat_role(shot: dict[str, Any]) -> str:
    spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
    return str(spec.get("beat_role") or shot.get("beat_role") or "").strip().upper()


def _shot_flag(shot: dict[str, Any], key: str) -> bool:
    spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
    return shot.get(key) is True or spec.get(key) is True


def mood_cues_enabled(contract: dict[str, Any]) -> bool:
    """BILI_V1 + bgm_mood_cues (contract -> brief -> runtime qingshan.json); always False under LEGACY."""
    try:
        episode = str(contract.get("episode") or "") or None
        return _cp.bgm_mood_cues(contract, episode=episode)
    except Exception:  # noqa: BLE001 -- the switch must never break the default
        return False


_CARD_TEXT_KEYS = ("type", "scene_type", "turn", "objective", "obstacle", "emotion", "emotional_beat", "tone")


def mood_cues(contract: dict[str, Any], palette: dict[str, Any] | None = None, *,
              family: str | None = None) -> dict[str, Any] | None:
    """{"cues", "hard_stop_shots", "moods", "mood_map"} for a contract whose scenes carry moods; None when none is
    marked.  ``family`` = the series style family (default: detected from the contract, no lock)."""
    palette = palette or load_palette()
    family = family or detect_family(contract)[0]
    moods_cfg = palette.get("moods") or {}
    max_cues = int(palette.get("max_cues_per_episode") or MAX_MOOD_CUES)
    shots = [row for row in (contract.get("shots") or []) if isinstance(row, dict)
             and str(row.get("shot_id") or "") and float(row.get("target_seconds") or 0) > 0]
    if not shots:
        return None
    cards = _scene_cards(contract)
    scenes: list[str] = []
    for row in shots:
        sid = str(row.get("scene_id") or "")
        if not scenes or scenes[-1] != sid:
            scenes.append(sid)
    mapped = [map_mood(cards.get(sid, {}).get("mood"), palette) for sid in scenes]
    if not any(m for m, _ in mapped):
        return None
    # every labelled scene maps to the nearest palette mood (never silently inherits); an unlabelled scene reads
    # its card text (type / turn / objective ...) by keywords, and only then takes its neighbour's mood
    mood_map: list[dict[str, Any]] = []
    for i, (sid, (mood, how)) in enumerate(zip(scenes, mapped)):
        if mood is None:
            card = cards.get(sid, {})
            text = _norm(" ".join(str(card.get(k) or "") for k in _CARD_TEXT_KEYS))
            hits = sorted(_keyword_hits(text, palette)) if text else []
            if hits:
                mood, how = _combine([m for _, m in hits], palette)[0], "CARD_KEYWORDS"
        mood_map.append({"scene_id": sid, "label": cards.get(sid, {}).get("mood"), "mood": mood, "how": how})
    first = next(row["mood"] for row in mood_map if row["mood"])
    moods, current = [], first
    for row in mood_map:
        if row["mood"] is None:
            row["mood"], row["how"] = current, "INHERITED_UNLABELLED"
        current = row["mood"]
        moods.append(current)
    # hard stops: the shot whose start ends the music; it and the rest of its scene stay unscored
    stop_ids: list[str] = []
    for sid in scenes:
        scene_shots = [row for row in shots if str(row.get("scene_id") or "") == sid]
        value = cards.get(sid, {}).get("music_stop")
        chosen = None
        if isinstance(value, str) and any(str(r["shot_id"]) == value for r in scene_shots):
            chosen = value
        elif value is True:
            chosen = next((str(r["shot_id"]) for r in scene_shots if _beat_role(r) == "PUNCHLINE"),
                          str(scene_shots[-1]["shot_id"]))
        chosen = chosen or next((str(r["shot_id"]) for r in scene_shots if _shot_flag(r, "music_stop")), None)
        if chosen:
            stop_ids.append(chosen)
    seconds = {str(r["shot_id"]): float(r["target_seconds"]) for r in shots}
    # runs of one mood over consecutive scenes
    runs: list[dict[str, Any]] = []
    for sid, mood in zip(scenes, moods):
        scene_shots = [str(r["shot_id"]) for r in shots if str(r.get("scene_id") or "") == sid]
        if runs and runs[-1]["mood"] == mood:
            runs[-1]["scenes"].append(sid); runs[-1]["shots"] += scene_shots
        else:
            runs.append({"mood": mood, "scenes": [sid], "shots": scene_shots})

    def run_seconds(run: dict[str, Any]) -> float:
        return sum(seconds[x] for x in run["shots"])

    def merge_adjacent() -> None:
        i = 0
        while i + 1 < len(runs):
            if runs[i]["mood"] == runs[i + 1]["mood"]:
                runs[i]["scenes"] += runs[i + 1]["scenes"]; runs[i]["shots"] += runs[i + 1]["shots"]
                del runs[i + 1]
            else:
                i += 1

    # at most max_cues runs, none shorter than a cue may be: the shortest joins its longer neighbour
    while len(runs) > 1 and (len(runs) > max_cues or min(run_seconds(r) for r in runs) < MIN_MOOD_CUE_SECONDS):
        k = min(range(len(runs)), key=lambda i: run_seconds(runs[i]))
        nbrs = [i for i in (k - 1, k + 1) if 0 <= i < len(runs)]
        j = max(nbrs, key=lambda i: run_seconds(runs[i]))
        runs[k]["mood"] = runs[j]["mood"]
        merge_adjacent()
    # split at hard stops (the stop shot + the rest of its scene unscored)
    scene_of = {str(r["shot_id"]): str(r.get("scene_id") or "") for r in shots}
    pieces: list[dict[str, Any]] = []
    for run in runs:
        piece: list[str] = []
        skip_scene = None
        for sid in run["shots"]:
            if skip_scene is not None and scene_of[sid] == skip_scene:
                continue
            skip_scene = None
            if sid in stop_ids:
                if piece:
                    pieces.append({"mood": run["mood"], "shots": piece})
                piece, skip_scene = [], scene_of[sid]
                continue
            piece.append(sid)
        if piece:
            pieces.append({"mood": run["mood"], "shots": piece})
    # coverage inside the default margins: trim leading shots (never a MUSIC_PASSAGE shot), the first cue first
    total = sum(seconds.values())
    limit = min(total * MAX_DEFAULT_COVERAGE_RATIO, total - MIN_DEFAULT_AMBIENCE_SECONDS)
    if limit <= 0:
        return None
    role = {str(r["shot_id"]): _beat_role(r) for r in shots}
    covered = sum(seconds[x] for piece in pieces for x in piece["shots"])
    for piece in pieces:
        while covered > limit + 1e-9 and piece["shots"] and role[piece["shots"][0]] != "MUSIC_PASSAGE":
            covered -= seconds[piece["shots"].pop(0)]
        if covered <= limit + 1e-9:
            break
    while covered > limit + 1e-9 and pieces:   # protected passages everywhere: drop whole cues from the front
        covered -= sum(seconds[x] for x in pieces.pop(0)["shots"])
    pieces = [piece for piece in pieces if piece["shots"]]
    # the cap holds after the stop splits too: the shortest pieces go first
    while len(pieces) > max_cues:
        pieces.remove(min(pieces, key=lambda piece: sum(seconds[x] for x in piece["shots"])))
    if not pieces:
        return None
    cues = []
    number = episode_number(contract)
    for i, piece in enumerate(pieces, 1):
        row = moods_cfg[piece["mood"]]
        brief, variant = mood_brief(palette, family, piece["mood"], number)
        cues.append({"cue_id": f"MOOD_{i}_{piece['mood'].upper()}", "shots": piece["shots"],
                     "narrative_function": str(row.get("narrative_function") or f"MOOD_{piece['mood'].upper()}"),
                     "brief": brief, "mood": piece["mood"], "style_family": family, "variant": variant + 1})
    return {"cues": cues, "hard_stop_shots": stop_ids, "moods": sorted({c["mood"] for c in cues}),
            "mood_map": mood_map}


def family_default_bed(palette: dict[str, Any], family: str, *, episode_bed: bool) -> str | None:
    """The line-default bed brief of a family with ``line_default_bed`` (ancient_cn / xianxia), its instrument rules
    applied; None for a family that keeps the historical Western bed (modern / suspense / western)."""
    row = (palette.get("families") or {}).get(family) or {}
    if not row.get("line_default_bed"):
        return None
    brief = row.get("episode_bed") if episode_bed else (row.get("ending_cue") or row.get("episode_bed"))
    return apply_family_rules(str(brief), palette, family) if brief else None


def resolve(contract: dict[str, Any], *, series_dir: Path | str | None = None) -> dict[str, Any]:
    """{"source": AUTHORED|AUTHORED_OPT_OUT|LINE_DEFAULT|DEFAULT_NOT_APPLICABLE, "declaration": ...}.

    ``series_dir`` (``<RUNTIME>/sources/<scope>/bgm``, or ``<RUNTIME>/series/bgm`` without a series scope) holds the
    series style-family lock.  The family is resolved for every line default (2026-12-04): with mood cues it picks the
    cue briefs; without, an ancient_cn / xianxia series gets its own bed instead of the Western strings + piano one."""
    audio = contract.get("audio_contract") if isinstance(contract.get("audio_contract"), dict) else {}
    authored = audio.get("bgm")
    if is_explicit_opt_out(authored):
        return {"source": "AUTHORED_OPT_OUT", "declaration": authored}
    if is_authored_music(authored):
        return {"source": "AUTHORED", "declaration": authored}
    family_bed: dict[str, Any] | None = None
    if mood_cues_enabled(contract):
        try:
            palette = load_palette()
            style = resolve_style_family(contract, series_dir=series_dir, palette=palette)
            planned = mood_cues(contract, palette, family=style["family"])
            family_bed = {"style": style, "brief": family_default_bed(palette, style["family"], episode_bed=True)
                          or (palette.get("families") or {}).get(style["family"], {}).get("episode_bed")}
        except Exception:  # noqa: BLE001 -- a broken palette / card falls back to the line default
            planned = None
        if planned:
            return {"source": "LINE_DEFAULT", "policy": MOOD_POLICY_ID,
                    "declaration": {"mode": DEFAULT_MODE, "cues": planned["cues"], "default_policy": MOOD_POLICY_ID,
                                    "authored_declaration": authored, "mood_cues": True, "series_cache": True,
                                    "hard_stop_shots": planned["hard_stop_shots"],
                                    "palette": MOOD_PALETTE_ID, "style_family": style["family"],
                                    "style_family_source": style["source"], "style_family_reason": style["reason"],
                                    "mood_map": planned["mood_map"]}}
    else:
        try:
            palette = load_palette()
            style = resolve_style_family(contract, series_dir=series_dir, palette=palette)
            brief = family_default_bed(palette, style["family"], episode_bed=_cg.active(contract))
            if brief:
                family_bed = {"style": style, "brief": brief}
        except Exception:  # noqa: BLE001 -- the family must never break the line default
            family_bed = None
    cues = default_cues(contract)
    if cues and family_bed and family_bed.get("brief"):
        # no mood cues (or none marked): the one default bed in the series' instrumentation
        cues = [{**cue, "brief": str(family_bed["brief"])} for cue in cues]
        return {"source": "LINE_DEFAULT", "policy": DEFAULT_POLICY_ID,
                "declaration": {"mode": DEFAULT_MODE, "cues": cues, "default_policy": DEFAULT_POLICY_ID,
                                "authored_declaration": authored, "palette": MOOD_PALETTE_ID,
                                "style_family": family_bed["style"]["family"],
                                "style_family_source": family_bed["style"]["source"]}}
    if not cues:
        return {"source": "DEFAULT_NOT_APPLICABLE", "declaration": authored,
                "reason": "NO_SHOTS_OR_TOO_SHORT_FOR_A_DEFAULT_CUE"}
    return {"source": "LINE_DEFAULT", "policy": DEFAULT_POLICY_ID,
            "declaration": {"mode": DEFAULT_MODE, "cues": cues, "default_policy": DEFAULT_POLICY_ID,
                            "authored_declaration": authored}}


def effective_contract(contract: dict[str, Any], *, series_dir: Path | str | None = None) -> dict[str, Any] | None:
    """The derived contract when the line default applies, else None (use the authored contract)."""
    decision = resolve(contract, series_dir=series_dir)
    if decision["source"] != "LINE_DEFAULT":
        return None
    derived = copy.deepcopy(contract)
    derived.setdefault("audio_contract", {})["bgm"] = decision["declaration"]
    return derived


def _bound_by_source_plan(out_path: Path, contract: dict[str, Any]) -> bool:
    """True when ``out_path`` (an existing derived contract) is the one a recorded S6 BGM source plan beside it is
    bound to (contract_sha256) and differs from ``contract`` only in ``audio_contract.bgm``: the sources were generated
    for it, so an engine update between S6 and S7 must not re-derive it (S7 would then skip the music)."""
    try:
        if not out_path.is_file():
            return False
        sha = hashlib.sha256(out_path.read_bytes()).hexdigest()
        bound = False
        for plan_path in out_path.parent.glob("*_BGM_SOURCE_PLAN.json"):
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            if isinstance(plan, dict) and plan.get("contract_sha256") == sha:
                bound = True
                break
        if not bound:
            return False
        existing = json.loads(out_path.read_text(encoding="utf-8"))
        authored = (contract.get("audio_contract") or {}).get("bgm")
        if ((existing.get("audio_contract") or {}).get("bgm") or {}).get("authored_declaration") != authored:
            return False   # the writer changed the music decision itself (e.g. an explicit NONE opt-out)
        if is_explicit_opt_out(authored) or is_authored_music(authored):
            return False
        a, b = copy.deepcopy(existing), copy.deepcopy(contract)
        for row in (a, b):
            if isinstance(row.get("audio_contract"), dict):
                row["audio_contract"].pop("bgm", None)
        return a == b
    except (OSError, ValueError, AttributeError):
        return False


def instrument_audit(declaration: Any, contract: dict[str, Any], *, series_dir: Path | str | None = None
                     ) -> dict[str, Any] | None:
    """Free text audit of the music briefs against the series family (``audit_brief``); None when nothing is off.
    Advisory: the warning is recorded, nothing is blocked."""
    try:
        cues = declaration.get("cues") if isinstance(declaration, dict) else None
        if not cues:
            return None
        family = declaration.get("style_family")
        if not family:
            family = resolve_style_family(contract, series_dir=series_dir)["family"]
        rows = [{"cue_id": cue.get("cue_id"), "warnings": audit_brief(str(cue.get("brief") or ""), family)}
                for cue in cues if isinstance(cue, dict)]
        rows = [row for row in rows if row["warnings"]]
        if not rows:
            return None
        return {"schema": "nalu.bgm_instrument_audit.v1", "authority": "ADVISORY_NOT_A_GATE", "style_family": family,
                "cues": rows}
    except Exception:  # noqa: BLE001 -- an audit never breaks the music
        return None


def write_effective_contract(contract_path: Path, out_path: Path, *,
                             series_dir: Path | str | None = None) -> dict[str, Any]:
    """Write the derived contract (byte-stable: rewritten only when its content changes; kept as is while an S6 source
    plan is bound to it and the authored contract is unchanged).

    Returns {"source", "contract": <path to hand to the BGM tool / AgentCut builder>, ...}; ``instrument_warnings``
    (advisory, also written to ``<out dir>/<EP>_BGM_INSTRUMENT_AUDIT.json``) when a brief contradicts the family."""
    contract = json.loads(Path(contract_path).read_text(encoding="utf-8"))
    out_path = Path(out_path)
    if _bound_by_source_plan(out_path, contract):
        derived = json.loads(out_path.read_text(encoding="utf-8"))
        bgm = derived["audio_contract"]["bgm"]
        return {"source": "LINE_DEFAULT", "policy": bgm.get("default_policy", DEFAULT_POLICY_ID),
                "contract": str(out_path), "authored_contract": str(contract_path), "cues": bgm.get("cues") or [],
                "kept": "BOUND_BY_S6_SOURCE_PLAN"}
    decision = resolve(contract, series_dir=series_dir)
    audit = instrument_audit(decision.get("declaration"), contract, series_dir=series_dir)
    if audit is not None:
        try:
            episode = str(contract.get("episode") or "EP")
            target = out_path.parent / f"{episode}_BGM_INSTRUMENT_AUDIT.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
    warn = {"instrument_warnings": audit["cues"], "style_family": audit["style_family"]} if audit else {}
    if decision["source"] != "LINE_DEFAULT":
        return {"source": decision["source"], "contract": str(contract_path),
                **({"reason": decision["reason"]} if decision.get("reason") else {}), **warn}
    derived = copy.deepcopy(contract)
    derived.setdefault("audio_contract", {})["bgm"] = decision["declaration"]
    payload = json.dumps(derived, ensure_ascii=False, indent=2) + "\n"
    if not out_path.is_file() or out_path.read_text(encoding="utf-8") != payload:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    return {"source": "LINE_DEFAULT", "policy": derived["audio_contract"]["bgm"].get("default_policy", DEFAULT_POLICY_ID),
            "contract": str(out_path),
            "authored_contract": str(contract_path), "cues": derived["audio_contract"]["bgm"]["cues"], **warn}


# ------------------------------------------------------------------------------------------------------------ CLI
def lock_series_family(*, episode: str = "E01", series_dir: Path | str | None = None, family: str | None = None,
                       runtime_root: Path | str | None = None) -> dict[str, Any]:
    """Series start (hub agent or headless nalu-deploy): lock the style family from the runtime sources (brief, plan,
    series card, ``project.bgm_style_family``) before any music exists.  ``family`` = an explicit choice.  A weak
    detection (language only) writes nothing -- the first BGM run decides with the contract."""
    palette = load_palette()
    families = palette.get("families") or {}
    brief, config = _cp.runtime_sources(episode, runtime_root)
    root = Path(runtime_root) if runtime_root else _cp.default_runtime_root()
    lock_dir = Path(series_dir) if series_dir else (Path(root) / "series" / "bgm" if root else None)
    if lock_dir is None:
        return {"status": "NO_RUNTIME_ROOT"}
    chosen = normalise_family(family) if family else None
    if family and chosen not in families:
        return {"status": "ERROR", "reason": f"UNKNOWN_FAMILY:{family}"}
    if chosen:
        reason = "EXPLICIT"
    else:
        override, where = _family_override({}, brief, config)
        detected = detect_family({}, brief, extra_text=runtime_series_text(config, runtime_root=root))
        if override in families and not (override == "suspense_dark" and _ancient_beats(override, detected)):
            chosen, reason = override, where
        elif detected[1].startswith(("XIANXIA_KEYWORD:", "ERA_LOCK:", "PERIOD_KEYWORD:", "GENRE_KEYWORD:")):
            chosen, reason = detected
        else:
            return {"status": "NOT_LOCKED_WEAK_SIGNAL", "detected": detected[0], "reason": detected[1]}
    lock = lock_dir / STYLE_FAMILY_LOCK
    write_lock(lock, chosen, reason, episode=episode, palette=palette, title=_series_title(config),
               extra={"locked_at_series_start": True})
    return {"status": "LOCKED", "family": chosen, "reason": reason, "lock": str(lock)}


def main(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("lock", help="lock the series BGM style family (series start)")
    lk.add_argument("--episode", default="E01")
    lk.add_argument("--family", default=None, help="ancient_cn | modern_urban | suspense_dark | fantasy_xianxia | "
                                                    "western_en (default: detect from the runtime sources)")
    lk.add_argument("--series-dir", default=None)
    lk.add_argument("--runtime-root", default=None)
    ds = sub.add_parser("detect", help="print the family the contract / runtime resolves to (read only)")
    ds.add_argument("--contract", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "lock":
        out = lock_series_family(episode=a.episode, series_dir=a.series_dir, family=a.family,
                                 runtime_root=a.runtime_root)
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("status") in ("LOCKED", "NOT_LOCKED_WEAK_SIGNAL") else 2
    contract = json.loads(Path(a.contract).read_text(encoding="utf-8"))
    brief, config = _cp.runtime_sources(str(contract.get("episode") or "") or None)
    print(json.dumps(dict(zip(("family", "reason"), detect_family(contract, brief,
                                                                 extra_text=runtime_series_text(config)))),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
