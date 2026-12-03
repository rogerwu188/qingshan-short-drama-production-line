#!/usr/bin/env python3
"""Post-generation lens-gaze check on a rendered clip (owner review of the E20 v2 demo, 2026-11-30).

H3 turns the SPEAKING face to the lens mid-clip even when the start frame has it in profile toward the listener (v2
S04-04: Ashi seated, Chenqi standing behind / right of her, Ashi delivered her line straight into the camera).  A start
frame cannot prevent it, so every rendered clip is measured: while a line is spoken, the speaker's face (identified
against the cast face references with InsightFace embeddings) is checked for head yaw / pitch; the clip is flagged when
the speaker faces the lens (|yaw| < LENS_YAW_DEG and |pitch| < LENS_PITCH_DEG) for MIN_RUN_S or longer.

Two judges: (1) InsightFace head yaw of the speaker's face (default, local, free).  (2) ``check_clip_vlm``: the
speech frames at 4 fps, each labelled with its time, one question per frame (is <speaker> looking into the lens?).
Lab finding 2026-11-30 on the eight v2 E20 units: the yaw judge flagged S04-03 (Chenqi speaking toward Ashi, who sits
in the near foreground on the lens axis, 2.25 s under 12 deg); the VLM judge flagged nothing and cost 7 credits for
eight clips at full media resolution -- so it is not wired by default.  Neither flags the owner's v2 S04-04 complaint
(Ashi in three-quarter toward the lens with Chenqi BEHIND her: her eyes go to frame right, not to the lens), which is a
staging problem (listener behind the speaker) prevented in the prompt, not measurable as a lens look.

Exempt: spans given as ``exempt`` (a mirror POV, a scripted camera look).  Advisory only (S6 reroll / final review
evidence), never a new gate.

usage: clip_lens_gaze.py <clip> --faces CHAR=face.png ... --speech START:END:CHAR ... [--exempt START:END ...]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

LENS_YAW_DEG = 12.0
LENS_PITCH_DEG = 20.0
MIN_RUN_S = 0.5
SAMPLE_FPS = 8.0
MIN_FACE_WIDTH = 0.06
MATCH_MIN = 0.30          # cosine similarity to accept a face as a cast member
_APP = None


def _app():
    global _APP
    if _APP is None:
        from insightface.app import FaceAnalysis  # noqa: PLC0415
        app = FaceAnalysis(name="buffalo_l", allowed_modules=["detection", "landmark_3d_68", "recognition"],
                           providers=["CPUExecutionProvider"])
        app.prepare(ctx_id=-1, det_size=(640, 640))
        _APP = app
    return _APP


def _unit(v):
    import numpy as np  # noqa: PLC0415
    v = np.asarray(v, dtype="float32")
    return v / (float(np.linalg.norm(v)) or 1.0)


def reference_embeddings(faces: dict[str, str]) -> dict[str, Any]:
    import cv2  # noqa: PLC0415
    out = {}
    for cid, path in faces.items():
        img = cv2.imread(str(path))
        found = _app().get(img) if img is not None else []
        if found:
            best = max(found, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            out[cid] = _unit(best.normed_embedding)
    return out


def frame_faces(img, refs: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for face in _app().get(img):
        pose = getattr(face, "pose", None)
        if pose is None:
            continue
        pitch, yaw, _roll = (float(v) for v in pose)
        emb = _unit(face.normed_embedding)
        sims = {cid: float(emb @ ref) for cid, ref in refs.items()}
        who = max(sims, key=sims.get) if sims else None
        rows.append({"who": who if who and sims[who] >= MATCH_MIN else None,
                     "sim": round(sims.get(who, 0.0), 2) if who else 0.0, "yaw": round(yaw, 1),
                     "pitch": round(pitch, 1), "width": round(float(face.bbox[2] - face.bbox[0]) / img.shape[1], 3)})
    return rows


def facing_lens(face: dict[str, Any]) -> bool:
    return abs(face["yaw"]) < LENS_YAW_DEG and abs(face["pitch"]) < LENS_PITCH_DEG and face["width"] >= MIN_FACE_WIDTH


def check_clip(clip: str | Path, *, faces: dict[str, str], speech: list[tuple[float, float, str]],
               exempt: list[tuple[float, float]] | None = None, sample_fps: float = SAMPLE_FPS) -> dict[str, Any]:
    """{runs: [{speaker, start, end, seconds}], flagged, speech_frames, speaker_found_frames, samples}."""
    import cv2  # noqa: PLC0415
    refs = reference_embeddings(faces)
    cap = cv2.VideoCapture(str(clip))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    step = 1.0 / sample_fps
    exempt = exempt or []
    samples, t = [], 0.0
    while t * fps < n:
        who = next((c for a, b, c in speech if a <= t <= b), None)
        if who and not any(a <= t <= b for a, b in exempt):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
            ok, img = cap.read()
            if not ok:
                break
            found = frame_faces(img, refs)
            mine = [f for f in found if f["who"] == who]
            samples.append({"t": round(t, 3), "speaker": who, "speaker_seen": bool(mine),
                            "lens": any(facing_lens(f) for f in mine),
                            "speaker_yaw": mine[0]["yaw"] if mine else None})
        t += step
    return {**_runs(samples, step), "judge": "insightface_yaw", "samples": samples}


VLM_SAMPLE_FPS = 4.0
VLM_PROMPT = ("These are frames of one vertical video clip, in time order, each preceded by its time.  In each frame, "
              "find {who}.  Answer for every frame: is that person's face turned to the camera AND are the eyes looking "
              "into the camera lens (at the viewer)?  A face in three-quarter or profile looking at another person or "
              "an object is NOT looking at the lens.  Use null when that person is not visible.  Answer ONLY JSON: "
              "{{\"frames\":[{{\"t\":0.0,\"lens\":false}}]}}")


def check_clip_vlm(clip: str | Path, *, speech: list[tuple[float, float, str]], who_text: dict[str, str],
                   call, exempt: list[tuple[float, float]] | None = None,
                   sample_fps: float = VLM_SAMPLE_FPS) -> dict[str, Any]:
    """VLM judge.  ``call(parts) -> {status, text, credits}`` (storyboard_review.call_vlm shape); one call per line."""
    import cv2  # noqa: PLC0415
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import storyboard_review as sbr  # noqa: PLC0415
    exempt = exempt or []
    cap = cv2.VideoCapture(str(clip))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    # a landscape clip (16:9 episode, 2026-12-02) is described as horizontal; portrait wording is unchanged
    wide = (cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0) > (cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    prompt = VLM_PROMPT.replace("one vertical video clip", "one horizontal video clip") if wide else VLM_PROMPT
    step = 1.0 / sample_fps
    samples, credits = [], 0.0
    for a, b, who in speech:
        parts = [{"text": prompt.format(who=who_text.get(who, who))}]
        times, t = [], a
        while t <= b:
            if not any(x <= t <= y for x, y in exempt):
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
                ok, img = cap.read()
                if ok:
                    ok2, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
                    parts += [{"text": f"t={t:.2f}"}, sbr.image_part(buf.tobytes())]
                    times.append(round(t, 2))
            t += step
        if not times:
            continue
        ans = call(parts)
        credits += float(ans.get("credits") or 0.0)
        rows = (sbr.parse_json(ans.get("text") or "").get("frames") or []) if ans.get("status") == "OK" else []
        got = {round(float(r.get("t", -1)), 2): r.get("lens") for r in rows if isinstance(r, dict)}
        for i, tt in enumerate(times):
            lens = got.get(tt, rows[i].get("lens") if i < len(rows) and isinstance(rows[i], dict) else None)
            samples.append({"t": tt, "speaker": who, "speaker_seen": lens is not None, "lens": lens is True})
    return {**_runs(samples, step), "credits": round(credits, 3), "judge": "vlm", "samples": samples}


def _runs(samples: list[dict[str, Any]], step: float) -> dict[str, Any]:
    runs, cur = [], None
    for s in samples:
        if s["lens"] and cur and cur["speaker"] == s["speaker"] and s["t"] - cur["end"] <= step * 1.5:
            cur["end"] = s["t"]
        elif s["lens"]:
            cur = {"speaker": s["speaker"], "start": s["t"], "end": s["t"]}
            runs.append(cur)
        else:
            cur = None
    for r in runs:
        r["seconds"] = round(r["end"] - r["start"] + step, 2)
    return {"flagged": [r for r in runs if r["seconds"] >= MIN_RUN_S], "runs": runs, "speech_frames": len(samples),
            "speaker_found_frames": sum(s["speaker_seen"] for s in samples),
            "lens_frames": sum(s["lens"] for s in samples)}


def _span(text: str) -> tuple[float, float, str]:
    a, b, *rest = text.split(":")
    return float(a), float(b), (rest[0] if rest else "")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("clip")
    ap.add_argument("--faces", nargs="+", required=True, help="CHAR=path")
    ap.add_argument("--speech", nargs="+", required=True, help="START:END:CHAR")
    ap.add_argument("--exempt", nargs="*", default=[], help="START:END")
    args = ap.parse_args(argv)
    faces = dict(x.split("=", 1) for x in args.faces)
    res = check_clip(args.clip, faces=faces, speech=[_span(s) for s in args.speech],
                     exempt=[_span(s)[:2] for s in args.exempt])
    res.pop("samples")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 1 if res["flagged"] else 0


if __name__ == "__main__":
    sys.exit(main())
