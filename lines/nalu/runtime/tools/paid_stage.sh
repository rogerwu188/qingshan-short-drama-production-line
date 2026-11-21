#!/bin/bash
# paid_stage.sh — the line's single, auditable entry point for PAID provider stages.
#
# WHY THIS EXISTS
# A paid stage needs the provider credential in the environment and the `--paid` flag.  Written
# out as a shell one-liner it is `cd … && set -a && source .env && … && nalu_pipeline.py run
# --paid`, which no permission rule can match narrowly: the command is a chain, it sources a
# file full of secrets, and the interesting part (`--paid`) is buried in the middle.  The result
# is that every paid step is either re-approved by hand or refused outright, and the line owner
# has to sit in the loop for work his standing order already authorised.
#
# This script collapses that into ONE argv with no shell operators and no visible secret access,
# so a permission rule can name exactly this entry point and nothing else.  It does not grant
# itself anything: the authorization it relies on is the line's own, checked at run time by
# materialize_paid_authorization.py (D-11) and nalu_budget_ledger.py, exactly as before.
#
# WHAT STILL GUARDS THE SPEND (none of it is bypassed here)
#   * the line owner's private order: sequence, episode scope, paid stages, model, rights basis,
#     confirmed source receipt, and paid_requests_allowed=true;
#   * configs-relative `generation.paid_requests_enabled` in the runtime's qingshan.json — the
#     second lock, independent of `--paid`;
#   * the per-episode credit cap (HARD_STOP at the order's cap; the ledger refuses before POST);
#   * the whole-batch prompt gate (K041) — every unit's keyframe and video prompt must be
#     registered with a reviewer PASS receipt whose SHA still matches the file;
#   * the durable transaction store, so a task fingerprint is never POSTed twice.
#
# USAGE
#   paid_stage.sh <EPISODE> <FROM_STAGE> <UNTIL_STAGE>
#   paid_stage.sh E11 S5 S5
#   paid_stage.sh E11 S6 S6
#   paid_stage.sh E11 S3 S3 --s3-subjects CHAR-A,CHAR-B
#       Narrow S3 to exactly these subject ids (e.g. base plates only). No permission is added;
#       the core still authorizes and deduplicates the filtered plan through its normal gates.
#   paid_stage.sh E11 S5 S5 --s5-repair-plan /absolute/path/repair-plan.json
#       Explicit failed-review-bound execution repair; not an authorisation or a new task key.
#
#   paid_stage.sh --check <EPISODE>            print the budget position, spend nothing
#
#   paid_stage.sh --status <EPISODE>
#       Free, no credentials: a few lines on in-flight work (paid lock holder, the last paid run's verdict and
#       log, each stage's status, the newest pipeline log line).  Use it instead of ps/pgrep/tail loops.
#
# OUTPUT (Codex cost, 2026-11-16): the pipeline's full output goes to
# $NALU_RUNTIME_ROOT/runtime/paid_runs/<EP>/<ts>_<label>.log; only its last NALU_PAID_STAGE_TAIL_LINES (30) lines
# and the log path are printed (NALU_PAID_STAGE_STREAM=1 streams everything as before).  A stage run ends with ONE
# line from paid_run_status.py: `NEXT: END_TURN_WAIT_FOR_TICK (...)` when the stage only waits on the provider
# (report WAITING_REMOTE and end the turn: the system tick re-runs this same command and resumes the producer when
# something needs judgement), or `NEXT: ACT (...)`.
#
#   paid_stage.sh <EPISODE> --isolate-reference <TASK_KEY>
#       Single-reference HopsAPI probes (low quality) for ONE S5 task whose request settled as the
#       zero-cost 424, through the S5 paid step (order, budget reservation, durable store); a reference
#       refused deterministically while others pass is declared in
#       $NALU_RUNTIME_ROOT/preproduction/<EP>/provider_reference_exclusions.json.
#       Free plan: nalu_pipeline.py isolate-reference --episode <EP> --task-key <KEY>   (no --paid)
#
#   paid_stage.sh <EPISODE> --ab-variant <variant_manifest.json>
#       ONE owner-approved A/B task written by tools/h3_constraint_ab_variant.py (--variant zh, the
#       default, or camera_lock_strict), through the same
#       guards as S6 (provenance + source unit, whole-batch prompt registration, D-11 for that one
#       task key, budget reservation against the cap, durable fingerprint store, credit statement +
#       ledger).  The clip goes to workflow/nalu/<EP>/video_ab/ and never enters assembly.
#       Free rehearsal: nalu_pipeline.py ab-variant --episode <EP> --variant <json>   (no --paid)
#
# Exit codes: 0 ok · 2 usage · 3 preflight refused (no spend, no POST attempted) · other = pipeline.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENGINE_ROOT="$(cd "$HERE/../../../.." && pwd)"
VENV="${NALU_VENV_PYTHON:-$ENGINE_ROOT/.qingshan-venv/bin/python}"

# SELF-DETACH (device …1485 JA-01 E01, 2026-11-19): a paid_stage.sh run started from the producer's exec tool
# was killed together with that tool's process group when the producer's turn ended -- three S6/S7 runs died
# mid-step with no exit line, no traceback and no OOM, while every run started under setsid finished.  The run
# therefore re-launches itself in its own session (setsid -w); this caller waits, prints its output and returns
# its exit code.  If the caller is killed the run carries on and the system tick follows it (paid lock + record).
# --status / --check stay in-process (free, instant).  NALU_PAID_STAGE_NO_DETACH=1 or no setsid: as before.
if [ "${NALU_PAID_STAGE_DETACHED:-0}" != "1" ] && [ "${NALU_PAID_STAGE_NO_DETACH:-0}" != "1" ] \
    && [ "${1:-}" != "--status" ] && [ "${1:-}" != "--check" ] && [ $# -ge 2 ] \
    && command -v setsid >/dev/null 2>&1; then
  DETACH_DIR="${NALU_RUNTIME_ROOT:-$HOME/nalu_runtime}/runtime/paid_runs/_detached"
  mkdir -p "$DETACH_DIR"
  DETACH_OUT="$DETACH_DIR/$(date -u +%Y%m%dT%H%M%SZ)_$$.out"
  : > "$DETACH_OUT"
  NALU_PAID_STAGE_DETACHED=1 setsid -w bash "${BASH_SOURCE[0]}" "$@" > "$DETACH_OUT" 2>&1 < /dev/null &
  DETACH_RC=0
  wait "$!" || DETACH_RC=$?
  cat "$DETACH_OUT"   # already capped (run_capped): the tail, the full-log path and the NEXT line
  exit "$DETACH_RC"
fi

die() { printf 'paid_stage: %s\n' "$*" >&2; exit "${2:-3}"; }

usage() {
  printf 'usage: paid_stage.sh <EPISODE> <FROM_STAGE> <UNTIL_STAGE>\n' >&2
  printf '       paid_stage.sh <EPISODE> S3 S3 --s3-subjects <ID[,ID...]>\n' >&2
  printf '       paid_stage.sh <EPISODE> S5 S5 --s5-repair-plan <absolute-plan-path>\n' >&2
  printf '       paid_stage.sh --check <EPISODE>\n' >&2
  printf '       paid_stage.sh --status <EPISODE>\n' >&2
  printf '       paid_stage.sh <EPISODE> --ab-variant <variant_manifest.json>\n' >&2
  printf '       paid_stage.sh <EPISODE> --isolate-reference <TASK_KEY>\n' >&2
  exit 2
}

[ $# -ge 2 ] || usage
CHECK_ONLY=0
AB_VARIANT=""
S3_SUBJECT_ARGS=()
S5_REPAIR_ARGS=()
ISOLATE_TASK=""
if [ "$1" = "--status" ]; then
  [ $# -eq 2 ] || usage
  case "$2" in E[0-9][0-9]) ;; *) die "episode must look like E11, got '$2'" 2 ;; esac
  PY="$VENV"; [ -x "$PY" ] || PY=python3
  exec "$PY" "$HERE/paid_run_status.py" status --episode "$2"
elif [ "$1" = "--check" ]; then
  [ $# -eq 2 ] || usage
  CHECK_ONLY=1; EPISODE="$2"
elif [ "$2" = "--isolate-reference" ]; then
  [ $# -eq 3 ] && [ -n "$3" ] || usage
  case "$3" in *[!A-Za-z0-9_.-]*|-*) usage ;; esac
  EPISODE="$1"; ISOLATE_TASK="$3"
elif [ "$2" = "--ab-variant" ]; then
  [ $# -eq 3 ] && [ -n "$3" ] || usage
  EPISODE="$1"; AB_VARIANT="$3"
else
  [ $# -eq 3 ] || [ $# -eq 5 ] || usage
  case "$2" in S[1-8]) ;; *) usage ;; esac
  case "$3" in S[1-8]) ;; *) usage ;; esac
  EPISODE="$1"; FROM_STAGE="$2"; UNTIL_STAGE="$3"
  [ "${FROM_STAGE#S}" -le "${UNTIL_STAGE#S}" ] || usage
  if [ $# -eq 5 ]; then
    if [ "$FROM_STAGE" = S5 ] && [ "$UNTIL_STAGE" = S5 ] && [ "$4" = --s5-repair-plan ]; then
      [[ "$5" = /* ]] && [ -f "$5" ] || usage
      S5_REPAIR_ARGS=(--s5-repair-plan "$5")
    else
      [ "$FROM_STAGE" = S3 ] && [ "$UNTIL_STAGE" = S3 ] && [ "$4" = --s3-subjects ] || usage
    # One literal comma-separated value: no shell syntax, paths, blanks, empty ids or
    # option injection. Do not split/rewrite it before forwarding to argparse.
    [[ "$5" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*(,[a-zA-Z0-9][a-zA-Z0-9_.-]*)*$ ]] || usage
      S3_SUBJECT_ARGS=(--s3-subjects "$5")
    fi
  fi
fi
case "$EPISODE" in E[0-9][0-9]) ;; *) die "episode must look like E11, got '$EPISODE'" 2 ;; esac

# The credential and the authority coordinates normally sit in .env.  Load it only when they are
# not already in the environment: a deployment that injects them per-process (for example an agent
# runtime whose settings carry an `env` block) then never has this script read a secret file at
# all, which is the difference between "the runtime can run its own paid stages" and "every paid
# step needs a human to type a command".  Never echo the values either way.
ENV_FILE="$ENGINE_ROOT/.env"
if [ -z "${GIGGLE_API_KEY:-}" ] || [ -z "${NALU_PAID_ORDER_SEQ:-}" ]; then
  [ -f "$ENV_FILE" ] || die "credentials are not in the environment and there is no $ENV_FILE"
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
elif [ -z "${HOPSAPI_API_KEY:-}" ] && [ -f "$ENV_FILE" ] && grep -q '^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}HOPSAPI_API_KEY=' "$ENV_FILE"; then
  # The HopsAPI video key may sit in .env next to injected Giggle credentials.  Load only that one
  # name (never echoed), so an injected deployment keeps its own values for everything else.
  HOPSAPI_API_KEY="$(set -a; . "$ENV_FILE" >/dev/null 2>&1; printf '%s' "${HOPSAPI_API_KEY:-}")"
  export HOPSAPI_API_KEY
fi
[ -x "$VENV" ] || die "no interpreter at $VENV (set NALU_VENV_PYTHON)"
if [ -z "${HOPSAPI_API_KEY:-}" ]; then
  # HopsAPI serves Codex AND the H3 video / gpt-image-2 calls with one key (owner 2026-11-05): when the engine
  # .env does not carry HOPSAPI_API_KEY, reuse the Codex provider key if that provider is HopsAPI.  Never echoed.
  HOPSAPI_API_KEY="$("$VENV" - <<'PY' 2>/dev/null
import json, os, pathlib
for root in (os.environ.get("NALU_RUNTIME_ROOT"), "~/nalu_runtime"):
    if not root:
        continue
    p = pathlib.Path(root).expanduser() / "credentials" / "llm_provider.json"
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        continue
    if "hopsapi" in str(d.get("base_url") or "").lower() and d.get("api_key"):
        print(d["api_key"], end="")
        break
PY
)"
  [ -n "$HOPSAPI_API_KEY" ] && export HOPSAPI_API_KEY || unset HOPSAPI_API_KEY
fi

for var in NALU_RUNTIME_ROOT NALU_ENGINE_ROOT NALU_SUPERVISOR_ORDERS_PATH NALU_PAID_ORDER_SEQ \
           NALU_LATEST_ORDER_SEQ NALU_LINE_OWNER_ID; do
  [ -n "${!var:-}" ] || die "$var is unset after sourcing $ENV_FILE; refusing to spend without it"
done
# Giggle still serves TTS (S4), BGM (S6) and the credit statements, so its key is always required.
# MiniMax-H3 VIDEO goes through HopsAPI (owner 2026-10-29) and every IMAGE (S3 plates/sheets/cards,
# S5 keyframes and redos) through HopsAPI gpt-image-2 (owner 2026-10-30) whenever the resolved
# provider is hopsapi: a run that reaches S3, S5 or S6 then also needs HOPSAPI_API_KEY.
[ -n "${GIGGLE_API_KEY:-}" ] || die "GIGGLE_API_KEY is unset; the paid submitter would fail after the gate passed"
IMAGE_PROVIDER="$("$VENV" "$ENGINE_ROOT/tools/hopsapi_image_client.py" resolve-provider 2>/dev/null)" \
  || die "could not resolve the image provider (NALU_IMAGE_PROVIDER / qingshan.json generation.image_provider)"
export NALU_IMAGE_PROVIDER="$IMAGE_PROVIDER"
VIDEO_PROVIDER="$("$VENV" "$ENGINE_ROOT/tools/hopsapi_video_client.py" resolve-provider 2>/dev/null)" \
  || die "could not resolve the video provider (NALU_VIDEO_PROVIDER / qingshan.json generation.video_provider)"
export NALU_VIDEO_PROVIDER="$VIDEO_PROVIDER"
REACHES_S6=0
if [ "${AB_VARIANT}" != "" ]; then REACHES_S6=1
elif [ "$CHECK_ONLY" = 0 ] && [ -z "$ISOLATE_TASK" ]; then
  case "$FROM_STAGE:$UNTIL_STAGE" in
    S[1-6]:S[6-8]|S6:*|*:S6) REACHES_S6=1 ;;
  esac
fi
if [ "$VIDEO_PROVIDER" = "hopsapi" ] && [ "$REACHES_S6" = 1 ]; then
  [ -n "${HOPSAPI_API_KEY:-}" ] || die "HOPSAPI_API_KEY is unset but the video provider is hopsapi; S6 would fail after the gate passed"
fi
# S3 (identity plates / sheets / cards) or S5 (keyframes, start frames, redos) inside FROM..UNTIL?
# S6 also counts: its Q2 controlled redo can generate a unit's own keyframe.
REACHES_IMAGES=0
if [ -n "$ISOLATE_TASK" ]; then REACHES_IMAGES=1
elif [ "$CHECK_ONLY" = 0 ] && [ "${AB_VARIANT}" = "" ]; then
  from_n="${FROM_STAGE#S}"; until_n="${UNTIL_STAGE#S}"
  case "$from_n$until_n" in *[!0-9]*|"") ;; *)
    for n in 3 5 6; do
      if [ "$from_n" -le "$n" ] && [ "$until_n" -ge "$n" ]; then REACHES_IMAGES=1; fi
    done ;;
  esac
fi
if [ "$IMAGE_PROVIDER" = "hopsapi" ] && [ "$REACHES_IMAGES" = 1 ]; then
  [ -n "${HOPSAPI_API_KEY:-}" ] || die "HOPSAPI_API_KEY is unset but the image provider is hopsapi; S3/S5 would fail after the gate passed"
fi
echo "paid_stage: video provider $VIDEO_PROVIDER, image provider $IMAGE_PROVIDER"

export PYTHONPATH="$ENGINE_ROOT:$ENGINE_ROOT/lines/nalu/runtime/tools${PYTHONPATH:+:$PYTHONPATH}"
export QINGSHAN_VOICE_REGISTRY="${QINGSHAN_VOICE_REGISTRY:-$NALU_RUNTIME_ROOT/runtime/voice_registry.json}"
export NALU_WORK_ROOT="${NALU_WORK_ROOT:-$ENGINE_ROOT/workflow/nalu}"

# Every order recorded after deployment (an acceptance, a new paid order) moves the inbox's
# latest_order_seq, and D-11 refuses to spend until the deployment acknowledges it.  That refusal
# is deliberate; arriving at it only after the pipeline has started was not: E11 (2026-10-09) the
# line owner signed seq=28, `--check` said PASS on budget alone, and the paid run then stopped at
# SUPERVISOR_ORDERS_LATEST_SEQ_MISMATCH:28!=27.  Say it here, before anything runs, with the fix.
INBOX_LATEST="$("$VENV" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("latest_order_seq", ""))' \
  "$NALU_SUPERVISOR_ORDERS_PATH" 2>/dev/null || true)"
if [ "$INBOX_LATEST" != "$NALU_LATEST_ORDER_SEQ" ]; then
  # Newer orders that cannot touch spending (receipted acceptances / standing rules / S8
  # approvals) are read without a manual ack; a paid order or revocation still stops here.
  ACK="$(cd "$(dirname "$0")" && "$VENV" -c '
import json, sys, roger_gate_acceptance as r
rows = json.load(open(sys.argv[1], encoding="utf-8")).get("orders") or []
ok, why = r.newer_orders_self_acknowledging(rows, expected_latest_seq=int(sys.argv[2]), expected_issuer=sys.argv[3])
print(("OK " if ok else "NO ") + why)' "$NALU_SUPERVISOR_ORDERS_PATH" "$NALU_LATEST_ORDER_SEQ" "$NALU_LINE_OWNER_ID" 2>&1 || true)"
  case "$ACK" in
    OK*) echo "paid_stage: inbox seq=$INBOX_LATEST > acknowledged $NALU_LATEST_ORDER_SEQ; newer orders are receipted non-paid ($ACK)" >&2 ;;
    *) die "order inbox latest_order_seq=${INBOX_LATEST:-unreadable} but NALU_LATEST_ORDER_SEQ=$NALU_LATEST_ORDER_SEQ ($ACK).
  A newer order that can change spending was recorded after deployment.  Read it, then set NALU_LATEST_ORDER_SEQ=$INBOX_LATEST
  where the deployment keeps it ($ENV_FILE or the service environment).
  No POST was attempted." ;;
  esac
fi

# GET-only HopsAPI reconciliation of RESPONSE_LOST creates BEFORE the budget preflight refuses them (lab E12):
# the executor shell carries no provider key, so this entry is the only place it can run.  Never POSTs.
# --auto honours the kill switch NALU_LOST_RESPONSE_AUTO_RECONCILE=0; each settled transaction prints one
# LOST_RESPONSE_RECONCILED line (ruling A: bound -> harvested, never re-POSTed; else written off + ONE new attempt).
RECON="$ENGINE_ROOT/tools/hopsapi_usage.py"
if [ -f "$RECON" ] && [ -n "${HOPSAPI_API_KEY:-}" ]; then
  echo "paid_stage: HopsAPI GET-only reconciliation of lost creates for $EPISODE"
  RECON_ERR="$(mktemp)"
  "$VENV" "$RECON" reconcile "$EPISODE" --auto >/dev/null 2>"$RECON_ERR" || echo "paid_stage: reconciliation skipped/failed (non-fatal); budget check decides" >&2
  grep '^LOST_RESPONSE_RECONCILED ' "$RECON_ERR" || true
  rm -f "$RECON_ERR"
fi

# A speech request that never bound a task id is written off (unit price counted as spent, one new attempt)
# BEFORE this preflight refuses it with AUDIO_UNRESOLVED_TRANSACTIONS: the pipeline's own settlement sits behind
# this check and never ran (fleet device 0899 E18 S4, 2026-11-17).  Real paid runs only; never calls the provider.
AUDIO_PROVIDER="$ENGINE_ROOT/tools/storyclaw_audio_provider.py"
if [ "$CHECK_ONLY" = 0 ] && [ -f "$AUDIO_PROVIDER" ]; then
  SETTLED="$("$VENV" "$AUDIO_PROVIDER" settle-unbound-speech --episode "$EPISODE" 2>/dev/null)" \
    || echo "paid_stage: unbound speech settlement skipped/failed (non-fatal); budget check decides" >&2
  case "${SETTLED:-}" in *'"status"'*) echo "paid_stage: unbound speech requests for $EPISODE: $SETTLED" ;; esac
  # Same rule for a selective-BGM music request (BGM_UNRESOLVED_TRANSACTIONS; fleet 0891 E15 / 1144 E13, 2026-11-18).
  SETTLED_BGM="$("$VENV" "$AUDIO_PROVIDER" settle-unbound-bgm --episode "$EPISODE" 2>/dev/null)" \
    || echo "paid_stage: unbound music settlement skipped/failed (non-fatal); budget check decides" >&2
  case "${SETTLED_BGM:-}" in *'"status"'*) echo "paid_stage: unbound music requests for $EPISODE: $SETTLED_BGM" ;; esac
fi

LEDGER="$ENGINE_ROOT/lines/nalu/runtime/tools/nalu_budget_ledger.py"
if [ -f "$LEDGER" ]; then
  echo "paid_stage: budget position for $EPISODE"
  PREFLIGHT_DIR="$NALU_RUNTIME_ROOT/runtime/paid_runs/$EPISODE"
  mkdir -p "$PREFLIGHT_DIR"
  PREFLIGHT_REPORT="$PREFLIGHT_DIR/preflight_budget.json"
  if ! "$VENV" "$LEDGER" --check --episode "$EPISODE" --planned-credits 0 --out "$PREFLIGHT_REPORT"; then
    # Refused ONLY by lost HopsAPI creates the engine settles itself (grace period running, or a usage read to
    # retry): a remote wait the system tick re-runs -- this same preflight then reconciles them -- instead of a
    # stop that waits for a human (fleet 1485 E03 S6 / 1101 E20 S5, 2026-11-21).  Anything else still stops here.
    if [ "$CHECK_ONLY" = 0 ] && [ -n "${FROM_STAGE:-}" ] && [ -f "$RECON" ] \
        && BLOCKER="$("$VENV" "$RECON" wait-state "$EPISODE" --budget-report "$PREFLIGHT_REPORT" --blocker-only 2>/dev/null)" \
        && [ -n "$BLOCKER" ]; then
      echo "paid_stage: budget preflight refused only by lost HopsAPI creates ($BLOCKER); no POST was attempted"
      "$VENV" "$HERE/paid_run_status.py" record-wait --episode "$EPISODE" --from "$FROM_STAGE" --until "$UNTIL_STAGE" \
        --rc 4 --reason "$BLOCKER" --started "$(date +%s)"
      exit 4
    fi
    die "budget preflight refused; no POST was attempted"
  fi
fi
[ "$CHECK_ONLY" = 1 ] && exit 0

# One paid run per episode at a time (E12 audit, 2026-10-18).  nalu_budget_ledger.py --check
# rescans already-settled transaction files and holds no lock, so two concurrent invocations both
# pass the cap check and both POST: in-flight spend from the first is invisible to the second
# until its statement lands.  The same mkdir-lock pattern run_unattended.sh uses: a stale lock
# from a crashed run is reclaimed, a live holder is refused.  This narrows a real double-spend
# window; it is not a substitute for the cap, the order or the transaction store.
LOCK="$NALU_RUNTIME_ROOT/runtime/.paid_${EPISODE}.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  holder="$(cat "$LOCK/pid" 2>/dev/null || true)"
  if [ -n "$holder" ] && kill -0 "$holder" 2>/dev/null; then
    printf 'paid_stage: another paid run for %s is active (pid %s); refusing to start a second one\n' "$EPISODE" "$holder" >&2
    echo "NEXT: END_TURN_WAIT_FOR_TICK (paid run pid $holder in flight; check with paid_stage.sh --status $EPISODE, do not poll)"
    exit 4
  fi
  rm -rf "$LOCK"; mkdir "$LOCK"   # stale lock from a crashed run
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT

# Compact output: the full pipeline output goes to a log file, Codex sees only its tail (device …1144 E08: single
# outputs up to 321 KB, re-read 142 times in one episode).
RUNS_DIR="$NALU_RUNTIME_ROOT/runtime/paid_runs/$EPISODE"
TAIL_LINES="${NALU_PAID_STAGE_TAIL_LINES:-30}"
case "$TAIL_LINES" in ''|*[!0-9]*) TAIL_LINES=30 ;; esac
RC=0
RUN_LOG=""
run_capped() {  # run_capped <label> <argv...>
  mkdir -p "$RUNS_DIR"
  RUN_LOG="$RUNS_DIR/$(date -u +%Y%m%dT%H%M%SZ)_$1.log"; shift
  RC=0
  if [ "${NALU_PAID_STAGE_STREAM:-0}" = 1 ]; then
    "$@" 2>&1 | tee "$RUN_LOG" || RC=$?
  else
    "$@" > "$RUN_LOG" 2>&1 || RC=$?
    total="$(wc -l < "$RUN_LOG" | tr -d ' ')"
    if [ "${total:-0}" -gt "$TAIL_LINES" ]; then
      echo "paid_stage: ($((total - TAIL_LINES)) earlier lines only in the full log)"
    fi
    tail -n "$TAIL_LINES" "$RUN_LOG" | cut -c1-400
  fi
  echo "paid_stage: exit=$RC full log: $RUN_LOG"
}

if [ -n "$AB_VARIANT" ]; then
  echo "paid_stage: $EPISODE A/B variant $AB_VARIANT --paid (order seq=$NALU_PAID_ORDER_SEQ, owner=$NALU_LINE_OWNER_ID)"
  run_capped "ab_variant" "$VENV" "$ENGINE_ROOT/lines/nalu/runtime/tools/nalu_pipeline.py" ab-variant \
    --episode "$EPISODE" --variant "$AB_VARIANT" --paid
  exit "$RC"
fi

if [ -n "$ISOLATE_TASK" ]; then
  echo "paid_stage: $EPISODE isolate-reference $ISOLATE_TASK --paid (order seq=$NALU_PAID_ORDER_SEQ, owner=$NALU_LINE_OWNER_ID)"
  run_capped "isolate_${ISOLATE_TASK}" "$VENV" "$ENGINE_ROOT/lines/nalu/runtime/tools/nalu_pipeline.py" isolate-reference \
    --episode "$EPISODE" --task-key "$ISOLATE_TASK" --paid
  exit "$RC"
fi

# NALU_PAID_FORCE=1 re-runs a stage whose input fingerprint says PASS (e.g. S5 after a free S2 rebuild added a
# keyframe task: the stage must rebuild its manifest so D-46 can POST only the missing image).  Paid POSTs stay
# bound by the durable transactions and D-46 either way; --force never re-POSTs a bound task.
FORCE_ARGS=()
if [ "${NALU_PAID_FORCE:-0}" = "1" ]; then FORCE_ARGS=(--force); fi
echo "paid_stage: $EPISODE $FROM_STAGE..$UNTIL_STAGE --paid ${FORCE_ARGS[*]:-} (order seq=$NALU_PAID_ORDER_SEQ, owner=$NALU_LINE_OWNER_ID)"
STARTED="$(date +%s)"
run_capped "${FROM_STAGE}_${UNTIL_STAGE}" "$VENV" "$ENGINE_ROOT/lines/nalu/runtime/tools/nalu_pipeline.py" run \
  --episode "$EPISODE" --from "$FROM_STAGE" --until "$UNTIL_STAGE" --paid ${FORCE_ARGS[@]+"${FORCE_ARGS[@]}"} \
  ${S3_SUBJECT_ARGS[@]+"${S3_SUBJECT_ARGS[@]}"} \
  ${S5_REPAIR_ARGS[@]+"${S5_REPAIR_ARGS[@]}"}
# the last line: NEXT: END_TURN_WAIT_FOR_TICK (only the provider is working) or NEXT: ACT (something to judge)
"$VENV" "$HERE/paid_run_status.py" record --episode "$EPISODE" --from "$FROM_STAGE" --until "$UNTIL_STAGE" \
  --rc "$RC" --log "$RUN_LOG" --started "$STARTED" || echo "NEXT: ACT (PAID_RUN_RECORD_FAILED: read the tail above)"
exit "$RC"
