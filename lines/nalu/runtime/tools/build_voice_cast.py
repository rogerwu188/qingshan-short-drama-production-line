#!/usr/bin/env python3
"""build_voice_cast.py — seq=19 (E04 review, C1): the character → voice binding table with a
MEASURED pitch band per character, plus the pre-generation co-presence check.

This line has no TTS stage: lines are spoken natively by the video model from a 2-second
reference clip per character (S4).  E04 shipped nine distinct references and still came out
with three timbres, so the reference alone proves nothing about the take — the table built
here is what the post-generation F0 check (tools/voice_cast_gate.postcheck via
tools/final_cut_audience_detectors) measures against.

Inputs   runtime/voice_registry.json (rows: character_id, generation_voice_id|voice_id,
         local_reference wav), the generation contract (character_entities, shots cast per
         scene → co-presence), optional S4 brief report (timbre_brief).
Outputs  runtime/voice_cast.json  {schema qingshan.voice_cast.v1, characters{...}}
         <voice dir>/voice_cast_gate.json (precheck)
Exit     0 PASS, 3 REQUIRES_HUMAN (band overlap > 50 % between co-present characters —
         the line owner decides), 1 FAIL (shared voice id in a scene / unmeasurable reference).
"""
from __future__ import annotations
import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))
import nalu_paths as _np

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ENGINE = Path(f"{_np.ENGINE_ROOT}")
RUNTIME = Path(f"{_np.RUNTIME_ROOT}")
# the engine tools live with THIS code (lines/nalu/runtime/tools → repo root is 4 levels up);
# the deployed engine root is only a fallback
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.dialogue_voice_metrics import F0_METHOD, load_audio, measure_segments  # noqa: E402
from tools.voice_cast_gate import build_f0_band, precheck  # noqa: E402
import roger_gate_acceptance as _rga  # noqa: E402

SCHEMA = "qingshan.voice_cast.v1"
# Roger 2026-10-30 (E12 成片审看 1c): 同场对手戏的两个角色，参考基频中位数差必须 ≥ 40 Hz，
# 否则 S4 FAIL，不得进 S6。Absolute Hz, not the 15 % ratio: two low male voices 98/132 Hz
# pass the ratio rule and are still one voice to the ear.
MIN_COPRESENT_F0_DIFF_HZ = 40.0


def copresent_f0_matrix(characters: dict[str, Any], copresence: list[list[str]]) -> dict[str, Any]:
    """Pairwise reference-F0 separation of every co-present speaking pair (Hz)."""
    from itertools import combinations
    pairs: dict[tuple[str, str], dict[str, Any]] = {}
    for scene_index, scene in enumerate(copresence):
        present = sorted(c for c in scene if c in characters and characters[c].get("reference_f0_hz"))
        for a, b in combinations(present, 2):
            fa, fb = float(characters[a]["reference_f0_hz"]), float(characters[b]["reference_f0_hz"])
            row = pairs.setdefault((a, b), {"a": a, "b": b, "f0_a": fa, "f0_b": fb,
                                             "diff_hz": round(abs(fa - fb), 2),
                                             "pass": abs(fa - fb) >= MIN_COPRESENT_F0_DIFF_HZ, "scenes": []})
            row["scenes"].append(scene_index)
    rows = sorted(pairs.values(), key=lambda r: r["diff_hz"])
    return {"min_diff_hz": MIN_COPRESENT_F0_DIFF_HZ, "pairs": rows,
            "failures": [f"COPRESENT_F0_DIFF_BELOW_40HZ:{r['a']}:{r['b']}:{r['diff_hz']}" for r in rows if not r["pass"]]}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def scene_copresence(contract: dict[str, Any]) -> list[list[str]]:
    """Character ids that SPEAK in the same scene.  Only speaking roles can be confused by ear, so a
    silent bystander does not put its voice band in competition (D-42); the pair rule stays the
    report's: shared voice id → FAIL, band overlap > 50 % → REQUIRES_HUMAN."""
    scene_of_shot = {str(s.get("shot_id")): str(s.get("scene_id") or "") for s in contract.get("shots") or []}
    by_scene: dict[str, set[str]] = {}
    for row in (contract.get("audio_contract") or {}).get("dialogue_units") or []:
        scene = scene_of_shot.get(str(row.get("shot_id") or ""), "")
        cid = str(row.get("speaker_id") or "")
        if scene and cid.startswith("CHAR-"):
            by_scene.setdefault(scene, set()).add(cid)
    return [sorted(v) for _, v in sorted(by_scene.items()) if len(v) > 1]


def measure_reference_f0(wav: Path) -> dict[str, Any]:
    samples, sr = load_audio(wav)
    duration = len(samples) / float(sr)
    rows = measure_segments(samples, sr, [{"start": 0.0, "end": duration}])
    row = rows[0] if rows else {}
    return {"reference_f0_hz": row.get("f0_median_hz"), "reference_rms_dbfs": row.get("rms_dbfs"),
            "reference_duration_s": round(duration, 3), "reference_f0_method": F0_METHOD}


def historical_voice_provenance(row: dict[str, Any], episode: str,
                                voice_id: str, *, _depth: int = 0) -> dict[str, Any]:
    """Legacy missing first-lock stamps are not automatically historical evidence."""
    first = str(row.get("episode_first_locked") or "")
    if first == episode:
        return {"status": "NEW_THIS_EPISODE"}
    current_num, first_num = re.fullmatch(r"E(\d+)", episode), re.fullmatch(r"E(\d+)", first)
    if current_num and first_num and int(first_num[1]) >= int(current_num[1]):
        return {"status": "UNVERIFIED", "reason": "FIRST_LOCK_NOT_PRIOR_TO_EPISODE"}
    history = row.get("reference_revision_history")
    if history:
        # S4 deliberately snapshots the inherited provenance under previous_reference
        # when refreshing a sample. Walk only explicit same-voice, SHA-linked revisions.
        bad = {"status": "UNVERIFIED", "reason": "HISTORICAL_REFRESH_CHAIN_INVALID"}
        if _depth >= 32 or not isinstance(history, list) or not isinstance(history[-1], dict):
            return bad
        tail = history[-1]
        request, previous = tail.get("request"), tail.get("previous_reference")
        if not isinstance(request, dict) or not isinstance(previous, dict):
            return bad
        prior_voice = (previous.get("generation_voice_id") or previous.get("voice_id")
                       or previous.get("agentcut_voice_id") or previous.get("remote_asset_id"))
        cid = row.get("canonical_character_id") or row.get("character_id")
        prior_cid = previous.get("canonical_character_id") or previous.get("character_id")
        request_sha = str(tail.get("request_sha256") or "")
        current_sha, previous_sha = str(row.get("local_sha256") or ""), str(previous.get("local_sha256") or "")
        if (request.get("mode") != "REFRESH_SAME_VOICE" or not cid or cid != prior_cid
                or request.get("character_id") != cid
                or request.get("previous_voice_id") != voice_id or request.get("voice_id") != voice_id
                or prior_voice != voice_id or row.get("reference_revision") != request
                or not _rga.SHA256_RE.fullmatch(request_sha)
                or row.get("reference_revision_request_sha256") != request_sha
                or not _rga.SHA256_RE.fullmatch(current_sha) or not _rga.SHA256_RE.fullmatch(previous_sha)
                or tail.get("new_reference_sha256") != current_sha
                or request.get("previous_reference_sha256") != previous_sha):
            return bad
        prior_row = {**previous, "reference_revision_history": history[:-1]}
        proof = historical_voice_provenance(prior_row, episode, voice_id, _depth=_depth + 1)
        if proof.get("status") != "VERIFIED":
            return {**bad, "previous_provenance": proof}
        return {"status": "VERIFIED", "basis": "SAME_VOICE_REFERENCE_REFRESH_CHAIN",
                "revision_request_sha256": request_sha, "previous_reference_sha256": previous_sha,
                "new_reference_sha256": current_sha, "voice_id": voice_id, "previous_provenance": proof}
    if current_num and first_num:
        return {"status": "VERIFIED", "basis": "PRIOR_EPISODE_LOCK", "episode_first_locked": first}
    provenance = row.get("reuse_provenance") or {}
    if not isinstance(provenance, dict):
        return {"status": "UNVERIFIED", "reason": "HISTORICAL_REGISTRY_BINDING_MISSING"}
    source = Path(str(provenance.get("source_registry") or ""))
    expected = str(provenance.get("source_registry_sha256") or "")
    if not source.is_file() or not _rga.SHA256_RE.fullmatch(expected):
        return {"status": "UNVERIFIED", "reason": "HISTORICAL_REGISTRY_BINDING_MISSING"}
    try:
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            return {"status": "UNVERIFIED", "reason": "HISTORICAL_REGISTRY_SHA_MISMATCH"}
        registry = json.loads(raw)
        entity = str(provenance.get("source_entity_id") or "")
        if not entity or str(registry.get("episode_scope") or "") == episode:
            return {"status": "UNVERIFIED", "reason": "HISTORICAL_SOURCE_NOT_PRIOR"}
        matches = [r for r in registry.get("major_roles") or [] if isinstance(r, dict)
                   and entity in (r.get("entity_id"), r.get("character_id"))]
        for prior in matches:
            prior_voice = (prior.get("generation_voice_id") or prior.get("voice_id")
                           or prior.get("agentcut_voice_id") or prior.get("remote_asset_id"))
            if prior_voice == voice_id:
                return {"status": "VERIFIED", "basis": "SHA_BOUND_HISTORICAL_REGISTRY",
                        "source_registry_sha256": expected, "source_entity_id": entity,
                        "source_voice_id": prior_voice}
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {"status": "UNVERIFIED", "reason": "HISTORICAL_VOICE_NOT_MATCHED"}


def historical_pair_admission(report: dict[str, Any], cast: dict[str, Any], *,
                              episode: str, orders: list[dict[str, Any]],
                              expected_issuer: str, report_path: Path) -> None:
    """Add an admission overlay; never rewrite measured status/failures or thresholds."""
    bindings, records = [], []
    accepted: set[str] = set()
    blockers = list(report.get("failures") or []) + list(report.get("requires_human") or [])
    characters = cast["characters"]
    for pair in (report.get("copresent_f0_matrix") or {}).get("pairs") or []:
        ids = sorted([pair["a"], pair["b"]])
        refs = []
        for cid in ids:
            row = characters[cid]
            refs.append({"character_id": cid, **{k: row.get(k) for k in (
                "voice_id", "reference_sha256", "reference_sha256_matches_registry",
                "reference_f0_hz", "reference_f0_method", "f0_band_hz",
                "episode_first_locked", "historical_provenance")}})
        binding = {"schema": "qingshan.voice_cast_pair_binding.v1", "episode": episode,
                   "references": refs, "scene_indexes": sorted(pair["scenes"]),
                   "minimum_separation_hz": MIN_COPRESENT_F0_DIFF_HZ}
        digest = hashlib.sha256(json.dumps(binding, ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":")).encode("utf-8")).hexdigest()
        item = {"media_item_id": "VOICE_PAIR:" + ":".join(ids), "binding_sha256": digest,
                "binding": binding}
        bindings.append(item)
        pair_failures = [f for f in blockers if len(str(f).split(":")) >= 3
                         and sorted(str(f).split(":")[1:3]) == ids]
        order = _rga.find_historical_voice_pair_acceptance(
            orders, episode=episode, pair_binding=item, failing=pair_failures,
            expected_issuer=expected_issuer, engine_root=ENGINE)
        if order is None:
            continue
        record = _rga.acceptance_record(
            order, episode=episode, gate_id=_rga.VOICE_CAST_GATE, failing=pair_failures,
            media_sha256=digest, media_item_id=item["media_item_id"],
            gate_result_path=str(report_path))
        record.update({"gate_status_kept": report["status"], "pair_binding": binding,
                       "risk_disposition": "FINAL_AUDITION_REQUIRED", "audition_performed": False})
        records.append(record)
        accepted.update(pair_failures)
    remaining_failures = [f for f in report.get("failures") or [] if f not in accepted]
    remaining_human = [f for f in report.get("requires_human") or [] if f not in accepted]
    unresolved = bool(remaining_failures or remaining_human or report.get("unverified"))
    report.update({"historical_pair_bindings": bindings, "line_owner_acceptances": records,
                   "accepted_failures": [f for f in report.get("failures") or [] if f in accepted],
                   "accepted_requires_human": [f for f in report.get("requires_human") or [] if f in accepted],
                   "remaining_failures": remaining_failures, "remaining_requires_human": remaining_human,
                   "admission_status": ("PARTIALLY_ACCEPTED_BLOCKED" if records else "BLOCKED")
                   if unresolved else ("ACCEPTED_BY_LINE_OWNER" if records else report["status"])})


def build(episode: str, contract_path: Path, registry_path: Path, out_path: Path, report_path: Path,
          brief_path: Path | None = None, cps_baseline: float = 4.0, *,
          orders_path: Path | None = None, expected_latest_seq: int = 0,
          expected_issuer: str = "") -> dict[str, Any]:
    contract = read_json(contract_path, {}) or {}
    registry = read_json(registry_path, {}) or {}
    briefs: dict[str, str] = {}
    brief = read_json(brief_path, {}) if brief_path else {}
    for row in (brief or {}).get("characters") or (brief or {}).get("rows") or []:
        cid = str(row.get("character_id") or "")
        if cid and row.get("timbre_brief"):
            briefs[cid] = str(row["timbre_brief"])
    # only characters that SPEAK in this episode need a voice (a silent character has no reference)
    speakers = {str(r.get("speaker_id")) for r in (contract.get("audio_contract") or {}).get("dialogue_units") or []}
    wanted = {str(c.get("character_id")): c for c in contract.get("character_entities") or []
              if str(c.get("character_id")) in speakers}
    characters: dict[str, Any] = {}
    # Voice registries intentionally use compact legacy entity keys while the
    # v4 adapter uses canonical CHAR-* ids. Resolve through the scoped identity
    # registry first, then a suffix fallback for voice-only entities; never
    # drop a valid voice merely because the two identifiers use different eras.
    identity_registry = read_json(Path(os.environ.get("QINGSHAN_CHARACTER_REGISTRY") or
        (Path(os.environ.get("NALU_RUNTIME_ROOT", str(RUNTIME))) / "runtime/character_asset_registry.json")), {}) or {}
    aliases: dict[str, str] = {}
    for canonical, row in (identity_registry.get("characters") or {}).items():
        for key in (canonical, row.get("entity_id"), row.get("canonical_name"), row.get("display_name")):
            if key:
                aliases[str(key).strip().lower()] = canonical
    for canonical, row in wanted.items():
        keys = {canonical, row.get("voice_entity_id"), row.get("identity_reference_entity_id"),
                row.get("canonical_name")}
        # Compact provider keys such as e60_scholar / e41_liuquxing.
        for key in list(keys):
            if key:
                aliases.setdefault(str(key).strip().lower(), canonical)
    unmeasured: list[str] = []
    for row in registry.get("major_roles") or []:
        raw_cid = str(row.get("character_id") or "")
        cid = aliases.get(raw_cid.lower())
        if cid is None:
            compact = raw_cid.lower().removeprefix("e60_").removeprefix("e41_")
            compact_key = compact.replace("_", "")
            cid = next((wanted_id for wanted_id in wanted
                        if compact_key in wanted_id.lower().replace("char-", "").replace("-", "")), None)
        if cid not in wanted or row.get("status") != "LOCKED_PRODUCTION_READY":
            continue
        # Legacy/native references may not have an AgentCut generation_voice_id;
        # their provider-registered remote_asset_id is the actual SD2 voice
        # binding and is unique enough for the cast gate.  Treat it as the
        # measured voice identity instead of declaring a valid inherited voice
        # missing.
        voice_id = (row.get("generation_voice_id") or row.get("voice_id")
                    or row.get("agentcut_voice_id") or row.get("remote_asset_id"))
        local = Path(str(row.get("local_reference") or ""))
        entry: dict[str, Any] = {"voice_id": voice_id, "rate_cps_baseline": cps_baseline,
                                 "timbre_brief": briefs.get(cid) or row.get("voice_selection") or "",
                                 "reference_entity_id": row.get("entity_id"),
                                 "reference_sha256": row.get("local_sha256"),
                                 "episode_first_locked": row.get("episode_first_locked")}
        if local.is_file():
            try:
                actual_sha = hashlib.sha256(local.read_bytes()).hexdigest()
                entry["reference_sha256"] = actual_sha
                entry["reference_sha256_matches_registry"] = actual_sha == row.get("local_sha256")
                entry["historical_provenance"] = historical_voice_provenance(row, episode, voice_id)
                entry.update(measure_reference_f0(local))
            except Exception as exc:  # noqa: BLE001
                entry["measurement_error"] = f"{type(exc).__name__}: {exc}"
        f0 = entry.get("reference_f0_hz")
        if f0:
            entry["f0_band_hz"] = build_f0_band(float(f0))
        else:
            unmeasured.append(cid)
        # casting gender (2026-11-20, JA-01 E02: a woman locked to a young man's system voice; nothing recorded
        # either gender): the character's and the voice's gender with their evidence, and the check's status
        try:
            import voice_gender as _vg  # same directory
            ch = _vg.character_gender(wanted.get(cid))
            vg = _vg.voice_gender(voice_id, voice_name=row.get("voice_name"), row=row, f0=f0)
            entry.update({"gender": ch.get("gender"), "gender_basis": ch.get("basis"),
                          "voice_gender": vg.get("gender"), "voice_gender_basis": vg.get("basis"),
                          "casting_gender_check": _vg.casting_check(ch, vg)["status"]})
        except Exception as exc:  # noqa: BLE001 - advisory only
            entry["casting_gender_check"] = f"ERROR:{type(exc).__name__}"
        characters[cid] = entry
    cast = {"schema": SCHEMA, "episode": episode, "generated_at": now(),
            "source_registry": str(registry_path), "band_rule": "reference F0 median ±15 %",
            "characters": characters}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(cast, ensure_ascii=False, indent=2), encoding="utf-8")
    missing = sorted(set(wanted) - set(characters))
    if unmeasured or missing:
        report = {"schema": "qingshan.voice_cast_gate.v1", "episode": episode, "status": "FAIL",
                  "failures": [f"VOICE_REFERENCE_F0_UNMEASURABLE:{c}" for c in unmeasured]
                              + [f"VOICE_CAST_CHARACTER_MISSING:{c}" for c in missing],
                  "requires_human": [], "unverified": [], "voice_cast": str(out_path)}
    else:
        report = precheck({"schema": SCHEMA, "characters": {k: {kk: vv for kk, vv in v.items()
                                              if kk in ("voice_id", "f0_band_hz", "rate_cps_baseline", "timbre_brief")}
                                          for k, v in characters.items()}},
                          scene_copresence(contract),
                          # S4 stamps episode_first_locked when it locks a voice; a legacy row without
                          # the stamp cannot be told apart and is not judged as newly cast
                          new_characters=[cid for cid, row in characters.items()
                                          if str(row.get("episode_first_locked") or "") == episode])
        report.update({"schema": "qingshan.voice_cast_gate.v1", "episode": episode, "voice_cast": str(out_path),
                       "scene_copresence": scene_copresence(contract)})
    # Roger 2026-10-30: absolute ≥40 Hz separation per co-present pair is a hard FAIL, whatever the
    # ratio/overlap verdicts above said (no advisory, no line-owner default acceptance here).
    matrix = copresent_f0_matrix(characters, scene_copresence(contract))
    report["copresent_f0_matrix"] = matrix
    # Owner 2026-11-04 (lab 化神 E03/E04): the 40 Hz hard rule forced recasting locked voices and WORLD pitch shifts
    # that crackled; E04 without them sounded better.  Default: co-present voices must be DISTINCT provider voices;
    # the F0 gap is still measured and reported as advisory.  NALU_VOICE_COPRESENT_RULE=F0_40HZ restores the old rule.
    if str(os.environ.get("NALU_VOICE_COPRESENT_RULE") or "TIMBRE_DISTINCT").strip().upper() != "F0_40HZ":
        same = [f"COPRESENT_SAME_VOICE_ID:{r['a']}:{r['b']}" for r in matrix["pairs"]
                if characters.get(r["a"], {}).get("voice_id")
                and characters[r["a"]].get("voice_id") == characters.get(r["b"], {}).get("voice_id")]
        matrix["rule"] = "TIMBRE_DISTINCT"
        matrix["advisories"], matrix["failures"] = matrix["failures"], same
    # advisory (the S4 casting check recasts a MISMATCH before generation; anything left is reported, never blocks)
    report["voice_gender_flags"] = [f"VOICE_GENDER_{row['casting_gender_check']}:{cid}:{row.get('gender')}:"
                                    f"{row.get('voice_gender')}:{row.get('reference_f0_hz')}"
                                    for cid, row in characters.items()
                                    if row.get("casting_gender_check") in ("MISMATCH", "REVIEW")]
    if matrix["failures"]:
        report["failures"] = list(report.get("failures") or []) + matrix["failures"]
        report["status"] = "FAIL"
    orders = (_rga._orders(orders_path, expected_latest_seq=expected_latest_seq, engine_root=ENGINE)
              if orders_path and expected_latest_seq > 0 and expected_issuer else [])
    historical_pair_admission(report, cast, episode=episode, orders=orders,
                              expected_issuer=expected_issuer, report_path=report_path)
    report["generated_at"] = now()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--episode", required=True)
    ap.add_argument("--contract", type=Path, required=True)
    ap.add_argument("--registry", type=Path, default=RUNTIME / "runtime" / "voice_registry.json")
    ap.add_argument("--brief", type=Path)
    ap.add_argument("--out", type=Path, default=RUNTIME / "runtime" / "voice_cast.json")
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--orders", type=Path, default=os.environ.get("NALU_SUPERVISOR_ORDERS_PATH"))
    ap.add_argument("--latest-order-seq", type=int, default=os.environ.get("NALU_LATEST_ORDER_SEQ", "0"))
    ap.add_argument("--line-owner-id", default=os.environ.get("NALU_LINE_OWNER_ID", ""))
    args = ap.parse_args()
    report = build(args.episode, args.contract, args.registry, args.out, args.report, args.brief,
                   orders_path=args.orders, expected_latest_seq=args.latest_order_seq,
                   expected_issuer=args.line_owner_id)
    print(json.dumps({"status": report.get("status"), "failures": report.get("failures"),
                      "requires_human": report.get("requires_human"), "voice_cast": str(args.out),
                      "admission_status": report.get("admission_status"),
                      "remaining_failures": report.get("remaining_failures"),
                      "remaining_requires_human": report.get("remaining_requires_human")},
                     ensure_ascii=False))
    if report.get("admission_status") in ("PASS", "ACCEPTED_BY_LINE_OWNER"):
        return 0
    return 3 if report.get("status") == "REQUIRES_HUMAN" else 1


if __name__ == "__main__":
    sys.exit(main())
