#!/usr/bin/env python3
"""identity_sheen.py -- identity images are never oily (IDENTITY_MATTE_V1, owner 2026-12-13).

Owner: 「以后角色身份图不能有油腻」.  焚骨宴 showed the chain: a locked identity card with shiny skin (forehead / nose
bridge highlights, studio sheen) is the reference H3 copies into every unit, and the tail-frame / final-fix
machinery downstream can only soften it afterwards.  So every NEW identity image is made matte at the source and
measured before it is locked:

* **Prompt hygiene** (:func:`matte_identity_prompt`, free): gloss-inviting wording is removed from identity prompts
  (positive "highlights" / "glossy" / "dewy" / "shine" / rim or beauty light / the MATTE_SKIN_V1 sentence "高光只在鼻梁
  上段、颧骨……" / "半哑光" / "唇中略润") -- negated mentions ("无镜面高光", "no specular highlights",
  "unmotivated rim light" in a forbidden list) stay, and so does the period lock's grading phrase "柔和高光滚降"
  (tonal roll-off of the whole frame; the culture lock re-appends its block verbatim) -- and a soft, diffuse
  key-light sentence is added.
* **Sheen measurement** (:func:`face_sheen`, free, local OpenCV): on the LARGEST face of the image (the close-up of a
  multi-view card, the small face of a full-body plate -- always a face crop, never the whole picture), skin pixels
  only: p99 minus median of the gray level, and the engine's specular share (``tail_frame_normalize.metrics``: L >= 88
  and chroma <= 14).  Glossy when p99-median >= 58 or specular share >= 0.005.  Calibrated on the 焚骨宴 matte
  refresh (2026-12-13, 60 locked images + 32 candidates): the 15 images judged oily and replaced scored 53-80
  (specular up to 0.0042), the 15 matte replacements / 12-11 refreshes 38-61; 58 catches 12/15 oily at 2/15 false
  flags -- a false flag costs one cheap image and the less glossy image is kept, so the bar leans to "never oily".
* **Regenerate once, never a gate** (:func:`evaluate_rows`, S3): a glossy, not yet locked identity plate / view /
  multi-view card is regenerated ONCE with a stronger matte correction (policy file next to the prompt dir; the
  bootstrap derives ``<prompt>__MATTE_R1.txt``, the old plate is parked so the durable store cannot hand it back).
  If the redo is still glossy the LESS glossy of the two is kept (the original is restored when it was better) and a
  finding is recorded.  Nothing here blocks, and any error leaves S3 exactly as before.

Cost: one extra image only for an image that measured glossy (HopsAPI gpt-image-2, ~0.2-0.6 cr); a new character
has 3 identity views + 1 multi-view card, so ~0-1 cr per new character.  The measurement and the prompt hygiene are
free.  Live-action only (anime has no photographic skin).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

_ENGINE_ROOT = Path(__file__).resolve().parents[4]
for _entry in (str(_ENGINE_ROOT), str(_ENGINE_ROOT / "tools")):
    if _entry not in sys.path:
        sys.path.append(_entry)

SCHEMA = "nalu.identity_sheen.v1"
POLICY_ID = "IDENTITY_MATTE_V1"
#: glossy bar on the largest face's skin (calibration in the module docstring)
P99_MINUS_MEDIAN_GLOSSY = 58.0
SPECULAR_SHARE_GLOSSY = 0.005
#: a face crop with fewer skin pixels than this is not measured
MIN_SKIN_PIXELS = 200
POLICY_NAME = "identity_sheen_policy.json"
PARK_DIR = "_sheen_superseded"
SUFFIX = "__MATTE_R1"

#: statuses whose row keeps the matte-corrected prompt (the bootstrap derives ``__MATTE_R1``)
REGENERATING = "REGENERATING"
MATTE_AFTER_REGEN = "MATTE_AFTER_REGEN"
KEPT_REGENERATED = "KEPT_REGENERATED_STILL_GLOSSY"
KEPT_ORIGINAL = "KEPT_ORIGINAL_STILL_GLOSSY"
MATTE = "MATTE"
GLOSSY_NOT_REGENERATED = "GLOSSY_NOT_REGENERATED"
APPLIED = frozenset({REGENERATING, MATTE_AFTER_REGEN, KEPT_REGENERATED})
FINAL = frozenset({MATTE, MATTE_AFTER_REGEN, KEPT_REGENERATED, KEPT_ORIGINAL, GLOSSY_NOT_REGENERATED})

#: soft, diffuse key light on the face (every live-action identity prompt)
MATTE_KEY_LIGHT_ZH = ("布光：大面积柔和漫射主光（如大柔光箱或阴天窗光）从正面略偏上方均匀照亮脸部，阴影过渡柔和；"
                      "不用硬光、轮廓光、逆光勾边、美颜灯或环形灯，脸上没有任何反光点；整张脸干爽哑光。")
MATTE_KEY_LIGHT_MARK = "布光：大面积柔和漫射主光"


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ------------------------------------------------------------------------------------------------ measurement
def largest_face_box(image: Any) -> tuple[int, int, int, int] | None:
    import cv2  # noqa: PLC0415
    import tail_frame_normalize as _tfn  # noqa: PLC0415
    boxes = _tfn._face_boxes(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
    return max(boxes, key=lambda b: b[2] * b[3]) if boxes else None


def face_sheen(image: Any, box: tuple[int, int, int, int] | None = None) -> dict[str, Any]:
    """Sheen of the largest face (or ``box``) of one BGR image: skin pixels of the face crop only."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    import tail_frame_normalize as _tfn  # noqa: PLC0415
    box = box if box is not None else largest_face_box(image)
    if box is None:
        return {"status": "NO_FACE"}
    h, w = image.shape[:2]
    x, y, bw, bh = (int(v) for v in box)
    region = np.zeros((h, w), np.float32)
    region[max(0, int(y - .15 * bh)):min(h, int(y + 1.1 * bh)), max(0, int(x - .1 * bw)):min(w, int(x + 1.1 * bw))] = 1
    sel = (region * _tfn.skin_mask(image)) > .5
    out: dict[str, Any] = {"face_box": [x, y, bw, bh], "skin_pixels": int(sel.sum())}
    if sel.sum() < MIN_SKIN_PIXELS:
        return {**out, "status": "FACE_TOO_SMALL"}
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)[sel]
    med = float(np.median(gray))
    m = _tfn.metrics(image, sel.astype(np.float32))
    return {**out, "status": "MEASURED", "p99_minus_median": round(float(np.percentile(gray, 99) - med), 1),
            "face_specular_fraction": m["specular_fraction"], "face_l_p99": m["l_p99"],
            "bright_share": round(float((gray > med + 20).mean()), 4)}


def measure_file(path: Path) -> dict[str, Any]:
    """:func:`face_sheen` of an image file; never raises (status ERROR)."""
    try:
        import tail_frame_normalize as _tfn  # noqa: PLC0415
        return face_sheen(_tfn._read(Path(path)))
    except Exception as exc:  # noqa: BLE001 - measurement is advisory
        return {"status": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:120]}"}


def severity(m: dict[str, Any] | None) -> float:
    """How far over the glossy bar (>= 1.0 = glossy); 0 when not measured."""
    if not m or m.get("status") != "MEASURED":
        return 0.0
    return round(max(float(m.get("p99_minus_median") or 0) / P99_MINUS_MEDIAN_GLOSSY,
                     float(m.get("face_specular_fraction") or 0) / SPECULAR_SHARE_GLOSSY), 4)


def verdict(m: dict[str, Any] | None) -> dict[str, Any]:
    """{glossy, reasons, severity} of a measurement (not measured = not glossy: never a reason to redo)."""
    reasons = []
    if m and m.get("status") == "MEASURED":
        if float(m.get("p99_minus_median") or 0) >= P99_MINUS_MEDIAN_GLOSSY:
            reasons.append("FACE_HIGHLIGHTS_ABOVE_SKIN")
        if float(m.get("face_specular_fraction") or 0) >= SPECULAR_SHARE_GLOSSY:
            reasons.append("FACE_SPECULAR_SHARE")
    return {"glossy": bool(reasons), "reasons": reasons, "severity": severity(m)}


def is_glossy(m: dict[str, Any] | None) -> bool:
    return verdict(m)["glossy"]


# ------------------------------------------------------------------------------------------------ prompt hygiene
_NEGATION = re.compile(r"(?:无|不|没|禁|免|别|勿|去掉|去除|避免|杜绝|拒绝|\bno\b|\bnot\b|\bnever\b|\bwithout\b|\bavoid\w*|"
                       r"\bunmotivated\b|\bforbid\w*|\bban\w*|\bfree of\b|-free\b)", re.IGNORECASE)
#: always rewritten (old skin wording that asks for a highlight; negation does not apply)
_ALWAYS: tuple[tuple[str, str], ...] = (
    (r"高光只在[^；。\n]*[；。]", ""),
    (r"半哑光", "哑光"),
    (r"唇中略润而", ""),
    (r"[、，]?唇中略润", ""),
    (r"small broken highlights on the upper nose bridge and (?:the )?cheekbones[;,]?\s*", ""),
    (r"\bsemi-matte\b", "matte"),
)
#: removed unless negated in the preceding words ("无油光", "no glossy skin", "unmotivated rim light" stay)
_POSITIVE: tuple[str, ...] = (
    r"(?:鼻梁|鼻头|额头|颧骨|脸颊|下巴|脸部|面部|唇)(?:上)?(?:的)?(?:细碎)?(?:小块)?(?:高光|亮光|反光|光泽)",
    r"(?:皮肤|肌肤)(?:的)?(?:光泽感?|透亮|水润|油亮|发亮)",
    r"水光肌|光泽肌|奶油肌|油光满面|满面油光|满脸油光|油亮的?(?:脸|皮肤|额头)|泛着油光|汗津津",
    r"轮廓光|逆光勾边|发丝光|美颜(?:灯|光)|环形灯|眼神光",
    r"\b(?:glossy|dewy|glistening|shiny|lustrous|oily|sweaty|wet-looking|luminous)\s+(?:skin|face|complexion|forehead)\b",
    r"\b(?:skin|face)\s+(?:sheen|glow|shine)\b",
    r"\b(?:specular|glossy)\s+highlights?\b",
    r"\bhighlights?\s+on\s+(?:the\s+)?(?:nose|cheek|cheekbones|forehead|lips)\b",
    r"\b(?:rim|beauty|ring)\s+(?:light|lighting|dish)\b",
)


def _negated(text: str, start: int) -> bool:
    window = text[max(0, start - 48):start]
    clause = re.split(r"[。；;.!?！？\n，,：:]", window)[-1]
    return bool(_NEGATION.search(clause))


def strip_gloss_wording(text: str) -> str:
    """``text`` without gloss-inviting phrases; negated mentions and every other word are kept."""
    out = str(text or "")
    for pattern, repl in _ALWAYS:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE)
    for pattern in _POSITIVE:
        rx = re.compile(pattern, re.IGNORECASE)
        pieces, last = [], 0
        for match in rx.finditer(out):
            if _negated(out, match.start()):
                continue
            pieces.append(out[last:match.start()])
            last = match.end()
        if pieces or last:
            pieces.append(out[last:])
            out = "".join(pieces)
    # punctuation left dangling by a removal ("，，" / "、；" / "（）")
    out = re.sub(r"([，、])\s*(?=[，、；。])", "", out)
    out = re.sub(r"（\s*）|\(\s*\)", "", out)
    return out


def matte_identity_prompt(text: str) -> str:
    """A live-action identity prompt made matte: gloss wording removed, the diffuse key-light sentence present."""
    out = strip_gloss_wording(text)
    if MATTE_KEY_LIGHT_MARK not in out:
        out = out.rstrip() + "\n" + MATTE_KEY_LIGHT_ZH + "\n"
    return out


def matte_correction_zh(measured: dict[str, Any] | None = None) -> str:
    """The stronger matte correction block of the one regeneration."""
    note = ""
    if measured and measured.get("status") == "MEASURED":
        note = (f"（测量：脸部亮部高出肤色中位 {measured.get('p99_minus_median')}，镜面占比 "
                f"{measured.get('face_specular_fraction')}）")
    return ("【哑光重做·硬性】上一版这张身份图脸上发亮、显油" + note + "。这次必须是完全哑光的干爽皮肤，像薄薄扑过一层散粉："
            "额头、鼻梁、鼻头、颧骨、脸颊、下巴、嘴唇都没有任何高光、亮斑、油光或湿亮反光；主光更柔、更散，脸部亮度略降，"
            "不用轮廓光、逆光、美颜光与环形灯；保留真实毛孔与肤色不均，不磨皮。人物、五官、年龄、发型、服装、构图与其余描述"
            "全部保持不变。")


# ------------------------------------------------------------------------------------------------ S3 policy
def policy_path(prompt_dir: Path | str) -> Path:
    return Path(prompt_dir).parent / POLICY_NAME


def load_policy(prompt_dir: Path | str | None) -> dict[str, Any]:
    if prompt_dir is None:
        return {}
    try:
        data = json.loads(policy_path(prompt_dir).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_policy(prompt_dir: Path | str, policy: dict[str, Any]) -> Path:
    path = policy_path(prompt_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    policy = {"schema": SCHEMA, "policy": POLICY_ID, **policy, "updated_at": now()}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(policy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def design_name(prompt_file: str | Path) -> str:
    """The prompt file name of a row without the matte suffix (the 'design' a policy entry belongs to)."""
    return re.sub(rf"{re.escape(SUFFIX)}(?=\.txt$)", "", Path(str(prompt_file)).name)


def regeneration_for(prompt_dir: Path | str | None, row_id: str, design: str) -> dict[str, Any] | None:
    entry = ((load_policy(prompt_dir).get("rows") or {}).get(row_id))
    if isinstance(entry, dict) and entry.get("status") in APPLIED and entry.get("design") == design \
            and entry.get("block"):
        return entry
    return None


def apply_to_prompt(prompt_dir: Path | str | None, row_id: str, prompt: Path) -> Path:
    """The prompt file a row submits: the matte-corrected derivative (written once) when the row is regenerating /
    kept regenerated, else ``prompt`` itself."""
    entry = regeneration_for(prompt_dir, row_id, Path(prompt).name)
    if entry is None:
        return Path(prompt)
    derived = Path(prompt).with_name(Path(prompt).stem + SUFFIX + ".txt")
    if not derived.is_file():
        text = Path(prompt).read_text(encoding="utf-8")
        derived.write_text(text.rstrip() + "\n\n" + str(entry["block"]).strip() + "\n", encoding="utf-8")
    return derived


def plate_for(plates_dir: Path, episode: str, row_id: str) -> Path | None:
    """The harvested plate of one plan row (``<EP>_<row id>_<task id>.png``, the harvester's name)."""
    if not Path(plates_dir).is_dir():
        return None
    pattern = re.compile(rf"^{re.escape(episode)}_{re.escape(row_id)}_(?:[0-9a-fA-F-]{{8,}}|tsk_[0-9A-Za-z_]{{8,}})\.png$")
    found = sorted(p for p in Path(plates_dir).iterdir() if p.is_file() and pattern.match(p.name))
    return found[-1] if found else None


def _park(plates_dir: Path, plate: Path) -> Path:
    target = Path(plates_dir) / PARK_DIR
    target.mkdir(parents=True, exist_ok=True)
    dest = target / plate.name
    plate.replace(dest)
    return dest


def _views_harvested(plates_dir: Path, episode: str, subject_id: str) -> bool:
    pattern = re.compile(rf"^{re.escape(episode)}_{re.escape(subject_id)}__[A-Z][A-Z_]*[A-Z]_"
                         r"(?:[0-9a-fA-F-]{8,}|tsk_[0-9A-Za-z_]{8,})\.png$")
    return Path(plates_dir).is_dir() and any(pattern.match(p.name) for p in Path(plates_dir).iterdir())


def evaluate_rows(rows: Iterable[dict[str, Any]], *, plates_dir: Path, episode: str, prompt_dir: Path,
                  skip_ids: set[str] | None = None, paid: bool = True, may_regenerate: bool = True,
                  measure: Callable[[Path], dict[str, Any]] = measure_file) -> dict[str, Any]:
    """Measure every harvested, not yet locked CHARACTER plan row once (per plate) and decide: matte / regenerate
    once (plate parked, policy entry) / keep the less glossy after the redo.  ``report["regenerate"]`` or
    ``report["reverted"]`` non-empty = run another S3 round.  Never raises (``report["error"]``)."""
    report: dict[str, Any] = {"schema": SCHEMA, "policy": POLICY_ID, "evaluated_at": now(),
                              "thresholds": {"p99_minus_median": P99_MINUS_MEDIAN_GLOSSY,
                                             "specular_share": SPECULAR_SHARE_GLOSSY},
                              "measured": [], "regenerate": [], "reverted": [], "findings": [], "advisories": []}
    try:
        policy = load_policy(prompt_dir)
        entries: dict[str, Any] = dict(policy.get("rows") or {})
        history: list[Any] = list(policy.get("history") or [])
        changed = False
        for row in rows:
            if not isinstance(row, dict) or row.get("kind") != "CHARACTER":
                continue
            row_id = str(row.get("id") or "")
            if not row_id.startswith("CHAR-") or row_id in (skip_ids or set()):
                continue
            plate = plate_for(plates_dir, episode, row_id)
            if plate is None:
                continue
            design = design_name(row.get("prompt_file") or "")
            sha = sha256_file(plate)
            entry = entries.get(row_id)
            if isinstance(entry, dict) and entry.get("design") != design:
                history.append({"row_id": row_id, **entry, "retired_at": now(), "reason": "NEW_DESIGN"})
                entry = None
            if isinstance(entry, dict) and (sha in (entry.get("checked") or []) or entry.get("status") in FINAL):
                continue
            m = measure(plate)
            v = verdict(m)
            report["measured"].append({"row_id": row_id, "plate": str(plate), "sha256": sha, "sheen": m, **v})
            if not isinstance(entry, dict):
                base = {"design": design, "view": row.get("view"), "checked": [sha],
                        "first": {"plate": str(plate), "sha256": sha, "sheen": m, **v}, "at": now()}
                if not v["glossy"]:
                    entries[row_id] = {**base, "status": MATTE}
                    changed = True
                    continue
                subject = row_id.split("__")[0]
                if not paid:  # nothing parked without a paid route; the next paid run decides
                    report["advisories"].append({"row_id": row_id, "reason": "GLOSSY_NEEDS_PAID_RUN", **v})
                    continue
                why = ("" if may_regenerate else "S6_STARTED_CARD_ALREADY_IN_VIDEO")
                if not why and row_id == subject and _views_harvested(plates_dir, episode, subject):
                    why = "BASE_VIEWS_ALREADY_MADE_FROM_IT"
                if why:
                    entries[row_id] = {**base, "status": GLOSSY_NOT_REGENERATED, "reason": why}
                    report["findings"].append({"row_id": row_id, "finding": GLOSSY_NOT_REGENERATED, "reason": why, **v})
                    changed = True
                    continue
                parked = _park(plates_dir, plate)
                base["first"]["parked"] = str(parked)
                entries[row_id] = {**base, "status": REGENERATING, "suffix": SUFFIX, "block": matte_correction_zh(m)}
                report["regenerate"].append({"row_id": row_id, "parked": str(parked), **v})
                changed = True
                continue
            # the one regeneration has landed
            first = entry.get("first") or {}
            entry = {**entry, "checked": [*(entry.get("checked") or []), sha],
                     "regen": {"plate": str(plate), "sha256": sha, "sheen": m, **v}, "settled_at": now()}
            if not v["glossy"]:
                entry["status"] = MATTE_AFTER_REGEN
            elif v["severity"] <= float(first.get("severity") or 0.0) or not Path(str(first.get("parked") or "")).is_file():
                entry["status"] = KEPT_REGENERATED
                report["findings"].append({"row_id": row_id, "finding": KEPT_REGENERATED,
                                           "severity_first": first.get("severity"), "severity_regen": v["severity"]})
            else:  # the original was less glossy: it comes back, the redo is parked
                parked_regen = _park(plates_dir, plate)
                original = Path(str(first["parked"]))
                original.replace(Path(plates_dir) / original.name)
                entry["status"] = KEPT_ORIGINAL
                entry["regen"]["parked"] = str(parked_regen)
                report["reverted"].append({"row_id": row_id, "restored": original.name})
                report["findings"].append({"row_id": row_id, "finding": KEPT_ORIGINAL,
                                           "severity_first": first.get("severity"), "severity_regen": v["severity"]})
            entries[row_id] = entry
            changed = True
        if changed:
            report["policy_file"] = str(save_policy(prompt_dir, {"rows": entries, "history": history[-40:]}))
    except Exception as exc:  # noqa: BLE001 - advisory step: S3 goes on exactly as before
        report["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    report["status"] = ("ERROR" if report.get("error") else "REGENERATE" if report["regenerate"]
                        else "RESTORED" if report["reverted"] else "FINDINGS" if report["findings"] else "PASS")
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(description="identity image sheen (largest face, skin only)")
    ap.add_argument("images", nargs="+", type=Path)
    args = ap.parse_args(argv)
    for path in args.images:
        m = measure_file(path)
        print(json.dumps({"image": str(path), "sheen": m, **verdict(m)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
