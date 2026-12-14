#!/usr/bin/env python3
"""One per-series render style: ``live_action`` (the historical line, the default) or ``anime``.

Owner + boss 2026-11-19, after the paid JA-01 probe (``~/Desktop/动漫风格测试``): MiniMax-H3 holds 2D cel-shaded
TV-anime style, on-model characters and Japanese lip-sync from anime keyframes, but InsightFace cannot tell anime
characters apart (a DIFFERENT character's card scored 0.587 > the 0.45 pass threshold; the speaker was detected on
1 frame of 9).  So an anime series changes two things and nothing else:

* the prompt blocks (identity cards, plates, keyframes, H3, poster, Codex note) say "2D anime", never "live-action /
  real materials / photographic";
* every InsightFace identity / face-count / speaker-framing / push-in measurement is NOT_APPLICABLE and never blocks
  or auto-redoes; the identity evidence is the engine's existing VLM review (``vlm_review_protocol``) answering an
  anime character-consistency question (hair colour and style, eye colour, outfit, accessories vs the card).

Where a series declares it (first hit wins):

1. the generation contract ``visual_culture_contract.render_style`` (also a compiled unit's copy of it, or a
   top-level ``render_style`` on a unit);
2. the episode's production brief ``render_style`` (``<runtime>/briefs/<EP>_PRODUCTION_BRIEF.json``);
3. the runtime ``qingshan.json`` ``project.render_style`` (series-wide default);
4. ``live_action``.

Live-action output is byte-identical to before this module: every site keeps its historical text and only
branches when the resolved style is ``anime``.  Pure data and functions; the runtime lookups read two small JSON
files and never raise.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

LIVE_ACTION = "live_action"
ANIME = "anime"
STYLES = (LIVE_ACTION, ANIME)
DEFAULT_STYLE = LIVE_ACTION
FIELD = "render_style"

_ALIASES = {
    "live_action": LIVE_ACTION, "liveaction": LIVE_ACTION, "live": LIVE_ACTION, "realistic": LIVE_ACTION,
    "real": LIVE_ACTION, "photographic": LIVE_ACTION, "真人": LIVE_ACTION, "实拍": LIVE_ACTION,
    "anime": ANIME, "2d_anime": ANIME, "japanese_anime": ANIME, "tv_anime": ANIME, "cel_shaded": ANIME,
    "animation": ANIME, "动漫": ANIME, "动画": ANIME, "アニメ": ANIME,
}

# --------------------------------------------------------------------------- anime look (2026-12-14)
#: The look of an anime-family (non-photographic) series.  Every gate / measurement decision is the anime one for
#: every look (``is_anime`` / ``== ANIME`` stay true); only the prompt / question / note TEXT changes.
#: ``jp_tv_anime`` (the default) is byte-identical to the anime text before looks existed; ``us_tv_cartoon`` is an
#: original American adult animated-sitcom 2D TV-cartoon look (flat colours, thick clean outlines, exaggerated
#: proportions and expressions, sitcom staging) -- never a copy of any existing show, its characters or designs.
JP_TV_ANIME = "jp_tv_anime"
US_TV_CARTOON = "us_tv_cartoon"
LOOKS = (JP_TV_ANIME, US_TV_CARTOON)
DEFAULT_LOOK = JP_TV_ANIME
LOOK_FIELD = "anime_look"

_LOOK_ALIASES = {
    "jp_tv_anime": JP_TV_ANIME, "jp_anime": JP_TV_ANIME, "japanese_anime": JP_TV_ANIME, "tv_anime": JP_TV_ANIME,
    "japanese_tv_anime": JP_TV_ANIME, "日式动画": JP_TV_ANIME, "日漫": JP_TV_ANIME,
    "us_tv_cartoon": US_TV_CARTOON, "us_cartoon": US_TV_CARTOON, "western_cartoon": US_TV_CARTOON,
    "adult_animated_sitcom": US_TV_CARTOON, "animated_sitcom": US_TV_CARTOON, "american_cartoon": US_TV_CARTOON,
    "tv_cartoon": US_TV_CARTOON, "2d_cartoon": US_TV_CARTOON, "cartoon": US_TV_CARTOON,
    "美式动画": US_TV_CARTOON, "美式卡通": US_TV_CARTOON, "美式成人动画": US_TV_CARTOON,
}
#: render_style values that name the US look directly (one config key is enough): they normalise to ANIME and
#: imply ``us_tv_cartoon``
_STYLE_IMPLIES_US = ("us_tv_cartoon", "us_cartoon", "western_cartoon", "adult_animated_sitcom", "animated_sitcom",
                     "american_cartoon", "tv_cartoon", "2d_cartoon", "cartoon", "美式动画", "美式卡通", "美式成人动画")
_ALIASES.update({key: ANIME for key in _STYLE_IMPLIES_US})


# --------------------------------------------------------------------------- resolution
def normalise(value: Any) -> str | None:
    """"anime" / "2D-anime" / "Live Action" ... -> one of STYLES; anything else -> None."""
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _ALIASES.get(text)


def from_contract(contract: Any) -> str | None:
    """The style a generation contract, a visual_culture_contract or a compiled unit declares (None = silent)."""
    if not isinstance(contract, dict):
        return None
    vcc = contract.get("visual_culture_contract")
    for source in (vcc if isinstance(vcc, dict) else None, contract):
        if isinstance(source, dict):
            style = normalise(source.get(FIELD))
            if style:
                return style
    return None


def from_brief(brief: Any) -> str | None:
    return normalise(brief.get(FIELD)) if isinstance(brief, dict) else None


def from_config(config: Any) -> str | None:
    project = config.get("project") if isinstance(config, dict) else None
    return normalise(project.get(FIELD)) if isinstance(project, dict) else None


def resolve(contract: Any = None, brief: Any = None, config: Any = None) -> str:
    """contract -> brief -> runtime config -> live_action."""
    return from_contract(contract) or from_brief(brief) or from_config(config) or DEFAULT_STYLE


def _read(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def default_runtime_root() -> Path | None:
    try:
        import nalu_paths as _np  # noqa: PLC0415 - runtime tools dir
    except ImportError:  # pragma: no cover - imported from engine tools/ without the runtime dir
        try:
            import importlib.util as _util  # noqa: PLC0415
            spec = _util.spec_from_file_location("nalu_paths", Path(__file__).resolve().parent / "nalu_paths.py")
            _np = _util.module_from_spec(spec)
            spec.loader.exec_module(_np)  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            return None
    return Path(f"{_np.RUNTIME_ROOT}")


def brief_path(runtime_root: Path, episode: str) -> Path:
    return Path(runtime_root) / "briefs" / f"{episode}_PRODUCTION_BRIEF.json"


def resolve_runtime(episode: str | None = None, *, contract: Any = None,
                    runtime_root: Path | str | None = None) -> str:
    """``resolve`` with the brief and ``qingshan.json`` read from the runtime root (env / pin / beside tools)."""
    style = from_contract(contract)
    if style:
        return style
    root = Path(runtime_root) if runtime_root else default_runtime_root()
    if root is None:
        return DEFAULT_STYLE
    brief = _read(brief_path(root, episode)) if episode else None
    return from_brief(brief) or from_config(_read(root / "qingshan.json")) or DEFAULT_STYLE


def _key(value: Any) -> str:
    return str(value or "").strip().lower().replace("-", "_").replace(" ", "_")


def normalise_look(value: Any) -> str | None:
    """"us_tv_cartoon" / "western cartoon" / "美式动画" / "jp_tv_anime" ... -> one of LOOKS; anything else -> None."""
    return _LOOK_ALIASES.get(_key(value))


def look_from_style_value(value: Any) -> str | None:
    """The look a raw ``render_style`` value implies ("cartoon" -> us_tv_cartoon); None for "anime" / live-action."""
    return US_TV_CARTOON if _key(value) in _STYLE_IMPLIES_US else None


def _look_in(source: Any) -> str | None:
    if not isinstance(source, dict):
        return None
    return normalise_look(source.get(LOOK_FIELD)) or look_from_style_value(source.get(FIELD))


def look_from_contract(contract: Any) -> str | None:
    """The look a generation contract, a visual_culture_contract or a compiled unit declares (None = silent)."""
    if not isinstance(contract, dict):
        return None
    vcc = contract.get("visual_culture_contract")
    return _look_in(vcc) or _look_in(contract)


def look_from_brief(brief: Any) -> str | None:
    return _look_in(brief)


def look_from_config(config: Any) -> str | None:
    return _look_in(config.get("project")) if isinstance(config, dict) else None


def resolve_look(contract: Any = None, brief: Any = None, config: Any = None) -> str:
    """contract -> brief -> runtime config -> jp_tv_anime (the same order as ``resolve``)."""
    return look_from_contract(contract) or look_from_brief(brief) or look_from_config(config) or DEFAULT_LOOK


def resolve_look_runtime(episode: str | None = None, *, contract: Any = None,
                         runtime_root: Path | str | None = None) -> str:
    """``resolve_look`` with the brief and ``qingshan.json`` read from the runtime root (as ``resolve_runtime``)."""
    look = look_from_contract(contract)
    if look:
        return look
    root = Path(runtime_root) if runtime_root else default_runtime_root()
    if root is None:
        return DEFAULT_LOOK
    brief = _read(brief_path(root, episode)) if episode else None
    return look_from_brief(brief) or look_from_config(_read(root / "qingshan.json")) or DEFAULT_LOOK


def look_of(*sources: Any, episode: str | None = None, runtime_root: Path | str | None = None) -> str:
    """The look a call site renders in: the first source that declares one (a look name, a raw render_style value
    such as "cartoon", a contract / unit / visual_culture_contract / brief / runtime config dict), else the episode
    brief and ``qingshan.json`` of the runtime (``resolve_look_runtime``), else jp_tv_anime.  Call it only on the
    anime branch: live-action never reads a look."""
    for source in sources:
        if isinstance(source, dict):
            look = look_from_contract(source) or look_from_config(source)
        else:
            look = normalise_look(source) or look_from_style_value(source)
        if look:
            return look
    return resolve_look_runtime(episode, runtime_root=runtime_root)


def is_us_cartoon(look: Any) -> bool:
    return normalise_look(look) == US_TV_CARTOON


def is_anime(value: Any) -> bool:
    """True for "anime", or for a contract / unit that declares it."""
    if isinstance(value, dict):
        return from_contract(value) == ANIME
    return normalise(value) == ANIME


def stamp(contract: dict[str, Any] | None, style: str, look: Any = None) -> dict[str, Any] | None:
    """A copy of a visual_culture_contract carrying ``render_style`` (only for anime: live-action stays unstamped
    so every live-action unit is byte-identical) and, for a non-default look, ``anime_look`` (a jp_tv_anime unit
    stays byte-identical too)."""
    if not isinstance(contract, dict) or normalise(style) != ANIME:
        return contract
    out = {**contract, FIELD: ANIME}
    look = normalise_look(look) or look_from_style_value(style) or look_from_contract(contract)
    if look and look != DEFAULT_LOOK:
        out[LOOK_FIELD] = look
    return out


# --------------------------------------------------------------------------- prompt blocks (anime only)
#: the wording that held in the paid probe (identity cards, keyframes)
STYLE_PHRASE_EN = ("modern high-quality Japanese TV anime, 2D cel-shaded, clean consistent line art, "
                   "not photorealistic, not 3D")
IMAGE_STYLE_BLOCK_EN = (
    "ART STYLE LOCK (anime): modern high-quality Japanese TV anime key visual, 2D cel-shaded animation style, clean "
    "consistent line art, flat cel shading with soft two-tone shadows, large expressive anime eyes, detailed hair "
    "strands drawn as clean shapes. Not photorealistic, not 3D, not a real person, no photographic skin texture."
)
IMAGE_STYLE_BLOCK_ZH = (
    "【画风锁·日式电视动画】modern high-quality Japanese TV anime, 2D cel-shaded, clean consistent line art, "
    "not photorealistic, not 3D：现代高品质日式电视动画，2D 赛璐璐上色，干净统一的线稿，平涂配柔和的两阶阴影，"
    "动画式大眼睛，发丝画成干净的块面；不写实、不做3D、不是真人，没有照片式皮肤质感。"
)
IMAGE_TEXTURE_ZH = "现代高品质日式电视动画：2D 赛璐璐上色、干净统一的线稿、平涂与柔和两阶阴影；不写实、不做3D、不是真人照片质感"
IMAGE_TEXTURE_EN = ("modern high-quality Japanese TV anime: 2D cel shading, clean consistent line art, flat colour "
                    "with soft two-tone shadows; not photorealistic, not 3D, no photographic skin")
#: replaces the live-action texture / ban pair of the authored-world fallback contract (bootstrap_identity_cards)
FORBIDDEN_INFLUENCES_EN = (
    "drift into another era or culture", "photorealistic, live-action or 3D CGI look",
    "style drift between frames or views", "black-gold fantasy poster light",
    "teal-orange blockbuster grade", "visible text and watermarks",
)

# H3 (English provider prompt)
H3_GENRE = "2D anime short drama"
H3_ART_STYLE_LINE = (
    "art_style: 2D Japanese TV anime, cel-shaded, clean line art, flat anime colouring, TV anime quality; NOT "
    "photorealistic, not live-action, not 3D CGI, no real human faces or photographic skin. Every frame stays a "
    "hand-drawn-looking anime frame matching @Image1."
)
H3_NEGATIVES = ("photorealistic, live-action, real people, 3D render", "style drift or face morphing")


def h3_insert_genre(props: str, look: Any = None) -> str:
    if is_us_cartoon(look):
        return (f"a single 2D cartoon insert shot of {props}; flat colours, thick clean outlines, no people, no "
                "hands, no body parts")
    return f"a single anime insert shot of {props}; 2D cel-shaded, no people, no hands, no body parts"


H3_RESCUE_HEADER = "H3 2D ANIME SHORT-DRAMA AUDIO RESCUE. MACHINE METADATA IS NEVER SPOKEN."
H3_RESCUE_STYLE = "STYLE=2D_JAPANESE_TV_ANIME_CEL_SHADED;NOT_PHOTOREAL;NOT_3D"

#: live-action lock wording -> anime wording (period / world locks, visual-culture prompt blocks).  Applied only
#: when the style is anime, so the live-action text never changes.
_LOCK_SUBSTITUTIONS_EN = (
    ("real materials, soft motivated light, muted natural palette",
     "clean anime line art and stable cel shading, soft motivated light, muted consistent palette"),
    ("real materials, soft motivated light, natural grade",
     "clean anime line art and stable cel shading, soft motivated light, consistent palette"),
    ("soft motivated daylight, real materials", "soft motivated daylight, clean anime line art and cel shading"),
    ("soft motivated light, real materials", "soft motivated light, clean anime line art and cel shading"),
    ("game-poster light", "photoreal or 3D CGI rendering"),
    ("game-poster", "photoreal or 3D CGI"),
)
_LOCK_SUBSTITUTIONS_ZH = (
    ("自然柔光、真实材质", "自然柔光、干净线稿与稳定的赛璐璐上色"),
    ("真实材质", "统一的动画材质表现（赛璐璐上色、干净线稿）"),
    ("黑金奇幻游戏海报", "黑金奇幻海报/写实或3D渲染"),
    ("游戏海报光", "写实或3D渲染光"),
)


#: the us_tv_cartoon look: the same substitutions, cartoon wording
_LOCK_SUBSTITUTIONS_US_EN = (
    ("real materials, soft motivated light, muted natural palette",
     "thick clean cartoon outlines and flat colours, soft motivated light, muted consistent palette"),
    ("real materials, soft motivated light, natural grade",
     "thick clean cartoon outlines and flat colours, soft motivated light, consistent palette"),
    ("soft motivated daylight, real materials", "soft motivated daylight, thick clean cartoon outlines and flat colours"),
    ("soft motivated light, real materials", "soft motivated light, thick clean cartoon outlines and flat colours"),
    ("game-poster light", "photoreal or 3D CGI rendering"),
    ("game-poster", "photoreal or 3D CGI"),
)
_LOCK_SUBSTITUTIONS_US_ZH = (
    ("自然柔光、真实材质", "自然柔光、粗而干净的卡通描边与平涂色块"),
    ("真实材质", "统一的卡通材质表现（平涂色块、粗而干净的描边）"),
    ("黑金奇幻游戏海报", "黑金奇幻海报/写实或3D渲染"),
    ("游戏海报光", "写实或3D渲染光"),
)


def anime_lock(text: str, look: Any = None) -> str:
    """A period / world lock with its live-action wording swapped for the anime-family wording of ``look``."""
    out = str(text or "")
    pairs = ((*_LOCK_SUBSTITUTIONS_US_EN, *_LOCK_SUBSTITUTIONS_US_ZH) if is_us_cartoon(look)
             else (*_LOCK_SUBSTITUTIONS_EN, *_LOCK_SUBSTITUTIONS_ZH))
    for old, new in pairs:
        out = out.replace(old, new)
    return out


def style_lock(text: str, style: Any, look: Any = None) -> str:
    """``text`` unchanged for live-action; the anime-family wording (of ``look``) for anime."""
    return anime_lock(text, look) if normalise(style) == ANIME else text


# keyframes / plates (Chinese image prompts, build_keyframe_manifest + build_episode_asset_requirements)
KEYFRAME_HEADER_STYLE_ZH = "竖屏 9:16 日式电视动画（2D 赛璐璐上色、干净统一线稿，非写实、非3D）单帧画面，"
KEYFRAME_HARD_STYLE_ZH = ("透视合理、人物脚底落地、人体比例可信；角色造型与身份卡一致（发型发色、瞳色、服装配饰不变），"
                          "2D 赛璐璐上色、干净统一的线稿，不写实、不做3D渲染、无照片式皮肤质感；单帧静止画面，无运动模糊特效。")
TOPOLOGY_OUTPUT_ZH = "输出必须是日式电视动画风格画面（2D 赛璐璐上色、干净线稿），不得画成地图、示意图、平面图或带任何标注线条。"
LOCATION_OUTPUT_ZH = ("输出必须是日式电视动画风格的场景背景美术（2D 赛璐璐上色、干净线稿，非写实、非3D），"
                      "不得画成地图、示意图、平面图或带任何标注线条。")
PROMPT_BATCH_FRAME_EN = ("Create exactly one continuous 2D anime frame (modern Japanese TV anime, cel-shaded, clean line "
                         "art, not photorealistic, not 3D) with one camera position and one decisive dramatic moment; "
                         "no collage, panels, split screen, storyboard sheet, contact sheet, or inset image. ")

# frame aspect words for keyframes / location stills (owner 2026-12-02: landscape 16:9 support).  Identity cards,
# props and wardrobe stay 9:16 portrait references; only frames the episode is shot in follow its aspect.
PORTRAIT_ASPECT = "9:16"
LANDSCAPE_ASPECT = "16:9"


def frame_aspect(value: Any) -> str:
    """'16:9' for a landscape value ('16:9' / '16x9' / 'landscape'), else '9:16'."""
    text = str(value or "").strip().lower().replace("x", ":")
    return LANDSCAPE_ASPECT if text in (LANDSCAPE_ASPECT, "landscape", "horizontal") else PORTRAIT_ASPECT


def episode_aspect(episode: Any) -> str:
    """The episode's recorded frame aspect (tools/frame_aspect.episode_aspect_ratio); 9:16 when unknown."""
    try:
        import sys  # noqa: PLC0415
        import nalu_paths as _np  # noqa: PLC0415
        tools = str(Path(f"{_np.ENGINE_ROOT}") / "tools")
        if tools not in sys.path:
            sys.path.append(tools)
        import frame_aspect as _fa  # noqa: PLC0415
        return frame_aspect(_fa.episode_aspect_ratio(episode))
    except Exception:  # noqa: BLE001 -- geometry only; the paid gates read the lock themselves
        return PORTRAIT_ASPECT


def aspect_frame_zh(aspect: Any) -> str:
    """'画幅：9:16 竖构图。' / '画幅：16:9 横构图。'"""
    return "画幅：16:9 横构图。" if frame_aspect(aspect) == LANDSCAPE_ASPECT else "画幅：9:16 竖构图。"


def aspect_header(text: str, aspect: Any) -> str:
    """A portrait keyframe header ('竖屏 9:16 …') turned landscape ('横屏 16:9 …'); unchanged for portrait."""
    if frame_aspect(aspect) != LANDSCAPE_ASPECT:
        return text
    return (str(text).replace("竖屏 9:16", "横屏 16:9").replace("竖幅 9:16", "横幅 16:9")
            .replace("Vertical 9:16", "Horizontal 16:9").replace("vertical 9:16", "horizontal 16:9"))


# identity cards (bootstrap_identity_cards, character_reference_sheet)
SAME_IDENTITY_CLAUSE_ZH = (
    "【参考图】参考图是同一角色已锁定的全身设定图：发型与发色、眼睛颜色与眼型、脸型、体型、服装与配饰必须与参考图完全一致，"
    "同一个动画角色设计（on-model）；只改变取景与朝向，不改变角色。"
)
SHEET_REFERENCE_CLAUSE_ZH = (
    "【参考图】参考图是同一角色已锁定的设定图：发型与发色、眼睛颜色、脸型、体型、服装与配饰必须与参考图完全一致，"
    "同一个动画角色设计（on-model）；只改变排版与朝向，不改变角色。"
)

# poster (tools/series_poster.py)
POSTER_OPENING_EN = "Modern high-quality Japanese TV anime key-visual poster, vertical 9:16, for an anime series. "
POSTER_COMPOSITION_EN = (
    "Composition: premium anime series key visual, 2D cel-shaded, clean consistent line art, rich anime colouring, "
    "dramatic anime lighting, characters exactly on-model with their references, not photorealistic, not 3D, the "
    "faces in the upper two thirds of the frame. "
)

# Codex start prompt (nalu_craft_standard.codex_section)
CODEX_NOTE_ZH = (
    "## 画风：日式电视动画（render_style=anime）\n"
    "本剧按 2D 日式电视动画制作（赛璐璐上色、干净统一线稿，非写实、非3D）。表演用动画惯例：姿态与表情清楚可读、"
    "口型开合对台词、眨眼与发丝衣摆的二次动作；不写真人皮肤质感、微表情或镜头光学参数。角色设计全剧一致："
    "发型发色、瞳色、服装配饰按身份卡，不换造型；身份卡由文字描述生成，不需要真人照片。"
    "每集生成合同保持 visual_culture_contract.render_style=\"anime\"。"
)

# --------------------------------------------------------------------------- identity (anime)
#: the identity method of an anime still / clip: the reviewer's structured anime character-consistency answers
VLM_IDENTITY_METHOD = "VLM_ANIME_CHARACTER_CONSISTENCY_V1"
VLM_IDENTITY_QUESTION = "anime_character_design_matches_card"
ART_STYLE_QUESTION = "plate_matches_declared_art_style"
INSIGHTFACE_NOT_APPLICABLE_REASON = (
    "render_style=anime: InsightFace does not separate anime characters (JA-01 probe 2026-11-19: different-character "
    "cosine 0.587 > 0.45 pass; speaker detected on 1/9 frames) -- the VLM character-consistency review is the "
    "identity evidence")
_PASS = {"PASS", "YES"}


def vlm_identity_question(kind: str, look: Any = None) -> dict[str, Any]:
    """The closed anime character-consistency question for a review kind (identity / keyframe / video_q2)."""
    against = ("the identity card description (expectations.appearance / expectations.wardrobe)"
               if kind == "identity" else "its locked identity plates / reference images")
    scope = {"identity": "every plate", "keyframe": "the frame", "video_q2": "every frame of the clip"}.get(kind, "the media")
    if is_us_cartoon(look):
        return {
            "enum": ["PASS", "FAIL", "NOT_APPLICABLE", "UNCERTAIN"],
            "maps_to": ["CHARACTER-IDENTITY-ADMISSION", VLM_IDENTITY_METHOD],
            "question": (f"CARTOON CHARACTER CONSISTENCY (render_style=anime, anime_look=us_tv_cartoon; replaces the "
                         f"face-embedding measurement): in {scope}, is each visible character exactly on-model as the "
                         f"same 2D cartoon design as {against} -- same hair colour and hairstyle, same face design, same "
                         "skin tone, same body shape and proportions, same outfit and accessories, same outline weight "
                         "-- with no off-model frame and no character swapped for another"
                         + (" (nor a person who turns into a different character partway through the clip)"
                            if kind == "video_q2" else "")
                         + "?  NOT_APPLICABLE only when no character is declared visible."),
        }
    return {
        "enum": ["PASS", "FAIL", "NOT_APPLICABLE", "UNCERTAIN"],
        "maps_to": ["CHARACTER-IDENTITY-ADMISSION", VLM_IDENTITY_METHOD],
        "question": (f"ANIME CHARACTER CONSISTENCY (render_style=anime; replaces the face-embedding measurement): in "
                     f"{scope}, is each visible character exactly on-model with {against} -- same hair colour and "
                     "hairstyle, same eye colour, same outfit and accessories, same face design -- with no off-model "
                     "frame and no character swapped for another"
                     + (" (nor a person who turns into a different character partway through the clip)"
                        if kind == "video_q2" else "")
                     + "?  NOT_APPLICABLE only when no character is declared visible."),
    }


#: JA-01 anime E04 VU-007 (2026-11-21): H3 drew the character's multi-view identity sheet as the picture and the Q2
#: VLM passed every identity question.  Asked of anime video_q2 items; a FAIL fails the anime identity check (redo /
#: order path as before), a missing answer (a request built before this question) is not counted.
SHEET_LEAK_QUESTION = "picture_is_performance_shot_not_character_sheet"
SHEET_LEAK_QUESTION_SPEC: dict[str, Any] = {
    "enum": ["PASS", "FAIL", "UNCERTAIN"],
    "maps_to": ["CHARACTER-IDENTITY-ADMISSION", "QA-REFERENCE-SHEET-LEAK"],
    "question": ("REFERENCE-SHEET LEAK: is every frame a normal performance shot of the scene -- NOT a character "
                 "sheet / turnaround / model sheet (the same character shown as front, side and back full-body "
                 "views side by side, often with a big face close-up inset on a flat background), NOT a collage, and "
                 "with no character appearing as two or more copies in one frame?  FAIL if any frame shows such a "
                 "sheet, collage or duplicated character."),
}


ART_STYLE_QUESTION_SPEC: dict[str, Any] = {
    "enum": ["PASS", "FAIL", "UNCERTAIN"],
    "maps_to": ["asset_library.qa.checks.REALISM"],
    "question": ("Is the plate consistent with the declared art style (render_style=anime: modern Japanese TV anime, "
                 "clean consistent line art, stable cel shading, on-model) -- not photorealistic, not 3D, not "
                 "mixed styles?"),
}


#: anime cast distinctness (line owner 2026-11-19): InsightFace cannot compare anime faces, so the identity review asks
#: whether this character's design is distinguishable from the other characters' plates.  Descriptive: no enum value
#: is a FAIL/UNCERTAIN answer, so it never rejects a plate; TOO_SIMILAR is recorded as an advisory
#: (character_distinctness.anime_record, identity_qa_lock).
CAST_DISTINCT_QUESTION = "anime_cast_design_distinct"
CAST_DISTINCT_QUESTION_SPEC: dict[str, Any] = {
    "enum": ["DISTINCT", "TOO_SIMILAR", "NOT_APPLICABLE"],
    "maps_to": ["identity_qa_lock.character_distinctness (advisory)", "VLM_ANIME_CAST_DESIGN_DISTINCT_V1"],
    "descriptive": True,
    "question": ("CAST DISTINCTNESS (render_style=anime; descriptive, never a failure): compared with the OTHER "
                 "characters' plates supplied as PEER_CHARACTER_PLATE media, is this character's design clearly "
                 "distinguishable at a glance -- hair colour and style, eye colour and shape, silhouette, outfit "
                 "palette?  TOO_SIMILAR when a viewer could mistake one for the other (name the other character in "
                 "the observation); NOT_APPLICABLE when no peer plate is supplied."),
}


#: the us_tv_cartoon wording of the art-style / cast-distinct questions (same keys, enums and mappings)
ART_STYLE_QUESTION_SPEC_US: dict[str, Any] = {
    **ART_STYLE_QUESTION_SPEC,
    "question": ("Is the plate consistent with the declared art style (render_style=anime, anime_look=us_tv_cartoon: "
                 "an original American adult animated-sitcom 2D TV cartoon -- flat colours, thick clean outlines, "
                 "simplified exaggerated shapes, stable on-model designs) -- not photorealistic, not 3D, not "
                 "Japanese anime (no big anime eyes), not mixed styles?"),
}
CAST_DISTINCT_QUESTION_SPEC_US: dict[str, Any] = {
    **CAST_DISTINCT_QUESTION_SPEC,
    "question": ("CAST DISTINCTNESS (render_style=anime, anime_look=us_tv_cartoon; descriptive, never a failure): "
                 "compared with the OTHER characters' plates supplied as PEER_CHARACTER_PLATE media, is this "
                 "character's 2D cartoon design clearly distinguishable at a glance -- hair colour and style, face "
                 "design, skin tone, body shape and silhouette, outfit palette?  TOO_SIMILAR when a viewer could "
                 "mistake one for the other (name the other character in the observation); NOT_APPLICABLE when no "
                 "peer plate is supplied."),
}


def style_questionnaire(kind: str, questionnaire: dict[str, dict[str, Any]], style: Any,
                        look: Any = None) -> dict[str, dict[str, Any]]:
    """The questionnaire of one review kind for the style: unchanged for live-action; for anime the photographic
    realism question becomes the art-style question and the anime character-consistency question is added (in
    the wording of ``look``; the question keys never change)."""
    if normalise(style) != ANIME or kind not in ("identity", "keyframe", "video_q2"):
        return questionnaire
    us = is_us_cartoon(look)
    out: dict[str, dict[str, Any]] = {}
    for key, row in questionnaire.items():
        if key == "plate_is_photographic_not_illustrated":
            out[ART_STYLE_QUESTION] = dict(ART_STYLE_QUESTION_SPEC_US if us else ART_STYLE_QUESTION_SPEC)
            continue
        out[key] = row
    out[VLM_IDENTITY_QUESTION] = vlm_identity_question(kind, look)
    if kind == "video_q2":
        out[SHEET_LEAK_QUESTION] = dict(SHEET_LEAK_QUESTION_SPEC)
    if kind == "identity":
        out[CAST_DISTINCT_QUESTION] = dict(CAST_DISTINCT_QUESTION_SPEC_US if us else CAST_DISTINCT_QUESTION_SPEC)
    return out


def vlm_identity_failures(answers: Any, *, characters_declared: bool = True) -> list[str]:
    """[] when the anime VLM identity evidence is present and passing, else the reasons."""
    answer = str((answers or {}).get(VLM_IDENTITY_QUESTION) or "").strip().upper() if isinstance(answers, dict) else ""
    if not answer:
        return ["ANIME_VLM_IDENTITY_EVIDENCE_MISSING"]
    if answer in _PASS or (answer == "NOT_APPLICABLE" and not characters_declared):
        return []
    return [f"ANIME_VLM_IDENTITY_NOT_CONFIRMED:{answer}"]


def not_applicable_measurement(method: str, **extra: Any) -> dict[str, Any]:
    """The record an InsightFace-based measurement leaves for an anime series: never a failure."""
    return {"method": method, "status": "NOT_APPLICABLE", "decision": "NOT_APPLICABLE", "render_style": ANIME,
            "reason": INSIGHTFACE_NOT_APPLICABLE_REASON, "failures": [], **extra}


# --------------------------------------------------------------------------- final review (anime)
#: decision (2026-11-19): REDEFINE ``anti_ai`` for anime instead of adding an ``art_style_consistency`` dimension.
#: The dimension set is a schema shared by the reviewer contract, the 3.5 floor (final_cut_quality_gates /
#: audience_score_gate), the exemplar library and every stored review -- a new dimension would be a new required
#: score (a new gate) and split the history; the same key with an anime question keeps the floor and the gates
#: exactly as they are while asking the right thing.
ANTI_AI_QUESTION_ANIME = (
    "ANIME SERIES (render_style=anime): clean 2D cel-shaded stylization is the intended look and is NOT an 'AI look' "
    "-- never penalize it.  Does the film avoid AI defects: warping or melting shapes, off-model frames (a "
    "character's hair, eyes, outfit or face design changing), mid-clip style drift (toward photoreal or 3D, or "
    "between drawing styles), repetition and synthetic rhythm?"
)


# --------------------------------------------------------------------------- us_tv_cartoon text (2026-12-14)
#: The us_tv_cartoon wording of every anime-family text above, keyed by the jp constant's name.  An ORIGINAL
#: American adult animated-sitcom 2D TV-cartoon look: flat cel colours, thick clean outlines, simple flat colours,
#: exaggerated proportions and expressions, sitcom staging and comic timing; natural varied human skin tones in
#: flat colour (never one uniform yellow); never a real show's characters or designs; not Japanese anime (no big
#: anime eyes).  ``look_text(name, look)`` returns the jp constant unchanged for jp_tv_anime.
_US_PHRASE = ("original American adult animated-sitcom 2D TV cartoon, flat colours, thick clean outlines, not "
              "photorealistic, not 3D, not Japanese anime")
US_TEXT: dict[str, Any] = {
    "STYLE_PHRASE_EN": _US_PHRASE,
    "IMAGE_STYLE_BLOCK_EN": (
        "ART STYLE LOCK (2D TV cartoon): an original American adult animated-sitcom look, 2D TV cartoon, flat cel "
        "colouring with simple flat colours and at most one hard-edged shadow tone, thick clean even outlines, "
        "simplified shapes, exaggerated proportions and exaggerated, readable cartoon expressions with simple small "
        "cartoon eyes, natural varied human skin tones painted as flat colour (never one uniform yellow skin for "
        "everyone). Not photorealistic, not 3D, not Japanese anime, no big anime eyes, not a real person, no "
        "photographic skin texture, no specular highlights."),
    "IMAGE_STYLE_BLOCK_ZH": (
        "【画风锁·美式成人情景喜剧2D电视卡通】" + _US_PHRASE + "：原创的美式成人情景喜剧风格2D电视卡通，平涂简单色块、"
        "至多一层硬边阴影，粗而干净均匀的描边，造型简化，比例与表情夸张、清楚可读，卡通式简洁小眼睛（不画日式动画大眼睛）；"
        "人物肤色是自然多样的人类肤色平涂（绝不把所有人统一涂成黄色）；不写实、不做3D、不是日式动画、不是真人，"
        "没有照片式皮肤质感，没有高光反光。"),
    "IMAGE_TEXTURE_ZH": ("原创美式成人情景喜剧2D电视卡通：平涂简单色块、粗而干净的描边、夸张的比例与表情、自然多样的平涂肤色；"
                         "不写实、不做3D、不是日式动画、不是真人照片质感"),
    "IMAGE_TEXTURE_EN": ("original American adult animated-sitcom 2D TV cartoon: flat simple colours, thick clean "
                         "outlines, exaggerated proportions and expressions, natural varied skin tones as flat colour; "
                         "not photorealistic, not 3D, not Japanese anime, no photographic skin"),
    "FORBIDDEN_INFLUENCES_EN": (*FORBIDDEN_INFLUENCES_EN, "Japanese anime look or big anime eyes",
                                "one uniform yellow skin tone for every character"),
    "H3_GENRE": "2D TV-cartoon sitcom short drama",
    "H3_ART_STYLE_LINE": (
        "art_style: original American adult animated-sitcom 2D TV cartoon, flat cel colours, thick clean outlines, "
        "exaggerated cartoon proportions and expressions, sitcom staging and comic timing, natural varied skin tones "
        "in flat colour; NOT photorealistic, not live-action, not 3D CGI, not Japanese anime, no big anime eyes, no "
        "real human faces or photographic skin. Every frame stays a flat 2D cartoon frame matching @Image1."),
    "H3_NEGATIVES": ("Japanese anime style, big anime eyes, photorealistic, live-action, 3D CGI",
                     "real people, 3D render", "style drift, off-model character designs or face morphing"),
    "H3_RESCUE_HEADER": "H3 2D TV-CARTOON SHORT-DRAMA AUDIO RESCUE. MACHINE METADATA IS NEVER SPOKEN.",
    "H3_RESCUE_STYLE": "STYLE=2D_US_TV_CARTOON_FLAT_COLOUR;NOT_PHOTOREAL;NOT_3D;NOT_JAPANESE_ANIME",
    "KEYFRAME_HEADER_STYLE_ZH": "竖屏 9:16 原创美式成人情景喜剧2D电视卡通（平涂色块、粗而干净的描边，非写实、非3D、非日式动画）单帧画面，",
    "KEYFRAME_HARD_STYLE_ZH": (
        "透视合理、人物脚底落地；卡通的夸张比例按角色设定全剧统一；角色造型与身份卡一致（发型发色、脸型、肤色、体型、服装配饰、"
        "描边粗细不变），情景喜剧式清楚站位，姿态与表情夸张可读；平涂色块、粗而干净的描边，不写实、不做3D渲染、不是日式动画"
        "（不画大眼睛），无照片式皮肤质感、无高光反光；单帧静止画面，无运动模糊特效。"),
    "TOPOLOGY_OUTPUT_ZH": "输出必须是美式2D电视卡通风格画面（平涂色块、粗而干净的描边），不得画成地图、示意图、平面图或带任何标注线条。",
    "LOCATION_OUTPUT_ZH": ("输出必须是美式2D电视卡通风格的场景背景美术（平涂色块、粗而干净的描边、造型简化，非写实、非3D、非日式动画），"
                           "不得画成地图、示意图、平面图或带任何标注线条。"),
    "PROMPT_BATCH_FRAME_EN": (
        "Create exactly one continuous 2D TV-cartoon frame (original American adult animated-sitcom look, flat "
        "colours, thick clean outlines, not photorealistic, not 3D, not Japanese anime) with one camera position and "
        "one decisive dramatic or comic moment; no collage, panels, split screen, storyboard sheet, contact sheet, "
        "or inset image. "),
    "SAME_IDENTITY_CLAUSE_ZH": (
        "【参考图】参考图是同一角色已锁定的全身设定图：发型与发色、脸型与五官造型、肤色、体型与比例、服装与配饰、描边粗细必须与"
        "参考图完全一致，同一个2D卡通角色设计（on-model）；只改变取景与朝向，不改变角色。"),
    "SHEET_REFERENCE_CLAUSE_ZH": (
        "【参考图】参考图是同一角色已锁定的设定图：发型与发色、脸型与五官造型、肤色、体型与比例、服装与配饰必须与参考图完全一致，"
        "同一个2D卡通角色设计（on-model）；只改变排版与朝向，不改变角色。"),
    "POSTER_OPENING_EN": ("Original American adult animated-sitcom 2D TV-cartoon key-art poster, vertical 9:16, for a "
                          "cartoon comedy series. "),
    "POSTER_COMPOSITION_EN": (
        "Composition: premium 2D TV-cartoon series key art, flat colours, thick clean outlines, exaggerated comic "
        "poses and expressions, characters exactly on-model with their references (same face design, skin tone and "
        "body shape), not photorealistic, not 3D, not Japanese anime, the faces in the upper two thirds of the "
        "frame. "),
    "POSTER_HERO_EN": (
        "The hero of the poster is the cartoon character in {refs}: keep that exact character design -- hair colour "
        "and hairstyle, face design, skin tone, body shape, outfit and accessories; the face is large, clean and "
        "clearly visible (a comic close-up or three-quarter portrait), the emotional centre of the image."),
    "CODEX_NOTE_ZH": (
        "## 画风：美式成人情景喜剧2D电视卡通（render_style=anime，anime_look=us_tv_cartoon）\n"
        "本剧按原创的美式成人情景喜剧风格2D电视卡通制作（平涂色块、粗而干净的描边、简化造型，比例与表情夸张；非写实、非3D、"
        "不是日式动画，不画日式大眼睛）；不模仿任何现有动画作品、角色或造型。表演用情景喜剧惯例：清楚的情景喜剧站位、"
        "喜剧节奏（铺垫—停顿—包袱、反应镜头）、夸张的姿态与表情、口型开合对台词；不写真人皮肤质感、微表情或镜头光学参数。"
        "角色设计全剧一致：发型发色、脸型、肤色、体型与比例、服装配饰按身份卡，不换造型；人物肤色是自然多样的人类肤色平涂，"
        "不统一涂成黄色；身份卡由文字描述生成，不需要真人照片。"
        "每集生成合同保持 visual_culture_contract.render_style=\"anime\" 与 visual_culture_contract.anime_look=\"us_tv_cartoon\"。"),
    "ANTI_AI_QUESTION_ANIME": (
        "2D TV-CARTOON SERIES (render_style=anime, anime_look=us_tv_cartoon): flat 2D cartoon stylization -- flat "
        "colours, thick outlines, simplified shapes, exaggerated proportions and expressions, sitcom staging -- is the "
        "intended look and is NOT an 'AI look' -- never penalize it.  Does the film avoid AI defects: warping or "
        "melting shapes, off-model frames (a character's hair, face design, skin tone, body shape or outfit "
        "changing), mid-clip style drift (toward photoreal, 3D or Japanese anime, or between drawing styles), "
        "repetition and synthetic rhythm?"),
    #: tools/h3_provider_prompt_renderer.ANIME_FINISH_NEGATIVE / tools/h3_director_prompt_v2.ANIME_FINISH_NEVER
    "ANIME_FINISH_NEGATIVE": ("No glossy, oily or wet-looking shine on skin or hair and no 3D-rendered skin shading: "
                              "flat matte cartoon colours with thick clean outlines"),
    "ANIME_FINISH_NEVER": ("glossy, oily or wet-looking shine on skin or hair, or 3D-rendered skin shading (keep flat "
                           "matte cartoon colours)"),
}
#: jp_tv_anime text of the names that live outside this module (kept verbatim at their sites)
_JP_EXTRA = {
    "POSTER_HERO_EN": (
        "The hero of the poster is the anime character in {refs}: keep that exact character design -- hair colour "
        "and hairstyle, eye colour, outfit and accessories; the face is large, clean and clearly visible (a dramatic "
        "close-up or three-quarter portrait), the emotional centre of the image."),
    "ANIME_FINISH_NEGATIVE": ("No glossy, oily or wet-looking shine on skin or hair and no 3D-rendered skin shading: "
                              "flat matte cel shading with clean two-tone shadows"),
    "ANIME_FINISH_NEVER": ("glossy, oily or wet-looking shine on skin or hair, or 3D-rendered skin shading (keep flat "
                           "matte cel shading)"),
}


def look_text(name: str, look: Any = None) -> Any:
    """The anime-family text ``name`` (a constant name of this module, e.g. "IMAGE_STYLE_BLOCK_ZH") in ``look``:
    the jp_tv_anime constant unchanged unless ``look`` is us_tv_cartoon."""
    if is_us_cartoon(look) and name in US_TEXT:
        return US_TEXT[name]
    if name in _JP_EXTRA:
        return _JP_EXTRA[name]
    return globals()[name]


#: photographic-skin wording a live-action default (visual_culture_defaults) or a writer's palette.skin may carry;
#: an anime-family prompt drops it (the skin is flat colour, never real skin texture)
_PHOTO_SKIN = re.compile(
    r"[，,；;、]?\s*(?:保留)?真实(?:的)?皮肤纹理|[，,；;]?\s*(?:with\s+)?(?:real|natural|realistic|photographic)\s+skin\s+"
    r"(?:texture|pores|microtexture)", re.IGNORECASE)


def anime_skin_text(text: Any) -> str:
    """A palette ``skin`` line with its photographic-skin wording removed (anime family, any look)."""
    value = str(text or "")
    return _PHOTO_SKIN.sub("", value).strip(" ，,；;") if _PHOTO_SKIN.search(value) else value


def anime_style_blocks() -> tuple[str, ...]:
    """Every look's IMAGE_STYLE_BLOCK_ZH (a prompt containing one of them is an anime-family prompt)."""
    return (IMAGE_STYLE_BLOCK_ZH, US_TEXT["IMAGE_STYLE_BLOCK_ZH"])

#: live-action image prompts with people (identity cards, turnaround sheets, keyframes).  Line owner 2026-11-24 (KO
#: E01 0:32, device ...1437): a man's face read oily / wet with specular highlights; the H3 video prompt already
#: forbade sheen (h3_provider_prompt_renderer.SKIN_FINISH_NEGATIVE) but the images it starts from did not, and the
#: S6 sheen check only measures DRIFT from those images -- an oily card or keyframe passed as its own reference.
LIVE_SKIN_FINISH_ZH = ("皮肤质感：自然哑光肌肤，脸部受光柔和漫射，脸上任何部位都没有镜面高光；无油光、无汗珠、无湿亮反光"
                       "（额头、鼻梁、颧骨、脸颊不发亮），头发干爽；不做塑料感磨皮、不美颜、不过度锐化"
                       "（剧情明确写雨水、汗水、泪水时除外）。")

# --------------------------------------------------------------------------- live-action skin (positive)
#: Line owner 2026-11-25 (faces read airbrushed / porcelain / oily -- an "AI face"): the anti-oil NEGATIVES above
#: alone left the model nothing to aim at, so live-action image prompts (identity cards, turnaround sheets,
#: keyframes) also DESCRIBE real skin, in six parts: (1) physical state, (2) regional texture, (3) restrained
#: flaws, never "flawless", (4) the finish (matte, no specular highlights), (5) skin driven by the scene light and
#: the expression, (6) continuity.  Pores / lip lines / under-eye texture only where the face is big enough to show
#: them (MCU and closer, identity-card face views); medium / wide / full-body framings get the overall tone and
#: finish only.  Prompt text only (no extra image, no extra credit, no gate).  Never for anime, never in H3 video
#: prompts (the reference image locks the face there).
#: MATTE_SKIN_V2 (焚骨宴 oily-face root cause, owner 2026-12-11): part (4) used to say "small broken highlights on
#: the upper nose bridge and the cheekbones" (and "semi-matte", "centre of the lips slightly moist") -- exactly where
#: the locked cards of 陈七 / 侯爷 / 刘嬷嬷 came out shiny, and H3 carries a card's / start frame's shine through every
#: unit.  Now: matte, soft diffused light on the face, no specular highlight anywhere on the face, no smoothing.
MATTE_SKIN_VERSION = "MATTE_SKIN_V2"
LIVE_SKIN_POSITIVE_FULL_ZH = (
    "皮肤真实感：自然哑光肌肤，脸部受光柔和漫射；额头有细小毛孔，鼻翼毛孔略可见，两侧脸颊质感不完全均匀，眼下有薄而细的纹理，"
    "嘴唇有竖向唇纹、唇边偏干；保留克制的小瑕疵——肤色轻微不均、鼻翼淡淡泛红、眼下浅浅细纹，不追求完美无瑕，不磨皮、不美颜；"
    "整张脸低反光，额头、鼻梁、颧骨、脸颊、下巴任何部位都没有镜面高光或亮斑；皮肤随场景光线变化（侧光、斜射光下纹理清楚，"
    "平光下更柔和），随表情自然起褶；同一人物各镜头肤质与肤色一致。")
LIVE_SKIN_POSITIVE_BASE_ZH = ("皮肤真实感：自然哑光肌肤，脸部受光柔和漫射、无镜面高光，肤色自然、略有不均，不追求完美无瑕、不磨皮；"
                              "皮肤随场景光线自然变化；同一人物各镜头肤色一致。")
LIVE_SKIN_POSITIVE_FULL_EN = (
    "Real skin: matte natural skin under soft, diffused light on the face; visible fine pores on the forehead, "
    "slightly visible pores at the nose wings, the two cheeks not perfectly uniform, thin fine texture under the "
    "eyes, vertical lip lines with dry lip edges; restrained small flaws -- slightly uneven skin tone, faint redness "
    "at the nose wings, faint fine lines under the eyes -- never flawless, no beauty smoothing; the whole face is "
    "low-reflectance with no specular highlights anywhere on the face (forehead, nose bridge, cheekbones, cheeks, "
    "chin); the skin reacts to the scene light (texture reads in side or raking light, softer in flat light) and "
    "creases with the expression; the same skin texture and tone in every shot.")
LIVE_SKIN_POSITIVE_BASE_EN = ("Real skin: matte natural skin under soft, diffused light on the face, no specular "
                              "highlights, a natural, slightly uneven tone, never flawless, no beauty smoothing; the "
                              "skin follows the scene light; the same skin tone in every shot.")

#: framings close enough for pore / lip-line / under-eye detail (9:16 vertical: MCU is the dominant dialogue size)
CLOSE_SKIN_SCALES = frozenset({
    "MEDIUM_CLOSE_UP", "MEDIUM_CLOSEUP", "MCU", "CLOSE_UP", "CLOSEUP", "CU", "EXTREME_CLOSE_UP", "EXTREME_CLOSEUP",
    "ECU", "XCU", "BIG_CLOSE_UP", "BCU", "TIGHT_CLOSE_UP", "INSERT_FACE",
    # identity-card / reference-sheet face views
    "FACE", "FACE_CLOSE_UP", "PORTRAIT", "HEADSHOT", "FRONT_NEUTRAL_HEADSHOT", "THREE_QUARTER_BUST", "BUST",
    "近景", "中近景", "特写", "近特写", "大特写", "面部特写", "头像", "半身像", "肖像",
})


def is_close_skin_scale(shot_scale: Any) -> bool:
    """True when ``shot_scale`` (MEDIUM_CLOSE_UP / "close up" / 特写 / a face view ...) shows skin detail."""
    text = str(shot_scale or "").strip()
    if not text:
        return False
    key = re.sub(r"[\s\-]+", "_", text.upper())
    if key in CLOSE_SKIN_SCALES or text in CLOSE_SKIN_SCALES:
        return True
    # free text such as "MEDIUM_CLOSE_UP (chest up)" or "特写：手与脸"
    return bool(re.match(r"^(?:MEDIUM_CLOSE|EXTREME_CLOSE|CLOSE_?UP|MCU|ECU|BCU)\b", key)
                or re.match(r"^(?:中近景|近景|近特写|大特写|特写|面部特写)", text))


def live_skin_positive(shot_scale: Any = None, lang: str = "zh") -> str:
    """The live-action skin POSITIVE description for a framing: full six-part detail for MCU and closer (and the
    identity-card face views), the overall tone + matte finish only for medium / wide / full-body."""
    full = is_close_skin_scale(shot_scale)
    if str(lang or "zh").lower().startswith("en"):
        return LIVE_SKIN_POSITIVE_FULL_EN if full else LIVE_SKIN_POSITIVE_BASE_EN
    return LIVE_SKIN_POSITIVE_FULL_ZH if full else LIVE_SKIN_POSITIVE_BASE_ZH


# --------------------------------------------------------------------------- negatives hygiene (image + H3)
#: texture negatives (line owner 2026-11-25): plastic skin, over-processed HDR, oversaturation, exaggerated or
#: teeth-baring mouths.  Live-action only.
TEXTURE_NEGATIVES_ZH = ("塑料质感", "HDR过度", "饱和过高", "夸张口型", "露牙说话")
TEXTURE_NEGATIVES_EN = ("plastic skin texture", "over-processed HDR", "oversaturated colour", "exaggerated mouth shapes",
                        "teeth-baring speech")
#: replaces "extra person / second person / crowd" negatives in a shot that really shows two or more people
CHARACTER_COUNT_NEGATIVE_ZH = "人物数量变化"
CHARACTER_COUNT_NEGATIVE_EN = "character count changes"
_EXTRA_PERSON = re.compile(
    r"多人|第二个?人|第二名|第三个?人|额外(?:的)?人|多余(?:的)?人|多出(?:的|一个|一名)?人|其他人物|其余人物|人群|路人|围观|群众|"
    r"\b(?:extra|additional|second|third|other|more|unwanted|stray)\s+(?:people|persons?|figures?|characters?|man|woman|men|women)\b|"
    r"\bcrowds?\b|\bbystanders?\b|\bpassers?-?by\b|\bmultiple (?:people|persons|figures)\b",
    re.IGNORECASE)
#: a negative about on-screen text is never dropped for a prop (a letter / sign prop must not unlock captions)
_PROTECTED_NEGATIVE = re.compile(r"字幕|文字|水印|logo|标志|caption|subtitle|watermark|letters|words|text|logo",
                                 re.IGNORECASE)
_TERM_SPLIT = re.compile(r"\s*[、，,/／]\s*")


def _prop_hit(term: str, prop_names: list[str], action_text: str) -> bool:
    low = term.lower()
    for name in prop_names:
        if not name:
            continue
        if _CJK_CHAR.search(name):
            if name in term or (len(term) >= 1 and term in name):
                return True
        elif re.search(r"\b" + re.escape(name.lower()) + r"(?:e?s)?\b", low):
            return True
    core = re.sub(r"^(?:no|never|any|禁止|不要|无)\s*", "", term.strip(), flags=re.IGNORECASE).strip()
    if not core or not action_text:
        return False
    if _CJK_CHAR.search(core):
        return len(core) >= 1 and core in action_text
    return bool(re.search(r"\b" + re.escape(core.lower()) + r"(?:e?s)?\b", action_text.lower()))


_CJK_CHAR = re.compile(r"[㐀-鿿]")


def filter_negatives(terms: Any, *, prop_names: Any = (), action_text: str = "", multi_person: bool = False,
                     lang: str = "zh", count_term: str | None = None) -> list[str]:
    """Negative terms made safe for one shot (never a new gate, only text):

    * a term that names a prop / object the shot itself needs (declared props, or a short term the shot's action
      text names) is dropped -- a compound term ("手机、电脑") loses only that part; on-screen-text negatives are
      never dropped this way;
    * in a shot with two or more people, "extra person / second person / crowd" terms are replaced by one
      "character count changes" term (single-person shots keep them); ``count_term`` overrides its wording.
    """
    names = [str(n).strip() for n in (prop_names or []) if str(n or "").strip()]
    action = str(action_text or "")
    out: list[str] = []
    replaced = False
    for raw in terms or []:
        term = str(raw or "").strip()
        if not term:
            continue
        if multi_person and _EXTRA_PERSON.search(term):
            replaced = True
            continue
        if _PROTECTED_NEGATIVE.search(term) or not (names or action):
            out.append(term)
            continue
        parts = _TERM_SPLIT.split(term) if _CJK_CHAR.search(term) else [term]
        kept = [p for p in parts if p and not _prop_hit(p, names, action)]
        if len(kept) == len(parts):
            out.append(term)
        elif kept:
            out.append("、".join(kept))
    if replaced or multi_person:
        count = count_term or (CHARACTER_COUNT_NEGATIVE_EN if str(lang).lower().startswith("en")
                               else CHARACTER_COUNT_NEGATIVE_ZH)
        if count not in out:
            out.append(count)
    return out


# --------------------------------------------------------------------------- quality boosters
#: "8K / 超高清 / masterpiece ..." push image and video models toward the over-sharpened, airbrushed AI look; they
#: never belong in a positive prompt (as a NEGATIVE, e.g. "HDR过度", they stay).
QUALITY_BOOSTER = re.compile(
    r"\b(?:8|4|16)\s?K\b(?:\s*(?:resolution|UHD|quality))?|超高清|高清晰度|高清|电影级(?:画质|质感)?|电影质感|"
    r"\bultra[- ]?(?:detailed|HD|realistic|high definition)\b|\bUHD\b|\bHDR\b|\bhyper[- ]?realistic\b|"
    r"\bmasterpiece\b|\bbest quality\b|\bhighly detailed\b|\bcinematic quality\b|\bhigh[- ]?resolution\b",
    re.IGNORECASE)


def strip_quality_boosters(text: Any) -> str:
    """``text`` without quality-booster words, separators tidied ("" stays "")."""
    value = str(text or "")
    if not QUALITY_BOOSTER.search(value):
        return value
    value = QUALITY_BOOSTER.sub("", value)
    value = re.sub(r"(?:\s*[、，,；;]\s*){2,}", lambda m: m.group(0).strip()[0], value)
    value = re.sub(r"^\s*[、，,；;]\s*|\s*[、，,；;]\s*(?=[。.]|$)", "", value)
    return re.sub(r"[ \t]{2,}", " ", value).strip()


__all__ = [
    "MATTE_SKIN_VERSION", "LIVE_SKIN_POSITIVE_FULL_ZH", "LIVE_SKIN_POSITIVE_BASE_ZH", "LIVE_SKIN_POSITIVE_FULL_EN",
    "LIVE_SKIN_POSITIVE_BASE_EN", "CLOSE_SKIN_SCALES", "is_close_skin_scale", "live_skin_positive",
    "TEXTURE_NEGATIVES_ZH", "TEXTURE_NEGATIVES_EN", "CHARACTER_COUNT_NEGATIVE_ZH", "CHARACTER_COUNT_NEGATIVE_EN",
    "filter_negatives", "QUALITY_BOOSTER", "strip_quality_boosters",
    "LIVE_SKIN_FINISH_ZH", "LIVE_ACTION", "ANIME", "STYLES", "DEFAULT_STYLE", "FIELD", "normalise", "from_contract", "from_brief",
    "from_config", "resolve", "default_runtime_root", "brief_path", "resolve_runtime", "is_anime", "stamp",
    "STYLE_PHRASE_EN", "IMAGE_STYLE_BLOCK_EN", "IMAGE_STYLE_BLOCK_ZH", "IMAGE_TEXTURE_ZH", "IMAGE_TEXTURE_EN",
    "FORBIDDEN_INFLUENCES_EN", "H3_GENRE", "H3_ART_STYLE_LINE", "H3_NEGATIVES", "h3_insert_genre",
    "H3_RESCUE_HEADER", "H3_RESCUE_STYLE", "anime_lock", "style_lock", "KEYFRAME_HEADER_STYLE_ZH",
    "PORTRAIT_ASPECT", "LANDSCAPE_ASPECT", "frame_aspect", "episode_aspect", "aspect_frame_zh", "aspect_header",
    "KEYFRAME_HARD_STYLE_ZH", "TOPOLOGY_OUTPUT_ZH", "LOCATION_OUTPUT_ZH", "PROMPT_BATCH_FRAME_EN",
    "SAME_IDENTITY_CLAUSE_ZH", "SHEET_REFERENCE_CLAUSE_ZH", "POSTER_OPENING_EN", "POSTER_COMPOSITION_EN",
    "CODEX_NOTE_ZH", "VLM_IDENTITY_METHOD", "VLM_IDENTITY_QUESTION", "ART_STYLE_QUESTION",
    "SHEET_LEAK_QUESTION", "SHEET_LEAK_QUESTION_SPEC",
    "INSIGHTFACE_NOT_APPLICABLE_REASON", "vlm_identity_question", "ART_STYLE_QUESTION_SPEC", "style_questionnaire",
    "vlm_identity_failures", "not_applicable_measurement", "ANTI_AI_QUESTION_ANIME", "CAST_DISTINCT_QUESTION",
    "CAST_DISTINCT_QUESTION_SPEC",
    "JP_TV_ANIME", "US_TV_CARTOON", "LOOKS", "DEFAULT_LOOK", "LOOK_FIELD", "normalise_look", "look_from_style_value",
    "look_from_contract", "look_from_brief", "look_from_config", "resolve_look", "resolve_look_runtime", "look_of",
    "is_us_cartoon", "US_TEXT", "look_text", "anime_style_blocks", "anime_skin_text", "ART_STYLE_QUESTION_SPEC_US",
    "CAST_DISTINCT_QUESTION_SPEC_US",
]
