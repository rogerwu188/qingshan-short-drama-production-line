"""Plain props (SD-TEST-1, ROAN 2026-12-03): no readable text, letters or brand logos on props and costumes.

ROAN job_21be8248 E01 showed readable pseudo-Chinese/English writing on a golf bag (~52 s) and a logo resembling a
real brand (~3 s, ~62 s).  A ROAN order is the customer's own drama distributed on TikTok / YouTube: a fake or real
brand mark is a rights risk and pseudo-writing reads as AI.  Prompt-only (no gate): the keyframe prompt, the H3 prompt
(V2 "Never" list and the official-format description) and the ROAN dispatch carry the rule.

Scope: an ACTIVE ROAN job on this runtime (``series/ROAN_JOB.json``) or ``qingshan.json generation.plain_props`` true.
Our own lines keep plot props with writing (a letter, a contract) -- their evidence showed no logo problem.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

#: keyframe prompt (zh, appended to the visual-culture block)
KEYFRAME_ZH = ("道具、服装、包袋、器物和招牌表面一律素面：不得出现任何可读文字、字母、数字、伪文字，"
               "不得出现品牌 logo、商标、徽标或标志图案；需要文字的道具（信、合同、屏幕）只拍背面、折起或虚焦。")
#: H3 DIRECTOR_V2 "Never:" item (noun phrase)
NEVER_EN = ("printed words, letters, numbers, brand logos or emblems on any prop, bag, garment or sign "
            "(every surface stays plain and unmarked)")
#: H3 OFFICIAL_REF_V1 description sentence: positive wording only -- the official format carries no negative lists
#: and never names writing (naming text invites H3 to draw it; test_no_text_negatives_no_never_list_no_at_labels)
OFFICIAL_EN = "Every prop, bag, garment and sign has plain, blank, unbranded surfaces."


def _runtime(runtime_root: str | os.PathLike[str] | None) -> Path | None:
    root = runtime_root or os.environ.get("NALU_RUNTIME_ROOT") or ""
    if not root:
        try:  # the engine's portable resolver (env or auto-detect)
            import sys  # noqa: PLC0415
            tools = Path(__file__).resolve().parents[1] / "lines" / "nalu" / "runtime" / "tools"
            if str(tools) not in sys.path:
                sys.path.append(str(tools))
            import nalu_paths  # noqa: PLC0415
            root = str(nalu_paths.RUNTIME_ROOT or "")
        except Exception:  # noqa: BLE001
            root = ""
    return Path(root).expanduser() if root else None


def job_in_production(job: object) -> bool:
    """A ROAN job whose rules apply: ACTIVE, or finished with an OPEN redelivery (REDELIVERY_SCOPE_V1, 2026-12-25:
    the E01 v2 remake of job_da7519b5 lost the plain-props line because the job was STOPPED)."""
    if not isinstance(job, dict):
        return False
    red = job.get("redelivery")
    return job.get("status") == "ACTIVE" or (isinstance(red, dict) and red.get("status") == "OPEN")


def active(runtime_root: str | os.PathLike[str] | None = None) -> bool:
    """True for an active ROAN job or an explicit ``generation.plain_props``.  Never raises."""
    root = _runtime(runtime_root)
    if root is None:
        return False
    try:
        job = json.loads((root / "series" / "ROAN_JOB.json").read_text(encoding="utf-8"))
        if job_in_production(job):
            return True
    except (OSError, ValueError):
        pass
    try:
        cfg = json.loads((root / "qingshan.json").read_text(encoding="utf-8"))
        return bool(((cfg.get("generation") or {}) if isinstance(cfg, dict) else {}).get("plain_props"))
    except (OSError, ValueError, AttributeError):
        return False


# SELL-DRAMA-2 (ROAN 2026-12-06): a scriptless "product" order puts the seller's own products into the story as
# registered props (PROP-ROAN-P<k>) whose reference card is the product photo.  That product is the one exception:
# it looks like its photo, packaging included.  Every other prop stays plain.
FEATURED_ZH = "例外：本剧的带货商品（道具 PROP-ROAN-*）按它的商品参考图原样呈现，包装照参考图，不另加别的字。"
FEATURED_NEVER_EN = ("printed words, letters, numbers, brand logos or emblems on any prop, bag, garment or sign "
                     "(every surface stays plain and unmarked; only the featured product keeps the exact packaging of "
                     "its reference image)")
FEATURED_OFFICIAL_EN = "The featured product looks exactly like its reference image."


def featured_products(runtime_root: str | os.PathLike[str] | None = None) -> list[str]:
    """Names of the products an ACTIVE ROAN job puts into the story (``ROAN_JOB.json`` ``products``).  Never raises."""
    root = _runtime(runtime_root)
    if root is None:
        return []
    try:
        job = json.loads((root / "series" / "ROAN_JOB.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not job_in_production(job):
        return []
    return [str(p.get("name")) for p in job.get("products") or [] if isinstance(p, dict) and p.get("name")]


def keyframe_zh(runtime_root: str | os.PathLike[str] | None = None) -> str:
    """The keyframe clause for this runtime ('' when plain props are off)."""
    if not active(runtime_root):
        return ""
    return KEYFRAME_ZH + (FEATURED_ZH if featured_products(runtime_root) else "")


def never_en(runtime_root: str | os.PathLike[str] | None = None) -> str:
    return FEATURED_NEVER_EN if featured_products(runtime_root) else NEVER_EN


def official_en(runtime_root: str | os.PathLike[str] | None = None) -> str:
    return OFFICIAL_EN + (" " + FEATURED_OFFICIAL_EN if featured_products(runtime_root) else "")
