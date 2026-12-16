#!/usr/bin/env python3
"""Prebuilt background-music library (owner 2026-12-15: 「音乐都用……接到引擎就好」).

A cue takes a finished track from the library instead of a paid, sometimes failing, music task.  The repository holds
only the manifest (``configs/BGM_LIBRARY_V1.json``: labels, loop points, sha256, credits; no audio, no links).  The
audio lives outside the engine checkout, so no engine update can remove it:

    $NALU_BGM_LIBRARY_DIR  >  ~/nalu_assets/bgm_library  >  <RUNTIME_ROOT>/runtime/assets/bgm_library

``nalu_selective_bgm source-plan`` (S6) calls :func:`bind`: each cue gets a track by setting (:func:`library_family`)
and mood (:func:`pick`), and the file is copied, sha-checked, into the episode's work dir, so S7 no longer depends on
the library.  S7 ``qa`` renders the track to the cue's exact length (:func:`fit`): loops at the checked seam, the
track's own ending landing on the cue's end when the cue fades out, a plain trim when it stops on a story beat.

Nothing here blocks an episode: no library, a damaged file or any error leaves the cue on the generation route.
Switch: ``"project": {"bgm_library": "off"}`` in qingshan.json (or ``NALU_BGM_LIBRARY=off``) returns to generation.

    bgm_library.py status                 what is installed on this machine
    bgm_library.py verify [--dir D]       sha256 of every file against the manifest
    bgm_library.py install --from SRC     copy a library folder / .tar into place and verify it
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

SR = 48000
MANIFEST_PATH = Path(__file__).resolve().parents[1] / "configs" / "BGM_LIBRARY_V1.json"
DIR_ENV, SWITCH_ENV = "NALU_BGM_LIBRARY_DIR", "NALU_BGM_LIBRARY"
SWITCH_KEY = "bgm_library"
OFF = {"0", "off", "false", "no", "generate"}
SOURCE_RECORD = "LIBRARY_SOURCE.json"
SOURCE_SCHEMA = "nalu.bgm_library_source.v1"
#: what a loopable track offers the cue shaper: longer than any cue
HELD_SECONDS = 240.0
BED = "episode_bed"
CUE_SOURCE_LUFS = -14.0

#: families the generation palette does not know; a series is routed here by its setting (two different words, or one
#: that names the genre outright), only from the palette families in ROUTED_FROM
EXTRA_FAMILIES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "republic_era": (("民国", "旧上海", "上海滩", "republican-era china", "republic of china", "1920s shanghai",
                      "1930s shanghai", "old shanghai"),
                     ("军阀", "少帅", "大帅", "督军", "租界", "巡捕房", "百乐门", "歌舞厅", "洋行", "黄包车", "旗袍", "warlord",
                      "rickshaw", "cheongsam", "qipao")),
    "sci_fi": (("科幻", "星际", "赛博朋克", "sci-fi", "science fiction", "cyberpunk", "space opera", "ciencia ficción"),
               ("机甲", "末世", "末日", "外星", "飞船", "太空", "人工智能", "机器人", "虫族", "spaceship", "starship", "alien",
                "android", "dystopia", "post-apocalyptic", "robot", "mecha")),
    "campus_youth": (("校园剧", "校园恋爱", "青春校园", "campus romance", "high school drama", "school drama"),
                     ("校园", "高中", "校草", "校花", "同桌", "学霸", "教室", "高考", "班主任", "学长", "宿舍", "high school",
                      "campus", "classmate", "classroom", "dormitory", "freshman", "instituto", "universidad")),
    "family_life": (("家庭伦理", "家长里短", "婆媳", "family drama", "family sitcom", "domestic comedy"),
                    ("婆婆", "儿媳", "丈母娘", "岳母", "养老", "赡养", "二胎", "亲子", "邻里", "小姑子", "广场舞", "mother-in-law",
                     "daughter-in-law", "stay-at-home", "grandkids", "suegra")),
}
ROUTED_FROM = {"modern_urban", "western_en"}
#: where else to look for a mood, nearest first; a Chinese-period series never borrows piano / Western families
SISTERS = {
    "ancient_cn": ["fantasy_xianxia"], "fantasy_xianxia": ["ancient_cn"],
    "modern_urban": ["western_en", "family_life"], "western_en": ["modern_urban", "family_life"],
    "suspense_dark": ["western_en", "modern_urban"], "republic_era": ["modern_urban", "western_en"],
    "campus_youth": ["modern_urban", "family_life"], "family_life": ["modern_urban", "campus_youth"],
    "sci_fi": ["suspense_dark", "modern_urban"],
}
#: moods that can stand in for each other inside one family
NEIGHBOURS = {
    "tender": ["relief", "romance_tension"], "relief": ["tender"], "romance_tension": ["tender"],
    "heartbreak": ["grief_anger"], "grief_anger": ["heartbreak", "oppressive"], "tension": ["oppressive"],
    "oppressive": ["tension", "mystery"], "mystery": ["scheming", "oppressive"], "scheming": ["mystery"],
    "triumph": [], "comic_bounce": [], BED: [],
}
SISTER_FAMILY, NEIGHBOUR_MOOD = 1.4, 1.6
#: a track heard n episodes ago; two variants of a mood alternate, a single one gives way to a relative
RECENT = {1: 2.2, 2: 1.0, 3: 0.5}
#: an episode with a comic cue is a light story: its scheming is a caper, not a crime scene -- and the other way round
COMIC, DARK = "comic_bounce", {"mystery", "oppressive", "grief_anger"}


def _tone(track: dict[str, Any], mood: str, light: bool) -> float:
    top = next(iter(track["moods"]))
    if mood in (COMIC, BED):
        return 0.0
    if light:
        return -0.9 if COMIC in track["moods"] else 0.5 if top in DARK else 0.3
    return 0.4 if COMIC in track["moods"] else 0.0


# ------------------------------------------------------------------------------------------ manifest + files
def load_manifest(path: Path | None = None) -> dict[str, Any]:
    return json.loads(Path(path or MANIFEST_PATH).read_text(encoding="utf-8"))


def library_dir() -> Path:
    explicit = os.environ.get(DIR_ENV)
    if explicit:
        return Path(explicit).expanduser()
    home = Path.home() / "nalu_assets" / "bgm_library"
    if not home.is_dir():
        try:
            import nalu_paths as _np  # noqa: PLC0415
            runtime = Path(_np.RUNTIME_DIR) / "assets" / "bgm_library"
            if runtime.is_dir():
                return runtime
        except Exception:  # noqa: BLE001
            pass
    return home


def enabled(config: Any = None) -> bool:
    """False when the operator returned to generation (environment, else qingshan.json ``project.bgm_library``)."""
    value = os.environ.get(SWITCH_ENV)
    if value is None and isinstance(config, dict):
        project = config.get("project")
        value = project.get(SWITCH_KEY) if isinstance(project, dict) else None
    return value is None or str(value).strip().lower() not in OFF


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(root: Path | None = None, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    root, manifest = Path(root or library_dir()), manifest or load_manifest()
    missing, damaged = [], []
    for track in manifest["tracks"]:
        path = root / track["file"]
        if not path.is_file():
            missing.append(track["id"])
        elif sha256_file(path) != track["sha256"]:
            damaged.append(track["id"])
    total = len(manifest["tracks"])
    return {"status": "PASS" if not missing and not damaged else ("NOT_INSTALLED" if len(missing) == total else "PARTIAL"),
            "dir": str(root), "library": manifest.get("library_id"), "tracks": total,
            "installed": total - len(missing) - len(damaged), "missing": missing, "damaged": damaged}


def install(source: Path, root: Path | None = None) -> dict[str, Any]:
    """Copy the manifest's files from a prepared folder or a .tar of one, each verified before it replaces anything."""
    root, manifest = Path(root or library_dir()), load_manifest()
    with tempfile.TemporaryDirectory(prefix="bgm_library_") as tmp:
        src = Path(source).expanduser()
        if src.is_file():
            with tarfile.open(src) as tar:
                tar.extractall(tmp, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
            src = Path(tmp)
        need = sum(t["bytes"] for t in manifest["tracks"])
        root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(root).free < need * 2 + (1 << 30):
            return {"status": "NOT_ENOUGH_DISK", "dir": str(root), "needed_bytes": need}
        for track in manifest["tracks"]:
            origin, target = src / track["file"], root / track["file"]
            if target.is_file() and sha256_file(target) == track["sha256"]:
                continue
            if origin.is_file() and sha256_file(origin) == track["sha256"]:
                _copy(origin, target)
        if (src / "CREDITS.json").is_file():
            _copy(src / "CREDITS.json", root / "CREDITS.json")
    return verify(root, manifest)


def _copy(origin: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    shutil.copyfile(origin, part)
    os.replace(part, target)


# ------------------------------------------------------------------------------------------ setting + mood
def library_family(text: str, style_family: str) -> tuple[str, str]:
    """(library family, why) from the series' genre / period text: one of the four extra settings when the text names
    it, else the palette family the series is locked to.  Language plays no part."""
    text = str(text or "").lower()
    if style_family in ROUTED_FROM:
        for family, (names, words) in EXTRA_FAMILIES.items():
            named = next((w for w in names if w in text), None)
            if named:
                return family, f"SETTING:{named}"
            hits = [w for w in words if w in text]
            if len(hits) >= 2:
                return family, "SETTING:" + "+".join(hits[:2])
    return style_family, "STYLE_FAMILY"


def cue_mood(cue: dict[str, Any], map_mood: Any) -> str:
    """The library mood of a cue: its own, the one in a ``MOOD_*`` function, the bed for the line-default cue, else
    read from the words of an authored function and brief."""
    if cue.get("mood"):
        return str(cue["mood"])
    function = str(cue.get("narrative_function") or "")
    if str(cue.get("cue_id") or "") == "DEFAULT_EPISODE_ENDING" or function == "EPISODE_ENDING_CLIFFHANGER":
        return BED
    for text in (re.sub(r"^MOOD_", "", function), str(cue.get("brief") or "").split(";")[0]):
        mood, how = map_mood(text)
        if mood and how != "FALLBACK":
            return mood
    return BED


def pick(manifest: dict[str, Any], family: str, mood: str, *, used: set[str] = frozenset(),
         recent: dict[str, int] | None = None, series: str = "", light: bool = False, usable: Any = None) -> dict[str, Any] | None:
    """The best track for (family, mood) that this episode has not used; None when nothing fits or is installed.

    A track lists the moods it can play with a cost each (``moods``: what the collector labelled it and what the
    blind listening heard) and ``rank`` (quality, how it sits under a line, whether it sounds like its setting;
    0 = best).  ``recent``: track id -> how many episodes ago the series last used it.  ``usable(track)``: file present and intact
    (asked only of the candidates, best first)."""
    recent = recent or {}
    families = {family: 0.0, **{f: SISTER_FAMILY + 0.3 * i for i, f in enumerate(SISTERS.get(family, []))}}
    moods = {mood: 0.0, **{m: NEIGHBOUR_MOOD + 0.3 * i for i, m in enumerate(NEIGHBOURS.get(mood, []))}}
    rows = []
    for track in manifest["tracks"]:
        if track.get("dropped") or track["id"] in used or track["family"] not in families:
            continue
        fits = [moods[m] + c for m, c in track["moods"].items() if m in moods]
        if not fits:
            continue
        cost = families[track["family"]] + min(fits) + float(track["rank"]) + _tone(track, mood, light) + RECENT.get(recent.get(track["id"], 0), 0.0)
        # the series decides between equals, so two series do not march through the library in step
        tie = hashlib.sha256(f"{series}|{track['id']}".encode()).hexdigest()
        rows.append((round(cost, 3), tie, track))
    for cost, _, track in sorted(rows, key=lambda r: r[:2]):
        if usable is None or usable(track):
            return {**track, "pick_cost": cost}
    return None


def series_usage(work_root: Path, episode: str) -> dict[str, list[int]]:
    """track id -> episode numbers of this engine's other episodes whose source plan uses it."""
    out: dict[str, list[int]] = {}
    for plan in Path(work_root).glob("E*/preproduction/bgm/E*_BGM_SOURCE_PLAN.json"):
        name = plan.name.split("_")[0]
        number = re.sub(r"\D", "", name)
        if name == episode or not number:
            continue
        try:
            rows = json.loads(plan.read_text(encoding="utf-8")).get("generations") or []
        except (OSError, ValueError, AttributeError):
            continue
        for row in rows:
            track = (row.get("library") or {}).get("id") if isinstance(row, dict) else None
            if track:
                out.setdefault(track, []).append(int(number))
    return out


def bind(cues: list[dict[str, Any]], *, family: str, episode: str, work: Path, work_root: Path, series: str = "",
         previous: dict[str, dict[str, Any]] | None = None, manifest: dict[str, Any] | None = None,
         root: Path | None = None) -> dict[str, dict[str, Any]]:
    """cue_id -> library row for ``[{"cue_id", "mood", "seconds"}]``, each file copied into ``<work>/<source_key>/``.

    A cue keeps the track it already has (``previous``) while that copy is intact, so re-entering S6 never changes
    the music.  A cue without a usable track is simply absent from the result."""
    manifest, root = manifest or load_manifest(), Path(root or library_dir())
    tracks = {t["id"]: t for t in manifest["tracks"]}
    number = int(re.sub(r"\D", "", episode) or 0)
    usage = series_usage(work_root, episode)
    recent = {t: min(number - n for n in eps if n < number) for t, eps in usage.items() if any(n < number for n in eps)}
    out: dict[str, dict[str, Any]] = {}

    def row_for(cue: dict[str, Any], track: dict[str, Any], entry: int) -> dict[str, Any]:
        key = hashlib.sha256(f"library|{track['id']}|{cue['cue_id']}".encode()).hexdigest()[:16]
        return {"source_key": key, "id": track["id"], "sha256": track["sha256"], "mood": cue["mood"],
                "family": family, "entry": entry, "file": str(Path(work) / key / Path(track["file"]).name)}

    def place(row: dict[str, Any], track: dict[str, Any]) -> bool:
        target, origin = Path(row["file"]), root / track["file"]
        if target.is_file() and sha256_file(target) == track["sha256"]:
            return True
        if not origin.is_file() or sha256_file(origin) != track["sha256"]:
            return False
        _copy(origin, target)
        return True

    for cue in cues:
        old = (previous or {}).get(cue["cue_id"]) or {}
        track = tracks.get(str(old.get("id")))
        if track and not track.get("dropped") and old.get("mood") == cue["mood"] and old.get("family") == family:
            row = row_for(cue, track, int(old.get("entry") or 0))
            if place(row, track):
                out[cue["cue_id"]] = row
    intact: dict[str, bool] = {}

    def usable(track: dict[str, Any]) -> bool:
        if track["id"] not in intact:
            path = root / track["file"]
            intact[track["id"]] = path.is_file() and sha256_file(path) == track["sha256"]
        return intact[track["id"]]

    def choose(order: tuple[dict[str, Any], ...]) -> tuple[float, dict[str, dict[str, Any]]]:
        picks: dict[str, dict[str, Any]] = {}
        used, total = {r["id"] for r in out.values()}, 0.0
        for cue in order:
            track = pick(manifest, family, cue["mood"], used=used, recent=recent, series=series, usable=usable,
                         light=any(c["mood"] == COMIC for c in cues))
            seconds = float(cue.get("seconds") or 1.0)
            total += seconds * (track["pick_cost"] if track else 10.0)   # the long cues matter most
            if track:
                picks[cue["cue_id"]] = track
                used.add(track["id"])
        return total, picks
    open_cues = sorted((c for c in cues if c["cue_id"] not in out), key=lambda c: -float(c.get("seconds") or 0))
    # two cues may want the same track: the order of choosing that serves the whole episode best wins
    orders = itertools.permutations(open_cues) if len(open_cues) <= 4 else [tuple(open_cues)]
    _, picks = min((choose(order) for order in orders), key=lambda r: r[0])
    for cue in open_cues:
        track = picks.get(cue["cue_id"])
        if track is None:
            continue
        # a track that comes back later in the series enters at another phrase
        row = row_for(cue, track, len(usage.get(track["id"], [])))
        if place(row, track):
            out[cue["cue_id"]] = {**row, "pick_cost": track["pick_cost"], "track_mood": next(iter(track["moods"])),
                                  "track_family": track["family"]}
    for row in out.values():
        (Path(row["file"]).parent / SOURCE_RECORD).write_text(json.dumps(
            {"schema": SOURCE_SCHEMA, "episode": episode, "library": manifest.get("library_id"), **row,
             "credits": 0, "track": tracks[row["id"]]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def check(row: dict[str, Any], root: Path | None = None) -> list[str]:
    """Failures of a bound source; a damaged episode copy is first restored from the installed library."""
    path = Path(str(row.get("file") or ""))
    if path.is_file() and sha256_file(path) == row.get("sha256"):
        return []
    origin = next((Path(root or library_dir()) / t["file"] for t in load_manifest()["tracks"] if t["id"] == row.get("id")),
                  None)
    if origin is not None and origin.is_file() and sha256_file(origin) == row.get("sha256"):
        _copy(origin, path)
        return []
    return [f"LIBRARY_SOURCE_MISSING_OR_DAMAGED:{row.get('id')}"]


# ------------------------------------------------------------------------------------------ audio
def decode(path: Path | str) -> Any:
    """float32 (n, 2) at 48 kHz."""
    import numpy as np  # noqa: PLC0415
    run = subprocess.run([_ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "2", "-ar", str(SR),
                          "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(run.stdout, dtype="<f4").reshape(-1, 2).copy()


def _ffmpeg() -> str:
    try:
        import nalu_media_tools as _media  # noqa: PLC0415
        return str(_media.require_ffmpeg())
    except ImportError:  # the maintainer's prepare tool outside a runtime
        return "ffmpeg"


def _blend(a: Any, b: Any) -> Any:
    """Crossfade at constant loudness whatever the two sides have in common."""
    import numpy as np  # noqa: PLC0415
    t = np.linspace(0, np.pi / 2, len(a))[:, None]
    like = float(np.clip(np.sum(a * b) / (np.sqrt(np.sum(a * a) * np.sum(b * b)) + 1e-12), 0, 1))
    return (a * np.cos(t) + b * np.sin(t)) / np.sqrt(1 + 2 * like * np.cos(t) * np.sin(t))


def join(x: Any, loop_start: float, loop_end: float, xfade: float, repeats: int = 1) -> tuple[Any, int]:
    """``x`` with ``repeats`` extra passes of its loop, and the sample position of the first seam."""
    import numpy as np  # noqa: PLC0415
    n = int(xfade * SR) // 2 * 2
    s, e = int(round(loop_start * SR)) - n // 2, int(round(loop_end * SR)) - n // 2
    seam = _blend(x[e:e + n], x[s:s + n])
    parts = [x[:e]]
    for i in range(repeats):
        parts += [seam, x[s + n:e] if i < repeats - 1 else x[s + n:]]
    return np.concatenate(parts).astype(np.float32), e + n // 2


def fit(x: Any, track: dict[str, Any], seconds: float, *, closes: bool = False, entry: int = 0) -> Any:
    """Exactly ``seconds`` of the track.  ``closes``: the track's own ending lands on the last sample (the music
    enters later in the piece instead); otherwise it starts at phrase ``entry`` and is cut where the cue stops."""
    import math  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    need, loop = int(round(seconds * SR)), track["loop"]
    period = int(round((loop["loop_end_s"] - loop["loop_start_s"]) * SR))
    closes = closes and bool((track.get("ending") or {}).get("natural"))
    entries = [e for e in track.get("entries_s") or [0.0] if e < loop["loop_end_s"] - 1.0] or [0.0]
    start = 0 if closes else int(entries[entry % len(entries)] * SR)
    tail = 0 if closes else len(x) - int(loop["loop_end_s"] * SR)   # a cut cue never reaches the track's ending
    short = start + need - (len(x) - tail)
    repeats = max(0, math.ceil(short / period))
    if repeats:
        x, _ = join(x, loop["loop_start_s"], loop["loop_end_s"], loop["xfade_s"], repeats)
    if closes:
        start = max(0, len(x) - need)
        if start < 0.8 * SR:
            start = 0
    out = x[start:start + need]
    return np.pad(out, ((0, need - len(out)), (0, 0))).astype(np.float32)


def write_audio(path: Path, x: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([_ffmpeg(), "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-c:a",
                    "flac", "-sample_fmt", "s16", str(path)], input=x.astype("<f4").tobytes(), check=True,
                   capture_output=True)


def track_of(row: dict[str, Any]) -> dict[str, Any]:
    """The manifest entry a bound row was made from (recorded beside its file, so it survives a library update)."""
    record = json.loads((Path(row["file"]).parent / SOURCE_RECORD).read_text(encoding="utf-8"))
    return record["track"]


def render(row: dict[str, Any], seconds: float, *, closes: bool) -> Path:
    """The cue's source file, at the level of a generated track (about -14 LUFS, peaks under -1 dBTP): the mixer's
    volumes were tuned on those, and it never has to push a quiet track above unity."""
    out, track = Path(row["file"]).parent / "cue_fit.flac", track_of(row)
    gain_db = min(CUE_SOURCE_LUFS - float(track["loudness_lufs"]), -1.0 - float(track["true_peak_dbtp"]))
    audio = fit(decode(row["file"]), track, seconds, closes=closes, entry=int(row.get("entry") or 0))
    write_audio(out, audio * 10 ** (gain_db / 20))
    return out


# ------------------------------------------------------------------------------------------ credits
def credit_line(track: dict[str, Any]) -> str:
    title, author = track.get("title") or track["id"], track.get("author")
    return f"\"{title}\"" + (f" by {author}" if author else "") + f" ({track['license']})"


def episode_credits(episode: str, rows: list[dict[str, Any]], root: Path | None = None) -> dict[str, Any]:
    """The music record of one episode: every library track in the mix with its credit line, and ``short_line`` --
    only the tracks whose licence asks for attribution -- for a publish description."""
    try:
        links = json.loads((Path(root or library_dir()) / "CREDITS.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        links = {}
    tracks, seen = [], set()
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        track = track_of(row)
        tracks.append({"id": track["id"], "title": track.get("title"), "author": track.get("author"),
                       "license": track["license"], "attribution_required": bool(track.get("attribution_required")),
                       "content_id": bool(track.get("content_id")), "credit": credit_line(track),
                       "source": links.get(track["id"]), "cue_ids": [r["cue_id"] for r in rows if r["id"] == row["id"]]})
    named = [t["credit"] for t in tracks if t["attribution_required"]]
    return {"schema": "nalu.episode_music_credits.v1", "episode": episode, "tracks": tracks,
            "short_line": ("Music: " + "; ".join(named)) if named else ""}


def credits_text(record: dict[str, Any]) -> str:
    """Ready to paste: the attribution line first, then every track with its source."""
    lines = [record["short_line"], ""] if record["short_line"] else []
    for track in record["tracks"]:
        lines.append(track["credit"] + (f" — {track['source']}" if track.get("source") else ""))
        if track["license"].startswith("CC BY"):
            lines.append("  Edited for length and loudness.")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------ CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "verify"):
        sub.add_parser(name).add_argument("--dir", type=Path)
    ins = sub.add_parser("install")
    ins.add_argument("--from", dest="source", type=Path, required=True)
    ins.add_argument("--dir", type=Path)
    a = ap.parse_args(argv)
    out = install(a.source, a.dir) if a.cmd == "install" else verify(a.dir)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if a.cmd == "status" or out["status"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
