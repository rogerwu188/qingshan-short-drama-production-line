"""CAST_FACE_AGREEMENT_V1: which of a character's locked pictures shows the face the others agree on.

焚骨宴 E14 (2026-12-16): 沈彻's headshot was another man (cosine 0.49-0.53 to his full-body plate, bust and sheet, which
agree at 0.89-0.92).  The S3 lock passes anything >= 0.45.  Every start frame is drawn from the headshot and H3 gets the
sheet, so each clip opened on one man and cut to another.  Stricter locking would stall a line; instead the start frames
take the picture that agrees with the rest.  Free, local, never raises; unmeasurable = the headshot as before.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Callable

HEADSHOT, BUST, FULL_BODY = "FRONT_NEUTRAL_HEADSHOT", "THREE_QUARTER_BUST", "FULL_BODY_STANDING"
#: the headshot is the odd one out below this against EVERY other picture ...
HEADSHOT_ODD_BELOW = 0.60
#: ... while all the others agree with each other at least this well
OTHERS_AGREE_FROM = 0.70
_BACKEND: Any = None
#: FACE_MODEL_ONCE_V1 (ROAN "Everyday finds" E02, 2026-12-16): the keyframe builder compiles its tasks in threads; each
#: one loaded its own copy of the face model (5 GB) and the build was killed on a 2.8 GB machine.  One caller at a time:
#: one model, and the next caller finds the answer in the cache.
_LOCK = threading.Lock()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def largest_face(path: Path) -> list[float] | None:
    """Embedding of the largest face (a sheet shows one person several times)."""
    global _BACKEND
    if _BACKEND is None:
        try:
            from tools.character_identity_admission_gate import InsightFaceBackend
        except ImportError:
            from character_identity_admission_gate import InsightFaceBackend  # type: ignore
        _BACKEND = InsightFaceBackend()
    faces = _BACKEND.detect(Path(path))
    return max(faces, key=lambda f: f["area"])["embedding"] if faces else None


def cosine(a: list[float], b: list[float]) -> float:
    norm = (sum(x * x for x in a) * sum(x * x for x in b)) ** 0.5
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0


def pictures(asset: dict[str, Any], engine_root: Path | str) -> dict[str, tuple[Path, dict[str, Any]]]:
    """{view: (verified path, row)} of the character's own pictures, plus the default sheet as SHEET."""
    out: dict[str, tuple[Path, dict[str, Any]]] = {}

    def add(view: str, row: dict[str, Any]) -> None:
        path = Path(str(row.get("path") or ""))
        path = path if path.is_absolute() else Path(engine_root) / path
        if view not in out and row.get("sha256") and path.is_file() and _sha(path) == row["sha256"]:
            out[view] = (path, row)

    for row in asset.get("artifacts") or []:
        if not isinstance(row, dict):
            continue
        label = f"{row.get('role') or ''} {row.get('view') or ''} {Path(str(row.get('path') or '')).name}"
        view = next((v for v in (HEADSHOT, BUST, FULL_BODY) if v in label), None)
        if view is None and "__" not in Path(str(row.get("path") or "")).name:
            view = FULL_BODY
        if view:
            add(view, row)
    for key, row in (asset.get("reference_sheets") or {}).items():
        if isinstance(row, dict) and str(key).upper() in ("DEFAULT", "BASE", ""):
            add("SHEET", row)
    return out


def agreeing_view(asset: dict[str, Any], engine_root: Path | str, *, cache: Path | None = None,
                  embed: Callable[[Path], list[float] | None] = largest_face) -> dict[str, Any] | None:
    """None = keep the headshot.  Otherwise {"view", "headshot_cosines", "others_min"}: the picture to use instead."""
    with _LOCK:
        return _agreeing_view(asset, engine_root, cache, embed)


def _agreeing_view(asset: dict[str, Any], engine_root: Path | str, cache: Path | None,
                   embed: Callable[[Path], list[float] | None]) -> dict[str, Any] | None:
    try:
        found = pictures(asset, engine_root)
        replacement = next((v for v in (BUST, FULL_BODY) if v in found), None)
        if HEADSHOT not in found or replacement is None or len(found) < 3:
            return None
        key = "|".join(f"{v}:{row['sha256']}" for v, (_, row) in sorted(found.items()))
        store: dict[str, Any] = {}
        if cache is not None and cache.is_file():
            try:
                store = json.loads(cache.read_text(encoding="utf-8"))
            except ValueError:
                store = {}
        if key not in store:
            vectors = {v: embed(path) for v, (path, _) in found.items()}
            vectors = {v: e for v, e in vectors.items() if e}
            others = [v for v in vectors if v != HEADSHOT]
            result = None
            if HEADSHOT in vectors and replacement in vectors and len(others) >= 2:
                to_head = {v: round(cosine(vectors[HEADSHOT], vectors[v]), 3) for v in others}
                agree = min(cosine(vectors[a], vectors[b]) for i, a in enumerate(others) for b in others[i + 1:])
                if max(to_head.values()) < HEADSHOT_ODD_BELOW and agree >= OTHERS_AGREE_FROM:
                    result = {"view": replacement, "reason": "HEADSHOT_IS_THE_ODD_ONE_OUT",
                              "headshot_cosines": to_head, "others_min": round(agree, 3)}
            store[key] = result
            if cache is not None:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
        return store[key]
    except Exception:  # noqa: BLE001 - advisory: the headshot stays
        return None
