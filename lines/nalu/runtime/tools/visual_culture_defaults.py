#!/usr/bin/env python3
"""Fill the fields of a writer-authored ``visual_culture_contract`` that S2 reads but the writer left out.

2026-12-08 (Mac test lines L02 wuxia / L03 English mafia, S2 CODE_BLOCKER): the Opus writer authored a NEW series'
SERIES_CARD with ``profile_id / story_world / production_design / image_texture`` only.  screenplay_compile passed the
block through, and ``build_episode_asset_requirements`` dereferenced ``palette_system.base``, ``lighting_language`` and
``forbidden_influences`` -> ``KeyError``.  Any new series (ROAN scriptless orders included) could hit it.

:func:`normalise` keeps every authored value verbatim and fills only the missing ones, from a default set chosen by
the series' world: pre-modern East-Asian (wuxia / ancient / xianxia, via the BGM family detection), contemporary
(present-day words or era_lock CONTEMPORARY; suspense gets a darker palette), else a neutral "the world the script
states" set.  Text is Chinese when the authored block is (or the line is zh), English otherwise.  What was filled is
recorded on the contract (``engine_defaults``) and returned, so S1 can report it.  Never raises, never blocks.
"""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

SCHEMA = "qingshan.visual_culture_contract.v1"
TOOL = "visual_culture_defaults.v1"
PALETTE_KEYS = ("base", "accent", "skin")
TEXT_FIELDS = ("profile_id", "story_world", "production_design", "armor_tradition", "lighting_language",
               "image_texture", "decision_basis", "source_ref")

_CJK = re.compile(r"[一-鿿]")
_MODERN = re.compile(r"现代|当代|都市|\b(?:modern|contemporary|present[- ]day|urban|21st[- ]century)\b", re.IGNORECASE)
_MODERN_ERA_LOCKS = {"CONTEMPORARY", "MODERN", "PRESENT_DAY", "MODERN_URBAN", "URBAN"}

_COMMON = {
    "zh": {"decision_owner": "WRITER_DIRECTOR", "decision_basis": "剧本世界、时代与地域（引擎按题材补全）",
           "source_ref": "SERIES_CARD.yaml",
           "story_world": "按剧本写明的世界、时代与地域", "production_design": "按剧本写明的时代与地域：真实建筑、器物与衣着",
           "image_texture": "写实摄影，真实材质与自然皮肤纹理"},
    "en": {"decision_owner": "WRITER_DIRECTOR", "decision_basis": "the script's own world, era and region (engine default)",
           "source_ref": "SERIES_CARD.yaml",
           "story_world": "the world, era and region the script states",
           "production_design": "architecture, wardrobe and props of the world the script states",
           "image_texture": "live-action photographic realism, real materials, natural skin texture"},
}

#: per world kind x language: palette / lighting / armor / forbidden influences
DEFAULTS: dict[str, dict[str, dict[str, Any]]] = {
    "period_east_asian": {
        "zh": {"palette_system": {"base": "低饱和的木色、灰瓦、石青、土黄与布帛本色",
                                  "accent": "朱红、旧金或靛蓝只作服饰与道具的小面积强调",
                                  "skin": "自然东亚肤色，保留真实皮肤纹理"},
               "lighting_language": "自然动机光：日景天光与窗光，夜景灯笼、烛火与月光的冷暖对比，保留暗部细节；不用黑金海报硬光",
               "armor_tradition": "仅剧本写明时出现，形制取剧本时代的东方兵甲与刀剑；不使用欧洲板甲轮廓",
               "forbidden_influences": ["现代建筑、现代交通工具、电器与枪械", "现代服饰、眼镜与现代配饰",
                                        "欧洲中世纪骑士与西式板甲", "游戏CG或概念海报质感", "蓝橙商业大片调色",
                                        "塑料皮肤、蜡质磨皮与过度锐化"]},
        "en": {"palette_system": {"base": "muted wood, grey tile, stone-blue, ochre and undyed cloth",
                                  "accent": "vermilion, old gold or indigo only as small wardrobe and prop accents",
                                  "skin": "natural East-Asian complexions with real skin texture"},
               "lighting_language": "natural motivated light: daylight and window light by day, lanterns, candles and "
                                    "moonlight by night, shadow detail kept; no black-gold poster light",
               "armor_tradition": "only when the script states it, East-Asian armor and blades of the script's era; "
                                  "never European plate silhouettes",
               "forbidden_influences": ["modern buildings, vehicles, electronics and firearms",
                                        "modern clothing, eyeglasses and modern accessories",
                                        "European medieval knights and Western plate armor",
                                        "game CG or concept-poster look", "teal-orange blockbuster grade",
                                        "plastic skin, waxy smoothing and over-sharpening"]},
    },
    "contemporary": {
        "zh": {"palette_system": {"base": "现代都市低饱和的灰、黑、米白与木色",
                                  "accent": "灯牌、霓虹与服装配饰的小面积强调色",
                                  "skin": "自然肤色，按人物设定，保留真实皮肤纹理"},
               "lighting_language": "现代实景动机光：室内实用灯具与窗光，夜景街灯与霓虹，保留暗部细节；不用游戏海报光",
               "armor_tradition": "无盔甲；仅剧本写明时出现现代防护装备",
               "forbidden_influences": ["古装、盔甲与奇幻造型", "超自然特效与魔法光", "游戏CG或概念海报质感",
                                        "黑金奇幻海报光", "蓝橙商业大片调色", "塑料皮肤、蜡质磨皮与画面文字水印"]},
        "en": {"palette_system": {"base": "muted contemporary greys, blacks, off-whites and wood tones",
                                  "accent": "signage, neon and wardrobe accessories as small accents",
                                  "skin": "natural complexions as each character is described, real skin texture"},
               "lighting_language": "contemporary motivated light: practical lamps and window light inside, street "
                                    "lights and neon at night, shadow detail kept; no game-poster light",
               "armor_tradition": "no armor; modern protective gear only when the script states it",
               "forbidden_influences": ["period costume, armor and fantasy designs", "supernatural effects or magic glow",
                                        "game CG or concept-poster look", "black-gold fantasy poster light",
                                        "teal-orange blockbuster grade",
                                        "plastic skin, waxy smoothing, visible text and watermarks"]},
    },
    "neutral": {
        "zh": {"palette_system": {"base": "剧本世界的自然低饱和色", "accent": "只作小面积叙事强调",
                                  "skin": "自然肤色，按人物设定，保留真实皮肤纹理"},
               "lighting_language": "自然动机光、柔和高光滚降、保留暗部细节；不用黑金海报硬光",
               "armor_tradition": "仅剧本写明时出现，形制取剧本自己的世界",
               "forbidden_influences": ["漂移到其他时代或文化", "游戏CG或概念海报质感", "黑金奇幻海报光",
                                        "蓝橙商业大片调色", "无来源轮廓光", "画面文字与水印"]},
        "en": {"palette_system": {"base": "natural, muted palette of the stated world", "accent": "small narrative accents only",
                                  "skin": "natural complexions as each character is described"},
               "lighting_language": "natural motivated light, soft highlight roll-off, shadow detail kept",
               "armor_tradition": "only when the script states it, in the script's own world",
               "forbidden_influences": ["drift into another era or culture", "game CG or concept-poster look",
                                        "black-gold fantasy poster light", "teal-orange blockbuster grade",
                                        "unmotivated rim light", "visible text and watermarks"]},
    },
}
#: suspense / crime in a contemporary world: a darker base, same everything else
SUSPENSE_PALETTE = {
    "zh": {"base": "低调暗部、冷灰与深蓝黑", "accent": "暖色实用光源与血迹等叙事细节的小面积强调"},
    "en": {"base": "low-key shadows, cold greys and blue-black", "accent": "warm practical lights and story details "
                                                                           "such as blood as small accents"},
}


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or value in ([], {})


def _language(vcc: dict[str, Any], dialogue_language: Any) -> str:
    authored = " ".join(str(v) for v in vcc.values() if isinstance(v, str))
    if _CJK.search(authored):
        return "zh"
    if authored.strip():
        return "en"
    return "zh" if str(dialogue_language or "zh").strip().lower().startswith("zh") else "en"


#: a negated clause ("无古装与奇幻物件", "无现代物件", "no period costume") names what the world is NOT: dropped before
#: any keyword detection (the L03 card's "无古装" otherwise read as an ancient-China world)
_NEGATED_CLAUSE = re.compile(r"(?:\b(?:no|not|without|never|free of)\b|禁止?|无|不[见用出要]|没有)[^，,；;。.、\n]*",
                             re.IGNORECASE)


def _cleaned(vcc: dict[str, Any]) -> dict[str, Any]:
    return {k: (_NEGATED_CLAUSE.sub(" ", v) if isinstance(v, str) else v) for k, v in vcc.items()
            if "forbidden" not in k}


def _family(vcc: dict[str, Any], dialogue_language: Any, extra: str) -> tuple[str, str]:
    try:
        import nalu_bgm_default as _bgm  # noqa: PLC0415 -- same directory
        return _bgm.detect_family({"visual_culture_contract": vcc, "dialogue_language": dialogue_language},
                                  extra_text=extra)
    except Exception:  # noqa: BLE001 -- a flat test path without the BGM module: era lock only
        if str(vcc.get("era_lock") or "").upper() == "EAST_ASIAN_PERIOD":
            return "ancient_cn", "ERA_LOCK:EAST_ASIAN_PERIOD"
        return "", "UNDETECTED"


def world_kind(vcc: dict[str, Any], *, dialogue_language: Any = None, extra_text: str = "") -> tuple[str, str]:
    """(kind, reason): ``period_east_asian`` / ``contemporary`` / ``contemporary_suspense`` / ``neutral``.

    The writer's era_lock decides first; then xianxia words; then present-day words; then the other ancient-China
    words (BGM family detection, negated clauses removed); else neutral."""
    clean = _cleaned(vcc)
    extra = _NEGATED_CLAUSE.sub(" ", extra_text or "")
    family, reason = _family(clean, dialogue_language, extra)
    era = str(vcc.get("era_lock") or "").strip().upper()
    text = " ".join(str(clean.get(k) or "") for k in ("story_world", "production_design", "profile_id",
                                                       "decision_basis")).replace("_", " ").replace("-", " ")
    modern = era in _MODERN_ERA_LOCKS or bool(_MODERN.search(text + " " + extra))
    if era == "EAST_ASIAN_PERIOD" or family == "fantasy_xianxia" or (family == "ancient_cn" and not modern):
        return "period_east_asian", f"BGM_FAMILY:{family}:{reason}"
    if modern:
        why = f"ERA_LOCK:{era}" if era in _MODERN_ERA_LOCKS else "MODERN_WORDS"
        if family == "suspense_dark":
            return "contemporary_suspense", f"{why}+BGM_FAMILY:suspense_dark"
        return "contemporary", why
    return "neutral", f"NO_ERA_SIGNAL:{family or 'none'}"


def normalise(given: dict[str, Any] | None, *, dialogue_language: Any = None,
              extra_text: str = "") -> tuple[dict[str, Any], list[str]]:
    """(complete contract, filled field paths).  Authored values are kept verbatim; only blanks are filled."""
    vcc = deepcopy(given) if isinstance(given, dict) else {}
    lang = _language(vcc, dialogue_language)
    kind, reason = world_kind(vcc, dialogue_language=dialogue_language, extra_text=extra_text)
    base_kind = "contemporary" if kind.startswith("contemporary") else kind
    table = deepcopy(DEFAULTS[base_kind][lang])
    if kind == "contemporary_suspense":
        table["palette_system"].update(SUSPENSE_PALETTE[lang])
    filled: list[str] = []
    if _blank(vcc.get("schema")):
        vcc["schema"] = SCHEMA
    if _blank(vcc.get("status")):
        vcc["status"] = "LOCKED"
    defaults = {**_COMMON[lang], **table, "profile_id": "NALU_AUTHORED_WORLD_FROM_CONTRACT"}
    for field in (*TEXT_FIELDS, "decision_owner"):
        if _blank(vcc.get(field)):
            vcc[field] = defaults[field]
            filled.append(field)
    palette = vcc.get("palette_system")
    if isinstance(palette, str) and palette.strip():  # a one-line palette is the base colour scheme
        palette = {"base": palette.strip()}
    palette = dict(palette) if isinstance(palette, dict) else {}
    for key in PALETTE_KEYS:
        if _blank(palette.get(key)):
            palette[key] = table["palette_system"][key]
            filled.append(f"palette_system.{key}")
    vcc["palette_system"] = palette
    forbidden = vcc.get("forbidden_influences")
    if isinstance(forbidden, str) and forbidden.strip():
        forbidden = [part.strip() for part in re.split(r"[；;、\n]", forbidden) if part.strip()]
    if isinstance(forbidden, list) and [f for f in forbidden if str(f).strip()]:
        vcc["forbidden_influences"] = [str(f) for f in forbidden if str(f).strip()]
    else:
        vcc["forbidden_influences"] = list(table["forbidden_influences"])
        filled.append("forbidden_influences")
    if filled:
        vcc["engine_defaults"] = {"tool": TOOL, "world_kind": kind, "reason": reason, "language": lang,
                                  "filled": filled}
    return vcc, filled
