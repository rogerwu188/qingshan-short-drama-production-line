#!/usr/bin/env python3
"""static_design_gate — Roger 2026-09-13: "编剧层设计了太多固定机位的静止段落，修改这个问题".

Free, offline.  Reads <EP>_GENERATION_CONTRACT_v1.json and checks the authored camera plans:

  R1  LOCKED motion_family share of all shots        <= locked_share_max (0.35)
  R2  no two consecutive LOCKED shots
  R3  every no-dialogue shot has camera motion (motion_family != LOCKED)
  R4  a LOCKED shot must carry dialogue and be <= locked_dialogue_seconds_max (5 s)
  R5  no more than same_axis_run_max (2) consecutive shots on the same axis + scale inside a scene
  R6  the first shot of the episode is not LOCKED
  R7  (seq=10) a no-dialogue shot >= 3 s must carry body-level motion in its action text or a moving camera
      family (ARC/TRACK/CRANE/HANDHELD): micro-motion under PUSH_IN/LOCKED measured as an unmotivated
      static hold (E02-VU-010)
  R8  (seq=10) a dialogue shot must last >= spoken_chars/cps + 0.5 s tail, rounded up to 0.5 s (E02-VU-029's last
      syllable was cut; seq=29 5a dropped the original 1.0 s lead, nalu_prompt_rules.DLG_LEAD_S = 0).  Korean /
      Japanese lines use the exact seq29 5a calculation (nalu_prompt_rules.dialogue_min_seconds), so R8's floor
      is 5a's floor; a line too long for the 5 s speaking unit is split by the writer, not stretched

CAMERA_GRAMMAR_V1 (line owner 2026-10-22; contracts declaring camera_grammar_policy=CAMERA_GRAMMAR_V1 only):
the forced-motion rules R1-R4/R6/R7 are REPORT_ONLY ("advisories"), and English dialogue is timed in words.

E01 (delivered under the old rules) is REPORT_ONLY; E02+ BLOCK on any failure of R1-R6.  R7/R8 are REPORT_ONLY
for E01/E02 (already generated; the E02 reroll shots were restaged by hand) and BLOCK from E03.
exit 0 PASS / REPORT_ONLY, 3 BLOCK, 2 unreadable.
"""
from __future__ import annotations
import argparse, json, sys, datetime
from pathlib import Path

import nalu_policy_profile as _policy_profile
if str(Path(__file__).resolve().parents[4] / "tools") not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parents[4] / "tools"))
import voice_over_narration as _vo  # V.O. lines are not in the video: R3/R4/R7/R8 judge in-video dialogue
import camera_grammar_policy as _cg

POLICY = {"locked_share_max": 0.35, "locked_dialogue_seconds_max": 5.0, "same_axis_run_max": 2,
          "authority": "Roger 2026-09-13 + SUPERVISOR_ORDERS seq=7 PACING_E02_PLUS"}
REPORT_ONLY_EPISODES = {"E01"}
#: CAMERA_GRAMMAR_V1: a LOCKED / slow push-in shot is a valid choice; these rules only advise.
ADVISORY_UNDER_GRAMMAR = {"R1", "R2", "R3", "R4", "R6", "R7"}
#: LOCKED_DIALOGUE_CAMERA_V1 (Roger 2026-10-30, E12 item 2): dialogue shots default to a locked camera, so the
#: forced-motion rules only advise; R9 (a dialogue shot moving without an authored move) and R10 (opposite
#: directions of one family inside a scene) BLOCK; from E13 R11 (a dialogue move authored without 「动机：…」)
#: BLOCKs too.  tools/locked_dialogue_camera_policy decides activation.
ADVISORY_UNDER_LOCKED_DIALOGUE = {"R1", "R2", "R3", "R4", "R6"}
_OPPOSITE_DIRECTIONS = ({"PUSH_IN", "PULL_OUT"}, {"LEFT_TO_RIGHT", "RIGHT_TO_LEFT"}, {"RISE", "FALL"},
                        {"CLOCKWISE", "COUNTERCLOCKWISE"})


def _locked_dialogue_active(contract: dict) -> bool:
    try:
        import locked_dialogue_camera_policy as _ldc
    except ModuleNotFoundError:
        try:
            from tools import locked_dialogue_camera_policy as _ldc  # type: ignore
        except ModuleNotFoundError:
            return False
    return _ldc.active(contract)


def _writer_motive_required(contract: dict) -> bool:
    try:
        import locked_dialogue_camera_policy as _ldc
    except ModuleNotFoundError:
        try:
            from tools import locked_dialogue_camera_policy as _ldc  # type: ignore
        except ModuleNotFoundError:
            return False
    return _ldc.writer_motive_required(contract)


def _move_without_motive(text: str | None) -> bool:
    try:
        from camera_move_lint import move_without_motive
    except ModuleNotFoundError:
        return False
    return move_without_motive(text)


def _authored_move(text: str | None) -> bool:
    try:
        from camera_move_lint import authored_move
    except ModuleNotFoundError:
        return True
    return authored_move(text)
R7R8_REPORT_ONLY_EPISODES = {"E01", "E02"}   # seq=10 rules; BLOCK from E03


def _fight_design(contract: dict) -> dict:
    try:
        import fight_design_gate as _fdg
    except ModuleNotFoundError:
        try:
            from tools import fight_design_gate as _fdg  # type: ignore
        except ModuleNotFoundError:
            return {"status": "UNAVAILABLE", "failures": []}
    return _fdg.evaluate(contract)


def _cp(shot: dict) -> dict:
    return ((shot.get("prompt_spec") or {}).get("camera_plan") or {})


def _motion_purpose_active(contract: dict) -> bool:
    """Whether the narrow (purposeful-motion) R3 applies to this episode.

    Same switch as the previs gate: an episode is affected only once it is
    listed in configs/EPISODE_PREVIS_V1.json or reaches enabled_from_episode,
    or the contract opts in itself.  Episodes already produced keep R3 as it
    was — the plan forbids retroactive rework, and a changed verdict on a paid
    episode would be exactly that.
    """
    try:
        import episode_previs
        return episode_previs.gate_active(
            str(contract.get("episode") or contract.get("episode_id") or ""), contract=contract)
    except Exception:  # noqa: BLE001 — no policy module means the locked behaviour
        return False


def _dialogue(shot: dict) -> bool:
    d = (shot.get("prompt_spec") or {}).get("dialogue")
    if isinstance(d, list):
        return any(str(x.get("text") if isinstance(x, dict) else x).strip() for x in d)
    return bool(str(d or "").strip())


def evaluate(contract: dict, policy: dict, *, current_policy: bool = False) -> dict:
    shots = list(contract.get("shots") or [])
    vo_entities = contract.get("character_entities") or []
    if _vo.voice_over_character_ids(vo_entities):
        # a VOICE_ONLY_NO_PLATE narrator's line never reaches the video model; its timing is the
        # S2 window rule (VOICE_OVER_WINDOW_TOO_SHORT), so these rules see in-video dialogue only
        language = _vo.contract_language(contract)
        shots = [
            {**sh, "prompt_spec": {**(sh.get("prompt_spec") or {}), "dialogue": _vo.in_video_dialogue(
                (sh.get("prompt_spec") or {}).get("dialogue"), vo_entities, language)}}
            if isinstance((sh.get("prompt_spec") or {}).get("dialogue"), str) else sh
            for sh in shots
        ]
    grammar = _cg.active(contract)  # CAMERA_GRAMMAR_V1: forced-motion rules only advise
    locked_dialogue = _locked_dialogue_active(contract)  # LOCKED_DIALOGUE_CAMERA_V1: same, plus R9/R10
    writer_motive = locked_dialogue and _writer_motive_required(contract)  # E13+: R11
    language = _vo.contract_language(contract) if grammar else "zh"
    declared_language = _vo.contract_language(contract)  # ja / ko timing does not depend on CAMERA_GRAMMAR_V1
    rows, failures, advisories = [], [], []
    prev_locked = False
    axis_run, prev_key, prev_scene = 0, None, None
    scene_family_direction: dict[tuple, str] = {}
    for i, sh in enumerate(shots):
        cp = _cp(sh)
        fam = str(cp.get("motion_family") or "").upper()
        locked = fam in ("", "LOCKED", "STATIC")
        dlg = _dialogue(sh)
        secs = float(sh.get("target_seconds") or 0)
        sid = sh.get("shot_id")
        row = {"shot_id": sid, "scene_id": sh.get("scene_id"), "motion_family": fam or "MISSING", "dialogue": dlg,
               "seconds": secs, "axis": cp.get("camera_side"), "scale": cp.get("shot_scale"), "flags": []}
        if i == 0 and locked:
            # P1.3 TODO (codex §2.5): when motion-purpose is active, check if opening
            # shot has clear motivation + body action, not just "it's locked".
            row["flags"].append("R6_OPENING_SHOT_LOCKED")
        if locked and prev_locked:
            # P1.3 TODO (codex §2.5): when motion-purpose is active, check if each
            # locked shot has motivation + body action, not just "two in a row".
            row["flags"].append("R2_CONSECUTIVE_LOCKED")
        if locked and not dlg:
            # R3 was originally "every no-dialogue shot must have camera motion".  The
            # production-line optimisation plan (2026-10-17) makes the intent more precise:
            # a locked camera on a no-dialogue shot is acceptable when a character is visibly
            # performing, but a shot with no dialogue AND no body-level motion AND a locked
            # camera has nothing to show for itself.  R7 (seq=10) already fires when
            # primary_action lacks body-level verbs for a no-dialogue shot >= 3 s.
            #
            # The narrower rule is gated on the previs policy so an episode already paid for
            # keeps its locked behaviour byte-for-byte: the plan is explicit that nothing is
            # reworked retroactively.  Episodes below the switch keep the original R3.
            if _motion_purpose_active(contract):
                ps_act = str(((sh.get("prompt_spec") or {}).get("action") or {}).get("primary_action") or "")
                try:
                    import nalu_prompt_rules as _npr_r3
                    has_body = any(v in ps_act for v in _npr_r3.BODY_VERBS)
                    is_moving = fam in _npr_r3.MOVING_CAMERA
                except Exception:  # noqa: BLE001
                    has_body, is_moving = False, False
                if not is_moving and not has_body:
                    row["flags"].append("R3_LOCKED_NO_DIALOGUE_NO_BODY_MOTION")
            else:
                row["flags"].append("R3_NO_DIALOGUE_SHOT_WITHOUT_CAMERA_MOTION")
        if locked and dlg and secs > policy["locked_dialogue_seconds_max"]:
            row["flags"].append(f"R4_LOCKED_DIALOGUE_SHOT_OVER_{policy['locked_dialogue_seconds_max']:g}S")
        if locked_dialogue:
            if dlg and not locked and not _authored_move(sh.get("camera") or cp.get("lens_intent")):
                row["flags"].append("R9_DIALOGUE_SHOT_MOVING_CAMERA_UNAUTHORED")
            # E13+: the writer owns the default — a dialogue move in the camera text needs its motive there too
            if writer_motive and dlg and _move_without_motive(sh.get("camera") or cp.get("lens_intent")):
                row["flags"].append("R11_DIALOGUE_MOVE_WITHOUT_WRITER_MOTIVE")
            direction = str(cp.get("motion_direction") or "").upper()
            if not locked and direction and direction != "NONE":
                seen = scene_family_direction.get((sh.get("scene_id"), fam))
                if seen and seen != direction and any({seen, direction} == pair for pair in _OPPOSITE_DIRECTIONS):
                    row["flags"].append(f"R10_CAMERA_DIRECTION_REVERSAL_IN_SCENE:{seen}->{direction}")
                scene_family_direction.setdefault((sh.get("scene_id"), fam), direction)
        # seq=10 root-cause rules (nalu_prompt_rules): R7 body motion for no-dialogue holds, R8 dialogue length
        try:
            import nalu_prompt_rules as npr
            ps = sh.get("prompt_spec") or {}
            act = str(((ps.get("action") or {}).get("primary_action")) or "")
            if not dlg and secs >= 3.0 and not any(v in act for v in npr.BODY_VERBS) \
                    and fam not in npr.MOVING_CAMERA:
                row["flags"].append("R7_NO_DIALOGUE_HOLD_WITHOUT_BODY_MOTION")
            # Korean / Japanese lines: the calculation seq29 5a uses (npr.dialogue_min_seconds), whether or not
            # the contract is CAMERA_GRAMMAR_V1 -- every speaker label stripped, syllables / characters at the
            # shot's speech_units_per_second (device 0080 KO-01 E01: R8 4.0 s vs 5a <= 2.5 s on one line)
            need = npr.dialogue_min_seconds(ps.get("dialogue"), sh.get("dialogue_delivery"),
                                            declared_language) if dlg else None
            if dlg and need is None:
                dtxt = ps.get("dialogue")
                dtxt = dtxt if isinstance(dtxt, str) else " ".join(
                    str(x.get("text") if isinstance(x, dict) else x) for x in (dtxt or []))
                dtxt = dtxt.split("：", 1)[1] if "：" in dtxt[:8] else dtxt
                cps = (sh.get("dialogue_delivery") or {}).get("chinese_characters_per_second")
                if language == "en":  # words, not letters (CAMERA_GRAMMAR_V1 contracts only)
                    dtxt = dtxt.split(":", 1)[1] if ":" in dtxt[:24] else dtxt
                    cps = (sh.get("dialogue_delivery") or {}).get("english_words_per_second")
                need = npr.min_dialogue_seconds(dtxt, cps, language)
            if dlg:
                if secs < need:
                    row["flags"].append(f"R8_DIALOGUE_SHOT_SHORTER_THAN_{need:g}S")
        except Exception as exc:  # noqa: BLE001 - the rule module is optional for old contracts
            row["flags"].append(f"R7R8_UNAVAILABLE:{type(exc).__name__}")
        # Staying on one side of the dialogue axis does not make a reverse
        # shot the same view. Under explicit camera grammar, distinguish the
        # actually framed cast; changing an offscreen speaker alone is not a
        # cut. Incomplete visibility evidence preserves the conservative key.
        framed_cast = ()
        if grammar:
            framed_cast = tuple(sorted({
                str(member.get("character_id"))
                for member in (sh.get("prompt_spec") or {}).get("cast") or []
                if member.get("first_frame_visible") is True
                and member.get("character_id")
                and str(member.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"
            }))
        key = (sh.get("scene_id"), cp.get("camera_side"), cp.get("shot_scale"), framed_cast)
        # CAMERA_GRAMMAR_V1 monologue group: a same-take continuation (CONTINUOUS_ACTION, same setup) is one
        # fixed-camera take with the previous shot, not another cut on the same axis (lab 化神 E01 2026-11-02)
        same_take = (grammar and sh.get("scene_id") == prev_scene and key == prev_key
                     and str(sh.get("incoming_transition_mode") or "").strip().upper() == "CONTINUOUS_ACTION")
        if same_take:
            pass
        elif sh.get("scene_id") == prev_scene and key == prev_key:
            axis_run += 1
        else:
            axis_run = 1
        if axis_run > policy["same_axis_run_max"]:
            row["flags"].append("R5_SAME_AXIS_SCALE_RUN")
        prev_key, prev_scene, prev_locked = key, sh.get("scene_id"), locked
        rows.append(row)
        report_only = (
            not current_policy
            and str(contract.get("episode") or contract.get("episode_id") or "")
            in R7R8_REPORT_ONLY_EPISODES
        )
        for f in row["flags"]:
            if report_only and (f.startswith("R7_") or f.startswith("R8_")):
                continue
            code = f.split("_", 1)[0]
            soft = (grammar and code in ADVISORY_UNDER_GRAMMAR) or (locked_dialogue and code in ADVISORY_UNDER_LOCKED_DIALOGUE)
            (advisories if soft else failures).append(f"{sid}:{f}")
    locked_n = sum(1 for r in rows if r["motion_family"] in ("LOCKED", "STATIC", "MISSING"))
    share = round(locked_n / len(rows), 3) if rows else 0.0
    if rows and share > policy["locked_share_max"]:
        # P1.3 TODO (codex §2.5): when motion-purpose is active, R1 should count
        # locked shots WITHOUT valid motivation + body action, not all locked shots.
        (advisories if (grammar or locked_dialogue) else failures).insert(0, f"R1_LOCKED_SHARE_{share}_OVER_{policy['locked_share_max']}")
    # FIGHT_DESIGN_V1 (Roger 2026-11-07「以后的打斗片段，生产线都能学会怎么生产」): the E14/E15 fight shapes —
    # locked COMBAT shots, tactical lines inside the exchange, narrated fight scenes, exchanges too short to be
    # their own unit, fighters facing the lens, uncarded weapons — BLOCK here, before any keyframe is paid.
    fight = _fight_design(contract)
    if fight.get("status") == "BLOCK":
        failures.extend(f"FD_{row['code']}:{row.get('shot_id') or row.get('scene_id') or ','.join(row.get('shot_ids') or [])}"
                        for row in fight["failures"])
    result = {"shot_count": len(rows), "locked_count": locked_n, "locked_share": share, "rows": rows, "failures": failures,
              "fight_design": fight}
    if grammar:
        result.update({"camera_grammar_policy": _cg.POLICY_ID, "advisories": advisories})
    if locked_dialogue:
        result.update({"locked_dialogue_camera_policy": "LOCKED_DIALOGUE_CAMERA_V1", "advisories": advisories})
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--contract", required=True)
    ap.add_argument("--episode", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--policy-json", default=None, help="override thresholds (JSON object)")
    a = ap.parse_args()
    policy = dict(POLICY)
    if a.policy_json:
        policy.update(json.loads(a.policy_json))
    try:
        contract = json.loads(Path(a.contract).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"UNREADABLE_CONTRACT:{exc}", file=sys.stderr)
        return 2
    current_policy = _policy_profile.is_current()
    ev = evaluate(contract, policy, current_policy=current_policy)
    mode = (
        "REPORT_ONLY"
        if not current_policy and a.episode in REPORT_ONLY_EPISODES
        else "BLOCKING"
    )
    status = "PASS" if not ev["failures"] else ("REPORT_ONLY_FAIL" if mode == "REPORT_ONLY" else "BLOCK")
    report = {"schema": "nalu.static_design_gate.v1", "gate_id": "NALU-STATIC-DESIGN-GATE", "episode": a.episode,
              "contract": str(Path(a.contract).resolve()), "mode": mode, "status": status,
              "policy_profile": _policy_profile.selected(), "policy": policy,
              **ev, "recorded_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": status, "locked_share": ev["locked_share"], "failures": len(ev["failures"])}))
    return 0 if status in ("PASS", "REPORT_ONLY_FAIL") else 3


if __name__ == "__main__":
    sys.exit(main())
