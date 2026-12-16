#!/usr/bin/env python3
"""close_pictures.py -- a one-person close-up is sent with close pictures only (CLOSE_PICTURES_V1).

ROAN order E01, device 0430, 2026-12-16: H3 opened 9 of 10 single-shot close-ups as a full-body or waist-up shot of its
own.  Each was sent as a close keyframe plus two WIDE pictures, the character's full-body sheet and the empty room; two
takes stood her full-length in that very room picture, in the long sleeves of the sheet's raincoat she had taken off.

Such a unit now gets its keyframe, the character's face and hair cut from the locked headshot (no clothes), and the part
of the room picture that sits behind a head.  Cropping is free and local; whatever cannot be cropped falls back to the
picture sent before.  Nothing here blocks.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

POLICY_ID = "CLOSE_PICTURES_V1"
CLOSE_SCALES = {"MEDIUM_CLOSE_UP", "CLOSE_UP", "EXTREME_CLOSE_UP"}
#: file-name mark of a face-and-hair crop; tools/submit_giggle_video_manifest_v2 declares it a face-only reference
FACE_MARK = "__FACE_HAIR_CROP"
ROOM_MARK = "__HEAD_HEIGHT_CROP"
#: the crop around the detected face box, in box sizes: hair above and beside it, down to just under the chin
FACE_UP, FACE_DOWN, FACE_SIDE = 0.45, 1.10, 0.32
#: the room behind a standing person's head: the middle of the upper part, above table height
ROOM_WIDTH, ROOM_TOP, ROOM_BOTTOM = 0.62, 0.01, 0.39


def is_close_up_unit(shot_ids: list[str], shots: dict[str, dict[str, Any]], opening: str, derived: bool) -> bool:
    """One shot, one visible person, planned as a close-up, opening on its own generated keyframe."""
    if len(shot_ids) != 1 or derived or not re.match(r".+-keyframe-v\d+\.png$", Path(str(opening or "")).name):
        return False
    spec = (shots.get(shot_ids[0]) or {}).get("prompt_spec") or {}
    visible = [m for m in spec.get("cast") or [] if str(m.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"]
    return (len(visible) == 1
            and str((spec.get("camera_plan") or {}).get("shot_scale") or "").upper() in CLOSE_SCALES)


def _crop(source: Path, out_dir: Path, mark: str, box_of: Any) -> Path | None:
    """The cropped copy of ``source``, named by its bytes so a changed source is cut again; None when it cannot be."""
    try:
        import cv2  # noqa: PLC0415
        source = Path(source)
        out = Path(out_dir) / f"{source.stem}{mark}_{hashlib.sha256(source.read_bytes()).hexdigest()[:8]}.png"
        if out.is_file():
            return out
        image = cv2.imread(str(source))
        box = box_of(image) if image is not None else None
        if not box:
            return None
        x0, y0, x1, y1 = box
        out.parent.mkdir(parents=True, exist_ok=True)
        return out if cv2.imwrite(str(out), image[y0:y1, x0:x1]) else None
    except Exception:  # noqa: BLE001 - the picture sent before is used instead
        return None


def face_and_hair(headshot: Path, out_dir: Path) -> Path | None:
    def box(image: Any) -> tuple[int, int, int, int] | None:
        import identity_sheen  # noqa: PLC0415
        face = identity_sheen.largest_face_box(image)
        if not face:
            return None
        (height, width), (x, y, w, h) = image.shape[:2], (int(v) for v in face)
        return (max(0, int(x - FACE_SIDE * w)), max(0, int(y - FACE_UP * h)),
                min(width, int(x + (1 + FACE_SIDE) * w)), min(height, int(y + FACE_DOWN * h)))
    return _crop(headshot, out_dir, FACE_MARK, box)


def room_at_head_height(room: Path, out_dir: Path) -> Path | None:
    def box(image: Any) -> tuple[int, int, int, int]:
        height, width = image.shape[:2]
        x0 = int(width * (1 - ROOM_WIDTH) / 2)
        return x0, int(height * ROOM_TOP), x0 + int(width * ROOM_WIDTH), int(height * ROOM_BOTTOM)
    return _crop(room, out_dir, ROOM_MARK, box)
