#!/usr/bin/env python3
"""KEYFRAME_FACE_REPAIR_V1: the second attempt on a start frame with a wrong or cut-off face.

The official video prompt opens the clip exactly on its start frame, so a wrong face there is a wrong man in the film.
A plain redraw of the same request usually repeats the fault (焚骨宴 E14 2026-12-16: 4 of 4).  What worked, six times of
six, was an EDIT of the frame itself: keep the picture, change only this person, with the cast sheet as the one other
image.  Three cases, each at most once per image:

* FACE   Q1 rejected the frame for identity and a readable face in it is not this character's -> one edit against the
         character's sheet.  Kept only when the face is measurably nearer to the sheet, else the frame stays and goes the
         normal way (redraw, then the default terms).
* DETAIL Q1 rejected the frame for something else and it was already redrawn once -> one edit that corrects only what
         the review found.  A second redraw fixes one thing and loses another (Everyday finds E02 2026-12-17: two people
         looked into the lens, the redraw swapped the two women; a wrong cloth was fixed, the next redraw lost it and
         turned everybody to the lens).  Once per shot; the result goes to Q1 like any picture.
* REFRAME the provider answered a square and the 9:16 crop cut a face -> one picture recomposed from the uncut square.
* HOST_FACE a ROAN order whose cast photo is the room's host (``ROAN_CAST_MAP.json`` ``is_host``): a start frame in which
         the host's readable face measures below HOST_FACE_TARGET against her photo gets one edit of that face and hair,
         with the photo and the locked headshot as references.  Kept only when it measures nearer to the photo.
* HOST_CLOSER when that one edit left her face under HOST_FACE_TARGET: one recomposed picture of the same moment with the
         camera closer to her (medium close-up, head up, the others staggered behind or at the edge), the locked headshot
         as the main face reference.  Kept only when her face measures nearer to the photo than the frame on disk.

The provider tends to answer an edit with a true square (other framing).  So the frame is sent padded to a square with
flat bands and the middle is cut out again: the composition stays pixel for pixel where it was.

Never a gate and never raises into the line.  HopsAPI only, live action only, at most MAX_REPAIRS images per run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

_HERE = Path(__file__).resolve().parent
for _path in (str(_HERE), str(_HERE.parents[3])):
    if _path not in sys.path:
        sys.path.insert(0, _path)

SCHEMA = "nalu.keyframe_face_repair.v1"
MODE_ENV = "NALU_KEYFRAME_FACE_REPAIR"   # "off" disables
MAX_REPAIRS = 4
IMAGE_CREDITS = 2.22                         # one Img2Img edit on the default HopsAPI image model (flat)
TASK_PREFIX = "keyframe_face_repair"
MIN_FACE_WIDTH = 0.08      # of the frame: smaller faces are not measurable
SAME_PERSON_FROM = 0.60    # a readable face this near to the sheet is the right person: not edited
MIN_GAIN = 0.01             # a lowered or turned head gains little even when the edit is right (E14 S02-03)
BAND = 128
DETAIL_FROM_ROUND = 2       # keyframe_redo_revisions.json: the round of redraws this rejection would be
IDENTITY_MARKS = ("CHARACTER-IDENTITY-ADMISSION", "each_visible_character_identity_recognisable")
#: HOST_FACE_V1 (ROAN job_da7519b5 E01 v2, 2026-12-25): a ROAN order whose lead is the room's host is measured against
#: the host's own photo; ROAN's same-person line is 0.363 and video loses some, so a start frame aims at 0.40
HOST_FACE_TARGET = 0.40
MAX_HOST_EDITS = 8
CAST_MAP = ("runtime", "character_sources", "ROAN_CAST_MAP.json")

PADDED = ("The first picture is one photograph in the middle with plain flat grey bands beside it. Return the same "
          "layout: the photograph at exactly the same place and size, the grey bands untouched, plain and flat. Edit only "
          "inside the photograph. ")
END = " Photographic, matte natural skin, same light, grain and colour as the first picture. No text."


def sha256_file(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path: Any, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def record_path(preprod: Path | str, episode: str) -> Path:
    return Path(preprod) / "reports" / f"{episode}_KEYFRAME_FACE_REPAIR.json"


def enabled(environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(MODE_ENV) or "").strip().lower() not in ("off", "0", "false")


# ------------------------------------------------------------------------------------------------ padded edit
def pad_to_square(source: Path, target: Path) -> tuple[int, int, int, int]:
    """Write ``source`` centred on a flat grey square; returns the box of the picture in it."""
    from PIL import Image  # noqa: PLC0415
    with Image.open(source) as image:
        image = image.convert("RGB")
        side = max(image.size)
        box = ((side - image.width) // 2, (side - image.height) // 2)
        canvas = Image.new("RGB", (side, side), (BAND, BAND, BAND))
        canvas.paste(image, box)
        target.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(target, format="PNG")
        return box[0], box[1], box[0] + image.width, box[1] + image.height


BAND_SHARE_FLAT = 0.85   # of each band's width, from the outside in, that must come back plain grey


def cut_from_square(answer: Path, box: tuple[int, int, int, int], side: int, target: Path) -> bool:
    """Cut the picture back out of the answer.  False (nothing written) when the bands did not stay flat and grey: the
    model used the whole square and the middle would be another framing.  A picture that came back a little wider than
    its band edge is kept (Everyday finds E02 2026-12-17: an edit right in every detail was 28 px too wide at 2048 and
    was thrown away, and the redraw bought instead lost the scene); one that came back narrower is not, a grey strip
    would be cut in with it."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415
    with Image.open(answer) as image:
        image = image.convert("RGB")
        if abs(image.width / image.height - 1) > 0.02:
            return False
        if image.size != (side, side):
            image = image.resize((side, side), Image.LANCZOS)
        pixels = np.asarray(image.convert("L"), dtype=float)
        x0, y0, x1, y1 = box
        if not x0:  # a landscape picture: its bands are above and below
            pixels, x0, x1 = pixels.T, y0, y1
        width = int(x0 * BAND_SHARE_FLAT)
        for band in (pixels[:, 8:width], pixels[:, side - width:side - 8]):
            if band.size and (float(band.std()) > 12 or abs(float(band.mean()) - BAND) > 40):
                return False
        for strip in (pixels[:, x0 + 6:x0 + 12], pixels[:, x1 - 12:x1 - 6]):
            if x0 and float(strip.std()) < 4 and abs(float(strip.mean()) - BAND) < 12:
                return False
        image.crop(box).save(target, format="PNG")
    return True


class SquareClient:
    """The image client asking for a 1:1 picture and landing it untouched (the caller cuts the middle out)."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def prepare_request(self, **kwargs: Any) -> Any:
        return self._client.prepare_request(**{**kwargs, "aspect_ratio": "1:1", "resolution": "2048x2048"})

    @staticmethod
    def normalise_portrait_9_16(_path: Any, **_kw: Any) -> dict[str, Any]:
        return {"status": "UNCHANGED"}

    @staticmethod
    def normalise_to_aspect(_path: Any, _aspect: str = "", **_kw: Any) -> dict[str, Any]:
        return {"status": "UNCHANGED"}


# ------------------------------------------------------------------------------------------------ faces
def frame_faces(path: Path) -> list[dict[str, Any]]:
    """Readable faces left to right: {embedding, x (centre 0..1), width (0..1)}; [] when none / no runtime."""
    from PIL import Image  # noqa: PLC0415
    from tools import cast_face_agreement as _cfa  # noqa: PLC0415
    try:
        _cfa.largest_face(path)  # loads the backend
        rows = _cfa._BACKEND.detect(Path(path))
    except Exception:  # noqa: BLE001
        return []
    with Image.open(path) as image:
        width = image.width
    out = [{"embedding": r["embedding"], "x": (r["bbox"][0] + r["bbox"][2]) / 2 / width,
            "width": (r["bbox"][2] - r["bbox"][0]) / width,
            "upright": (r["bbox"][2] - r["bbox"][0]) / max(1, r["bbox"][3] - r["bbox"][1])} for r in rows]
    # a head seen from the side (narrow box) cannot be measured against a frontal sheet
    return sorted((f for f in out if f["width"] >= MIN_FACE_WIDTH and f["upright"] >= 0.62), key=lambda f: f["x"])


def matched_faces(faces: list[dict[str, Any]], cast: dict[str, list[float]]) -> list[dict[str, Any]]:
    """Faces given to the cast one to one, best match first: [{character_id, cosine, face}]."""
    from tools.cast_face_agreement import cosine  # noqa: PLC0415
    pairs = sorted(((cosine(f["embedding"], v), i, cid) for i, f in enumerate(faces) for cid, v in cast.items()),
                   reverse=True)
    used_faces: set[int] = set()
    used_cast: set[str] = set()
    matched = []
    for score, index, cid in pairs:
        if index in used_faces or cid in used_cast:
            continue
        used_faces.add(index)
        used_cast.add(cid)
        matched.append({"character_id": cid, "cosine": round(score, 3), "face": faces[index]})
    return matched


def host_subject(runtime_root: Path | str | None = None) -> dict[str, Any] | None:
    """{character_id, photo} of a ROAN order's host cast member with a photo on disk, else None.

    HOST_ROLE_FROM_JOB_V1 (ROAN job_381041d8, 2026-12-25): the writer writes ROAN_CAST_MAP.json as
    ``{role: {character_id, name, photo}}`` (roan_job.CAST_PROVIDED) with no ``is_host``; the host is named in
    ``series/ROAN_JOB.json`` ``cast_files[].is_host`` by role (as roan_voice.host_character reads it).  A map row
    whose role is the job's host role counts as the host, so an automatic order no longer skips the host-face path."""
    root = Path(runtime_root or os.environ.get("NALU_RUNTIME_ROOT") or "").expanduser()
    data = read_json(root.joinpath(*CAST_MAP), {}) if str(root) not in ("", ".") else {}
    job = read_json(root / "series" / "ROAN_JOB.json", {}) if str(root) not in ("", ".") else {}
    host_roles = {str(c.get("role") or "") for c in (job or {}).get("cast_files") or []
                  if isinstance(c, dict) and c.get("is_host") and c.get("role")}
    for role, row in (data or {}).items() if isinstance(data, dict) else []:
        if isinstance(row, dict) and (row.get("is_host") or role in host_roles) and row.get("character_id"):
            photo = Path(str(row.get("photo") or ""))
            photo = photo if photo.is_absolute() else root / photo
            if photo.is_file():
                return {"character_id": str(row["character_id"]), "photo": str(photo)}
    return None


def host_face_prompt(place: str, *, padded: bool = True) -> str:
    return ((PADDED if padded else "Edit the first picture. ")
            + "Keep everything exactly as it is: composition, camera, light, place, every object, every other person, every "
              f"pose, hand and piece of clothing. Change only the face and hair of {place}: this is the woman of the second "
              "and third pictures (the same real person). Give her exactly that face -- eyes and eyelids, brows, nose, lips, "
              "jaw, skin -- and that hairstyle and hairline, so a friend would know her at a glance. Keep the pose, the "
              "direction of the head and eyes, the expression and the clothes of the first picture; her face well lit."
            + END)


def host_closer_prompt(place: str) -> str:
    # v2 (2026-12-25): v1 asked for her face "turned towards the camera" and gave four smiling portraits into the lens in
    # the middle of a tense scene; the drama comes first -- three-quarter turn, eyes on the person she deals with
    return ("Turn the first picture into one tall vertical photograph of the same moment with the camera moved closer to "
            f"{place}: a medium close-up of her from mid-chest up, her face larger in the frame and evenly, brightly lit. "
            "Her head stays turned three-quarters towards the person she is dealing with in this moment, her eyes on that "
            "person, never on the camera; her expression is the one this moment of the scene asks for -- serious, uneasy "
            "or firm, as in the first picture -- not a smile for the camera. The same place, light, colours, clothes and "
            "the same things in the same hands; she stays on the same side of the frame. The other people stay in the "
            "picture, staggered behind her or at the edge of the frame, partly visible; nobody is added. Her face and hair "
            "exactly as the second picture shows them -- she is the same real woman as the third picture." + END)


#: v2 closers redo the v1 portraits once from the staged frame they replaced; kept at HOST_CLOSER_KEEP, else the staged
#: frame goes back (a coordinator ruling for job_da7519b5: drama over score)
HOST_CLOSER_VERSION = 2
HOST_CLOSER_KEEP = 0.38


def _png_with_sha(folder: Path, sha: str) -> Path | None:
    for path in sorted(Path(folder).glob("*.png")) if Path(folder).is_dir() else []:
        if sha256_file(path) == sha:
            return path
    return None


def wrong_face(faces: list[dict[str, Any]], cast: dict[str, list[float]]) -> dict[str, Any] | None:
    """The one face to edit.  Faces are given to the cast one to one, best match first, so a right face never counts for
    somebody else; of the pairs left below SAME_PERSON_FROM the worst is taken.  None when nothing can be told."""
    matched = matched_faces(faces, cast)
    doubtful = [m for m in matched if m["cosine"] < SAME_PERSON_FROM]
    # two doubtful pairs may be each other's: which person to change is then a guess
    return doubtful[0] if len(doubtful) == 1 else None


def where(face: dict[str, Any], faces: list[dict[str, Any]]) -> str:
    if len(faces) == 1:
        return "the person whose face is turned to us"
    index = faces.index(face)
    spot = ("leftmost" if index == 0 else "rightmost" if index == len(faces) - 1 else f"number {index + 1} from the left")
    return f"the {spot} of the {len(faces)} people whose faces are turned to us"


def face_prompt(place: str, *, padded: bool = True) -> str:
    return ((PADDED if padded else "Edit the first picture. ")
            + "Keep everything exactly as it is: composition, camera, light, place, every object, every other person, every "
              f"pose, hand and piece of clothing. Change only {place}: this must be the person of the second picture. Give "
              "that person's face, age, jaw, facial hair or none, hairline, hair colour and hairstyle exactly as the second "
              "picture shows them. Keep the pose, the direction of the head and eyes, the expression and the clothes of the "
              "first picture." + END)


def reframe_prompt(people: int) -> str:
    return ("Turn the first picture into one tall vertical photograph of the same moment: same place, same light, same "
            f"objects, same clothes, the same things in the same hands. Bring the {people} people closer together so that "
            "every head is completely inside the frame with space around it, faces readable. Nobody is added, nobody is "
            "left out, two hands each. The other pictures show who they are: exactly these faces and hair." + END)


def detail_prompt(findings: list[str], *, padded: bool = True) -> str:
    return ((PADDED if padded else "Edit the first picture. ")
            + "Keep everything that is not named below exactly as it is: composition, camera, light, place, every object, "
              "every person, hair, hand and piece of clothing. Correct only this, nothing else: "
            + " ".join(f"({n}) {text.rstrip('。. ')}." for n, text in enumerate(findings, 1))
            + " The other pictures show who the people are: keep exactly their faces and hair." + END)


# ------------------------------------------------------------------------------------------------ plan
def detail_rejected(index: dict[str, Any], review: dict[str, Any], redo: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{shot: {sha256, findings}} of the stills Q1 rejected with a described P0 / P1 fault after a redraw."""
    items = {str(i.get("item_id")): i for i in (review or {}).get("items") or [] if isinstance(i, dict)}
    out = {}
    for row in (index or {}).get("results") or []:
        shot = str(row.get("item_id") or "")
        if not shot or row.get("status") == "PASS" or row.get("downstream_status") == "ADMITTED_FOR_VIDEO_SUBMIT":
            continue
        if int((((redo or {}).get("shots") or {}).get(shot) or {}).get("round") or 0) < DETAIL_FROM_ROUND:
            continue
        findings = [str(d.get("description") or "").strip()[:400] for d in (items.get(shot) or {}).get("defects") or []
                    if isinstance(d, dict) and str(d.get("severity") or "").upper() in ("P0", "P1")]
        findings = [f for f in findings if f]
        if findings:
            out[shot] = {"sha256": str(row.get("asset_sha256") or ""), "findings": findings[:4]}
    return out


def identity_rejected(index: dict[str, Any], review: dict[str, Any]) -> dict[str, str]:
    """{shot: sha the review judged} of the stills Q1 did not admit and whose findings name the identity."""
    items = {str(i.get("item_id")): i for i in (review or {}).get("items") or [] if isinstance(i, dict)}
    out = {}
    for row in (index or {}).get("results") or []:
        shot = str(row.get("item_id") or "")
        if not shot or row.get("downstream_status") == "ADMITTED_FOR_VIDEO_SUBMIT":
            continue
        item = items.get(shot) or {}
        codes = [str(d.get("code") or "") for d in (item.get("defects") or []) + (row.get("blocking_defects") or [])
                 if isinstance(d, dict)]
        answers = item.get("answers") if isinstance(item.get("answers"), dict) else {}
        if IDENTITY_MARKS[0] in codes or str(answers.get(IDENTITY_MARKS[1]) or "").upper() in ("FAIL", "NO"):
            out[shot] = str(row.get("asset_sha256") or "")
    return out


def cut_frames(harvest: dict[str, Any], tasks: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    shots = {str(t.get("task_key")): shot for shot, t in tasks.items()}
    out = {}
    for row in (harvest or {}).get("results") or []:
        note = row.get("aspect_normalisation") or {}
        if note.get("faces_cut") and Path(str(note.get("uncut_original") or "")).is_file() \
                and str(row.get("task_key")) in shots:
            out[shots[str(row["task_key"])]] = {"uncut": note["uncut_original"], "sha256": row.get("sha256"),
                                               "people": int(note.get("faces_detected") or 0)}
    return out


def cast_pictures(task: dict[str, Any], library: dict[str, Any], engine_root: Path) -> dict[str, Path]:
    """{character id: sheet, else the face reference the frame was drawn with}."""
    import character_reference_sheet as _sheet  # noqa: PLC0415
    rows = ((library.get("assets") or {}).get("characters") or {})
    out: dict[str, Path] = {}
    for ref in task.get("reference_bindings") or []:
        if ref.get("role") != "character":
            continue
        row = rows.get(str(ref.get("library_asset_id") or ref.get("entity_id") or "")) or {}
        path = _sheet.registered_sheet(row) or Path(str(ref.get("path") or ""))
        path = path if path.is_absolute() else engine_root / path
        if path.is_file():
            out[str(ref.get("entity_id"))] = path
    return out


def plan(*, episode: str, preprod: Path, manifest: dict[str, Any], harvest: dict[str, Any], index: dict[str, Any],
         keyframe_dir: Path, runtime_root: Path | str | None = None) -> list[dict[str, Any]]:
    """What is owed now; free.  One repair per image: a record for these bytes (made or made from) closes it."""
    record = read_json(record_path(preprod, episode), {}) or {}
    seen = {str(r.get(k)) for r in record.get("repairs") or [] for k in ("source_sha256", "sha256") if r.get(k)}
    tasks = {str(t.get("shot_id") or ""): t for t in manifest.get("tasks") or []}
    review = read_json(str((index or {}).get("review_file") or ""), {}) or {}
    cut, wrong, out = cut_frames(harvest, tasks), identity_rejected(index, review), []
    detail = detail_rejected(index, review, read_json(Path(preprod) / "keyframe_redo_revisions.json", {}) or {})
    edited = {str(r.get("shot_id")) for r in record.get("repairs") or [] if r.get("kind") == "DETAIL"}
    for shot in tasks:
        frame = Path(keyframe_dir) / f"{shot}-keyframe-v1.png"
        if not frame.is_file() or (shot not in cut and shot not in wrong and shot not in detail):
            continue
        sha = sha256_file(frame)
        if sha in seen:
            continue
        if shot in cut and cut[shot]["sha256"] == sha:
            out.append({"shot_id": shot, "kind": "REFRAME", "frame": str(frame), "source_sha256": sha, **{
                k: cut[shot][k] for k in ("uncut", "people")}})
        elif wrong.get(shot) == sha:
            out.append({"shot_id": shot, "kind": "FACE", "frame": str(frame), "source_sha256": sha})
        elif shot not in wrong and shot not in edited and (detail.get(shot) or {}).get("sha256") == sha:
            out.append({"shot_id": shot, "kind": "DETAIL", "frame": str(frame), "source_sha256": sha,
                        "findings": detail[shot]["findings"]})
    out = out[:MAX_REPAIRS]
    host = host_subject(runtime_root)
    if host:  # HOST_FACE_V1: measured in the run (one record per image closes it, the edit or "already near")
        planned = {r["shot_id"] for r in out}
        # only a HOST_FACE record closes an image for HOST_FACE: a sheet FACE edit that was not kept, or a DETAIL edit,
        # must not keep the host's photo edit away (job_da7519b5 E01 v2 on 0216: S01-01's FACE try blocked it)
        host_seen = {str(r.get(k)) for r in record.get("repairs") or [] if r.get("kind") == "HOST_FACE"
                     for k in ("source_sha256", "sha256") if r.get(k)}
        for shot, task in tasks.items():
            frame = Path(keyframe_dir) / f"{shot}-keyframe-v1.png"
            binds = {str(r.get("entity_id")) for r in task.get("reference_bindings") or [] if r.get("role") == "character"}
            if shot in planned or host["character_id"] not in binds or not frame.is_file():
                continue
            sha = sha256_file(frame)
            closers = [r for r in record.get("repairs") or [] if r.get("shot_id") == shot and r.get("kind") == "HOST_CLOSER"]
            portrait = any(int(r.get("version") or 1) < HOST_CLOSER_VERSION and r.get("outcome") == "REPAIRED"
                           and r.get("sha256") == sha for r in closers)
            if not portrait and sha not in host_seen and len([r for r in out if r["kind"] == "HOST_FACE"]) < MAX_HOST_EDITS:
                out.append({"shot_id": shot, "kind": "HOST_FACE", "frame": str(frame), "source_sha256": sha, **host})
                continue
            # HOST_CLOSER: the host edit of exactly this image left her under the target -> one closer picture per shot
            last = next((r for r in reversed(record.get("repairs") or []) if r.get("shot_id") == shot
                         and r.get("kind") == "HOST_FACE" and sha in (r.get("sha256"), r.get("source_sha256"))), None)
            score = (last or {}).get("cosine_vs_photo_after") if (last or {}).get("outcome") == "REPAIRED" \
                else (last or {}).get("cosine_vs_photo_before")
            current = [r for r in closers if int(r.get("version") or 1) >= HOST_CLOSER_VERSION]
            old_portrait = next((r for r in reversed(closers) if int(r.get("version") or 1) < HOST_CLOSER_VERSION
                                 and r.get("outcome") == "REPAIRED" and r.get("sha256") == sha), None)
            if old_portrait and not current:  # a v1 portrait on disk: redo once from the staged frame it replaced
                staged = _png_with_sha(Path(preprod) / "keyframe_face_repair", str(old_portrait.get("source_sha256")))
                if staged is not None:
                    out.append({"shot_id": shot, "kind": "HOST_CLOSER", "frame": str(frame), "source_sha256": sha,
                                "staged_frame": str(staged), "score_before": old_portrait.get("cosine_vs_photo_before"),
                                **host})
            elif last and isinstance(score, (int, float)) and score < HOST_FACE_TARGET and not closers:
                out.append({"shot_id": shot, "kind": "HOST_CLOSER", "frame": str(frame), "source_sha256": sha,
                            "score_before": score, **host})
    return out


def awaiting_review(preprod: Path, episode: str, shot: str, shas: set[str], reviewed_sha: str) -> bool:
    """The repaired bytes are on disk and Q1 has not judged them yet: nothing to submit, they go to Q1."""
    record = read_json(record_path(preprod, episode), {}) or {}
    return any(r.get("shot_id") == shot and r.get("outcome") in ("REPAIRED", "STAGED_FRAME_RESTORED")
               and r.get("sha256") in shas
               and r.get("sha256") != reviewed_sha for r in record.get("repairs") or [])


# ------------------------------------------------------------------------------------------------ run
def repair(row: dict[str, Any], *, task: dict[str, Any], library: dict[str, Any], engine_root: Path, episode: str,
           out_dir: Path, client: Any, registry: dict[str, Any], save: Callable[[], None],
           generate: Callable[..., dict[str, Any]] | None = None,
           faces_of: Callable[[Path], list[dict[str, Any]]] = frame_faces,
           embed: Callable[[Path], list[float] | None] | None = None) -> dict[str, Any]:
    import scene_location_still as _sls  # noqa: PLC0415
    from tools import cast_face_agreement as _cfa  # noqa: PLC0415
    generate = generate or _sls.generate_one
    embed = embed or _cfa.largest_face
    frame, shot = Path(row["frame"]), row["shot_id"]
    result: dict[str, Any] = {k: row[k] for k in ("shot_id", "kind", "source_sha256")}
    cast = cast_pictures(task, library, engine_root)
    target = out_dir / f"{_sls.safe_key(shot)}__{row['source_sha256'][:10]}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    job = {"location_id": f"{shot}__{row['source_sha256'][:10]}", "scene_ids": [], "source_shot_id": shot,
           "source_keyframe": str(frame), "source_keyframe_sha256": row["source_sha256"]}
    common = {"engine_root": engine_root, "out_dir": out_dir, "episode": episode, "save": save,
              "task_key": f"{TASK_PREFIX}__{_sls.safe_key(shot)}__{row['source_sha256'][:10]}",
              "intent_extra": {"keyframe_face_repair": True, "shot_id": shot}}
    if row["kind"] == "REFRAME":
        made = generate(job, registry, client=client, prompt=reframe_prompt(row["people"] or len(cast)), out_path=target,
                        reference_paths=[row["uncut"], *cast.values()], **common)
        result.update({"cost_credits": made.get("cost_credits"), "image_status": made.get("status")})
        if made.get("status") != "READY":
            return {**result, "outcome": "IMAGE_FAILED"}
        kept = len(faces_of(target)) >= len(faces_of(frame))
        note: dict[str, Any] = {}
    elif row["kind"] == "DETAIL":
        padded, answer = out_dir / f"{target.stem}.padded.png", out_dir / f"{target.stem}.answer.png"
        box = pad_to_square(frame, padded)
        made = generate(job, registry, client=SquareClient(client), prompt=detail_prompt(row["findings"]),
                        out_path=answer, reference_paths=[padded, *list(cast.values())[:4]], **common)
        result.update({"findings": row["findings"], "cost_credits": made.get("cost_credits"),
                       "image_status": made.get("status")})
        if made.get("status") != "READY":
            return {**result, "outcome": "IMAGE_FAILED"}
        if not cut_from_square(answer, box, max(box[2] + box[0], box[3] + box[1]), target):
            return {**result, "outcome": "FRAMING_NOT_KEPT"}
        kept, note = True, {}  # whether the fault is gone is Q1's question, not a measurement
    elif row["kind"] == "HOST_CLOSER":
        result["version"] = HOST_CLOSER_VERSION
        staged = Path(row["staged_frame"]) if row.get("staged_frame") else None
        if staged is not None:  # start from the staged frame, not the portrait on disk
            frame = staged
        cid, photo = row["character_id"], Path(row["photo"])
        photo_vec = embed(photo)
        headshot = next((Path(str(a.get("path"))) for a in ((library.get("assets") or {}).get("characters") or {})
                         .get(cid, {}).get("artifacts") or [] if a.get("role") == "FRONT_NEUTRAL_HEADSHOT"
                         and Path(str(a.get("path"))).is_file()), cast.get(cid))
        faces = faces_of(frame)
        vectors = {c: v for c, v in ((c, embed(path)) for c, path in cast.items()) if v}
        mine = next((m for m in matched_faces(faces, vectors) if m["character_id"] == cid), None)
        place = where(mine["face"], faces) if mine else "the woman in the work jacket"
        result.update({"character_id": cid, "cosine_vs_photo_before": row.get("score_before")})
        if not photo_vec:
            return {**result, "outcome": "NO_PHOTO_FACE", "cost_credits": 0.0}
        made = generate(job, registry, client=client, prompt=host_closer_prompt(place), out_path=target,
                        reference_paths=[frame, *([headshot] if headshot else []), photo], **common)
        result.update({"cost_credits": made.get("cost_credits"), "image_status": made.get("status")})
        if made.get("status") != "READY":
            return {**result, "outcome": "IMAGE_FAILED"}
        best = max((_cfa.cosine(f["embedding"], photo_vec) for f in faces_of(target)), default=0.0)
        note = {"cosine_vs_photo_after": round(best, 3)}
        kept = best >= float(row.get("score_before") or 0) + MIN_GAIN
        if staged is not None:
            kept = best >= HOST_CLOSER_KEEP
            if not kept:  # the v1 portrait leaves: the staged frame goes back on disk
                frame = Path(row["frame"])
                shutil.copyfile(staged, frame)
                return {**result, **note, "outcome": "STAGED_FRAME_RESTORED", "sha256": sha256_file(frame)}
            frame = Path(row["frame"])
    elif row["kind"] == "HOST_FACE":
        cid, photo = row["character_id"], Path(row["photo"])
        faces = faces_of(frame)
        vectors = {c: v for c, v in ((c, embed(path)) for c, path in cast.items()) if v}
        photo_vec = embed(photo)
        mine = next((m for m in matched_faces(faces, vectors) if m["character_id"] == cid), None)
        if mine is None or not photo_vec:
            return {**result, "character_id": cid, "outcome": "NO_READABLE_HOST_FACE", "cost_credits": 0.0}
        before = round(_cfa.cosine(mine["face"]["embedding"], photo_vec), 3)
        result.update({"character_id": cid, "cosine_vs_photo_before": before})
        if before >= HOST_FACE_TARGET:
            return {**result, "outcome": "HOST_FACE_ALREADY_NEAR", "cost_credits": 0.0}
        headshot = next((Path(str(a.get("path"))) for a in ((library.get("assets") or {}).get("characters") or {})
                         .get(cid, {}).get("artifacts") or [] if a.get("role") == "FRONT_NEUTRAL_HEADSHOT"
                         and Path(str(a.get("path"))).is_file()), cast.get(cid))
        padded, answer = out_dir / f"{target.stem}.padded.png", out_dir / f"{target.stem}.answer.png"
        box = pad_to_square(frame, padded)
        made = generate(job, registry, client=SquareClient(client), prompt=host_face_prompt(where(mine["face"], faces)),
                        out_path=answer, reference_paths=[padded, photo, *([headshot] if headshot else [])], **common)
        result.update({"cost_credits": made.get("cost_credits"), "image_status": made.get("status")})
        if made.get("status") != "READY":
            return {**result, "outcome": "IMAGE_FAILED"}
        if not cut_from_square(answer, box, max(box[2] + box[0], box[3] + box[1]), target):
            return {**result, "outcome": "FRAMING_NOT_KEPT"}
        after = [f for f in faces_of(target) if abs(f["x"] - mine["face"]["x"]) < 0.12]
        best = max((_cfa.cosine(f["embedding"], photo_vec) for f in after), default=0.0)
        note = {"cosine_vs_photo_after": round(best, 3)}
        kept = best >= before + MIN_GAIN
    else:
        faces = faces_of(frame)
        vectors = {cid: v for cid, v in ((cid, embed(path)) for cid, path in cast.items()) if v}
        wrong = wrong_face(faces, vectors)
        if wrong is None:
            return {**result, "outcome": "NO_SINGLE_WRONG_FACE", "cost_credits": 0.0}
        cid = wrong["character_id"]
        result.update({"character_id": cid, "cosine_before": wrong["cosine"]})
        padded, answer = out_dir / f"{target.stem}.padded.png", out_dir / f"{target.stem}.answer.png"
        box = pad_to_square(frame, padded)
        made = generate(job, registry, client=SquareClient(client), prompt=face_prompt(where(wrong["face"], faces)),
                        out_path=answer, reference_paths=[padded, cast[cid]], **common)
        result.update({"cost_credits": made.get("cost_credits"), "image_status": made.get("status")})
        if made.get("status") != "READY":
            return {**result, "outcome": "IMAGE_FAILED"}
        side = max(box[2] + box[0], box[3] + box[1])
        if not cut_from_square(answer, box, side, target):
            return {**result, "outcome": "FRAMING_NOT_KEPT"}
        after = [f for f in faces_of(target) if abs(f["x"] - wrong["face"]["x"]) < 0.12]
        best = max((_cfa.cosine(f["embedding"], vectors[cid]) for f in after), default=0.0)
        note = {"cosine_after": round(best, 3)}
        kept = best >= wrong["cosine"] + MIN_GAIN
    if not kept:
        return {**result, **note, "outcome": "NOT_BETTER_FRAME_KEPT"}
    backup = out_dir / "originals" / frame.name
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.is_file():
        shutil.copyfile(frame, backup)
    with tempfile.NamedTemporaryFile(dir=frame.parent, suffix=".part", delete=False) as handle:
        part = Path(handle.name)
    shutil.copyfile(target, part)
    part.replace(frame)
    return {**result, **note, "outcome": "REPAIRED", "sha256": sha256_file(frame), "original": str(backup)}


def run(rows: list[dict[str, Any]], *, episode: str, preprod: Path, manifest: dict[str, Any], library: dict[str, Any],
        engine_root: Path, client: Any, **hooks: Any) -> dict[str, Any]:
    path = record_path(preprod, episode)
    record = read_json(path, {}) or {"schema": SCHEMA, "episode": episode, "repairs": []}
    out_dir = Path(preprod) / "keyframe_face_repair"
    registry_file = out_dir / f"{episode}_TRANSACTIONS.json"
    registry = read_json(registry_file, {}) or {"schema": SCHEMA + ".transactions", "episode": episode, "locations": {}}
    tasks = {str(t.get("shot_id") or ""): t for t in manifest.get("tasks") or []}
    done = []
    for row in rows:
        try:
            outcome = repair(row, task=tasks.get(row["shot_id"]) or {}, library=library, engine_root=engine_root,
                             episode=episode, out_dir=out_dir, client=client, registry=registry,
                             save=lambda: write_json(registry_file, registry), **hooks)
        except Exception as exc:  # noqa: BLE001 - the frame on disk stays and goes the normal way
            outcome = {k: row[k] for k in ("shot_id", "kind", "source_sha256")}
            outcome.update({"outcome": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
        record["repairs"].append(outcome)
        write_json(path, record)
        done.append(outcome)
    return {"schema": SCHEMA, "status": "DONE", "episode": episode, "repairs": done,
            "repaired": [r["shot_id"] for r in done if r["outcome"] == "REPAIRED"],
            "credits": round(sum(float(r.get("cost_credits") or 0) for r in done), 3),
            "response_lost": any(r.get("image_status") == "RESPONSE_LOST" for r in done)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("plan", "run"))
    for name in ("episode", "preproduction-dir", "manifest", "harvest-status", "q1-index", "keyframe-dir",
                 "asset-library", "engine-root"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args(argv)
    manifest = read_json(args.manifest, {}) or {}
    preprod = Path(args.preproduction_dir)
    rows = plan(episode=args.episode, preprod=preprod, manifest=manifest, harvest=read_json(args.harvest_status, {}) or {},
                index=read_json(args.q1_index, {}) or {}, keyframe_dir=Path(args.keyframe_dir)) if enabled() else []
    if args.command == "plan" or not rows:
        print(json.dumps({"schema": SCHEMA, "status": "PLANNED", "rows": rows}, ensure_ascii=False))
        return 0
    from tools import hopsapi_image_client as client  # noqa: PLC0415
    out = run(rows, episode=args.episode, preprod=preprod, manifest=manifest,
              library=read_json(args.asset_library, {}) or {}, engine_root=Path(args.engine_root), client=client)
    print(json.dumps(out, ensure_ascii=False))
    return 3 if out["response_lost"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
