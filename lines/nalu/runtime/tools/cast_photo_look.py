"""CAST_PHOTO_OWNS_LOOK_V1 (2027-01-02, ROAN order 声音的钥匙 job_f818fb, 4 dispatches blocked at E01 S3).

A ROAN cast photo (``<CHAR-ID>__SOURCE_PHOTO<ext>``, ROAN_CAST_PHOTO_V1) is a photo of the real person who plays the
part.  The writer describes her without seeing the photo: 声音的钥匙 wrote "与提供的照片一致——齐肩深色直发" for a
woman whose photo shows a loose bun and a soft smile.  Round 1 drew the photo's bun (source cosine 0.42-0.51); the
identity reviewer rejected it against the TEXT (APPEARANCE_HAIR_MISMATCH), the redo prompt then ordered "hair strictly
as described above", and the redrawn cards (hair down, blank "neutral" face) fell to 0.28-0.37, under the 0.45
source-likeness gate, with no redo left.  豪门千金 (12-25) passed only after a maintainer rewrote the card by hand to
keep the photo's bun and smile (0.49-0.62).

Rule: for a photo-cast character the photo owns the hair and the expression.  The card keeps face, age, build and
wardrobe text; hair words leave its appearance line, "neutral expression" becomes the photo's own resting expression,
the identity reviewer judges hair / expression against the attached photo (never the text, never the photo's own
finish), and a review finding about hair / expression / the customer photo never becomes a redo correction that
pulls the card away from the photo.  Free: prompt text and review wording only.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

SOURCE_PHOTO_MARK = "SOURCE_PHOTO"

#: appearance-line segments that describe hair (the photo owns them)
HAIR_RE = re.compile(r"发|刘海|马尾|辫|髻|鬓|hair|bangs|ponytail|braid|bun", re.I)
#: the appearance line of an identity card prompt ("外貌（原著第一章）：...")
APPEARANCE_LINE_RE = re.compile(r"^(外貌[^：:\n]*[：:])(.*)$", re.M)
NEUTRAL_ZH = "中性表情"
PHOTO_EXPRESSION_ZH = "自然神态（表情与参考照片一致）"

PHOTO_LOOK_BLOCK_ZH = (
    "【真人照片为准·发型与神态】发型完全按参考照片：盘发/扎发/披发的方式、发量、发际线、额前与鬓边碎发都与照片一致；"
    "本提示词其他位置任何关于发型的文字与照片不一致时，一律以照片为准。"
    "表情按参考照片里本人的自然神态：照片里是浅笑就保持同样的浅笑（嘴角弧度、眼神一致），"
    "不要木然无表情，也不要露齿大笑。"
)

#: identity review: what the reviewer judges a photo-cast character against
REVIEW_RULE_EN = (
    "This character is played by the real person in the OPERATOR_SOURCE_REFERENCE photo. Judge face, hairstyle and "
    "expression against that photo, not against the appearance text: hair that matches the photo is a PASS even where "
    "the text describes other hair, and a soft smile like the photo's is correct for every view. The photo itself is "
    "the customer's reference, not a plate under review: never judge its finish, lighting or realism."
)
REVIEW_APPEARANCE_NOTE_ZH = "发型与神态：以随附的真人照片（OPERATOR_SOURCE_REFERENCE）为准"

#: redo correction for appearance_matches_script on a photo-cast character (replaces the text-strict rule)
APPEARANCE_RULE_PHOTO_ZH = "脸、发型与神态严格按参考照片里的真人；体型和标志特征按上文人物描述"
#: a finding whose code or words are about hair / expression / the customer photo is not a correction here
_PHOTO_OWNED_FINDING_RE = re.compile(r"HAIR|EXPRESSION|SMILE|SOURCE", re.I)
_PHOTO_OWNED_WORDS_RE = re.compile(r"发型|头发|盘发|发髻|披发|直发|马尾|表情|微笑|浅笑|笑容|来源图|来源照|参考照|参考图|主播照|源照")


def is_photo_path(path: Any) -> bool:
    return SOURCE_PHOTO_MARK in Path(str(path or "")).name


def has_photo_source(sources: Iterable[dict[str, Any]] | None) -> bool:
    return any(is_photo_path(row.get("file")) for row in sources or [] if isinstance(row, dict))


def photo_source_for(subject_id: str, folder: Path | str | None) -> Path | None:
    """The subject's ``<ID>__SOURCE_PHOTO*`` file in the character-sources folder (recursive), if any."""
    if not folder:
        return None
    root = Path(folder)
    if not root.is_dir():
        return None
    hits = sorted(p for p in root.rglob(f"{subject_id}__{SOURCE_PHOTO_MARK}*") if p.is_file())
    return hits[0] if hits else None


def strip_hair(appearance: str) -> str:
    """The appearance text without its hair segments (split on Chinese / Latin commas and semicolons)."""
    text = str(appearance or "")
    parts = re.split(r"([，,；;])", text)
    out: list[str] = []
    for i in range(0, len(parts), 2):
        seg = parts[i]
        sep = parts[i + 1] if i + 1 < len(parts) else ""
        if HAIR_RE.search(seg):
            continue
        out.append(seg + sep)
    return "".join(out).strip().rstrip("，,；;")


def photo_card_text(text: str) -> str:
    """A photo-cast card prompt: hair leaves the appearance line, 中性表情 -> the photo's expression, and the
    photo-look block closes the prompt (after any redo block, so nothing later overrides it).  Idempotent."""
    text = APPEARANCE_LINE_RE.sub(lambda m: m.group(1) + strip_hair(m.group(2)), str(text), count=1)
    text = text.replace(NEUTRAL_ZH, PHOTO_EXPRESSION_ZH)
    if PHOTO_LOOK_BLOCK_ZH not in text:
        text = text.rstrip() + "\n" + PHOTO_LOOK_BLOCK_ZH + "\n"
    return text


def photo_view_text(text: str) -> str:
    """A derived view prompt (composition swapped in after the base text) keeps the photo's expression too."""
    return str(text).replace(NEUTRAL_ZH, PHOTO_EXPRESSION_ZH)


def review_expectations(expectations: dict[str, Any]) -> dict[str, Any]:
    """Identity-review expectations of a photo-cast character: hair-free appearance + the photo rule."""
    out = dict(expectations or {})
    appearance = strip_hair(str(out.get("appearance") or ""))
    out["appearance"] = (appearance + "；" if appearance else "") + REVIEW_APPEARANCE_NOTE_ZH
    out["source_photo_rule"] = REVIEW_RULE_EN
    return out


def photo_corrections(corrections: list[dict[str, str]]) -> list[dict[str, str]]:
    """Redo corrections for a photo-cast character: findings about hair / expression / the customer photo are dropped
    (the photo owns them), and the appearance rule points at the photo instead of the text."""
    out: list[dict[str, str]] = []
    for row in corrections or []:
        finding, sentence = str(row.get("finding") or ""), str(row.get("sentence") or "")
        if finding == "appearance_matches_script":
            said = sentence.split("本版必须：")[0]
            if _PHOTO_OWNED_WORDS_RE.search(said):
                continue
            out.append({"finding": finding, "sentence": said + f"本版必须：{APPEARANCE_RULE_PHOTO_ZH}。"})
            continue
        if _PHOTO_OWNED_FINDING_RE.search(finding) or _PHOTO_OWNED_WORDS_RE.search(sentence.split("本版必须")[0]):
            continue
        out.append(row)
    return out
