#!/usr/bin/env python3
"""Fail-closed line-owner acceptance for a registered gate that remains FAIL.

An acceptance is not a waiver the producer can issue. The active line-owner
order must name the episode, gate and every failing detector, carry a confirmed
source receipt, and bind the current media by its exact SHA-256. Missing, null,
stale or item-mismatched media bindings are rejected.

The private order inbox is validated against the deployment-configured latest
sequence before candidates are considered. The gate result and its evidence
stay FAIL; the acceptance record explains why downstream work continued.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KIND = "GATE_FAIL_ACCEPTANCE"
ORDERS_SCHEMA = "supervisor_orders_v1"
RECEIPT_SCHEMA = "qingshan.line_owner_order_source_receipt.v1"
SHA256_RE = re.compile(r"[0-9a-f]{64}")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _orders(path: Path, *, expected_latest_seq: int,
            engine_root: Path | None = None,
            expected_issuer: str | None = None) -> list[dict[str, Any]]:
    """Read a current, uniquely sequenced private order inbox or return no authority."""
    try:
        resolved = Path(path).expanduser().resolve()
        if engine_root is not None:
            try:
                resolved.relative_to(Path(engine_root).expanduser().resolve())
            except ValueError:
                pass
            else:
                return []
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(payload, dict) or payload.get("_schema") != ORDERS_SCHEMA:
        return []
    rows = payload.get("orders")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return []
    seqs = [row.get("seq") for row in rows]
    if any(isinstance(seq, bool) or not isinstance(seq, int) or seq < 1 for seq in seqs):
        return []
    if len(seqs) != len(set(seqs)):
        return []
    latest = payload.get("latest_order_seq")
    if isinstance(latest, bool) or not isinstance(latest, int):
        return []
    if (max(seqs) if seqs else 0) != latest:
        return []
    if latest != expected_latest_seq:
        ok, _reason = newer_orders_self_acknowledging(
            rows, expected_latest_seq=expected_latest_seq,
            expected_issuer=(expected_issuer if expected_issuer is not None
                             else os.environ.get("NALU_LINE_OWNER_ID", "")), engine_root=engine_root)
        if not ok:
            return []
    return rows


def gate_acceptance_orders(path: Path, *, expected_latest_seq: int, engine_root: Path | None = None,
                           expected_issuer: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The inbox rows a NON-PAID gate acceptance may read, plus why (``_orders`` returns ``[]`` silently).

    Structural refusals stay total (unreadable, inside the engine, wrong schema, bad / duplicate seqs,
    ``latest_order_seq`` not the highest row).  The acknowledged-seq check exists so a newer order that changes
    SPENDING authority is never silently ignored -- a gate acceptance spends nothing, so when the inbox is ahead
    of the acknowledgement because of a paid / other row (device 1101 E19, 2026-11-21: the whole inbox read as
    empty at S7 although the receipted acceptance rows were valid), the gate still reads every acknowledged row
    and every newer row that is itself self-acknowledging (active, non-paid kind, expected issuer, valid
    receipt).  The un-acknowledged rows are named in the diagnosis and are never read here."""
    diag: dict[str, Any] = {"orders_path": str(path), "expected_latest_seq": expected_latest_seq}
    strict = _orders(path, expected_latest_seq=expected_latest_seq, engine_root=engine_root,
                     expected_issuer=expected_issuer)
    if strict:
        diag["inbox"] = "STRICT_OK"
        return strict, diag
    try:
        resolved = Path(path).expanduser().resolve()
        if engine_root is not None:
            try:
                resolved.relative_to(Path(engine_root).expanduser().resolve())
                diag["inbox"] = "REFUSED_INBOX_INSIDE_ENGINE_ROOT"
                return [], diag
            except ValueError:
                pass
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        diag["inbox"] = f"REFUSED_UNREADABLE:{type(exc).__name__}"
        return [], diag
    if not isinstance(payload, dict) or payload.get("_schema") != ORDERS_SCHEMA:
        diag["inbox"] = "REFUSED_SCHEMA"
        return [], diag
    rows = payload.get("orders")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        diag["inbox"] = "REFUSED_ROWS_NOT_OBJECTS"
        return [], diag
    seqs = [row.get("seq") for row in rows]
    if any(isinstance(seq, bool) or not isinstance(seq, int) or seq < 1 for seq in seqs) or len(seqs) != len(set(seqs)):
        diag["inbox"] = "REFUSED_BAD_OR_DUPLICATE_SEQ"
        return [], diag
    latest = payload.get("latest_order_seq")
    if not rows:
        diag["inbox"] = "EMPTY"
        return [], diag
    if isinstance(latest, bool) or not isinstance(latest, int) or max(seqs) != latest:
        diag["inbox"] = f"REFUSED_LATEST_ORDER_SEQ_FIELD_{latest}_NOT_HIGHEST_ROW_{max(seqs)}"
        return [], diag
    if not expected_issuer:
        diag["inbox"] = "REFUSED_LINE_OWNER_ID_NOT_SET"
        return [], diag
    if latest < (expected_latest_seq or 0):
        diag["inbox"] = f"REFUSED_INBOX_SEQ_{latest}_BELOW_ACKNOWLEDGED_{expected_latest_seq}"
        return [], diag
    kept, ignored = [], []
    for row in rows:
        if int(row.get("seq") or 0) <= (expected_latest_seq or 0):
            kept.append(row)
            continue
        ok, _why = newer_orders_self_acknowledging([row], expected_latest_seq=expected_latest_seq,
                                                   expected_issuer=expected_issuer, engine_root=engine_root)
        (kept if ok else ignored).append(row)
    diag.update(inbox="ACK_TRAILS_INBOX_GATE_READ", inbox_latest_seq=latest,
                ignored_unacknowledged_seqs=[r.get("seq") for r in ignored],
                note=("NALU_LATEST_ORDER_SEQ trails the inbox because of rows that need acknowledgement; gate "
                      "acceptances read only acknowledged and self-acknowledging non-paid rows"))
    return kept, diag


def acceptance_row_refusal(row: dict[str, Any], *, episode: str, gate_id: str, expected_issuer: str,
                           engine_root: Path | None = None) -> str | None:
    """Why ``row`` cannot be a GATE_FAIL_ACCEPTANCE for ``episode``/``gate_id`` (None = it can); the same
    checks ``find_acceptance`` applies before detectors and sha, named for the S7 diagnostics."""
    dec = row.get("decision") or {}
    if dec.get("kind") != KIND:
        return f"KIND_{dec.get('kind')}"
    if str(dec.get("episode") or "") != episode:
        return f"EPISODE_{dec.get('episode')}"
    if normalize_gate_id(dec.get("gate_id")) != normalize_gate_id(gate_id):
        return f"GATE_{dec.get('gate_id')}"
    if str(row.get("issued_by") or "") != expected_issuer:
        return f"ISSUER_{row.get('issued_by')}_NOT_{expected_issuer}"
    if str(row.get("status") or "") != "active":
        return f"STATUS_{row.get('status')}"
    if not str(row.get("id") or "").strip() or not str(row.get("order") or "").strip():
        return "MISSING_ID_OR_VERBATIM"
    if not _receipt_valid(row, expected_issuer=expected_issuer, engine_root=engine_root):
        return "SOURCE_RECEIPT_INVALID"
    return None


def bound_shas(decision: dict[str, Any]) -> dict[str | None, str]:
    """Every sha256 an order binds: ``{None: media_sha256, <item>: media_sha256_by_item[item], ...}``."""
    out: dict[str | None, str] = {}
    if SHA256_RE.fullmatch(str(decision.get("media_sha256") or "")):
        out[None] = str(decision["media_sha256"])
    by_item = decision.get("media_sha256_by_item")
    if isinstance(by_item, dict):
        for key, value in by_item.items():
            if SHA256_RE.fullmatch(str(value or "")):
                out[str(key)] = str(value)
    return out


# Kinds that can only admit or approve; none of them can grant, widen or revoke spending.
NON_PAID_ORDER_KINDS = frozenset({"GATE_FAIL_ACCEPTANCE", "STANDING_RULE", "S8_APPROVAL"})


def newer_orders_self_acknowledging(rows: list[dict[str, Any]], *, expected_latest_seq: int,
                                    expected_issuer: str,
                                    engine_root: Path | None = None) -> tuple[bool, str]:
    """May orders appended after the deployment's acknowledged seq be read without a manual ack?

    The acknowledged seq (NALU_LATEST_ORDER_SEQ) exists so a newer order that changes spending
    authority is never silently ignored.  Requiring a hand edit of that number for EVERY new
    order -- including a gate acceptance the line owner just signed -- stopped E11 twice
    (2026-10-09, 2026-10-11) with nothing to decide.  A newer row is self-acknowledging only when
    it is active, issued by the expected line owner with a valid source receipt, and of a kind
    that cannot grant, widen or revoke spending.  Anything else (a paid order, a revocation, an
    unknown kind, a bad receipt, an inbox below the acknowledged seq) still refuses.
    """
    if not expected_issuer:
        return False, "LINE_OWNER_ID_NOT_SET"
    latest = max((int(r.get("seq") or 0) for r in rows), default=0)
    if latest < expected_latest_seq:
        return False, f"INBOX_SEQ_{latest}_BELOW_ACKNOWLEDGED_{expected_latest_seq}"
    for row in rows:
        if int(row.get("seq") or 0) <= expected_latest_seq:
            continue
        dec = row.get("decision") or {}
        kind = str(dec.get("kind") or "")
        if (kind not in NON_PAID_ORDER_KINDS or dec.get("paid_requests_allowed")
                or str(row.get("status") or "") != "active"
                or str(row.get("issued_by") or "") != expected_issuer
                or not _receipt_valid(row, expected_issuer=expected_issuer, engine_root=engine_root)):
            return False, f"ORDER_SEQ_{row.get('seq')}_NEEDS_ACKNOWLEDGEMENT:{kind or 'UNKNOWN_KIND'}"
    return True, "NEWER_ORDERS_ARE_RECEIPTED_NON_PAID"


def _receipt_valid(order: dict[str, Any], *, expected_issuer: str,
                   engine_root: Path | None = None) -> bool:
    binding = order.get("source_receipt")
    if not isinstance(binding, dict):
        return False
    try:
        path = Path(str(binding.get("path") or "")).expanduser()
        if not path.is_absolute():
            return False
        path = path.resolve()
        if engine_root is not None:
            try:
                path.relative_to(Path(engine_root).expanduser().resolve())
            except ValueError:
                pass
            else:
                return False
        expected_sha = str(binding.get("sha256") or "")
        if not SHA256_RE.fullmatch(expected_sha) or not path.is_file() or _sha256(path) != expected_sha:
            return False
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return (
        isinstance(receipt, dict)
        and receipt.get("schema") == RECEIPT_SCHEMA
        and receipt.get("status") == "CONFIRMED"
        and str(receipt.get("issued_by") or "") == expected_issuer
        and receipt.get("order_seq") == order.get("seq")
        and str(receipt.get("order_id") or "") == str(order.get("id") or "")
        and str(receipt.get("verbatim") or "") == str(order.get("order") or "")
        and bool(str(receipt.get("recorded_at_utc") or "").strip())
    )


def _bound_sha(decision: dict[str, Any], media_item_id: str | None) -> str:
    if media_item_id is None:
        return str(decision.get("media_sha256") or "")
    by_item = decision.get("media_sha256_by_item")
    if not isinstance(by_item, dict):
        return ""
    return str(by_item.get(media_item_id) or "")


#: Spellings an order may carry for a registered gate id (normalised: upper case, ``_`` -> ``-``).  Device
#: agents record orders from the S7 blocker text, which names the blocker code, not the gate id (device 1101 E18
#: 2026-11-20 RELEASE_AUDIO_LEVELLING_FAILED; KO-01 camera-motion order recorded under the blocker name).
GATE_ID_ALIASES = {
    "RELEASE-AUDIO-LEVELLING-FAILED": "RELEASE-AUDIO-LOUDNESS",
    "RELEASE-AUDIO-LEVELLING": "RELEASE-AUDIO-LOUDNESS",
    "FINAL-CUT-CAMERA-MOTION-FAIL": "FINAL-CUT-CAMERA-MOTION",
    "FINAL-CUT-AUDIENCE-DETECTORS-FAIL": "FINAL-CUT-AUDIENCE-DETECTORS",
}


def normalize_gate_id(gate_id: Any) -> str:
    """One canonical spelling per gate: upper case, ``-`` separators, blocker-code aliases folded."""
    norm = str(gate_id or "").strip().upper().replace("_", "-")
    return GATE_ID_ALIASES.get(norm, norm)


def find_acceptance(orders: list[dict[str, Any]], *, episode: str, gate_id: str,
                    failing: list[str], media_sha256: str | None,
                    expected_issuer: str, media_item_id: str | None = None,
                    engine_root: Path | None = None) -> dict[str, Any] | None:
    """Return the newest source-receipted order with an exact current-media binding."""
    current_sha = str(media_sha256 or "")
    required = {str(value) for value in failing if str(value)}
    if (not expected_issuer or not required or len(required) != len(failing)
            or not SHA256_RE.fullmatch(current_sha)):
        return None
    match = None
    for row in orders:
        dec = row.get("decision") or {}
        if (str(row.get("issued_by") or "") != expected_issuer
                or str(row.get("status") or "") != "active"
                or not str(row.get("id") or "").strip()
                or not str(row.get("order") or "").strip()
                or dec.get("kind") != KIND
                or str(dec.get("episode") or "") != episode
                or normalize_gate_id(dec.get("gate_id")) != normalize_gate_id(gate_id)
                or not _receipt_valid(row, expected_issuer=expected_issuer,
                                      engine_root=engine_root)):
            continue
        allowed = {str(x) for x in dec.get("detectors") or [] if str(x)}
        if not required <= allowed:
            continue
        bound = _bound_sha(dec, media_item_id)
        if not SHA256_RE.fullmatch(bound) or bound != current_sha:
            continue
        if match is None or int(row.get("seq") or 0) > int(match.get("seq") or 0):
            match = row
    return match


def find_acceptance_any_binding(orders: list[dict[str, Any]], *, episode: str, gate_id: str,
                                failing: list[str], media_sha256: str | None, expected_issuer: str,
                                media_item_ids: list[str | None],
                                engine_root: Path | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """``find_acceptance`` over several media-binding keys; returns ``(order, matched_item_id)``.

    The sha binding stays exact -- only the KEY the sha sits under may vary.  Each S7 gate historically
    looked under one engine-chosen key (``UNIT_LOUDNESS_OUT_OF_ROLE_RANGE``, ``camera_motion``, ``loudness``)
    that nothing told the recording agent, so an order bound under ``media_sha256`` or under the gate id
    matched in the read-only helper and never in the runner (device 1101 E18, 2026-11-20).  ``None`` in
    ``media_item_ids`` means the order's plain ``decision.media_sha256``."""
    seen: set[Any] = set()
    for item in media_item_ids:
        if item in seen:
            continue
        seen.add(item)
        order = find_acceptance(orders, episode=episode, gate_id=gate_id, failing=failing,
                                media_sha256=media_sha256, expected_issuer=expected_issuer,
                                media_item_id=item, engine_root=engine_root)
        if order is not None:
            return order, item
    return None, None


def acceptance_record(order: dict[str, Any], *, episode: str, gate_id: str,
                      failing: list[str], media_sha256: str | None,
                      gate_result_path: str, media_item_id: str | None = None) -> dict[str, Any]:
    current_sha = str(media_sha256 or "")
    dec = order.get("decision") or {}
    bound_sha = _bound_sha(dec, media_item_id)
    if not SHA256_RE.fullmatch(current_sha) or bound_sha != current_sha:
        raise ValueError("acceptance record requires the exact current media sha256 bound by the order")
    return {
        "schema": "qingshan.line_owner_gate_acceptance.v2",
        "episode": episode, "gate_id": gate_id,
        "gate_status_kept": "FAIL",
        "accepted_detectors": sorted(failing),
        "order_seq": order.get("seq"), "order_id": order.get("id"),
        "issued_by": order.get("issued_by"), "order_verbatim": order.get("order"),
        "order_ts_utc": order.get("ts_utc"),
        "source_receipt": order.get("source_receipt"),
        "media_item_id": media_item_id,
        "media_sha256": current_sha,
        "media_sha256_bound_by_order": bound_sha,
        "gate_result": gate_result_path,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "self_issued": False,
        "note": "The gate row stays FAIL with its evidence; the stage continued on this explicit line-owner order only.",
    }


VOICE_CAST_GATE = "VOICE-CAST-PREGEN"
HISTORICAL_VOICE_SCOPE = "HISTORICAL_REFERENCE_PITCH_PROXIMITY"
HISTORICAL_PITCH_DETECTORS = frozenset({
    "F0_MEDIAN_SEPARATION_LT_40HZ", "COPRESENT_F0_DIFF_BELOW_40HZ",
    "F0_BAND_OVERLAP_REQUIRES_HUMAN",
})


def find_historical_voice_pair_acceptance(
        orders: list[dict[str, Any]], *, episode: str, pair_binding: dict[str, Any],
        failing: list[str], expected_issuer: str,
        engine_root: Path | None = None) -> dict[str, Any] | None:
    """Accept only explicitly named historical pairs, never new voices or shared ids.

    The caller measures and hashes the actual reference bytes and verifies historical
    provenance before constructing this binding. The ordinary receipted-order verifier
    still binds the exact pair digest; this is a risk decision, not a claimed audition.
    """
    binding = pair_binding.get("binding")
    if not isinstance(binding, dict):
        return None
    refs = binding.get("references")
    if (not isinstance(refs, list)
            or binding.get("schema") != "qingshan.voice_cast_pair_binding.v1"
            or binding.get("episode") != episode or len(refs) != 2
            or any(not isinstance(r, dict) for r in refs)):
        return None
    ids = sorted(str(r.get("character_id") or "") for r in refs)
    if (not all(ids) or len(set(ids)) != 2
            or any(r.get("episode_first_locked") == episode
                   or not isinstance(r.get("historical_provenance"), dict)
                   or r["historical_provenance"].get("status") != "VERIFIED"
                   or r.get("reference_sha256_matches_registry") is not True
                   or not SHA256_RE.fullmatch(str(r.get("reference_sha256") or ""))
                   for r in refs)
            or not all(r.get("voice_id") for r in refs)
            or refs[0]["voice_id"] == refs[1]["voice_id"]):
        return None
    item_id = "VOICE_PAIR:" + ":".join(ids)
    digest = hashlib.sha256(json.dumps(binding, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":")).encode("utf-8")).hexdigest()
    if (pair_binding.get("media_item_id") != item_id
            or pair_binding.get("binding_sha256") != digest or not failing):
        return None
    for failure in failing:
        fields = str(failure).split(":")
        if (len(fields) < 3 or fields[0] not in HISTORICAL_PITCH_DETECTORS
                or sorted(fields[1:3]) != ids):
            return None
    eligible = []
    for row in orders:
        dec = row.get("decision") or {}
        if not isinstance(dec, dict):
            continue
        historical_ids = dec.get("historical_character_ids")
        if (dec.get("scope_rule") == HISTORICAL_VOICE_SCOPE
                and isinstance(historical_ids, list)
                and all(isinstance(cid, str) for cid in historical_ids)
                and set(ids) <= set(historical_ids)
                and dec.get("risk_disposition") == "FINAL_AUDITION_REQUIRED"
                and dec.get("audition_performed") is False
                and not dec.get("paid_requests_allowed")):
            eligible.append(row)
    return find_acceptance(eligible, episode=episode, gate_id=VOICE_CAST_GATE,
                           failing=failing, media_sha256=digest, media_item_id=item_id,
                           expected_issuer=expected_issuer, engine_root=engine_root)


def failing_detectors(gate_result: dict[str, Any]) -> list[str]:
    """Detector names from a final-cut audience gate result."""
    names = [str(k) for k, v in (gate_result.get("detectors") or {}).items() if str(v) == "FAIL"]
    if names:
        return sorted(names)
    return sorted({str(f).split(":")[0] for f in gate_result.get("failures") or [] if str(f)})


# ---------------------------------------------------------------------------
# STANDING_RULE auto-acceptance (D-71, 2026-10-10)
#
# A GATE_FAIL_ACCEPTANCE order names each failing detector and binds the media sha it was
# issued against, so every regenerated keyframe needs a fresh signature.  Roger's
# 「同意，做吧」 to the redundancy plan asked for the other half: a policy signed ONCE,
# which the line applies itself and cites, instead of stopping per still.
#
# What he signed (seq=28, in his own words) was: 前景人物背对镜头、无脸可测；画内可见人物
# 余弦 0.64–0.87 全部通过.  That is a statement about a STILL and it is fully
# machine-derivable, so the rule re-derives it on every evaluation instead of binding a
# list of shas.  Three things must hold together:
#
#   1. an active, source-receipted STANDING_RULE from the line owner for this episode and
#      gate, carrying the NO_FACE_PIXELS_IN_STILL scope;
#   2. the still's ONLY failing registered gate is the identity gate — a still that also
#      fails scene / action / period is a different problem and stops the line;
#   3. every identity failure for the still is a NO-FACE-PIXELS code, AND every other
#      declared character measured a real PASS.  This is the part that keeps the rule from
#      becoming a way to wave through identity drift: a measured low cosine
#      (IDENTITY_BELOW_FAIL_THRESHOLD, BOUNDARY_REQUIRES_HUMAN, ...) is never a
#      no-face-pixels code, so a wrong face always stops the line for a human.
#
# Deliberately NOT part of the condition: parsing the contract's axis text.  Tested against
# the seven stills Roger actually accepted, a text rule recovered five — the contract words
# the same pose several ways (背对镜头 / 画右外 / 跟在身后).  A rule that covers five of
# seven is not a rule; the measurement is.
# ---------------------------------------------------------------------------

STANDING_KIND = "STANDING_RULE"
NO_FACE_PIXELS_SCOPE = "NO_FACE_PIXELS_IN_STILL"

#: Codes asserting the detector found no face pixels at all, which is the state this rule
#: covers.  A measured cosine that came back low is a different animal and is absent here
#: by design — never add a similarity code to this tuple.
NO_FACE_PIXELS_FAILURE_CODES = (
    "NO_EMBEDDING_SAMPLE_FOR_DECLARED_CHARACTER",
    "DECLARED_CHARACTER_FACE_NOT_FOUND",
)

#: ``FACE_COUNT_ZERO:<item_id>`` (keyframe_q1_builder, when InsightFace finds no face anywhere in the
#: still) is the same no-face state as the two codes above but names the ITEM, not a character, so it
#: cannot go in the character-keyed tuple: the regex would read the item id as a character id and the
#: unresolvable "character" would then count as a measured failure, which is exactly backwards.
#: Order 107 (E14, 2026-11-04) names FACE_COUNT_ZERO explicitly as a covered no-face-pixels code;
#: it excuses nobody by itself — the per-character excuse still has to come from a character-keyed
#: code — it only stops this still from being read as "a face was found and measured wrong".
STILL_NO_FACE_CODES = ("FACE_COUNT_ZERO",)

#: Codes that only COUNT what no-face already implies: with zero faces there are zero samples and
#: zero comparable canonical views, so a minimum over those counts is not independent evidence that
#: "a face was found and measured wrong".  They are not proof either way — they are consequences.
#: Counting them as measured failures made the rule read a by-design solo back view as an identity
#: drift (E14 VU-025, 2026-11-04).  A real low cosine is still a measured failure.
NO_FACE_COUNT_CONSEQUENCE_CODES = (
    "SAMPLE_FRAMES_BELOW_STILL_MINIMUM",
    "CANONICAL_VIEWS_BELOW_POLICY_MINIMUM",
)
NO_FACE_COUNT_CONSEQUENCE_RE = re.compile(
    r"(?:" + "|".join(NO_FACE_COUNT_CONSEQUENCE_CODES) + r"):")


def is_no_face_count_consequence(failure: str) -> bool:
    """A sample/view-count minimum that only restates the absence of any face."""
    return bool(NO_FACE_COUNT_CONSEQUENCE_RE.match(str(failure or "")))


NO_FACE_PIXELS_RE = re.compile(
    r"(?:" + "|".join(NO_FACE_PIXELS_FAILURE_CODES) + r"):(?:[A-Z0-9-]+:)?([A-Za-z0-9][A-Za-z0-9-]*)")

STILL_NO_FACE_RE = re.compile(r"(?:" + "|".join(STILL_NO_FACE_CODES) + r"):")


def still_has_no_face(failure: str) -> bool:
    """A failure asserting the still contains no face at all (``FACE_COUNT_ZERO:<item_id>``)."""
    return bool(STILL_NO_FACE_RE.match(str(failure or "")))


def no_face_pixels_character(failure: str) -> str | None:
    """The character a no-face-pixels failure names, else None.

    ``NO_EMBEDDING_SAMPLE_FOR_DECLARED_CHARACTER:CHAR-QINMING``
    ``DECLARED_CHARACTER_FACE_NOT_FOUND:E11-S01-01:CHAR-QINMING``

    The optional middle group is the item id, present in the second form only, so one
    pattern reads both.
    """
    found = NO_FACE_PIXELS_RE.search(str(failure or ""))
    return found.group(1).upper() if found else None


def find_standing_rule(orders: list[dict[str, Any]], *, episode: str, gate_id: str,
                       expected_issuer: str, engine_root: Path | None = None,
                       scope_rule: str = NO_FACE_PIXELS_SCOPE) -> dict[str, Any] | None:
    """Newest active source-receipted STANDING_RULE carrying ``scope_rule`` for this episode+gate."""
    if not expected_issuer:
        return None
    match = None
    for row in orders:
        dec = row.get("decision") or {}
        scope = dec.get("auto_accept_scope") or {}
        if (str(row.get("issued_by") or "") != expected_issuer
                or str(row.get("status") or "") != "active"
                or not str(row.get("id") or "").strip()
                or not str(row.get("order") or "").strip()
                or dec.get("kind") != STANDING_KIND
                or str(dec.get("episode") or "") != episode
                or str(dec.get("gate_id") or "") != gate_id
                or str(scope.get("rule") or "") != scope_rule
                or not str(scope.get("criteria_verbatim") or "").strip()
                or not _receipt_valid(row, expected_issuer=expected_issuer, engine_root=engine_root)):
            continue
        if match is None or int(row.get("seq") or 0) > int(match.get("seq") or 0):
            match = row
    return match


def standing_rule_condition(*, failed_gates: list[str], identity_failures: list[str],
                            identity_gate_id: str, decisions: list[dict[str, Any]],
                            declared_characters: list[str], render_style: str | None = None) -> dict[str, Any]:
    """Re-derive the NO_FACE_PIXELS_IN_STILL condition from one still's own measurements.

    ``identity_failures`` are the identity gate's raw failure codes, not "<item>:<char>"
    detector names.  The returned record carries both ``covered`` and the evidence the
    decision rested on, so the acceptance stays auditable without re-reading the media.
    """
    no_face = [str(f) for f in identity_failures if no_face_pixels_character(f)]
    # A still-level FACE_COUNT_ZERO asserts no face pixels anywhere: it excuses no character by
    # itself (the character excuse comes from the character-keyed code above), but it must not be
    # read as "a face was found and measured wrong".
    still_no_face = [str(f) for f in identity_failures if still_has_no_face(f)]
    count_consequences = [str(f) for f in identity_failures if is_no_face_count_consequence(f)]
    measured = [str(f) for f in identity_failures
                if not no_face_pixels_character(f) and not still_has_no_face(f)
                and not is_no_face_count_consequence(f)]
    excused = sorted({no_face_pixels_character(f) for f in no_face} - {None})
    decided = {str(d.get("character_id")): str(d.get("decision")) for d in decisions if d.get("character_id")}
    others = {cid: decided.get(cid, "NO_DECISION") for cid in declared_characters if cid not in excused}
    other_gates = sorted({str(g) for g in failed_gates if str(g) != identity_gate_id})
    condition = {
        "rule": NO_FACE_PIXELS_SCOPE,
        "identity_gate_failures": sorted(str(f) for f in identity_failures),
        "no_face_pixels_failures": no_face,
        "still_no_face_failures": still_no_face,
        "no_face_count_consequences": count_consequences,
        "excused_characters": excused,
        "other_declared_character_decisions": others,
        "other_failing_gates": other_gates,
        "declared_characters": sorted(declared_characters),
    }
    if str(render_style or "").strip().lower() == "anime":
        # render_style=anime: identity is the VLM character-consistency review, so a face-detector "no face pixels"
        # code is not evidence of anything and this rule never admits (or refuses) on it
        return {**condition, "covered": False, "render_style": "anime",
                "reason": "NO_FACE_RULE_NOT_APPLICABLE_RENDER_STYLE_ANIME"}
    if not no_face:
        return {**condition, "covered": False, "reason": "NO_NO_FACE_PIXELS_FAILURE"}
    if measured:
        # a face was found and did not measure up — a human decides, never this rule
        return {**condition, "covered": False, "reason": "MEASURED_IDENTITY_FAILURE_PRESENT",
                "measured_failures": sorted(set(measured))}
    if other_gates:
        return {**condition, "covered": False, "reason": "OTHER_REGISTERED_GATE_ALSO_FAILED"}
    # Every OTHER declared character must have been measured and passed.  "Other" is read literally:
    # when the excused characters are the whole cast of the still (E14 S12-03, Qinming walking away
    # from camera, nobody else in frame) there is no other face to measure, and demanding one made
    # the rule unusable for exactly the case it exists for.  A missing decision on a character who
    # is NOT excused is still not a pass.
    if sorted(set(others.values())) not in ([], ["PASS"]):
        return {**condition, "covered": False, "reason": "OTHER_DECLARED_CHARACTER_NOT_MEASURED_PASS"}
    return {**condition, "covered": True,
            "reason": "NO_FACE_PIXELS_AND_ALL_OTHER_DECLARED_CHARACTERS_PASSED"}


def standing_rule_acceptance(order: dict[str, Any], *, episode: str, gate_id: str,
                             excused_detectors: list[str], condition: dict[str, Any],
                             media_sha256: str, gate_result_path: str,
                             media_item_id: str | None = None) -> dict[str, Any]:
    """The record written when a STANDING_RULE — not a per-item signature — admits a still.

    ``media_sha256_admitted`` records which still was admitted; it is NOT what authorises the
    acceptance, because a regenerated frame is admissible under the same rule and is
    re-checked then.
    """
    scope = (order.get("decision") or {}).get("auto_accept_scope") or {}
    return {
        "schema": "qingshan.line_owner_standing_rule_acceptance.v1",
        "episode": episode, "gate_id": gate_id,
        "gate_status_kept": "FAIL",
        "accepted_detectors": sorted(excused_detectors),
        "order_seq": order.get("seq"), "order_id": order.get("id"),
        "issued_by": order.get("issued_by"), "order_verbatim": order.get("order"),
        "order_ts_utc": order.get("ts_utc"),
        "source_receipt": order.get("source_receipt"),
        "applied_rule": scope.get("rule"),
        "rule_criteria_verbatim": scope.get("criteria_verbatim"),
        "condition_verified": condition,
        "condition_source": "the still's own gate measurements, re-derived at evaluation time",
        "media_item_id": media_item_id,
        "media_sha256_admitted": str(media_sha256 or ""),
        # The engine's VIDEO start-frame gate (tools/shot_media_admission_gate.py:493-497) reads
        # line_owner_acceptance.media_sha256 and nothing else, and refuses every admission whose
        # record does not carry it.  A standing-rule record that only wrote media_sha256_admitted
        # therefore admitted the still for Q1 and then failed the video preflight with
        # Q1_START_FRAME_NOT_ADMITTED (E14 VU-025, 2026-11-04).  Same value, second key: it says
        # which still this record was written for, not that the rule is bound to it.
        "media_sha256": str(media_sha256 or ""),
        "media_sha256_binding": ("NOT_A_SHA_BINDING: the rule covers a condition, so a regenerated still "
                                 "is re-checked rather than inherited"),
        "gate_result": gate_result_path,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "self_issued": False,
        "note": ("Standing line-owner rule, not a per-frame signature: the gate row keeps its FAIL and its "
                 "evidence. A measured low-similarity identity failure, or any second failing gate, is "
                 "outside this rule and still stops the line."),
    }
