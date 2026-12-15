#!/usr/bin/env python3
"""Bind and validate the project's cultural visual language before generation."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

SCHEMA = "qingshan.visual_culture_contract.v1"
PROFILE_ID = "QINGSHAN_NORTHERN_SONG_EASTERN_CINEMATIC"
ACTIVE_FROM_EPISODE = 54
# Fields S2 reads verbatim (build_episode_asset_requirements.style_block / visual_culture block).
STRUCTURAL_TEXT_FIELDS = (
    "profile_id", "story_world", "production_design", "armor_tradition",
    "lighting_language", "image_texture",
)
PALETTE_KEYS = ("base", "accent", "skin")

DEFAULT_CONTRACT: dict[str, Any] = {
    "schema": SCHEMA,
    "status": "LOCKED",
    "profile_id": PROFILE_ID,
    "decision_owner": "WRITER_DIRECTOR",
    "decision_basis": "剧本世界、时代、地域与项目视觉圣经",
    "source_ref": "WRITER_GENERATION_CONTRACT",
    "story_world": "北宋末年东方历史武侠世界",
    "production_design": "宋代中国木构、灰瓦、石砖、竹木器、宋制衣冠与东方兵甲；超现实梦境仍沿用同一东方造型体系",
    "armor_tradition": "宋代山文甲、札甲、鳞甲、兜鍪与东方护面结构；甲片以系带、皮革、织物和局部金属连接，不使用欧洲板甲轮廓",
    "palette_system": {
        "base": "低饱和黛青、月白、赭石、灰绿、烟墨",
        "accent": "暗朱、矿物青绿或旧金只作小面积叙事强调",
        "skin": "自然东方肤色，不用青灰尸色或橙青商业大片肤色",
    },
    "lighting_language": "宋画式含蓄层次、自然动机光、柔和高光滚降、保留暗部细节与适度留白；不用黑金海报硬光",
    "image_texture": "真人实拍历史短剧，丝绢、棉麻、木、石、陶瓷和旧金属的真实材料层次；不是游戏CG或概念海报",
    "forbidden_influences": [
        "欧洲中世纪骑士", "哥特式建筑", "西式板甲与尖面骑士盔", "十字军与纹章盾牌",
        "好莱坞黑金暗黑奇幻", "欧美史诗游戏海报", "蓝橙商业大片调色", "无来源神圣轮廓光",
    ],
}


try:
    from tools import render_style as _render_style
except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
    import render_style as _render_style  # type: ignore[no-redef]


def _style(contract: Any, render_style: Any = None) -> str:
    """The render style a prompt block is written in: the explicit argument, else the contract's own field."""
    return _render_style.normalise(render_style) or _render_style.from_contract(contract) or _render_style.DEFAULT_STYLE


def _look(contract: Any, render_style: Any = None, anime_look: Any = None) -> str:
    """The anime-family look (render_style.look_of): the explicit argument, the contract's own field, the runtime."""
    return _render_style.look_of(anime_look, render_style, contract)


def image_texture(contract: dict[str, Any] | None, *, render_style: Any = None, language: str = "zh",
                  anime_look: Any = None) -> str:
    """The 质感 / texture line: the writer's ``image_texture`` for live-action (verbatim), the anime texture for an
    anime series (render_style; a live-action "真人实拍 / real materials" texture would fight the art style)."""
    if _style(contract, render_style) == _render_style.ANIME:
        look = _look(contract, render_style, anime_look)
        return _render_style.look_text("IMAGE_TEXTURE_ZH" if str(language or "zh").startswith("zh")
                                       else "IMAGE_TEXTURE_EN", look)
    return str((contract or {}).get("image_texture") or "") if isinstance(contract, dict) else ""


#: ``visual_culture_contract.era_lock`` values a writer may declare.
ERA_LOCK_AUTHORED_WORLD = "AUTHORED_WORLD"
ERA_LOCK_EAST_ASIAN_PERIOD = "EAST_ASIAN_PERIOD"


#: ERA_SCOPED_PERIOD_LOCK_V1 (El hombre de España E01, 2026-12-15): era locks that name today's world.  Every
#: anachronism rule ("nothing modern", the Song-China forbidden set, Latin text as an anachronism) belongs to a
#: period / ancient world only; a contemporary series is never held to it.
CONTEMPORARY_ERA_LOCKS = frozenset({"CONTEMPORARY", "MODERN", "PRESENT_DAY", "MODERN_URBAN", "URBAN"})


def is_contemporary_era(contract: dict[str, Any] | None) -> bool:
    """True when the writer's era_lock names today's world (CONTEMPORARY / MODERN / PRESENT_DAY / MODERN_URBAN)."""
    if not isinstance(contract, dict):
        return False
    return str(contract.get("era_lock") or "").strip().upper().replace("-", "_").replace(" ", "_") \
        in CONTEMPORARY_ERA_LOCKS


def declared_era_lock(contract: dict[str, Any] | None) -> str:
    """The writer's explicit era_lock ("AUTHORED_WORLD" / "EAST_ASIAN_PERIOD"), or "" when undeclared."""
    if not isinstance(contract, dict):
        return ""
    mode = str(contract.get("era_lock") or "").strip().upper()
    return mode if mode in {ERA_LOCK_AUTHORED_WORLD, ERA_LOCK_EAST_ASIAN_PERIOD} else ""


def is_authored_world(contract: dict[str, Any] | None, *, dialogue_language: Any = None,
                      episode_number: int | None = None) -> bool:
    """True when the writer's own world (not the East-Asian period lock) governs the visual culture.

    2026-10-31 (holmes lab E11): S3 chose the culture lock by episode number and so locked a Victorian
    London contract to 自然东方肤色 + 【东方时代视觉锁】.  The contract decides: an explicit era_lock wins
    for every episode; with none declared, an English-dialogue line below ACTIVE_FROM_EPISODE is an authored
    world, and everything else keeps the legacy East-Asian / qingshan lock.
    """
    mode = declared_era_lock(contract)
    if mode:
        return mode == ERA_LOCK_AUTHORED_WORLD
    # Japanese / Korean lines (2026-11-18) and Spanish lines (2026-12-14) are never the Song-China period lock:
    # their world is authored
    if str(dialogue_language or "").strip().lower()[:2] in ("ja", "ko", "es"):
        return True
    if episode_number is not None and episode_number >= ACTIVE_FROM_EPISODE:
        return False
    return str(dialogue_language or "zh").strip().lower().startswith("en")


#: PERIOD_TRAIT_LOCK (device 1101 E24, 2026-11-23): a pre-modern East-Asian / xianxia line showed a demon and a
#: townsperson in modern round eyeglasses -- the identity-card trait plan offered glasses, and no lock named them.
#: Pre-modern = the writer's world is set before modern objects existed; the words below decide it (the contract
#: has no explicit field).  A negated mention ("no modern objects") is not a modern world.
_PREMODERN_WORDS = re.compile(
    r"古|仙|侠|修真|修仙|玄幻|江湖|王朝|朝代|宫廷|皇宫|帝国|先秦|秦汉|汉代|唐|宋|元代|明代|明朝|清代|清朝|三国|战国|春秋|魏晋|"
    r"朝鲜王朝|高丽|江户|平安时代|战国时代|"
    r"\b(?:ancient|dynast(?:y|ic)|xianxia|wuxia|cultivation|imperial|feudal|medieval|joseon|goryeo|edo|heian|"
    r"sengoku|samurai|shogun(?:ate)?|historical|period drama|song dynasty|tang dynasty|ming dynasty|qing dynasty|"
    r"han dynasty|immortal(?:s)?)\b", re.IGNORECASE)
_MODERN_WORDS = re.compile(
    r"现代|当代|都市|民国|科幻|未来|赛博|"
    r"現代|現在の|현대|"
    r"\b(?:modern|contemporary|urban|present[- ]day|near[- ]future|future|futuristic|sci[- ]?fi|cyberpunk|"
    r"victorian|edwardian|20th|21st|19\d0s|20\d0s|"
    r"moderno|moderna|modernos|modernas|contemporáneo|contemporánea|contemporáneos|contemporáneas|actualidad)\b",
    re.IGNORECASE)
_NEGATED_MODERN = re.compile(r"(?:\b(?:no|not|without|never|free of)\s+(?:any\s+)?|禁|无|不[见用出]?|没有)"
                             r"(?:modern|contemporary|现代|当代)\w*", re.IGNORECASE)
#: what a pre-modern frame must never show (H3 Never line, identity-card forbidden influences)
PERIOD_FORBIDDEN_ITEMS_EN = ("eyeglasses or spectacles", "modern accessories (wristwatches, earbuds, zips, plastic)",
                             "phones or screens", "modern clothing", "modern signage or printed text")
PERIOD_FORBIDDEN_INFLUENCES = ["eyeglasses/spectacles", "modern accessories"]


def is_premodern_period(contract: dict[str, Any] | None, *, dialogue_language: Any = None,
                        episode_number: int | None = None) -> bool:
    """True when the episode's world is set before modern objects (eyeglasses, phones, modern clothes) exist.

    An explicit ``era_lock: EAST_ASIAN_PERIOD`` is pre-modern unless the writer's own world words say modern
    (民国 / urban / near-future ...).  Any other contract (AUTHORED_WORLD, or no era_lock) is pre-modern only when its
    story_world / production_design / profile_id name a pre-modern world (古代 / 仙侠 / dynasty / Joseon ...) and no
    modern one.  No contract: False (nothing is stripped or banned on a guess)."""
    if not isinstance(contract, dict):
        return False
    if is_contemporary_era(contract):  # ERA_SCOPED_PERIOD_LOCK_V1: a declared contemporary era is never pre-modern
        return False
    text = " ".join(str(contract.get(key) or "") for key in ("story_world", "production_design", "profile_id"))
    text = _NEGATED_MODERN.sub(" ", text.replace("_", " ").replace("-", " "))
    modern = bool(_MODERN_WORDS.search(text))
    if declared_era_lock(contract) == ERA_LOCK_EAST_ASIAN_PERIOD:
        return not modern
    return bool(_PREMODERN_WORDS.search(text)) and not modern


def authored_world_prompt_block(contract: dict[str, Any] | None, *, language: Any = "en",
                                render_style: Any = None, anime_look: Any = None) -> str:
    """Image-prompt world lock derived from an authored contract: no culture defaults, no East-Asian bans.
    An anime series (render_style) gets the same lock followed by the anime art-style block."""
    if _style(contract, render_style) != _render_style.ANIME:
        return _authored_world_prompt_block(contract, language=language)
    if isinstance(contract, dict) and isinstance(contract.get("palette_system"), dict):  # flat colour, no real skin
        palette = contract["palette_system"]
        contract = {**contract, "palette_system": {**palette, "skin": _render_style.anime_skin_text(palette.get("skin"))}}
    block = _authored_world_prompt_block(contract, language=language)
    zh = str(language or "").strip().lower().startswith("zh")
    look = _look(contract, render_style, anime_look)
    return (_render_style.anime_lock(block, look) + "\n"
            + _render_style.look_text("IMAGE_STYLE_BLOCK_ZH" if zh else "IMAGE_STYLE_BLOCK_EN", look))


def _authored_world_prompt_block(contract: dict[str, Any] | None, *, language: Any = "en") -> str:
    c = contract if isinstance(contract, dict) else {}
    profile = str(c.get("profile_id") or "AUTHORED_WORLD").strip()
    world = str(c.get("story_world") or "").strip().rstrip(".。")
    skin = str((c.get("palette_system") or {}).get("skin") or "").strip().rstrip(".。")
    if str(language or "").strip().lower().startswith("zh"):
        return (
            f"【世界视觉锁】ID={profile}；世界、时代、地域、建筑、服装、器物与人物肤色严格按本提示词前文与剧本设定"
            + (f"（{world}" + (f"；肤色：{skin}" if skin else "") + "）" if world else "")
            + "；不漂移到其他时代、地域或文化；不用游戏海报光，不用蓝橙调色。"
        )
    return (
        f"WORLD VISUAL LOCK ({profile}): keep the world, era, region, architecture, wardrobe, props and complexions "
        "exactly as described above"
        + (f" ({world}" + (f"; complexion: {skin}" if skin else "") + ")" if world else "")
        + "; never drift into another era, region or culture; no game-poster light, no teal-orange grade."
    )


def bind_visual_culture_contract(payload: dict[str, Any]) -> dict[str, Any]:
    """Preserve Writer-owned culture decisions; never invent them downstream."""
    result = deepcopy(payload)
    return result


def prompt_block_zh(contract: dict[str, Any] | None = None, *, render_style: Any = None, anime_look: Any = None) -> str:
    block = _prompt_block_zh(contract)
    if block and _style(contract, render_style) == _render_style.ANIME:
        return _render_style.anime_lock(block, _look(contract, render_style, anime_look))
    return block


def _prompt_block_zh(contract: dict[str, Any] | None = None) -> str:
    if not isinstance(contract, dict):
        return ""
    c = contract
    return (
        f"【东方视觉文化硬合同】ID={c['profile_id']}；北宋东方武侠，宋制木构衣冠、札甲/山文甲/兜鍪；"
        "黛青月白赭石低饱和，自然柔光、真实材质。禁欧洲骑士/哥特/西式板甲尖面盔/纹章/黑金奇幻游戏海报/蓝橙调色。"
    )


def prompt_block_en(contract: dict[str, Any] | None = None, *, render_style: Any = None, anime_look: Any = None) -> str:
    block = _prompt_block_en(contract)
    if block and _style(contract, render_style) == _render_style.ANIME:
        return _render_style.anime_lock(block, _look(contract, render_style, anime_look))
    return block


def _prompt_block_en(contract: dict[str, Any] | None = None) -> str:
    if not isinstance(contract, dict):
        return ""
    if contract.get("provider_scene_domain") == "REALITY_NORTHERN_SONG":
        return (
            "EAST-ASIAN PERIOD VISUAL LOCK: Northern Song Chinese civilian clinic or street; Song timber, gray tile, stone, ceramic, "
            "bamboo and historically appropriate civilian dress; muted ink-blue/moon-white/ochre, soft motivated daylight, real materials. "
            "Never western medieval, Gothic, heraldic, black-gold fantasy, game-poster or teal-orange design. "
            "Keep the frame strictly civilian and render only registered current-unit elements."
        )
    return (
        "EAST-ASIAN PERIOD VISUAL LOCK: Northern Song Chinese wuxia; Song timber/dress, lamellar or mountain-pattern armor, Chinese helmets; "
        "muted ink-blue/moon-white/ochre, soft motivated light, real materials. Never European medieval/Gothic, Western plate armor/pointed knight helmets, "
        "heraldry, black-gold Western fantasy/game-poster light, or teal-orange grade."
    )


def _episode_number(payload: dict[str, Any]) -> int | None:
    match = re.match(r"E(\d+)", str(payload.get("episode") or payload.get("unit_id") or "").upper())
    return int(match.group(1)) if match else None


def validate_visual_culture_contract(
    payload: dict[str, Any], *, prompt_text: str | None = None,
) -> dict[str, Any]:
    episode = _episode_number(payload)
    contract = payload.get("visual_culture_contract")
    # an explicitly AUTHORED_WORLD contract is never governed by the qingshan profile (holmes lab E11)
    required = (episode is not None and episode >= ACTIVE_FROM_EPISODE
                and declared_era_lock(contract) != ERA_LOCK_AUTHORED_WORLD)
    failures: list[str] = []
    if not isinstance(contract, dict):
        # 2026-09-22: S2 (build_episode_asset_requirements.style_block) dereferences every structural
        # field below unconditionally, so a missing/incomplete contract must fail here as a writer
        # blocker instead of surfacing later as a KeyError (device-2 《佛本是道》 E01 finding #14).
        failures.append("VISUAL_CULTURE_CONTRACT_MISSING")
    if isinstance(contract, dict):
        for field in STRUCTURAL_TEXT_FIELDS:
            if not str(contract.get(field) or "").strip():
                failures.append(f"VISUAL_CULTURE_{field.upper()}_MISSING")
        palette = contract.get("palette_system")
        if not isinstance(palette, dict):
            failures.append("VISUAL_CULTURE_PALETTE_SYSTEM_MISSING")
        else:
            for key in PALETTE_KEYS:
                if not str(palette.get(key) or "").strip():
                    failures.append(f"VISUAL_CULTURE_PALETTE_{key.upper()}_MISSING")
        if not isinstance(contract.get("forbidden_influences"), list):
            failures.append("VISUAL_CULTURE_FORBIDDEN_INFLUENCES_NOT_A_LIST")
        if contract.get("schema") != SCHEMA:
            failures.append("VISUAL_CULTURE_CONTRACT_SCHEMA_INVALID")
        if contract.get("status") != "LOCKED":
            failures.append("VISUAL_CULTURE_CONTRACT_NOT_LOCKED")
        if contract.get("profile_id") != PROFILE_ID and required:
            # 2026-09-20 (nalu line): the qingshan profile is mandated only from ACTIVE_FROM_EPISODE on.
            # Below it a line carries its own locked profile (夜无疆 uses
            # YEWUJIANG_PERMANENT_NIGHT_TANGSONG_VILLAGE_V2), and compile_grouped_seedance_manifest.py
            # now injects that contract into every compiled unit — which made this check reject
            # every E08 unit.  Episodes at or above ACTIVE_FROM_EPISODE are unaffected.
            failures.append("VISUAL_CULTURE_PROFILE_NOT_QINGSHAN_NORTHERN_SONG")
        if contract.get("decision_owner") != "WRITER_DIRECTOR":
            failures.append("VISUAL_CULTURE_DECISION_OWNER_NOT_WRITER_DIRECTOR")
        for field in ("decision_basis", "source_ref"):
            if not str(contract.get(field) or "").strip():
                failures.append(f"VISUAL_CULTURE_{field.upper()}_MISSING")
        if len(contract.get("forbidden_influences") or []) < 6:
            failures.append("VISUAL_CULTURE_FORBIDDEN_INFLUENCES_INCOMPLETE")
        # The Chinese token battery below spells the qingshan profile verbatim, so it can only be
        # demanded of the episodes that profile governs (>= ACTIVE_FROM_EPISODE).  Before the unit
        # injection added 2026-09-20 in compile_grouped_seedance_manifest.py, a nalu unit carried no
        # contract at all and this block never ran; keeping it off below the activation episode
        # restores that behaviour without relaxing anything for E54+.
        if prompt_text is not None and required:
            required_tokens = (
                (("EAST-ASIAN PERIOD VISUAL LOCK", "Northern Song", "western medieval", "strictly civilian", "black-gold")
                 if contract.get("provider_scene_domain") == "REALITY_NORTHERN_SONG" else
                 ("EAST-ASIAN PERIOD VISUAL LOCK", "Northern Song", "European medieval", "Western plate armor", "black-gold"))
                if "EAST-ASIAN PERIOD VISUAL LOCK" in prompt_text else
                (PROFILE_ID, "宋", "东方", "欧洲", "板甲", "黑金")
            )
            failures.extend(
                f"VISUAL_CULTURE_PROMPT_TOKEN_MISSING:{token}"
                for token in required_tokens if token not in prompt_text
            )
    for row in payload.get("reference_bindings") or payload.get("reference_image_sequence") or []:
        if str(row.get("identity_visual_contract") or "").upper() != "FULLY_CONCEALED_IDENTITY":
            continue
        if row.get("cultural_style_profile_id") != PROFILE_ID:
            failures.append(
                "FULL_APPEARANCE_IDENTITY_REFERENCE_CULTURE_UNADMITTED:"
                + str(row.get("entity_id") or "UNKNOWN")
            )
    return {
        "schema": "qingshan.visual_culture_contract_gate.v1",
        "status": "PASS" if not failures else "FAIL",
        "required": required,
        "profile_id": contract.get("profile_id") if isinstance(contract, dict) else None,
        "failures": failures,
    }
