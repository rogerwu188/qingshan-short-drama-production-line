#!/usr/bin/env python3
"""face_hair_crop.py -- the face and hair of a locked headshot, without the clothes (WORN_CLOTHES_REFERENCE_V1).

ROAN order E01, device 0430, 2026-12-16: the lead takes her raincoat off mid-scene.  Her character sheet shows the coat;
the prompt said the sheet's clothes were not worn now, and H3 still put its long sleeves on her short-sleeved shirt in
two takes of clip 11.  The one take made with the face-and-hair crop had the sleeves right.  So a single-shot unit in
which a person no longer wears what the sheet shows gets this crop; the clothes come from the start frame and the
written wardrobe.

(CLOSE_PICTURES_V1, the same crop plus a cropped room for every one-person close-up, was tried on one clip the same day
and removed: the clip still opened full-body, in another kitchen.)

Local and free.  No face found, or any error: None, and the caller keeps the picture it had.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

#: file-name mark; tools/submit_giggle_video_manifest_v2 declares such a picture a face-only reference
FACE_MARK = "__FACE_HAIR_CROP"
#: around the detected face box, in box sizes: hair above and beside it, down to just under the chin
FACE_UP, FACE_DOWN, FACE_SIDE = 0.45, 1.10, 0.32


def face_and_hair(headshot: Path, out_dir: Path) -> Path | None:
    """The crop, named by the source bytes so a changed headshot is cut again."""
    try:
        import cv2  # noqa: PLC0415
        import identity_sheen  # noqa: PLC0415
        source = Path(headshot)
        out = Path(out_dir) / f"{source.stem}{FACE_MARK}_{hashlib.sha256(source.read_bytes()).hexdigest()[:8]}.png"
        if out.is_file():
            return out
        image = cv2.imread(str(source))
        face = identity_sheen.largest_face_box(image) if image is not None else None
        if not face:
            return None
        (height, width), (x, y, w, h) = image.shape[:2], (int(v) for v in face)
        crop = image[max(0, int(y - FACE_UP * h)):min(height, int(y + FACE_DOWN * h)),
                     max(0, int(x - FACE_SIDE * w)):min(width, int(x + (1 + FACE_SIDE) * w))]
        out.parent.mkdir(parents=True, exist_ok=True)
        return out if cv2.imwrite(str(out), crop) else None
    except Exception:  # noqa: BLE001 - the caller keeps the picture it had
        return None
