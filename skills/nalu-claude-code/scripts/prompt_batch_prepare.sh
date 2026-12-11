#!/bin/bash
# Whole-batch prompt gate, steps before the reviewer: S5 dry run (refresh keyframe prompts) -> planning compile -> register (HOLD) -> digest.
set -eo pipefail
EP=${1:-E01}; E=${NALU_ENGINE_ROOT:?}; R=${NALU_RUNTIME_ROOT:?}
cd $E; export NALU_WORK_ROOT=$E/workflow/nalu
# The prompt QA tools judge voice-over by the CURRENT_PORTABLE policy (voice_over_narration.enabled()); without it a
# narration-only shot is checked as on-screen dialogue and fails vp_dialogue_verbatim (field device …1324 E03,
# 2026-11-08).  Set it per QA call only -- never in this shell, where nalu_pipeline S1 would demand a private project.json.
QA_ENV="env -u GIGGLE_API_KEY NALU_POLICY_PROFILE=CURRENT_PORTABLE"
# The H3 compile anchor plan is written by S2, before S3 locks this episode's new characters; while it still
# lists a missing identity plate / prop card and no keyframe exists, re-run S2 (free, offline) so plan_compile
# sees the locked plates instead of stopping on H3_SPEAKER_SUBJECT_BINDING_MISSING (devices 1144 E03, 0069 E06).
if STALE=$($E/.qingshan-venv/bin/python tools/h3_compile_anchor_freshness.py --episode $EP --preproduction-dir $E/workflow/nalu/$EP/preproduction); then
  echo "refreshing S2: $STALE"
  $E/.qingshan-venv/bin/python lines/nalu/runtime/tools/nalu_pipeline.py run --episode $EP --from S2 --until S2 --force 2>&1 | grep "=> " || true
fi
$E/.qingshan-venv/bin/python lines/nalu/runtime/tools/nalu_pipeline.py run --episode $EP --from S5 --until S5 2>&1 | grep "=> " || true
"$(cd "$(dirname "$0")" && pwd)/plan_compile.sh" $EP | tail -1
REP=$E/workflow/nalu/$EP/preproduction/reports; mkdir -p $REP/prompt_batch_qa
# keep every PASS receipt: a unit whose keyframe and video prompt bytes did not change carries it (prompt_batch_qa
# CARRY_DIRNAME; 焚骨宴 E09: the whole batch was re-read after 4 keyframe redos)
mkdir -p $REP/prompt_batch_qa_carry
for f in $REP/prompt_batch_qa/*.json; do [ -f "$f" ] && grep -q '"status": "PASS"' "$f" && cp "$f" $REP/prompt_batch_qa_carry/; done
rm -f $REP/prompt_batch_qa/*.json
$QA_ENV $E/.qingshan-venv/bin/python lines/nalu/runtime/tools/prompt_batch_register.py --episode $EP --execution-id $EP-PROMPT-BATCH-V1 --qa-dir $REP/prompt_batch_qa --report $REP/${EP}_PROMPT_BATCH_REGISTER.json | tail -1 || true   # HOLD (exit!=0) is the expected state here; the digest below must still run
$QA_ENV $E/.qingshan-venv/bin/python lines/nalu/runtime/tools/prompt_batch_qa.py digest --episode $EP --out $REP/${EP}_PROMPT_BATCH_DIGEST.json | tail -1
echo "review only: $(python3 -c "import json,sys;print(','.join(json.load(open(sys.argv[1])).get('review_needed_units') or []) or 'none')" $REP/${EP}_PROMPT_BATCH_DIGEST.json) (unchanged units carry their PASS receipt; leave them out of ANSWERS)"
echo "next: reviewer writes $REP/${EP}_PROMPT_BATCH_ANSWERS.json, then prompt_batch_finish.sh $EP"
