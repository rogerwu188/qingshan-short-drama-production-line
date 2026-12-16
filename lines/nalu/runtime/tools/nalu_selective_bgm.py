#!/usr/bin/env python3
"""nalu_selective_bgm — selective narrative BGM for the nalu line (Roger 2026-09-14: 启用选择性配乐，
BGM 通过 giggle 接口生成；E02 不加).

The writer/director declares music in the generation contract (engine rule K016 / audio_profile_binding):

    "audio_contract": {"bgm": {"mode": "SELECTIVE", "cues": [
        {"cue_id": "FLASHBACK", "scenes": ["E03-S04"],          # or "shots": ["E03-S04-02", ...]
         "narrative_function": "FLASHBACK_DREAD",                  # required by the engine gate
         "brief": "low sustained strings and a distant bowed metal drone, ...",   # exact Giggle music prompt
         "volume": 0.14, "dialogue_duck_db": -8.0}]}}

Sub-commands (all offline except `generate --paid`):

  source-plan
            contract only -> preproduction/bgm/<EP>_BGM_SOURCE_PLAN.json.  This is deliberately
            independent of the S7 release timeline so every provider POST can happen in paid S6.
  generate  Use the portable StoryClaw audio provider (``tools/storyclaw_audio_provider.py``).
            Each source has an absolute durable transaction path; ``--paid`` is the only route
            that may POST, and the caller must also supply the paid-authority environment.
  verify    Require every source-plan transaction to be completed, prompt-bound, and backed by
            on-disk candidates whose SHA-256 still matches.  Never contacts the provider.
  plan      source plan + release timeline + grouping + unit ASR -> assembly/<EP>_BGM_PLAN.json
            (cue windows on the release timeline, dialogue windows for ducking, one generation per
            distinct brief, coverage policy from E37 v12: <= 85 % coverage, >= 8 s ambience-only)
            S7 uses this only after ``verify``; it cannot submit or regenerate music.
  qa        engine tools/qa_bgm_candidates.py per generation (no vocals, media probe, natural
            no-loop coverage of the longest cue that uses that source) -> selection
  mix       ducked stem + mix onto the rendered picture (video stream copied bit-exact); writes the
            solo stem (bgm_authenticity_gate needs an audible solo track), extends the AgentCut project
            with an `Audio.BGM` track + metadata.bgm_contract / bgm_cue_policy so
            audio_postproduction_contract.validate_audio_profile and bgm_authenticity_gate can PASS.
  status    what exists / what is missing for this episode.

Music library (owner 2026-12-15, bgm_library.py): ``source-plan`` gives each cue a prebuilt track (``library`` on its
generation row, the file copied into the work dir); such a source costs nothing, has no provider transaction and is
fitted to the cue in ``qa``.  Only a cue without a usable track stays on the generation route.

Craft profile (lines/nalu/runtime/tools/craft_profile.py, ``~/nalu_lab/bili_work/CHANGE_SPEC.md`` WP5), resolved once
in ``source-plan`` and carried by the source plan and the plan (LEGACY plans carry no new key):

* BILI_V1 (WP5-B): the bed plays at 0.24 (bgm_cue_shaping.bed_volume) and ducks -14 dB (duck_db): pauses +4.7 dB,
  under a line about as before; full level only 0.4 s away from a line (``duck_guard_s``); final_cut_audio_bed
  raises its pad to match.
* ``bgm_mood_cues`` (WP5-C, nalu_bgm_default.mood_cues): the declaration carries ``series_cache: true`` and
  ``hard_stop_shots``.  A completed source of the same brief from an earlier episode of the series is reused from the
  series cache (``<RUNTIME>/sources/<scope>/bgm/<source_key>/``; ``NALU_BGM_SERIES_CACHE_DIR`` overrides): no POST, no
  credits, no transaction in this episode's ledger store.  Each verified own source is stored there.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))  # nalu_paths lives in tools/
import nalu_paths as _np  # portable ENGINE_ROOT / RUNTIME_ROOT / VENV_PYTHON (env or auto-detect)
import nalu_media_tools as _media
import bgm_library as _library
import shutil
try:
    from tools import craft_profile as _cp
except ModuleNotFoundError:  # pragma: no cover - runtime tools dir only
    import craft_profile as _cp
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import datetime as _dt
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Statement walking (see cmd_reconcile): the provider returns newest-first pages of
# STATEMENT_PAGE_SIZE rows; we walk them until the page basis is older than the
# earliest submit window we need to isolate.  MAX_STATEMENT_PAGES bounds the walk
# so a provider that never reaches that point fails closed instead of looping.
STATEMENT_PAGE_SIZE = 100
MAX_STATEMENT_PAGES = 20

ENGINE = Path(f"{_np.ENGINE_ROOT}")
VENV = Path(f"{_np.VENV_PYTHON}")
AUDIO_PROVIDER = ENGINE / "tools/storyclaw_audio_provider.py"
PLANNED_CREDITS_PER_TASK = 8          # E37 v12 selective BGM: {"pay": 8, "refund": 0, "net": 8}
MAX_COVERAGE_RATIO = 0.85             # E37 bgm_cue_policy
MIN_AMBIENCE_ONLY_SECONDS = 8.0
DUCK_RANGE_DB = (-10.0, -6.0)         # bgm_authenticity_gate: dialogue_duck_db must be -10..-6
DUCK_RAMP_S = 0.25
FADE_IN_S, FADE_OUT_S = 1.5, 2.5   # owner 2026-11-19 (bgm_cue_shaping): no 0.5 s pops / 0.75 s cut-offs
TX_DIR = ENGINE / "workflow/tasks/giggle_bgm_transactions"
SERIES_CACHE_ENV = "NALU_BGM_SERIES_CACHE_DIR"
SERIES_CACHE_RECORD = "TRANSACTION.json"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def probe_duration(path: Path) -> float:
    out = subprocess.run([_media.require_ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=False).stdout.strip()
    return float(out or 0.0)


class Paths:
    def __init__(self, episode: str, *, contract: Path | None = None, assembly: Path | None = None,
                 grouping: Path | None = None, project: Path | None = None, work: Path | None = None,
                 transactions: Path | None = None) -> None:
        self.episode = episode
        self.contract = contract or ENGINE / f"workflow/claude_writer_agent/scripts/{episode}_GENERATION_CONTRACT_v1.json"
        self.assembly = assembly or ENGINE / f"workflow/nalu/{episode}/assembly"
        self.grouping = grouping or ENGINE / f"workflow/nalu/{episode}/preproduction/{episode}_VIDEO_UNIT_GROUPING_PLAN_V1.json"
        self.project = project or self.assembly / f"{episode}_agentcut_project.json"
        self.release_timeline = self.assembly / f"{episode}_release_timeline.json"
        self.unit_asr = self.assembly / f"{episode}_unit_asr.json"
        self.voice_over_placement = self.assembly / f"{episode}_voice_over_placement.json"  # S7 V.O. (optional)
        self.plan = self.assembly / f"{episode}_BGM_PLAN.json"
        self.selection = self.assembly / f"{episode}_BGM_SELECTION.json"
        self.stem = self.assembly / f"{episode}_bgm_stem.wav"                    # solo music, cue-only, unity gain (gate)
        self.stem_timeline = self.assembly / f"{episode}_bgm_stem_timeline.wav"  # placed, scaled, ducked (what the mix adds)
        self.mix_report = self.assembly / f"{episode}_BGM_MIX.json"
        self.work = work or ENGINE / f"workflow/nalu/{episode}/preproduction/bgm"
        self.source_plan = self.work / f"{episode}_BGM_SOURCE_PLAN.json"
        if transactions is not None and not transactions.is_absolute():
            raise SystemExit("--bgm-transactions-dir must be an absolute private path")
        self.tx = transactions or ((work / "_transactions") if work else TX_DIR / episode)


# --------------------------------------------------------------------------------------------- plan
def declaration(contract: dict) -> dict:
    bgm = (contract.get("audio_contract") or {}).get("bgm")
    if not isinstance(bgm, dict):
        raise SystemExit("audio_contract.bgm must be an object with mode/cues for the selective route")
    mode = str(bgm.get("mode") or bgm.get("usage_mode") or "").upper()
    if mode not in {"SELECTIVE", "SELECTIVE_NARRATIVE_CUES"}:
        raise SystemExit(f"audio_contract.bgm.mode is {mode or 'MISSING'}; selective BGM applies only to SELECTIVE")
    cues = bgm.get("cues") or []
    if not cues:
        raise SystemExit("audio_contract.bgm.cues is empty")
    return bgm


def _source_plan_payload(p: Paths, episode: str) -> dict[str, Any]:
    if not p.contract.is_file():
        raise SystemExit(f"generation contract missing: {p.contract}")
    contract = read_json(p.contract, {})
    if not isinstance(contract, dict):
        raise SystemExit(f"generation contract is not a JSON object: {p.contract}")
    bgm = declaration(contract)
    import bgm_cue_shaping as _shape
    bili_v1 = _cp.is_bili_v1(contract, episode=episode)
    contract_shots = [row for row in (contract.get("shots") or []) if isinstance(row, dict)]
    shot_by_id = {str(row.get("shot_id") or ""): row for row in contract_shots
                  if str(row.get("shot_id") or "")}
    if not shot_by_id:
        raise SystemExit("generation contract has no shot_id rows")

    cues_out: list[dict[str, Any]] = []
    sources: dict[str, dict[str, Any]] = {}
    cue_ids: set[str] = set()
    for cue in bgm["cues"]:
        if not isinstance(cue, dict):
            raise SystemExit("every audio_contract.bgm.cues row must be an object")
        cue_id = str(cue.get("cue_id") or "").strip()
        func = str(cue.get("narrative_function") or "").strip()
        brief = str(cue.get("brief") or "").strip()
        if not cue_id or not func or not brief:
            raise SystemExit(f"cue needs cue_id, narrative_function and brief: {cue}")
        if cue_id in cue_ids:
            raise SystemExit(f"duplicate BGM cue_id: {cue_id}")
        cue_ids.add(cue_id)

        requested = [str(value) for value in (cue.get("shots") or []) if str(value)]
        for scene in cue.get("scenes") or []:
            matched = [sid for sid, row in shot_by_id.items() if str(row.get("scene_id") or "") == str(scene)]
            if not matched:
                raise SystemExit(f"cue {cue_id} scene has no contract shots: {scene}")
            requested.extend(matched)
        shots = list(dict.fromkeys(requested))
        if not shots:
            raise SystemExit(f"cue {cue_id} names no shots/scenes")
        unknown = [sid for sid in shots if sid not in shot_by_id]
        if unknown:
            raise SystemExit(f"cue {cue_id} names unknown contract shots: {unknown}")

        duck = float(cue.get("dialogue_duck_db", -8.0))
        if not DUCK_RANGE_DB[0] <= duck <= DUCK_RANGE_DB[1]:
            raise SystemExit(f"cue {cue_id}: dialogue_duck_db {duck} outside {DUCK_RANGE_DB}")
        volume = (_shape.bed_volume(cue.get("volume"), bili_v1=True) if bili_v1
                  else float(cue.get("volume", 0.14)))
        if not 0.05 <= volume <= 0.35:
            raise SystemExit(f"cue {cue_id}: volume {volume} outside 0.05..0.35")
        authored_seconds = round(sum(float(shot_by_id[sid].get("target_seconds") or 0) for sid in shots), 3)
        if authored_seconds <= 0:
            raise SystemExit(f"cue {cue_id} has no positive authored duration")

        key = sha256_text(brief)[:16]
        source = sources.setdefault(
            key,
            {"source_key": key, "prompt": brief, "prompt_sha256": sha256_text(brief),
             "cue_ids": [], "authored_coverage_seconds_required": 0.0},
        )
        source["cue_ids"].append(cue_id)
        source["authored_coverage_seconds_required"] = round(
            max(float(source["authored_coverage_seconds_required"]), authored_seconds), 3)
        cues_out.append({
            "cue_id": cue_id,
            "narrative_function": func,
            "source_key": key,
            "shots": shots,
            "authored_duration_seconds": authored_seconds,
            "volume": volume,
            "dialogue_duck_db": duck,
            # optional per-cue fades (nalu_bgm_default's CAMERA_GRAMMAR_V1 episode bed); absent = FADE_IN_S/FADE_OUT_S
            **{k: float(cue[k]) for k in ("fade_in_s", "fade_out_s") if cue.get(k) is not None},
        })

    library = _bind_library(p, episode, contract, bgm, cues_out, sources)
    paid = sum(1 for row in sources.values() if not row.get("library"))
    return {
        "schema": "nalu.selective_bgm_source_plan.v1",
        "episode": episode,
        "recorded_at": now(),
        "contract": str(p.contract),
        "contract_sha256": sha256_file(p.contract),
        "policy": {
            "mode": "SELECTIVE_NARRATIVE_CUES",
            "maximum_coverage_ratio": MAX_COVERAGE_RATIO,
            "minimum_ambience_only_seconds": MIN_AMBIENCE_ONLY_SECONDS,
            "dialogue_duck_db_range": list(DUCK_RANGE_DB),
        },
        "cues": cues_out,
        "generations": list(sources.values()),
        "planned_credits": PLANNED_CREDITS_PER_TASK * paid,
        "library": library,
        "planned_credits_basis": "current provider observation: 8 credits per distinct instrumental music prompt",
        "timeline_dependency": "NONE_S6_SOURCE_GENERATION",
        **_craft_fields(bgm, shot_by_id, bili_v1),
        "status": "PASS",
    }


def _bgm_series_dir(p: "Paths") -> Path | None:
    """Where nalu_pipeline.bgm_series_dir keeps the series' style-family lock."""
    root = Path(f"{_np.RUNTIME_ROOT}")
    return series_cache_dir(p) or (root / "series" / "bgm" if (root / "series").is_dir() else None)


def _bind_library(p: "Paths", episode: str, contract: dict[str, Any], bgm: dict[str, Any],
                  cues_out: list[dict[str, Any]], sources: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Give every cue a library track (in place: ``cues_out[].source_key`` and ``sources``).  A cue stays on the
    generation route when its music is already paid for, when nothing suitable is installed or on any error."""
    try:
        import nalu_bgm_default as _default
        try:
            brief, config = _cp.runtime_sources(episode)
        except Exception:  # noqa: BLE001
            brief, config = None, None
        if not _library.enabled(config):
            return {"status": "OFF"}
        palette = _default.load_palette()
        style = bgm.get("style_family") or _default.resolve_style_family(
            contract, series_dir=_bgm_series_dir(p), palette=palette)["family"]
        text = _default._signal_text(contract, brief, _default.runtime_series_text(config))
        named = str(((config or {}).get("project") or {}).get(_default.STYLE_FAMILY_KEY) or "").strip().lower()
        family, why = ((named, "QINGSHAN_JSON") if named in _library.EXTRA_FAMILIES
                       else _library.library_family(text, style))
        authored = {str(c.get("cue_id")): c for c in bgm["cues"]}
        separate = bool(bgm.get("mood_cues"))   # a mood that returns after a story stop gets another track
        wanted: list[dict[str, Any]] = []
        groups: dict[str, str] = {}             # cue_id -> the cue whose track it plays
        first: dict[str, str] = {}
        for cue in cues_out:
            key, cue_id = cue["source_key"], cue["cue_id"]
            state = (read_json(p.tx / f"{key}.json", {}) or {}).get("state")
            if state in {"TERMINAL_COMPLETED", "TASK_ID_BOUND_QUERY_PENDING", "TASK_ID_BOUND_COMPLETED_DOWNLOAD_PENDING"}:
                continue   # this episode already paid for this source
            groups[cue_id] = cue_id if separate else first.setdefault(key, cue_id)
            if groups[cue_id] == cue_id:
                wanted.append({"cue_id": cue_id, "seconds": cue["authored_duration_seconds"], "mood": _library.cue_mood(
                    {**authored.get(cue_id, {}), "cue_id": cue_id}, lambda t: _default.map_mood(t, palette))})
        previous = {c: row["library"] for row in (read_json(p.source_plan, {}) or {}).get("generations") or []
                    if row.get("library") for c in row["cue_ids"]}
        title = _default._series_title(config) or str((brief or {}).get("title") or "")
        bound = _library.bind(wanted, family=family, episode=episode, work=p.work, work_root=p.work.parents[2],
                              series=title, previous=previous)
        for cue in cues_out:
            row = bound.get(groups.get(cue["cue_id"], ""))
            if row is None:
                continue
            old = sources[cue["source_key"]]
            old["cue_ids"].remove(cue["cue_id"])
            if not old["cue_ids"]:
                del sources[cue["source_key"]]
            new = sources.setdefault(row["source_key"], {
                "source_key": row["source_key"], "prompt": old["prompt"], "prompt_sha256": old["prompt_sha256"],
                "cue_ids": [], "authored_coverage_seconds_required": 0.0, "library": row})
            new["cue_ids"].append(cue["cue_id"])
            new["authored_coverage_seconds_required"] = max(new["authored_coverage_seconds_required"],
                                                            cue["authored_duration_seconds"])
            cue["source_key"] = row["source_key"]
        return {"status": "BOUND" if bound else "NO_TRACK_AVAILABLE", "family": family, "family_reason": why,
                "cues": {c: {"track": r["id"], "mood": r["mood"], "entry": r["entry"]} for c, r in bound.items()},
                "generated_cues": [c["cue_id"] for c in cues_out if groups.get(c["cue_id"]) not in bound]}
    except Exception as exc:  # noqa: BLE001 -- the library never breaks the generation route
        return {"status": f"ERROR:{type(exc).__name__}:{str(exc)[:200]}"}


def _craft_fields(bgm: dict[str, Any], shot_by_id: dict[str, Any], bili_v1: bool) -> dict[str, Any]:
    """Source-plan keys of the craft profile (WP5); {} under LEGACY so a LEGACY plan is unchanged."""
    if not bili_v1:
        return {}
    out: dict[str, Any] = {"craft_profile": _cp.BILI_V1}
    if bgm.get("mood_cues"):
        out["mood_cues"] = True
    if bgm.get("series_cache"):
        out["series_cache"] = True
    stops = [str(x) for x in (bgm.get("hard_stop_shots") or []) if str(x) in shot_by_id]
    if stops:
        out["hard_stop_shots"] = stops
    return out


# ------------------------------------------------------------------------------------- series cache (WP5-C)
def series_cache_dir(p: "Paths") -> Path | None:
    """``<RUNTIME>/sources/<scope>/bgm`` for a current-policy store (``.../giggle_bgm_transactions/<scope>/<EP>``);
    ``NALU_BGM_SERIES_CACHE_DIR`` overrides; None for a historical per-episode store (no series scope)."""
    override = os.environ.get(SERIES_CACHE_ENV)
    if override:
        return Path(override)
    tx = Path(p.tx)
    if tx.parent.parent.name != "giggle_bgm_transactions" or not tx.parent.name:
        return None
    return Path(f"{_np.RUNTIME_ROOT}") / "sources" / tx.parent.name / "bgm"


def _cache_record(p: "Paths", key: str) -> Path | None:
    root = series_cache_dir(p)
    return (root / key / SERIES_CACHE_RECORD) if root is not None and key else None


def transaction_path(p: "Paths", generation: dict[str, Any], plan: dict[str, Any] | None = None) -> Path:
    """This episode's own transaction; else, when the source plan opted into the series cache and the cached
    source verifies, the series-cache record (a completed transaction of an earlier episode, files local)."""
    key = str(generation.get("source_key") or "")
    if generation.get("library"):
        return Path(generation["library"]["file"]).parent / _library.SOURCE_RECORD
    own = p.tx / f"{key}.json"
    if own.exists() or not (plan or {}).get("series_cache"):
        return own
    record = _cache_record(p, key)
    if record is not None and record.is_file() and _completed_transaction(record, generation)[0]:
        return record
    return own


def from_series_cache(p: "Paths", generation: dict[str, Any], plan: dict[str, Any] | None) -> bool:
    return not generation.get("library") and transaction_path(p, generation, plan) != p.tx / f"{generation.get('source_key')}.json"


def store_in_series_cache(p: "Paths", generation: dict[str, Any], tx_path: Path) -> str | None:
    """Copy a verified own source (every candidate, sha-checked) into the series cache; idempotent, never raises."""
    try:
        key = str(generation.get("source_key") or "")
        record = _cache_record(p, key)
        if record is None or (record.is_file() and _completed_transaction(record, generation)[0]):
            return None
        tx = read_json(tx_path, {}) or {}
        rows = []
        for row in _transaction_candidates(tx):
            src = Path(str(row.get("path") or ""))
            dst = record.parent / src.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.is_file() or sha256_file(dst) != row.get("sha256"):
                shutil.copy2(src, dst)
            rows.append({**row, "path": str(dst)})
        cached = {**tx, "result": {**(tx.get("result") or {}), "files": rows}, "files": rows,
                  "series_cache": {"origin_transaction": str(tx_path), "origin_episode": p.episode,
                                   "stored_at": now(), "note": "reuse costs 0 credits; the charge is booked "
                                   "once, on the origin episode's own transaction"}}
        write_json(record, cached)
        return str(record)
    except Exception:  # noqa: BLE001 -- the cache is an optimisation; the episode is unaffected
        return None


def cmd_source_plan(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    plan = _source_plan_payload(p, a.episode)
    write_json(p.source_plan, plan)
    print(json.dumps({"status": "PASS", "cues": len(plan["cues"]),
                      "generations": len(plan["generations"]),
                      "planned_credits": plan["planned_credits"],
                      "out": str(p.source_plan)}, ensure_ascii=False))
    return 0


def _load_current_source_plan(p: Paths, episode: str) -> dict[str, Any]:
    plan = read_json(p.source_plan, {})
    if not isinstance(plan, dict) or plan.get("status") != "PASS":
        raise SystemExit(f"run `source-plan` in S6 first: {p.source_plan}")
    if plan.get("schema") != "nalu.selective_bgm_source_plan.v1" or plan.get("episode") != episode:
        raise SystemExit("BGM source plan schema/episode mismatch")
    if not p.contract.is_file() or plan.get("contract_sha256") != sha256_file(p.contract):
        raise SystemExit("BGM source plan is stale for the current generation contract; rerun S6")
    return plan


def _transaction_candidates(tx: dict[str, Any]) -> list[dict[str, Any]]:
    result = tx.get("result") if isinstance(tx.get("result"), dict) else {}
    rows = result.get("files") or []
    return [row for row in rows if isinstance(row, dict)]


def retry_prompt(prompt: str) -> str:
    """BGM_RETRY_STYLE_VARIANT_V1 (owner 2026-12-09: on a provider failure retry with a different style prompt): the
    one new attempt of a key whose first task the provider failed sends a shorter, plainer variant of the same brief --
    its first clause (the style and mood), capped, as a plain instrumental cue -- instead of the identical long prompt
    that just failed.  Same key, same price, still one attempt."""
    head = re.split(r"[:;。；：]", str(prompt or ""), maxsplit=1)[0].strip().rstrip(",， ")
    head = head[:160].rsplit(" ", 1)[0] if len(head) > 160 else head
    return f"{head or 'cinematic instrumental underscore'}, instrumental music only, steady and continuous, no vocals"


def prompt_shas(generation: dict[str, Any]) -> set[str]:
    """The prompt sha256 a transaction of this generation may carry: its prompt, or its retry style variant."""
    shas = {str(generation.get("prompt_sha256") or "")}
    if generation.get("prompt"):
        shas.add(sha256_text(retry_prompt(str(generation["prompt"]))))
    return shas


def _completed_transaction(tx_path: Path, generation: dict[str, Any]) -> tuple[bool, list[str]]:
    if generation.get("library"):
        failures = _library.check(generation["library"])
        return not failures, failures
    tx = read_json(tx_path, {})
    failures: list[str] = []
    if not isinstance(tx, dict) or tx.get("schema") != "qingshan.storyclaw_audio_transaction.v1":
        return False, ["TRANSACTION_MISSING_OR_SCHEMA_INVALID"]
    if tx.get("state") != "TERMINAL_COMPLETED":
        failures.append(f"STATE_{tx.get('state') or 'MISSING'}")
    request = tx.get("request") if isinstance(tx.get("request"), dict) else {}
    if request.get("prompt_sha256") not in prompt_shas(generation):
        failures.append("PROMPT_SHA256_MISMATCH")
    if request.get("instrumental") is not True:
        failures.append("INSTRUMENTAL_BINDING_MISSING")
    authority = tx.get("paid_authority") if isinstance(tx.get("paid_authority"), dict) else {}
    if (authority.get("config_lock") != "1" or not authority.get("authorization_ref")
            or not str(authority.get("order_seq") or "").isdigit()
            or not re.fullmatch(r"[0-9a-f]{64}", str(authority.get("orders_sha256") or ""))):
        failures.append("PAID_AUTHORITY_BINDING_INVALID")
    if not str(tx.get("task_id") or "").strip():
        failures.append("TASK_ID_MISSING")
    candidates = _transaction_candidates(tx)
    if not candidates:
        failures.append("CANDIDATES_MISSING")
    for row in candidates:
        path = Path(str(row.get("path") or ""))
        if not path.is_file():
            failures.append(f"CANDIDATE_MISSING:{path}")
        elif not re.fullmatch(r"[0-9a-f]{64}", str(row.get("sha256") or "")):
            failures.append(f"CANDIDATE_SHA256_MISSING:{path}")
        elif sha256_file(path) != row.get("sha256"):
            failures.append(f"CANDIDATE_SHA256_MISMATCH:{path}")
    return not failures, failures


def _generation_transaction_state(p: Paths, generation: dict[str, Any],
                                  plan: dict[str, Any] | None = None) -> tuple[str, list[str]]:
    if generation.get("library"):
        ok, failures = _completed_transaction(transaction_path(p, generation), generation)
        return ("COMPLETED", []) if ok else ("BLOCKED", failures)
    key = str(generation.get("source_key") or "")
    tx_path = p.tx / f"{key}.json"
    if not tx_path.exists():
        if from_series_cache(p, generation, plan):
            return "COMPLETED", []
        return "NEW_SUBMISSION", []
    tx = read_json(tx_path, {})
    if not isinstance(tx, dict) or tx.get("schema") != "qingshan.storyclaw_audio_transaction.v1":
        return "BLOCKED", ["TRANSACTION_SCHEMA_INVALID"]
    request = tx.get("request") if isinstance(tx.get("request"), dict) else {}
    if request.get("prompt_sha256") not in prompt_shas(generation):
        return "BLOCKED", ["TRANSACTION_PROMPT_SHA256_MISMATCH"]
    if tx.get("state") == "TERMINAL_COMPLETED":
        ok, failures = _completed_transaction(tx_path, generation)
        return ("COMPLETED", []) if ok else ("BLOCKED", failures)
    if tx.get("state") in {"TASK_ID_BOUND_QUERY_PENDING", "TASK_ID_BOUND_COMPLETED_DOWNLOAD_PENDING"}:
        return "RESUME_WITHOUT_POST", []
    if retire_failed_task(tx_path, tx):
        return "NEW_SUBMISSION", []
    return "BLOCKED", [f"TRANSACTION_STATE_{tx.get('state') or 'MISSING'}_REQUIRES_RECONCILIATION"]


#: a bound music task the provider reported failed is parked here once; the key then gets one new attempt
FAILED_TASK_SUFFIX = ".failed_1.json"


def retire_failed_task(tx_path: Path, tx: dict[str, Any]) -> bool:
    """A music task bound to a task id that the provider reported failed (``TERMINAL_FAILED``,
    ``last_remote_status`` failed) is terminal: park it as ``<key>.failed_1.json`` (the budget ledger keeps
    its per-task price reserved until S7's statement) and open one new attempt for the key.  A second failure of
    the same key stays blocked.  Mac line L02 E02 2026-12-08: one failed music task blocked S6 and every paid
    re-entry (BGM_UNRESOLVED_TRANSACTIONS / TRANSACTION_STATE_TERMINAL_FAILED_REQUIRES_RECONCILIATION)."""
    if tx.get("state") != "TERMINAL_FAILED" or not str(tx.get("task_id") or "").strip():
        return False
    if str(tx.get("last_remote_status") or "").lower() not in {"failed", "fail", "error", "cancelled", "canceled"}:
        return False
    parked = tx_path.with_name(tx_path.name[: -len(".json")] + FAILED_TASK_SUFFIX)
    if parked.exists():
        return False  # this key already failed once
    write_json(parked, {**tx, "retired": {"at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                                          "basis": "provider reported the bound task failed",
                                          "new_attempts_allowed": 1}})
    tx_path.unlink()
    return True


def _pending_generations(
    p: Paths, source_plan: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    pending: list[dict[str, Any]] = []
    completed: list[str] = []
    blocked: list[dict[str, Any]] = []
    for generation in source_plan.get("generations") or []:
        key = str(generation.get("source_key") or "")
        state, failures = _generation_transaction_state(p, generation, source_plan)
        generation["transaction_route"] = state
        if state == "COMPLETED":
            completed.append(key)
        elif state in {"NEW_SUBMISSION", "RESUME_WITHOUT_POST"}:
            pending.append(generation)
        else:
            blocked.append({"source_key": key, "failures": failures,
                            "transaction": str(p.tx / f"{key}.json")})
    return pending, completed, blocked


def cmd_pending(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    source_plan = _load_current_source_plan(p, a.episode)
    pending, completed, blocked = _pending_generations(p, source_plan)
    new_posts = [row["source_key"] for row in pending if row["transaction_route"] == "NEW_SUBMISSION"]
    resumes = [row["source_key"] for row in pending if row["transaction_route"] == "RESUME_WITHOUT_POST"]
    status = "PASS" if not blocked else "BLOCKED"
    print(json.dumps({"status": status, "pending": [row["source_key"] for row in pending],
                      "new_post_candidates": new_posts, "resume_without_post": resumes,
                      "completed": completed, "blocked": blocked,
                      "planned_credits": PLANNED_CREDITS_PER_TASK * len(new_posts)}, ensure_ascii=False))
    return 0 if not blocked else 2


def cmd_verify(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    source_plan = _load_current_source_plan(p, a.episode)
    rows: list[dict[str, Any]] = []
    for generation in source_plan.get("generations") or []:
        key = str(generation.get("source_key") or "")
        tx_path = transaction_path(p, generation, source_plan)
        ok, failures = _completed_transaction(tx_path, generation)
        row = {"source_key": key, "status": "PASS" if ok else "FAIL", "failures": failures,
               "transaction": str(tx_path)}
        if generation.get("library"):
            row["library"] = generation["library"]["id"]
        elif source_plan.get("series_cache"):   # WP5-C: reuse marker / store a verified own source for the series
            if tx_path != p.tx / f"{key}.json":
                row["series_cache"] = "REUSED_ZERO_CREDITS"
            elif ok:
                stored = store_in_series_cache(p, generation, tx_path)
                if stored:
                    row["series_cache"] = f"STORED:{stored}"
        rows.append(row)
    good = bool(rows) and all(row["status"] == "PASS" for row in rows)
    print(json.dumps({"status": "PASS" if good else "FAIL", "rows": rows,
                      "source_plan": str(p.source_plan)}, ensure_ascii=False))
    return 0 if good else 2


MIN_CUE_SECONDS = 12.0   # owner 2026-11-19: no 3-8 s fragments (bgm_cue_shaping.MIN_CUE_SECONDS)
SOURCE_TAIL_MARGIN_S = 0.5


def fit_cues_to_sources(windows: dict[str, tuple[float, float]], source_seconds: dict[str, float],
                        delays: dict[str, float]) -> None:
    """Delay a cue's entry (in place) so it never needs more than its longest source holds (no loop, no stretch)."""
    for cid, length in source_seconds.items():
        held = float(length or 0.0) - SOURCE_TAIL_MARGIN_S
        t0, t1 = windows[cid]
        if held <= 0 or (t1 - t0) <= held:
            continue
        new_t0 = round(t1 - max(held, MIN_CUE_SECONDS), 3)
        if new_t0 > t0:
            windows[cid] = (new_t0, t1)
            delays[cid] = round(delays.get(cid, 0.0) + (new_t0 - t0), 3)


def longest_source_seconds(p: "Paths", source_key: str, source_plan: dict[str, Any] | None = None) -> float:
    """Duration of the longest completed candidate for one source (0.0 when none is on disk yet)."""
    generation = {"source_key": source_key, **next(
        (g for g in (source_plan or {}).get("generations") or [] if g.get("source_key") == source_key), {})}
    if generation.get("library"):
        return _library.HELD_SECONDS
    tx = read_json(transaction_path(p, generation, source_plan), {}) or {}
    files = [Path(f["path"]) for f in _transaction_candidates(tx) if Path(f.get("path", "")).is_file()]
    return max((probe_duration(f) for f in files), default=0.0)


def fit_cues_to_cut(windows: dict[str, tuple[float, float]], content: float) -> dict[str, float]:
    """Delay cue entries (in place) so the placed music meets the coverage/ambience policy on the RELEASE cut.

    nalu_bgm_default sizes the episode bed on the authored shot seconds (<=80 %, >=9 s ambience), but S7 cuts to the
    performance and the un-scored opening shrinks most: field device …1324 E03 placed 97.8 % coverage / 5.2 s
    ambience and S7 stopped at SELECTIVE_BGM_PLAN_FAILED.  The music now enters later -- longest cue first, never
    below MIN_CUE_SECONDS -- which is what an editor would do.  Returns cue_id -> seconds delayed."""
    covered = sum(t1 - t0 for t0, t1 in windows.values())
    need = max(covered - MAX_COVERAGE_RATIO * content, MIN_AMBIENCE_ONLY_SECONDS - (content - covered))
    delays: dict[str, float] = {}
    if need <= 0:
        return delays
    need += 0.05  # strictly inside the limits after rounding
    for cid in sorted(windows, key=lambda c: windows[c][1] - windows[c][0], reverse=True):
        t0, t1 = windows[cid]
        take = min(need, max(0.0, (t1 - t0) - MIN_CUE_SECONDS))
        if take <= 0:
            continue
        windows[cid] = (round(t0 + take, 3), t1)
        delays[cid] = round(take, 3)
        need -= take
        if need <= 0:
            break
    return delays


def cmd_plan(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    contract = read_json(p.contract, {})
    source_plan = _load_current_source_plan(p, a.episode)
    timeline = read_json(p.release_timeline, {})
    grouping = read_json(p.grouping, {})
    asr = read_json(p.unit_asr, {}) or {}
    voice_over = list((read_json(p.voice_over_placement, {}) or {}).get("rows") or [])
    if not timeline or not grouping:
        raise SystemExit(f"release timeline / grouping plan missing: {p.release_timeline} {p.grouping}")
    seg_by_unit = {s["unit_id"]: s for s in timeline["segments"]}
    unit_shots = {u["unit_id"]: list(u["editorial_shot_ids"]) for u in grouping["units"]}
    shot_unit = {sid: uid for uid, shots in unit_shots.items() for sid in shots}
    shot_secs = {s["shot_id"]: float(s.get("target_seconds") or 0) for s in contract.get("shots") or []}
    content = float(timeline["content_runtime_seconds"])

    def window_for_shots(shot_ids: list[str]) -> tuple[float, float]:
        # a shot inside a unit: proportional share of the unit's rendered window
        starts, ends = [], []
        for sid in shot_ids:
            uid = shot_unit.get(sid)
            if not uid or uid not in seg_by_unit:
                raise SystemExit(f"cue shot {sid} is not on the release timeline")
            seg = seg_by_unit[uid]
            u0, u1 = float(seg["output_start"]), float(seg["output_end"])
            shots = unit_shots[uid]
            total = sum(shot_secs.get(s, 0) for s in shots) or 1.0
            before = sum(shot_secs.get(s, 0) for s in shots[:shots.index(sid)])
            s0 = u0 + (u1 - u0) * before / total
            s1 = s0 + (u1 - u0) * (shot_secs.get(sid, 0) / total)
            starts.append(s0); ends.append(s1)
        return round(min(starts), 3), round(max(ends), 3)

    windows = {cue["cue_id"]: window_for_shots(list(cue["shots"])) for cue in source_plan["cues"]}
    windows = {cid: (t0, min(t1, content)) for cid, (t0, t1) in windows.items()}
    # Cue shaping (owner 2026-11-19: music for one or two shots, then a stop): ends only at scene / mood
    # boundaries with a fade, crossfade or hit stop; fade / pre-lap / hit entries; no fragments, no flicker.
    import bgm_cue_shaping as _shape
    shots_tl = []
    for shot in contract.get("shots") or []:
        sid = str(shot.get("shot_id") or "")
        if shot_unit.get(sid) in seg_by_unit:
            t0_, t1_ = window_for_shots([sid])
            shots_tl.append({"shot_id": sid, "t0": t0_, "t1": t1_, "scene_id": shot.get("scene_id"), "shot": shot})
    shots_tl.sort(key=lambda r: r["t0"])
    source_len = {cue["source_key"]: longest_source_seconds(p, cue["source_key"], source_plan)
                  for cue in source_plan["cues"]}
    plan_cues = {cue["cue_id"]: cue for cue in source_plan["cues"]}
    bili_v1 = source_plan.get("craft_profile") == _cp.BILI_V1
    stop_ids = set(source_plan.get("hard_stop_shots") or [])
    stops = sorted(r["t0"] for r in shots_tl if r["shot_id"] in stop_ids) if stop_ids else None
    shaping = _shape.shape([{"cue_id": cid, "source_key": plan_cues[cid]["source_key"], "t0": t0, "t1": t1,
                             "narrative_function": plan_cues[cid].get("narrative_function"),
                             "sting": bool(plan_cues[cid].get("sting"))} for cid, (t0, t1) in windows.items()],
                           shots_tl, content, source_len, **({"stops": stops} if stops else {}))
    shaped = {c["cue_id"]: c for c in shaping["cues"]}
    windows = {cid: (c["t0"], c["t1"]) for cid, c in shaped.items()}
    entry_delays = fit_cues_to_cut(windows, content)
    # The generated sources are already on disk (S6): a cue never asks for more than its longest candidate holds,
    # because the gate forbids loops and stretching (field device …1324 E03: 167 s sources, 196.7 s cue ->
    # SOURCE_TOO_SHORT_FOR_NO_LOOP_COVERAGE on both candidates).  The music enters later instead.
    fit_cues_to_sources(windows, {cue["cue_id"]: source_len[cue["source_key"]]
                                  for cue in source_plan["cues"] if cue["cue_id"] in windows}, entry_delays)
    cues_out = []
    for cue in source_plan["cues"]:
        cue_id = cue["cue_id"]
        if cue_id not in windows:   # dropped as a fragment / merged into an earlier cue of the same source
            continue
        func = cue["narrative_function"]
        shots = list(cue["shots"])
        t0, t1 = windows[cue_id]
        # owner 2026-11-19: duck about 10-14 dB under speech, never mute; the authenticity gate accepts -6..-14
        duck = _shape.duck_db(bili_v1=bili_v1)   # BILI_V1: -14 dB, so the 0.24 bed holds the old under-line level
        volume = float(cue["volume"])
        # dialogue windows inside the cue, from the per-unit ASR (assembly), on the release timeline
        dialogue = []
        for uid, seg in seg_by_unit.items():
            u0 = float(seg["output_start"])
            for row in asr.get(uid) or []:
                ds, de = u0 + float(row["start"]), u0 + float(row["end"])
                if de > t0 and ds < t1:
                    dialogue.append({"start": round(max(ds, t0), 3), "end": round(min(de, t1), 3), "unit_id": uid})
        # V.O. narration mixed in at S7 (release-timeline seconds): music ducks under it like dialogue
        for row in voice_over:
            ds, de = float(row["start"]), float(row["end"])
            if de > t0 and ds < t1:
                dialogue.append({"start": round(max(ds, t0), 3), "end": round(min(de, t1), 3),
                                 "unit_id": None, "source": "VOICE_OVER", "shot_id": row.get("shot_id")})
        if voice_over:
            dialogue.sort(key=lambda w: w["start"])
        # CAMERA_GRAMMAR_V1 (line owner 2026-10-27, lab E07 "BGM goes louder/quieter"): one smooth, lighter duck
        # over each dialogue exchange instead of a -8 dB toggle per line (tools/s7_audio_smoothing.py)
        smooth = _smoothing(contract, a.episode)
        # music level B (owner 2026-11-25): on the smooth-duck path the music comes back up in short gaps and sits
        # ~6 LU under the dialogue there (volume set at mix time from measured loudness); -10 dB under a line
        level = _shape.music_level() if smooth is not None else None
        if level is not None:
            duck = float(level["duck_db"])
        shape = {}
        if smooth is not None and dialogue:
            shape = {"duck_shape": smooth.duck_shape(dialogue, level)}
        sc = shaped[cue_id]
        if bili_v1 and level is None:   # WP5-B: full bed level only 0.4 s (guard + ramp) away from a line
            shape = {**shape, "duck_guard_s": _shape.BILI_V1_DUCK_GUARD_S}
        if level is not None:
            shape = {**shape, "music_level": level}
        cues_out.append({"cue_id": cue_id, "narrative_function": func, "source_key": cue["source_key"],
                         "shots": shots, "timeline_start": t0, "duration": round(t1 - t0, 3),
                         "volume": volume, "dialogue_duck_db": duck, "dialogue_windows": dialogue,
                         "dialogue_present": bool(dialogue),
                         **({"entry_delayed_seconds": entry_delays[cue_id]} if cue_id in entry_delays else {}),
                         **{k: sc[k] for k in ("fade_in_s", "fade_out_s", "entry_type", "end_type", "end_at_boundary",
                                               "sting", "fade_curve", "prelap_s", "hit_at", "merged_cue_ids",
                                               "flicker_unresolved", "hard_stop") if k in sc},
                         **({"entry_type": "FADE_IN"} if cue_id in entry_delays else {}), **shape})
    cues_out.sort(key=lambda c: c["timeline_start"])

    def union_seconds(rows: list[dict]) -> float:
        total, end = 0.0, 0.0
        for r in sorted(rows, key=lambda r: r["timeline_start"]):
            s0, s1 = r["timeline_start"], r["timeline_start"] + r["duration"]
            total += max(0.0, s1 - max(s0, end))
            end = max(end, s1)
        return total

    # coverage policy (<= 85 %, >= 8 s ambience) after shaping: the shortest cue goes before the limits break --
    # less music, never a fragment
    while len(cues_out) > 1 and (union_seconds(cues_out) / content > MAX_COVERAGE_RATIO
                                 or content - union_seconds(cues_out) < MIN_AMBIENCE_ONLY_SECONDS):
        victim = min(cues_out, key=lambda c: c["duration"])
        shaping["dropped"].append({"cue_id": victim["cue_id"], "reason": "COVERAGE_POLICY_AFTER_SHAPING"})
        cues_out.remove(victim)
    covered = union_seconds(cues_out)
    failures = []
    for x, y in zip(cues_out, cues_out[1:]):
        if y["timeline_start"] < x["timeline_start"] + x["duration"] - _shape.allowed_overlap(x, y):
            failures.append(f"CUES_OVERLAP:{x['cue_id']}->{y['cue_id']}")
    ratio = round(covered / content, 6) if content else 0.0
    if ratio > MAX_COVERAGE_RATIO:
        failures.append(f"COVERAGE_RATIO_{ratio}_OVER_{MAX_COVERAGE_RATIO}")
    if content - covered < MIN_AMBIENCE_ONLY_SECONDS:
        failures.append(f"AMBIENCE_ONLY_SECONDS_{round(content - covered, 3)}_UNDER_{MIN_AMBIENCE_ONLY_SECONDS}")
    exact_seconds: dict[str, float] = {}
    for cue in cues_out:
        exact_seconds[cue["source_key"]] = max(exact_seconds.get(cue["source_key"], 0.0), float(cue["duration"]))
    generations = [{**row, "coverage_seconds_required": round(exact_seconds.get(row["source_key"], 0.0), 3)}
                   for row in source_plan["generations"]]
    plan = {"schema": "nalu.selective_bgm_plan.v1", "episode": a.episode, "recorded_at": now(),
            "contract": str(p.contract), "contract_sha256": sha256_file(p.contract),
            "source_plan": str(p.source_plan), "source_plan_sha256": sha256_file(p.source_plan),
            "release_timeline": str(p.release_timeline), "content_runtime_seconds": content,
            "policy": {"mode": "SELECTIVE_NARRATIVE_CUES", "maximum_coverage_ratio": MAX_COVERAGE_RATIO,
                       "minimum_ambience_only_seconds": MIN_AMBIENCE_ONLY_SECONDS,
                       "dialogue_duck_db_range": (_shape.BILI_V1_DUCK_DB, DUCK_RANGE_DB[1]) if bili_v1 else DUCK_RANGE_DB,
                       "policy": "No wall-to-wall score. Native ambience, foley and dialogue stay; music only on the declared narrative cues, ducked under every spoken line."},
            "cues": cues_out, "generations": generations,
            "cue_shaping": {"rule": shaping["rule"], "dropped": shaping["dropped"], "merged": shaping["merged"],
                            "boundaries": shaping["boundaries"]},
            "actual_cue_seconds": round(covered, 3), "actual_coverage_ratio": ratio,
            "actual_ambience_only_seconds": round(content - covered, 3),
            "planned_credits": source_plan["planned_credits"],
            "planned_credits_basis": source_plan["planned_credits_basis"],
            **{k: source_plan[k] for k in ("craft_profile", "mood_cues", "series_cache", "hard_stop_shots")
               if k in source_plan},
            "status": "PASS" if not failures else "FAIL", "failures": failures}
    write_json(p.plan, plan)
    print(json.dumps({"status": plan["status"], "cues": len(cues_out), "generations": len(generations),
                      "coverage_ratio": ratio, "planned_credits": plan["planned_credits"], "failures": failures,
                      "out": str(p.plan)}, ensure_ascii=False))
    return 0 if not failures else 2


# ----------------------------------------------------------------------------------------- generate
def cmd_generate(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    source_plan = _load_current_source_plan(p, a.episode)
    pending, completed, blocked = _pending_generations(p, source_plan)
    if blocked:
        print(json.dumps({"status": "BLOCKED", "blocked": blocked,
                          "note": "reconcile or repair the existing durable transaction; no new POST is allowed"},
                         ensure_ascii=False))
        return 2
    if not pending:
        print(json.dumps({"status": "NOTHING_TO_SUBMIT", "generations": len(source_plan["generations"]),
                          "completed": completed}, ensure_ascii=False))
        return 0
    planned = PLANNED_CREDITS_PER_TASK * sum(
        1 for row in pending if row.get("transaction_route") == "NEW_SUBMISSION")
    if not AUDIO_PROVIDER.is_file():
        raise SystemExit(f"portable StoryClaw audio provider missing: {AUDIO_PROVIDER}")
    results = []
    for gen in pending:
        key = gen["source_key"]
        out_dir = p.work / key
        tx_path = p.tx / f"{key}.json"
        # the one new attempt after a provider failure sends the style variant (BGM_RETRY_STYLE_VARIANT_V1)
        retry_variant = (gen.get("transaction_route") == "NEW_SUBMISSION"
                         and tx_path.with_name(f"{key}{FAILED_TASK_SUFFIX}").is_file())
        prompt = retry_prompt(gen["prompt"]) if retry_variant else gen["prompt"]
        argv = [str(VENV), str(AUDIO_PROVIDER), "bgm-generate", prompt,
                "--output-dir", str(out_dir.resolve()), "--transaction", str(tx_path.resolve()),
                "--poll-interval", "20", "--timeout", "1500"]
        if a.paid:
            argv.append("--paid")
        run = subprocess.run(argv, capture_output=True, text=True, check=False)
        payload = None
        for line in reversed((run.stdout or "").strip().splitlines()):
            try:
                payload = json.loads(line); break
            except Exception:  # noqa: BLE001
                continue
        results.append({
            "source_key": key,
            "exit_code": run.returncode,
            "status": (payload or {}).get("status") or "NO_JSON_RESULT",
            "ok": bool((payload or {}).get("ok")),
            "task_id": (payload or {}).get("taskId"),
            "candidates": len((payload or {}).get("files") or []),
            "transaction": str(tx_path.resolve()),
            **({"retry_style_variant": prompt} if retry_variant else {}),
            "error": (payload or {}).get("error") or ((run.stderr or "")[-500:] if run.returncode else None),
        })
        if a.paid and (run.returncode != 0 or (payload or {}).get("status") != "completed"):
            # A response-lost or task-bound-pending transaction must be resolved
            # before another source can POST.  The next run resumes the same
            # absolute transaction and the budget ledger carries its provisional
            # 8-credit reservation; it never advances blindly to the next prompt.
            break
    if not a.paid:
        status = "DRY_RUN"
        good = all(row["exit_code"] == 0 and row["status"] == "DRY_RUN" for row in results)
    else:
        status = "PASS"
        good = all(row["exit_code"] == 0 and row["status"] == "completed" for row in results)
        if not good:
            status = "BLOCKED"
    print(json.dumps({"status": status, "results": results,
                      "pending": [g["source_key"] for g in pending], "completed_before": completed,
                      "new_post_candidates": [g["source_key"] for g in pending
                                              if g.get("transaction_route") == "NEW_SUBMISSION"],
                      "resume_without_post": [g["source_key"] for g in pending
                                              if g.get("transaction_route") == "RESUME_WITHOUT_POST"],
                      "planned_credits": planned,
                      "provider": "tools/storyclaw_audio_provider.py",
                      "note": "the S6 caller owns the budget check; credit statements are reconciled in S7"},
                     ensure_ascii=False))
    return 0 if good else 2


# ----------------------------------------------------------------------------------------------- qa
def _library_selection(gen: dict[str, Any], cues: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The library track of one source, rendered to its cue: its own ending on a cue that fades out, else cut at the
    cue's end.  None when shaping dropped every cue of the source."""
    if not cues:
        return None
    row = gen["library"]
    closes = len(cues) == 1 and cues[0].get("end_type") == "FADE_OUT"
    fitted = _library.render(row, max(float(c["duration"]) for c in cues), closes=closes)
    return {"status": "PASS", "selected": str(fitted), "selected_sha256": sha256_file(fitted), "library": row,
            "own_ending": closes, "transaction": str(Path(row["file"]).parent / _library.SOURCE_RECORD)}


def cmd_qa(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    plan = read_json(p.plan, {})
    selection = {"schema": "nalu.selective_bgm_selection.v1", "episode": a.episode, "recorded_at": now(), "sources": {}}
    failures = []
    for gen in plan.get("generations") or []:
        key = gen["source_key"]
        if gen.get("library"):
            try:
                row = _library_selection(gen, [c for c in plan["cues"] if c["source_key"] == key])
            except Exception as exc:  # noqa: BLE001
                failures.append(f"LIBRARY_TRACK_NOT_RENDERED:{key}:{type(exc).__name__}:{str(exc)[:160]}"); continue
            if row:
                selection["sources"][key] = row
            continue
        tx_path = transaction_path(p, gen, plan)
        tx = read_json(tx_path, {})
        files = [Path(f["path"]) for f in _transaction_candidates(tx)
                 if Path(f.get("path", "")).is_file()]
        if a.candidate:   # offline test route: explicit candidate files
            files = [Path(x) for x in a.candidate]
        if not files:
            failures.append(f"NO_CANDIDATES:{key}"); continue
        out = p.work / key / "QA_BGM_CANDIDATES.json"
        argv = [str(VENV), str(ENGINE / "tools/qa_bgm_candidates.py"), "--episode", a.episode,
                "--content-seconds", str(gen["coverage_seconds_required"]), "--bgm-start-seconds", "0", "--out", str(out)]
        for f in files:
            argv += ["--candidate", str(f)]
        run = subprocess.run(argv, capture_output=True, text=True, check=False, cwd=str(ENGINE),
                             env={**os.environ, "PYTHONPATH": str(ENGINE)})
        report = read_json(out, {})
        sel = report.get("selected_path") or report.get("selected")
        sel_path = (sel.get("path") or sel.get("candidate")) if isinstance(sel, dict) else (sel if isinstance(sel, str) else None)
        if run.returncode != 0 or not sel_path:
            failures.append(f"QA_REJECTED_ALL:{key}:{(run.stdout or run.stderr)[-200:]}")
            selection["sources"][key] = {"status": "FAIL", "report": str(out)}
            continue
        selection["sources"][key] = {"status": "PASS", "report": str(out), "selected": str(sel_path),
                                     "selected_sha256": sha256_file(Path(sel_path)), "task_id": tx.get("task_id"),
                                     "transaction": str(tx_path),
                                     **({"series_cache": "REUSED_ZERO_CREDITS"}
                                        if tx_path != p.tx / f"{key}.json" else {})}
    selection["status"] = "PASS" if not failures else "FAIL"; selection["failures"] = failures
    write_json(p.selection, selection)
    print(json.dumps({"status": selection["status"], "failures": failures, "out": str(p.selection)}, ensure_ascii=False))
    return 0 if not failures else 2


# ---------------------------------------------------------------------------------------------- mix
def _smoothing(contract: dict, episode: str):
    """tools/s7_audio_smoothing for a CAMERA_GRAMMAR_V1 contract, else None (the previous duck, unchanged)."""
    tools = str(ENGINE / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import camera_grammar_policy as _cgp
    if not _cgp.active(contract, episode=episode):
        return None
    import s7_audio_smoothing
    return s7_audio_smoothing


def duck_expr(cue: dict) -> str:
    """volume expression: 1 outside dialogue, 10^(duck/20) inside, 0.25 s linear ramps (t relative to the cue).

    A cue carrying ``duck_shape`` (CAMERA_GRAMMAR_V1 plan) uses the merged, raised-cosine duck instead."""
    if cue.get("duck_shape"):
        tools = str(ENGINE / "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import s7_audio_smoothing
        return s7_audio_smoothing.smooth_duck_expr(cue)
    lin = 10 ** (float(cue["dialogue_duck_db"]) / 20.0)
    guard = float(cue.get("duck_guard_s") or 0.0)   # BILI_V1: the full duck also covers +-guard around a line
    parts = []
    for w in cue["dialogue_windows"]:
        s = float(w["start"]) - float(cue["timeline_start"]) - guard
        e = float(w["end"]) - float(cue["timeline_start"]) + guard
        r = DUCK_RAMP_S
        # trapezoid 0..1 over [s-r, s] up, [e, e+r] down
        parts.append(f"max(0,min(1,min((t-({s - r:.3f}))/{r},(({e + r:.3f})-t)/{r})))")
    if not parts:
        return "1"
    env = "max(" * (len(parts) - 1) + parts[0] + "".join(f",{x})" for x in parts[1:]) if len(parts) > 1 else parts[0]
    return f"1-(1-{lin:.4f})*({env})"


def _fades(cue: dict) -> tuple[float, float]:
    """(fade in, fade out) seconds: the cue's own when declared, else the global defaults."""
    return cue.get("fade_in_s", FADE_IN_S), cue.get("fade_out_s", FADE_OUT_S)


def _curve(cue: dict) -> str:
    """afade curve: equal-power ("qsin") on crossfades (bgm_cue_shaping), the smooth "hsin" elsewhere."""
    return str(cue.get("fade_curve") or "hsin")


def music_level_b_volumes(plan: dict, selection: dict, picture: Path) -> dict:
    """Music level B (bgm_cue_shaping.MUSIC_LEVEL_B, owner 2026-11-25): each cue carrying ``music_level`` gets the
    volume that puts it ``below_dialogue_lu`` under the episode's dialogue -- the dialogue measured on the picture
    being mixed (EBU R128 over every dialogue window of the plan), the cue on its own source over the placed
    length.  A measurement that fails keeps the authored volume (recorded).  Free; never raises."""
    cues = [c for c in plan.get("cues") or [] if c.get("music_level")]
    if not cues:
        return {}
    tools = str(ENGINE / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import s7_audio_smoothing as _smooth
    import bgm_cue_shaping as _shape
    out: dict = {"cues": {}}
    try:
        ffmpeg = _media.require_ffmpeg()
    except Exception as exc:  # noqa: BLE001
        return {"status": f"SKIPPED:{type(exc).__name__}", "cues": {}}
    spans = sorted({(round(float(w["start"]), 3), round(float(w["end"]), 3))
                    for c in plan.get("cues") or [] for w in c.get("dialogue_windows") or []
                    if w.get("source") != "VOICE_OVER" and float(w["end"]) - float(w["start"]) > 0.2})
    dialogue = None
    try:
        dialogue = _smooth.measure_spans(picture, list(spans), ffmpeg=ffmpeg)["integrated_loudness_lufs"] if spans else None
    except Exception as exc:  # noqa: BLE001
        out["dialogue_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    out["dialogue_lufs"] = dialogue
    for cue in cues:
        src = Path(selection["sources"][cue["source_key"]]["selected"])
        try:
            source_lufs = _smooth.measure_spans(src, [(0.0, float(cue["duration"]))],
                                                ffmpeg=ffmpeg)["integrated_loudness_lufs"]
        except Exception:  # noqa: BLE001
            source_lufs = None
        volume, basis = _shape.level_b_volume(source_lufs, dialogue, cue["music_level"], float(cue["volume"]))
        out["cues"][cue["cue_id"]] = {"volume": volume, "basis": basis, "source_lufs": source_lufs,
                                      "authored_volume": float(cue["volume"]),
                                      "target_lufs": (round(dialogue - float(cue["music_level"]["below_dialogue_lu"]), 2)
                                                      if dialogue is not None else None)}
    return out


def _cue_rows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"cue_id": c["cue_id"], "narrative_function": c["narrative_function"],
             "timeline_start": c["timeline_start"], "duration": c["duration"]} for c in plan["cues"]]


def _write_credits(p: "Paths", rows: list[dict[str, Any]]) -> None:
    """``<EP>_MUSIC_CREDITS.json`` / ``.txt`` beside the mix; nalu_pipeline copies both to deliverables."""
    record_path, text_path = (p.assembly / f"{p.episode}_MUSIC_CREDITS{ext}" for ext in (".json", ".txt"))
    if not rows:   # an earlier mix of this episode used the library, this one does not
        record_path.unlink(missing_ok=True); text_path.unlink(missing_ok=True)
        return
    record = _library.episode_credits(p.episode, rows)
    write_json(record_path, record)
    text_path.write_text(_library.credits_text(record), encoding="utf-8")


def _library_contract(p: "Paths", plan: dict[str, Any], selection: dict[str, Any],
                      rows: list[dict[str, Any]]) -> dict[str, Any]:
    first = selection["sources"][plan["cues"][0]["source_key"]]
    return {"source_type": "LIBRARY_PRIMARY", "license_status": "LIBRARY_TRACKS_CREDITED",
            "usage_mode": "SELECTIVE_NARRATIVE_CUES", "cues": _cue_rows(plan),
            "dialogue_duck_db": float(plan["cues"][0]["dialogue_duck_db"]),
            "music_id": rows[0]["id"], "music_ids": sorted({r["id"] for r in rows}),
            "source_sha256": first["selected_sha256"],
            "credits": str(p.assembly / f"{p.episode}_MUSIC_CREDITS.json"),
            "generations": selection["sources"], "stem": str(p.stem), "credits_charged": 0}


def _generated_contract(p: "Paths", plan: dict[str, Any], selection: dict[str, Any],
                        generated: list[str]) -> dict[str, Any]:
    key = next(iter(generated or selection["sources"]))
    first = selection["sources"][key]
    first_transaction = read_json(Path(str(first.get("transaction") or "")), {})
    paid_authority = (first_transaction.get("paid_authority")
                      if isinstance(first_transaction.get("paid_authority"), dict) else {})
    authorization_ref = str(paid_authority.get("authorization_ref") or "").strip()
    if not authorization_ref:
        raise SystemExit("BGM_TRANSACTION_PAID_AUTHORIZATION_MISSING")
    return {
        "source_type": "GENERATED_EPISODE_BGM", "license_status": "SELF_GENERATED_ACCOUNT_OWNED",
        "usage_mode": "SELECTIVE_NARRATIVE_CUES",
        "cues": _cue_rows(plan),
        "dialogue_duck_db": float(plan["cues"][0]["dialogue_duck_db"]),
        "generation_task_id": first.get("task_id") or "OFFLINE_TEST_NO_TASK",
        "generation_receipt": first.get("transaction") or "OFFLINE_TEST_NO_RECEIPT",
        "source_sha256": first["selected_sha256"],
        "credit_evidence": str(p.work / key / "CREDIT_EVIDENCE.json"),
        "generations": selection["sources"], "stem": str(p.stem),
        "authorization_ref": authorization_ref,
        "authorization_status": "BOUND_TO_GENERATION_TRANSACTION",
        "authorization_order_seq": paid_authority.get("order_seq"),
        "authorization_orders_sha256": paid_authority.get("orders_sha256"),
    }


def cmd_mix(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    plan = read_json(p.plan, {}); selection = read_json(p.selection, {})
    if plan.get("status") != "PASS" or selection.get("status") != "PASS":
        raise SystemExit("plan and qa must both be PASS before mix")
    source = Path(a.source)
    if not source.is_file():
        raise SystemExit(f"picture missing: {source}")
    out = Path(a.out)
    release = probe_duration(source)
    inputs = [str(source)]
    srcs = {}
    for key, row in selection["sources"].items():
        srcs[key] = len(inputs); inputs.append(row["selected"])
    level_b = music_level_b_volumes(plan, selection, source)
    filters, labels = [], []
    for i, cue in enumerate(plan["cues"]):
        idx = srcs[cue["source_key"]]
        dur = float(cue["duration"]); start = float(cue["timeline_start"])
        fin, fout = _fades(cue)
        if cue["cue_id"] in level_b.get("cues", {}):
            cue["volume"] = level_b["cues"][cue["cue_id"]]["volume"]
        filters.append(
            f"[{idx}:a]atrim=start=0:end={dur:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"afade=t=in:st=0:d={fin}:curve={_curve(cue)},afade=t=out:st={max(dur - fout, 0):.3f}:d={fout}:curve={_curve(cue)},"
            f"volume='{duck_expr(cue)}':eval=frame,volume={float(cue['volume']):.3f},"
            f"adelay={int(round(start * 1000))}|{int(round(start * 1000))}[c{i}]")
        labels.append(f"[c{i}]")
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
                   f"apad=whole_dur={release:.3f},atrim=duration={release:.3f},asetpts=N/SR/TB[stem]")
    filters.append("[stem]asplit=2[stem_out][stem_mix]")
    filters.append("[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[native]")
    filters.append("[native][stem_mix]amix=inputs=2:duration=first:normalize=0[aout]")
    argv = [_media.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"]
    for x in inputs:
        argv += ["-i", x]
    argv += ["-filter_complex", ";".join(filters),
             "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
             "-movflags", "+faststart", str(out),
             "-map", "[stem_out]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(p.stem_timeline)]
    run = subprocess.run(argv, capture_output=True, text=True, check=False)
    if run.returncode != 0 or not out.is_file():
        raise SystemExit("mix failed: " + (run.stderr or "")[-1500:])
    # solo stem for bgm_authenticity_gate: the music that actually plays (each cue's source segment, unity
    # gain, edge fades), concatenated without the silent gaps — the gate measures audible energy over the
    # whole file, and a selective score is silent for most of the runtime by design.
    solo_filters, solo_labels = [], []
    for i, cue in enumerate(plan["cues"]):
        idx = srcs[cue["source_key"]]; dur = float(cue["duration"])
        fin, fout = _fades(cue)
        solo_filters.append(f"[{idx}:a]atrim=start=0:end={dur:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                            f"aformat=sample_fmts=fltp:channel_layouts=stereo,afade=t=in:st=0:d={fin},"
                            f"afade=t=out:st={max(dur - fout, 0):.3f}:d={fout}[s{i}]")
        solo_labels.append(f"[s{i}]")
    solo_filters.append("".join(solo_labels) + f"concat=n={len(solo_labels)}:v=0:a=1[solo]")
    solo_argv = [_media.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"]
    for x in inputs:
        solo_argv += ["-i", x]
    solo_argv += ["-filter_complex", ";".join(solo_filters), "-map", "[solo]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(p.stem)]
    solo = subprocess.run(solo_argv, capture_output=True, text=True, check=False)
    if solo.returncode != 0 or not p.stem.is_file():
        raise SystemExit("solo stem failed: " + (solo.stderr or "")[-800:])
    # video stream must be bit-exact
    def vhash(path: Path) -> str:
        r = subprocess.run([_media.require_ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:v:0", "-c", "copy", "-f", "md5", "-"],
                           capture_output=True, text=True, check=False)
        return r.stdout.strip()
    if vhash(source) != vhash(out):
        out.unlink(missing_ok=True)
        raise SystemExit("video stream changed during mix")
    # AgentCut project: Audio.BGM track + bgm_contract (engine gates read these)
    project = read_json(p.project, {})
    clips = []
    for cue in plan["cues"]:
        row = selection["sources"][cue["source_key"]]
        clips.append({"id": f"{a.episode}-BGM-{cue['cue_id']}", "source": row["selected"], "start": cue["timeline_start"],
                      "in": 0.0, "duration": cue["duration"], "volume": cue["volume"],
                      "transitionIn": {"type": "fade", "duration": _fades(cue)[0]},
                      "transitionOut": {"type": "fade", "duration": _fades(cue)[1]},
                      "metadata": {"cue_role": cue["narrative_function"], "dialogue_present": cue["dialogue_present"],
                                   "dialogue_duck_db": cue["dialogue_duck_db"] if cue["dialogue_present"] else 0.0,
                                   "source_sha256": row["selected_sha256"]}})
    tracks = (project.setdefault("timeline", {})).setdefault("audioTracks", [])
    tracks[:] = [t for t in tracks if t.get("id") != "Audio.BGM"]
    tracks.append({"id": "Audio.BGM", "clips": clips})
    played = {c["source_key"] for c in plan["cues"]}
    library_rows = [{**row["library"], "cue_id": c["cue_id"]} for c in plan["cues"]
                    if (row := selection["sources"][c["source_key"]]).get("library")]
    generated = [k for k in selection["sources"] if not selection["sources"][k].get("library") and k in played]
    meta = project.setdefault("metadata", {})
    _write_credits(p, library_rows)
    if library_rows and not generated:
        meta["bgm_contract"] = _library_contract(p, plan, selection, library_rows)
    else:
        meta["bgm_contract"] = _generated_contract(p, plan, selection, generated)
    meta["bgm_cue_policy"] = {"mode": "SELECTIVE_NARRATIVE_CUES", **{k: v for k, v in plan["policy"].items() if k != "mode"},
                              "actual_cue_seconds": plan["actual_cue_seconds"], "actual_coverage_ratio": plan["actual_coverage_ratio"],
                              "actual_ambience_only_seconds": plan["actual_ambience_only_seconds"]}
    write_json(p.project, project)
    report = {"schema": "nalu.selective_bgm_mix.v1", "episode": a.episode, "recorded_at": now(),
              "source_picture": str(source), "source_sha256": sha256_file(source), "output": str(out),
              "output_sha256": sha256_file(out), "stem": str(p.stem), "stem_sha256": sha256_file(p.stem),
              "stem_timeline": str(p.stem_timeline), "stem_timeline_sha256": sha256_file(p.stem_timeline),
              "stem_note": "stem = cue-only solo music at unity gain (gate audibility); stem_timeline = placed, scaled and dialogue-ducked signal that was mixed",
              "video_stream_bit_exact": True, "cues": len(clips), "project_updated": str(p.project),
              **({"music_level_b": level_b} if level_b else {})}
    write_json(p.mix_report, report)
    print(json.dumps({"status": "PASS", "output": str(out), "stem": str(p.stem), "cues": len(clips)}, ensure_ascii=False))
    return 0


# ------------------------------------------------------------------------------- window isolation (music)
def _iso(ts: str):
    import datetime as _dt
    value = _dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=_dt.timezone.utc)


def _window_isolated_ledger(tx: dict, all_tx: list, statements: list) -> dict:
    """giggle.pro books GenerateMusic Pay/Refund rows with an EMPTY project_id (observed 2026-09-15, sunoV5), so the
    exact per-task query can never match a music task.  Fallback: the rows whose created_at (provider clock, UTC)
    fall inside THIS task's own submit window [intent_recorded_at, finished_at]; the episode's music tasks
    are submitted sequentially (the portable provider polls each to completion), so the windows never overlap.  The evidence is
    labelled PASS_WINDOW_ISOLATED_LEDGER_NET — a distinct label, never presented as the exact method."""
    import datetime as _dt
    # Half-open [intent, finished): generation calls are sequential, so windows do not overlap;
    # the Pay row is booked 1-2 s after intent (observed), so no leading slack is needed and none is allowed
    slack = _dt.timedelta(seconds=0)
    try:
        end_stamp = tx.get("finished_at") or tx.get("task_id_bound_at")
        start, end = _iso(tx["intent_recorded_at"]) - slack, _iso(end_stamp) + slack
    except Exception as exc:  # noqa: BLE001
        return {"status": "FAIL_WINDOW_TIMESTAMPS_MISSING", "error": str(exc), "net_charged_credits": None}
    for other in all_tx:
        if other.get("source_key") == tx.get("source_key") or not other.get("intent_recorded_at") \
                or not (other.get("finished_at") or other.get("task_id_bound_at")):
            continue
        o0 = _iso(other["intent_recorded_at"]) - slack
        o1 = _iso(other.get("finished_at") or other.get("task_id_bound_at")) + slack
        if o0 < end and start < o1:
            return {"status": "FAIL_WINDOW_OVERLAP", "overlaps": other.get("source_key"), "net_charged_credits": None}

    def _ts(row):
        return _dt.datetime.strptime(str(row.get("created_at")), "%Y-%m-%d %H:%M:%S").replace(tzinfo=_dt.timezone.utc)
    stamped = [r for r in statements if r.get("created_at")]
    if not stamped or min(_ts(r) for r in stamped) > start:
        return {"status": "FAIL_STATEMENT_PAGE_TOO_SHORT", "net_charged_credits": None}
    def _music_in(lo, hi):
        inside = [r for r in stamped if lo <= _ts(r) < hi]
        music = [r for r in inside if r.get("event_description") == "GenerateMusic" and r.get("event_type") in ("Pay", "Refund")]
        return inside, music, [r for r in music if r["event_type"] == "Pay"]

    # The fleet shares one Giggle account, so another device's GenerateMusic can be booked while this task
    # is still generating (E04 2026-11-11: own Pay 12:34:37, foreign Pay 12:35:12, finished 12:36:25).
    # The Pay row is booked at submit, before the response that binds the task id, so the submit->response
    # window [intent, task_id_bound_at + 3 s) is tried first; the wider generation window is the fallback.
    # Both still demand exactly one Pay row (fail closed).
    isolation = "SUBMIT_WINDOW"
    inside, music, pays = None, None, None
    if tx.get("task_id_bound_at"):
        try:
            narrow_end = min(end, _iso(tx["task_id_bound_at"]) + _dt.timedelta(seconds=3))
        except Exception:  # noqa: BLE001
            narrow_end = None
        if narrow_end is not None:
            n_inside, n_music, n_pays = _music_in(start, narrow_end)
            if len(n_pays) == 1:
                inside, music, pays, end = n_inside, n_music, n_pays, narrow_end
                isolation = "SUBMIT_RESPONSE_WINDOW"
    if pays is None:
        inside, music, pays = _music_in(start, end)
    other_events = sorted({str(r.get("event_description")) for r in inside if r not in music})
    if len(pays) != 1:
        return {"status": f"FAIL_WINDOW_PAY_ROW_COUNT_{len(pays)}", "statement_rows": music, "net_charged_credits": None}
    paid = sum(abs(float(r["credit"])) for r in pays)
    refunded = sum(abs(float(r["credit"])) for r in music if r["event_type"] == "Refund")
    net = paid - refunded
    status = "PASS_ZERO_REFUNDED" if net == 0 else ("PASS_CHARGED" if net > 0 else "INVALID_NEGATIVE_NET")
    return {"status": status, "isolation": isolation, "endpoint": "/api/v1/payment/credit-statements",
            "method": "WINDOW_ISOLATED_GENERATE_MUSIC_PAY_MINUS_REFUND", "task_id": tx.get("task_id"),
            "window_utc": [start.strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ")],
            "paid_credits": paid, "refunded_credits": refunded, "net_charged_credits": net,
            "matched_count": len(music), "statement_rows": music, "other_events_in_window": other_events,
            "note": "provider books GenerateMusic rows with empty project_id; the exact per-task query returned no row"}


# ----------------------------------------------------------------------------------------- reconcile
def cmd_reconcile(a: argparse.Namespace) -> int:
    """Credit provenance for every completed S6 music transaction.

    Prefer exact per-task Pay-minus-Refund.  Where the provider leaves the
    music project id empty, use the already documented sequential submit-window
    isolation and label it distinctly; never present that fallback as exact.
    """
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    if not os.environ.get("GIGGLE_API_KEY"):
        raise SystemExit("GIGGLE_API_KEY not set (read-only statement query)")
    sys.path.insert(0, str(ENGINE))
    from tools.giggle_credit_statements import fetch_task_credit_net_by_task_id, _get, STATEMENT_PATH  # type: ignore
    rows = []
    all_tx = []
    for path in (sorted(p.tx.glob("*.json")) if p.tx.is_dir() else []):
        row = read_json(path, {})
        if isinstance(row, dict):
            all_tx.append({**row, "source_key": path.stem})
    statements = None
    for tx_path in (sorted(p.tx.glob("*.json")) if p.tx.is_dir() else []):
        tx = read_json(tx_path, {})
        if tx.get("state") != "TERMINAL_COMPLETED" or not tx.get("task_id"):
            continue
        ledger = fetch_task_credit_net_by_task_id(str(tx["task_id"]))
        isolation = "EXACT_PROJECT_ID"
        if str(ledger.get("status")) == "INCOMPLETE" and not ledger.get("statement_rows"):
            if statements is None:
                # Paginate until the page reaches back before the EARLIEST submit
                # window in this episode's transaction set.  A single page-1 fetch
                # was the 2026-10-13 E11 blocker: the provider returns 100 rows per
                # page newest-first, and by the time S7 reconciled (17:22 on the
                # 13th) page 1 only reached back to 01:30 that day, while E11's
                # three music windows sat at 23:21-23:26 on the 12th.  The oldest
                # fetched row was therefore NEWER than every window start, and
                # `_window_isolated_ledger` refused with FAIL_STATEMENT_PAGE_TOO_SHORT
                # (fail closed, correctly) — the rows themselves were present, one
                # page further down.  Keep the fail-closed check: stopping early is
                # only allowed once the page basis is strictly older than the oldest
                # window start, and a page that comes back empty or short ends the
                # walk so the check can still refuse.
                def _window_start(row: dict):
                    try:
                        return _iso(row["intent_recorded_at"])
                    except Exception:  # noqa: BLE001 — a row without a usable stamp cannot bound the walk
                        return None

                starts = [value for value in (_window_start(row) for row in all_tx) if value is not None]
                earliest = min(starts) if starts else None
                statements = []
                for page in range(1, MAX_STATEMENT_PAGES + 1):
                    resp = _get(STATEMENT_PATH, {"page": page, "page_size": STATEMENT_PAGE_SIZE,
                                                 "project_id": ""})
                    if resp.get("code") != 200:
                        statements = []
                        break
                    page_rows = (resp.get("data") or {}).get("list") or []
                    statements.extend(page_rows)
                    stamps = [_dt.datetime.strptime(str(r.get("created_at")), "%Y-%m-%d %H:%M:%S")
                              .replace(tzinfo=_dt.timezone.utc)
                              for r in page_rows if r.get("created_at")]
                    if len(page_rows) < STATEMENT_PAGE_SIZE or not stamps:
                        break
                    if earliest is not None and min(stamps) <= earliest:
                        break
            ledger = {"exact_query": ledger,
                      **_window_isolated_ledger({**tx, "source_key": tx_path.stem}, all_tx, statements)}
            isolation = "SUBMIT_WINDOW"
        ok = str(ledger.get("status") or "").startswith("PASS_")
        label = "PASS_EXACT_ISOLATED_LEDGER_NET" if isolation == "EXACT_PROJECT_ID" else "PASS_WINDOW_ISOLATED_LEDGER_NET"
        net = ledger.get("net_credits", ledger.get("net_charged_credits"))
        tx["credit"] = {"net_charged_credits": net, "paid_credits": ledger.get("paid_credits"),
                        "refunded_credits": ledger.get("refunded_credits"), "statement_status": ledger.get("status"),
                        "isolation": isolation, "reconciled_at": now()}
        # The engine authenticity gate consumes ``files`` at receipt top level.
        # Keep the portable provider's canonical result untouched and expose the
        # same SHA-bound rows as a compatibility projection for that consumer.
        tx["files"] = _transaction_candidates(tx)
        write_json(tx_path, tx)
        source_key = tx_path.stem
        evidence = p.work / source_key / "CREDIT_EVIDENCE.json"
        write_json(evidence, {"schema": "nalu.bgm_credit_evidence.v1", "episode": a.episode, "task_id": tx["task_id"],
                              "status": label if ok else f"FAIL_{ledger.get('status')}", "isolation": isolation,
                              "net_charged_credits": net, "ledger": ledger, "recorded_at": now(),
                              "method": ("GET /api/v1/payment/credit-statements?project_id=<task_id>: Pay minus Refund for this task only"
                                         if isolation == "EXACT_PROJECT_ID" else
                                         "GET /api/v1/payment/credit-statements (newest-first pages, walked back past the earliest window start): GenerateMusic Pay minus Refund rows inside this "
                                         "task's own submit window; windows sequential and non-overlapping; provider leaves project_id empty for music")})
        rows.append({"source_key": source_key, "task_id": tx["task_id"], "status": ledger.get("status"),
                     "isolation": isolation, "net": net})
    cached_only = _series_cache_only(p)
    good = (bool(rows) or cached_only) and all(str(r["status"]).startswith("PASS_") for r in rows)
    print(json.dumps({"status": "PASS" if good else "FAIL", "rows": rows,
                      **({"series_cache": "ALL_SOURCES_REUSED_ZERO_CREDITS"} if cached_only and not rows else {})},
                     ensure_ascii=False))
    return 0 if good else 2


def _series_cache_only(p: "Paths") -> bool:
    """Every source of this episode's source plan was free -- from the music library or the series cache (WP5-C) --
    so there is nothing to reconcile."""
    plan = read_json(p.source_plan, {}) or {}
    gens = plan.get("generations") or []
    return bool(gens) and all(g.get("library") or (plan.get("series_cache") and from_series_cache(p, g, plan))
                              for g in gens)


def cmd_status(a: argparse.Namespace) -> int:
    p = Paths(a.episode, contract=a.contract, assembly=a.assembly, grouping=a.grouping,
              project=a.project, work=a.work, transactions=a.bgm_transactions_dir)
    contract = read_json(p.contract, {})
    bgm = (contract.get("audio_contract") or {}).get("bgm")
    mode = (bgm.get("mode") if isinstance(bgm, dict) else str(bgm)[:40]) if bgm else None
    print(json.dumps({"episode": a.episode, "declared_mode": mode,
                      "source_plan": p.source_plan.is_file(), "plan": p.plan.is_file(),
                      "selection": p.selection.is_file(), "stem": p.stem.is_file(),
                      "transactions": sorted(x.name for x in p.tx.glob("*.json")) if p.tx.is_dir() else []}, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("source-plan", cmd_source_plan), ("pending", cmd_pending),
                     ("generate", cmd_generate), ("verify", cmd_verify), ("plan", cmd_plan),
                     ("reconcile", cmd_reconcile), ("qa", cmd_qa), ("mix", cmd_mix),
                     ("status", cmd_status)):
        s = sub.add_parser(name)
        s.add_argument("--episode", required=True)
        s.add_argument("--contract", type=Path); s.add_argument("--assembly", type=Path)
        s.add_argument("--grouping", type=Path); s.add_argument("--project", type=Path)
        s.add_argument("--work", type=Path, help="candidate/transaction work dir override (offline tests)")
        s.add_argument("--bgm-transactions-dir", type=Path,
                       help="absolute private durable transaction directory; current portable runs pass scope/Episode")
        s.set_defaults(fn=fn)
        if name == "generate":
            s.add_argument("--paid", action="store_true")
        if name == "qa":
            s.add_argument("--candidate", action="append", default=[], help="offline test: explicit candidate files")
        if name == "mix":
            s.add_argument("--source", required=True); s.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        return a.fn(a)
    except _media.MediaToolBlocked as exc:
        print(str(exc), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
