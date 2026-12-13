#!/usr/bin/env python3
"""identity_refresh.py -- owner-approved refresh of a LOCKED character image (IDENTITY_REFRESH_V1).

Why (焚骨宴 oily-face root cause, owner 2026-12-11): the locked identity images of 陈七 / 侯爷 / 刘嬷嬷 were rendered
with the old skin wording ("small highlights on the nose bridge and cheekbones") and came out shiny; H3 copies the
reference's finish into every unit.  A LOCKED identity is reused by every later episode
(``nalu_pipeline.locked_subjects``: status LOCKED + qa PASS + artifact sha still matching the file) and the S3 redo
path only serves subjects that are not locked yet, so there was no supported way to change the bytes of a locked
image short of hand-copying over a locked file (which breaks the sha binding) or recasting the character.

This tool is that path, and only for an explicit owner order:

* ``prompt``   the refresh prompt: Img2Img from the CURRENT locked image (same person, same composition, wardrobe,
               background) with only the skin finish / face light changed, in the engine's current skin wording
               (``render_style.LIVE_SKIN_FINISH_ZH`` + ``live_skin_positive``).
* ``generate`` one paid Img2Img (HopsAPI gpt-image-2) per call, ledgered in ``<out>/identity_refresh_ledger.jsonl``;
               the candidate lands in ``<out>`` -- nothing in the library changes.
* ``measure``  InsightFace (the engine's ``InsightFaceBackend``) best-face cosine of the candidate vs the old image,
               and over the character's past appearances (real tail frames + keyframes of earlier episodes in which
               the OLD image finds the character at >= ``APPEARANCE_MIN``): mean cosine new vs old.  Decision PASS
               when cosine(new, old) >= ``MIN_COSINE_VS_OLD`` and the appearance mean drops by at most
               ``MAX_APPEARANCE_DROP``.  Written to ``<candidate>.identity_refresh_measure.json`` (bound to both shas).
* ``adopt``    only with ``--owner-approval "<who / when / order>"`` and a PASS measurement of exactly these bytes:
               the candidate is copied under ``<plates>/../identity_refresh/`` (no harvest pattern matches there),
               the old file is backed up next to it and never overwritten, and every occurrence of the old path /
               sha in the character's series-library row (artifacts, lock.canonical_view_*, reference_sheets) and
               in the character registry is replaced; ``history`` gets an ``IDENTITY_REFRESH`` event and
               ``identity_refresh`` a record with old / new sha, the similarity and the approval.  The status / qa
               verdict stay as they are (the owner's order + the measurement are the evidence for the new bytes),
               so the next episode reuses the refreshed image through the normal lock (``locked_subjects``).

IDENTITY_MATTE_V1 (owner 2026-12-13): ``generate`` measures the candidate's skin sheen (identity_sheen.py) and
regenerates a glossy one once with a stronger matte correction (the less glossy candidate is returned);
``generate --from-headshot`` makes a NEW multi-view card from the locked full-body plate + a matte headshot (the S3
card prompt) when an Img2Img of the old card cannot move its small close-up's skin.

Never a gate, never automatic: the pipeline does not call it.
"""
from __future__ import annotations

import sys as _sys
import pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))
import nalu_paths as _np  # noqa: E402
for _entry in (str(_pathlib.Path(__file__).resolve().parents[4]), str(_np.ENGINE_ROOT)):
    for _path in (_entry, str(_pathlib.Path(_entry) / "tools")):
        if _path not in _sys.path:
            _sys.path.append(_path)

import argparse  # noqa: E402
import datetime  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any, Callable  # noqa: E402

import render_style as _render_style  # noqa: E402
import identity_sheen as _sheen  # noqa: E402  (IDENTITY_MATTE_V1: identity images are never oily, 2026-12-13)

SCHEMA = "nalu.identity_refresh.v1"
POLICY_ID = "IDENTITY_REFRESH_V1"
SHEET_VIEW = "MULTIVIEW_REFERENCE_SHEET"
IDENTITY_VIEWS = ("FRONT_NEUTRAL_HEADSHOT", "THREE_QUARTER_BUST", "FULL_BODY_STANDING")
VIEWS = IDENTITY_VIEWS + (SHEET_VIEW,)
MIN_COSINE_VS_OLD = 0.70
MAX_APPEARANCE_DROP = 0.05
APPEARANCE_MIN = 0.40
MAX_APPEARANCES = 80
REFRESH_DIR = "identity_refresh"
LEDGER = "identity_refresh_ledger.jsonl"


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, data: Any) -> None:
    tmp = Path(path).with_name(Path(path).name + ".identity_refresh.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def default_library() -> Path:
    return Path(_np.RUNTIME_ROOT) / "runtime" / "asset_library.json"


def default_registry() -> Path:
    return Path(_np.RUNTIME_ROOT) / "runtime" / "nalu_character_asset_registry.json"


def default_frames_root() -> Path:
    return Path(_np.ENGINE_ROOT) / "workflow" / "nalu"


# ------------------------------------------------------------------------------------------------ library
def character_row(library: dict[str, Any], character_id: str) -> dict[str, Any]:
    row = (((library or {}).get("assets") or {}).get("characters") or {}).get(character_id)
    if not isinstance(row, dict):
        raise SystemExit(f"IDENTITY_REFRESH_NO_LIBRARY_ROW:{character_id}")
    if row.get("status") != "LOCKED" or (row.get("qa") or {}).get("status") != "PASS":
        raise SystemExit(f"IDENTITY_REFRESH_NOT_LOCKED:{character_id}:{row.get('status')}")
    return row


def current_image(row: dict[str, Any], view: str) -> dict[str, Any]:
    """{path, sha256, kind} of the image a refresh replaces; the sha must still match the file."""
    if view == SHEET_VIEW:
        entry = ((row.get("reference_sheets") or {}).get("DEFAULT") or {})
        path, sha, kind = entry.get("path"), entry.get("sha256"), "reference_sheet"
    elif view in IDENTITY_VIEWS:
        entry = next((a for a in row.get("artifacts") or [] if isinstance(a, dict)
                      and (a.get("role") or a.get("view")) == view), {})
        path, sha, kind = entry.get("path"), entry.get("sha256"), "artifact"
    else:
        raise SystemExit(f"IDENTITY_REFRESH_UNKNOWN_VIEW:{view}")
    if not path or not Path(path).is_file():
        raise SystemExit(f"IDENTITY_REFRESH_NO_CURRENT_IMAGE:{view}")
    if sha256_file(Path(path)) != sha:
        raise SystemExit(f"IDENTITY_REFRESH_CURRENT_IMAGE_SHA_MISMATCH:{path}")
    return {"path": str(path), "sha256": str(sha), "kind": kind, "view": view}


# ------------------------------------------------------------------------------------------------ prompt
def refresh_prompt(row: dict[str, Any], view: str) -> str:
    """Img2Img from the current locked image: same person and picture, only the skin finish / face light change."""
    if _render_style.normalise((row.get("specification") or {}).get(_render_style.FIELD)) == _render_style.ANIME:
        raise SystemExit("IDENTITY_REFRESH_ANIME_NOT_SUPPORTED: skin finish is a live-action refresh")
    layout = ("同一张多视图转面设定图：四个视图（正面脸部特写、全身正面、全身侧面、全身背面）的排版、位置、大小、朝向、姿势、"
              "服装、发型与配饰全部保持不变；" if view == SHEET_VIEW else
              "同一构图、同一取景、同一姿势与朝向、同一服装、发型、配饰与背景、同一画幅；")
    return "\n\n".join([
        "【参考图·最高优先级】参考图是这个人物已锁定的身份图。输出是这张图本身的重制，必须是同一个人、同一张脸："
        "脸型骨骼、眉骨、眼距与眼型、鼻梁鼻翼、嘴唇、下颌线、耳形、肤色、年龄、皱纹与痣疤全部与参考图一致，"
        "人脸识别应判定为同一人；不换脸、不美化、不年轻化、不改五官比例。",
        layout,
        "只改变一件事：皮肤表面质感与脸部受光。去掉脸上所有油光、反光与亮斑，改为自然哑光真实皮肤。",
        _render_style.LIVE_SKIN_FINISH_ZH,
        _render_style.live_skin_positive("FACE_CLOSE_UP" if view != "FULL_BODY_STANDING" else "FULL_BODY", "zh"),
        _sheen.MATTE_KEY_LIGHT_ZH,
        "禁止：文字、标签、水印、编号；新增人物或道具；改变服装、发型与背景。",
    ]) + "\n"


def sheet_from_headshot_prompt(row: dict[str, Any]) -> str:
    """Option C (焚骨宴 主母, owner 2026-12-13): a NEW multi-view card from the engine's S3 card prompt
    (``character_reference_sheet.sheet_prompt``), references = the locked full-body plate + a matte headshot.  Used
    when an Img2Img of the old card cannot move the small close-up's skin (the card is only as matte as its face)."""
    import character_reference_sheet as _crs  # noqa: PLC0415
    spec = row.get("specification") or {}
    if _render_style.normalise(spec.get(_render_style.FIELD)) == _render_style.ANIME:
        raise SystemExit("IDENTITY_REFRESH_ANIME_NOT_SUPPORTED: skin finish is a live-action refresh")
    entity = {"character_id": row.get("asset_id"), "canonical_name": spec.get("canonical_name") or row.get("label"),
              "appearance_ch1": spec.get("appearance_ch1") or spec.get("appearance") or ""}
    return _crs.sheet_prompt(entity, render_style=spec.get(_render_style.FIELD))


# ------------------------------------------------------------------------------------------------ generate
def _ledger(out_dir: Path, row: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / LEDGER).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": now(), **row}, ensure_ascii=False) + "\n")


def spent(out_dir: Path) -> float:
    total = 0.0
    path = out_dir / LEDGER
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("event") == "settled":
                total += float(row.get("cost") or 0)
    return total


def _land(client: Any, *, prompt: str, references: list[str], key: str, out_dir: Path, character_id: str,
          view: str, current: dict[str, Any], poll_s: float) -> dict[str, Any]:
    """One paid Img2Img task, ledgered; the downloaded candidate (library untouched)."""
    estimate = float(client.estimated_task_credits(references=len(references)))
    prepared = client.prepare_request(prompt=prompt, reference_paths=references, aspect_ratio="9:16", task_key=key)
    _ledger(out_dir, {"event": "intent", "character_id": character_id, "view": view, "old": current,
                      "references": references, "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                      "estimated_credits": estimate, "provider_task": prepared["payload"]["task"]})
    os.environ["QINGSHAN_DURABLE_SUBMITTER_CONTEXT"] = "1"  # this ledger is the transaction (owner-ordered refresh)
    try:
        created = client.create_image_task(prepared["payload"])
    finally:
        os.environ.pop("QINGSHAN_DURABLE_SUBMITTER_CONTEXT", None)
    task_id = str(created.get("task_id") or created.get("id") or "")
    _ledger(out_dir, {"event": "created", "character_id": character_id, "view": view, "task_id": task_id})
    while True:
        status = client.query_task(task_id)
        state = str(status.get("remote_status") or status.get("status") or "")
        if state in ("completed", "failed", "cancelled"):
            break
        time.sleep(poll_s)
    _ledger(out_dir, {"event": "settled", "character_id": character_id, "view": view, "task_id": task_id,
                      "status": state, "cost": status.get("cost"), "error": status.get("error")})
    if state != "completed":
        raise SystemExit(f"IDENTITY_REFRESH_TASK_{state.upper()}:{task_id}")
    candidate = out_dir / f"{character_id}__{view}__refresh_{task_id}.png"
    client.download_image((status.get("urls") or [None])[0], candidate)
    client.normalise_to_aspect(candidate, "9:16")
    sheen = _sheen.measure_file(candidate)
    result = {"candidate": str(candidate), "sha256": sha256_file(candidate), "task_id": task_id,
              "cost": status.get("cost"), "old": current, "references": references,
              "sheen": sheen, **_sheen.verdict(sheen)}
    _ledger(out_dir, {"event": "landed", **result})
    return result


def generate(character_id: str, view: str, *, out_dir: Path, library_path: Path, cap: float,
             client: Any = None, poll_s: float = 10.0, from_headshot: Path | None = None,
             matte_retry: bool = True) -> dict[str, Any]:
    """One paid Img2Img from the current locked image (or, ``from_headshot`` with the multi-view card: a new card
    from the full-body plate + that matte headshot); the candidate lands in ``out_dir`` (library untouched).

    IDENTITY_MATTE_V1: the candidate's skin sheen is measured (free); a glossy one is regenerated ONCE with the
    stronger matte correction when the cap allows, and ``candidate`` is the less glossy of the two (both recorded in
    ``attempts``).  Never a gate."""
    library = read_json(library_path, {}) or {}
    row = character_row(library, character_id)
    current = current_image(row, view)
    if from_headshot is not None:
        if view != SHEET_VIEW:
            raise SystemExit("IDENTITY_REFRESH_FROM_HEADSHOT_ONLY_FOR_THE_MULTIVIEW_CARD")
        if not Path(from_headshot).is_file():
            raise SystemExit(f"IDENTITY_REFRESH_NO_HEADSHOT:{from_headshot}")
        prompt = sheet_from_headshot_prompt(row)
        references = [current_image(row, "FULL_BODY_STANDING")["path"], str(from_headshot)]
    else:
        prompt = refresh_prompt(row, view)
        references = [current["path"]]
    if client is None:
        try:
            from tools import hopsapi_image_client as client  # type: ignore  # noqa: PLC0415
        except ImportError:
            import hopsapi_image_client as client  # type: ignore  # noqa: PLC0415
    estimate = float(client.estimated_task_credits(references=len(references)))
    if spent(out_dir) + estimate > cap:
        raise SystemExit(f"IDENTITY_REFRESH_BUDGET_CAP:{spent(out_dir):.2f}+{estimate:.2f}>{cap:.2f}")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{character_id}__{view}.refresh_prompt.txt").write_text(prompt, encoding="utf-8")
    key = f"refresh-{character_id}-{view}" + ("-fromhead" if from_headshot is not None else "")
    first = _land(client, prompt=prompt, references=references, key=key, out_dir=out_dir,
                  character_id=character_id, view=view, current=current, poll_s=poll_s)
    attempts = [first]
    if first["glossy"] and matte_retry:
        if spent(out_dir) + estimate > cap:
            _ledger(out_dir, {"event": "matte_retry_skipped", "reason": "BUDGET_CAP", "character_id": character_id,
                              "view": view})
        else:
            retry_prompt = prompt.rstrip() + "\n\n" + _sheen.matte_correction_zh(first["sheen"]) + "\n"
            (out_dir / f"{character_id}__{view}.refresh_prompt_matte.txt").write_text(retry_prompt, encoding="utf-8")
            attempts.append(_land(client, prompt=retry_prompt, references=references, key=key + "-matte",
                                  out_dir=out_dir, character_id=character_id, view=view, current=current,
                                  poll_s=poll_s))
    best = min(attempts, key=lambda a: a["severity"])
    if best["glossy"]:
        _ledger(out_dir, {"event": "finding", "finding": "STILL_GLOSSY_KEPT_LESS_GLOSSY", "character_id": character_id,
                          "view": view, "candidate": best["candidate"], "severity": best["severity"]})
    return {**best, "attempts": [{k: a[k] for k in ("candidate", "task_id", "cost", "severity", "glossy")}
                                 for a in attempts]}


# ------------------------------------------------------------------------------------------------ measure
def appearance_frames(root: Path, *, exclude_episodes: set[str] | None = None) -> list[Path]:
    """Real tail frames and keyframes of every episode under ``root`` (``<EP>/preproduction/...``)."""
    out: list[Path] = []
    if not Path(root).is_dir():
        return out
    for episode in sorted(p for p in Path(root).iterdir() if p.is_dir() and re.fullmatch(r"E\d+", p.name)):
        if exclude_episodes and episode.name in exclude_episodes:
            continue
        for sub in ("real_final_frames", "keyframes"):
            folder = episode / "preproduction" / sub
            if folder.is_dir():
                out.extend(sorted(p for p in folder.glob("*.png") if ".raw." not in p.name
                                  and not p.name.startswith(".")))
    return out


class FaceIndex:
    """Face embeddings per image, cached by sha (``<cache>.json``); backend = the engine's InsightFaceBackend."""

    def __init__(self, backend: Any, cache: Path | None = None) -> None:
        self.backend, self.cache_path = backend, cache
        self.cache: dict[str, list[list[float]]] = (read_json(cache, {}) or {}) if cache else {}

    def faces(self, path: Path) -> list[list[float]]:
        key = sha256_file(path)
        if key not in self.cache:
            try:
                self.cache[key] = [list(map(float, v)) for v in self.backend.embed_all(Path(path))]
            except Exception:  # noqa: BLE001 - an image without a detectable face has no embedding
                self.cache[key] = []
        return self.cache[key]

    def save(self) -> None:
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self.cache), encoding="utf-8")


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def best_cosine(a: list[list[float]], b: list[list[float]]) -> float:
    return max((_cos(x, y) for x in a for y in b), default=0.0)


def measure(old: Path, new: Path, frames: list[Path], index: FaceIndex) -> dict[str, Any]:
    """Cosine new vs old + mean cosine over the past appearances the OLD image finds; decision PASS / DRIFT."""
    old_faces, new_faces = index.faces(old), index.faces(new)
    vs_old = round(best_cosine(new_faces, old_faces), 4)
    rows = []
    for frame in frames:
        faces = index.faces(frame)
        if not faces:
            continue
        c_old = best_cosine(old_faces, faces)
        if c_old >= APPEARANCE_MIN:
            rows.append({"frame": str(frame), "old": round(c_old, 4), "new": round(best_cosine(new_faces, faces), 4)})
    rows.sort(key=lambda r: -r["old"])
    rows = rows[:MAX_APPEARANCES]
    mean_old = round(sum(r["old"] for r in rows) / len(rows), 4) if rows else None
    mean_new = round(sum(r["new"] for r in rows) / len(rows), 4) if rows else None
    reasons = []
    if not old_faces or not new_faces:
        reasons.append("NO_FACE")
    if vs_old < MIN_COSINE_VS_OLD:
        reasons.append("DRIFT_VS_OLD")
    if mean_old is not None and mean_new is not None and mean_new < mean_old - MAX_APPEARANCE_DROP:
        reasons.append("DRIFT_VS_APPEARANCES")
    return {"schema": SCHEMA, "policy": POLICY_ID, "method": "INSIGHTFACE_BEST_FACE_COSINE",
            "old": str(old), "old_sha256": sha256_file(old), "new": str(new), "new_sha256": sha256_file(new),
            "cosine_vs_old": vs_old, "appearances": len(rows), "appearance_mean_old": mean_old,
            "appearance_mean_new": mean_new, "appearance_rows": rows,
            "thresholds": {"min_cosine_vs_old": MIN_COSINE_VS_OLD, "max_appearance_drop": MAX_APPEARANCE_DROP,
                           "appearance_min": APPEARANCE_MIN},
            "decision": "DRIFT" if reasons else "PASS", "reasons": reasons, "measured_at": now()}


def measurement_path(candidate: Path) -> Path:
    return Path(candidate).with_name(Path(candidate).name + ".identity_refresh_measure.json")


# ------------------------------------------------------------------------------------------------ adopt
def _replace_deep(value: Any, mapping: dict[str, str]) -> tuple[Any, int]:
    """Exact-string replacement of values AND dict keys; returns (new value, replacements)."""
    if isinstance(value, str):
        return (mapping[value], 1) if value in mapping else (value, 0)
    if isinstance(value, list):
        out, n = [], 0
        for item in value:
            new, k = _replace_deep(item, mapping)
            out.append(new)
            n += k
        return out, n
    if isinstance(value, dict):
        out_d, n = {}, 0
        for key, item in value.items():
            new_key = mapping.get(key, key)
            n += int(new_key != key)
            new, k = _replace_deep(item, mapping)
            out_d[new_key] = new
            n += k
        return out_d, n
    return value, 0


def adopt(character_id: str, view: str, candidate: Path, *, approval: str, library_path: Path,
          registry_path: Path | None) -> dict[str, Any]:
    """Replace the locked image by ``candidate`` (PASS measurement of exactly these bytes required)."""
    if not str(approval or "").strip():
        raise SystemExit("IDENTITY_REFRESH_NEEDS_OWNER_APPROVAL")
    library = read_json(library_path, {}) or {}
    row = character_row(library, character_id)
    current = current_image(row, view)
    m = read_json(measurement_path(candidate), {}) or {}
    new_sha = sha256_file(candidate)
    if m.get("decision") != "PASS" or m.get("new_sha256") != new_sha or m.get("old_sha256") != current["sha256"]:
        raise SystemExit(f"IDENTITY_REFRESH_NO_PASS_MEASUREMENT_FOR_THESE_BYTES:{m.get('decision')}")
    old_path = Path(current["path"])
    folder = old_path.parent.parent / REFRESH_DIR
    (folder / "backup").mkdir(parents=True, exist_ok=True)
    backup = folder / "backup" / old_path.name
    if not backup.is_file():
        shutil.copy2(old_path, backup)
    new_path = folder / f"{old_path.stem}__refresh_{new_sha[:12]}.png"
    shutil.copy2(candidate, new_path)
    if sha256_file(new_path) != new_sha:
        raise SystemExit("IDENTITY_REFRESH_COPY_SHA_MISMATCH")
    mapping = {str(old_path): str(new_path), current["sha256"]: new_sha}
    shutil.copy2(library_path, library_path.with_name(library_path.name + f".bak-identity-refresh-{int(time.time())}"))
    new_row, count = _replace_deep(row, mapping)
    record = {"event": "IDENTITY_REFRESH", "policy": POLICY_ID, "at": now(), "by": "identity_refresh.v1",
              "view": view, "kind": current["kind"], "old_path": str(old_path), "old_sha256": current["sha256"],
              "backup_path": str(backup), "new_path": str(new_path), "new_sha256": new_sha,
              "similarity": {k: m.get(k) for k in ("method", "cosine_vs_old", "appearances",
                                                     "appearance_mean_old", "appearance_mean_new")},
              "measurement_file": str(measurement_path(candidate)), "owner_approval": approval,
              "skin_wording": _render_style.MATTE_SKIN_VERSION, "replacements": count,
              "sheen": {**_sheen.measure_file(new_path), "policy": _sheen.POLICY_ID},
              "status_kept": new_row.get("status"), "qa_status_kept": (new_row.get("qa") or {}).get("status")}
    new_row.setdefault("history", []).append({k: record[k] for k in ("event", "at", "by", "view", "old_sha256",
                                                                      "new_sha256")})
    new_row.setdefault("identity_refresh", []).append(record)
    new_row["updated_at"] = record["at"]
    library["assets"]["characters"][character_id] = new_row
    write_json(library_path, library)
    registry_changes = 0
    if registry_path is not None and Path(registry_path).is_file():
        registry = read_json(registry_path, {}) or {}
        new_registry, registry_changes = _replace_deep(registry, mapping)
        if registry_changes:
            shutil.copy2(registry_path, Path(str(registry_path) + f".bak-identity-refresh-{int(time.time())}"))
            write_json(Path(registry_path), new_registry)
    return {**record, "registry_replacements": registry_changes}


# ------------------------------------------------------------------------------------------------ CLI
def _backend() -> Any:
    try:
        from tools.character_identity_admission_gate import InsightFaceBackend  # noqa: PLC0415
    except ImportError:
        _sys.path.insert(0, str(Path(_np.ENGINE_ROOT)))
        from tools.character_identity_admission_gate import InsightFaceBackend  # noqa: PLC0415
    return InsightFaceBackend("buffalo_l")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--library", type=Path, default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prompt", "generate", "measure", "adopt"):
        p = sub.add_parser(name)
        p.add_argument("--character", required=True)
        p.add_argument("--view", required=True, choices=VIEWS)
        if name == "generate":
            p.add_argument("--out", type=Path, required=True)
            p.add_argument("--cap", type=float, required=True, help="credit cap for this out dir's ledger")
            p.add_argument("--from-headshot", type=Path, default=None,
                           help="multi-view card only: a new card from the full-body plate + this matte headshot")
            p.add_argument("--no-matte-retry", action="store_true",
                           help="do not regenerate a glossy candidate once")
        if name in ("measure", "adopt"):
            p.add_argument("--candidate", type=Path, required=True)
        if name == "measure":
            p.add_argument("--frames-root", type=Path, default=None)
            p.add_argument("--cache", type=Path, default=None)
        if name == "adopt":
            p.add_argument("--owner-approval", required=True)
            p.add_argument("--registry", type=Path, default=None)
    args = ap.parse_args(argv)
    library_path = args.library or default_library()
    if args.cmd == "prompt":
        print(refresh_prompt(character_row(read_json(library_path, {}) or {}, args.character), args.view), end="")
        return 0
    if args.cmd == "generate":
        result = generate(args.character, args.view, out_dir=args.out, library_path=library_path, cap=args.cap,
                          from_headshot=args.from_headshot, matte_retry=not args.no_matte_retry)
    elif args.cmd == "measure":
        row = character_row(read_json(library_path, {}) or {}, args.character)
        old = Path(current_image(row, args.view)["path"])
        index = FaceIndex(_backend(), args.cache)
        result = measure(old, args.candidate, appearance_frames(args.frames_root or default_frames_root()), index)
        index.save()
        write_json(measurement_path(args.candidate), result)
        result = {k: v for k, v in result.items() if k != "appearance_rows"}
    else:
        result = adopt(args.character, args.view, args.candidate, approval=args.owner_approval,
                       library_path=library_path, registry_path=args.registry or default_registry())
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
