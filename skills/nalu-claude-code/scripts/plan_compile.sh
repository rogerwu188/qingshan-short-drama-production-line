#!/bin/bash
# Planning-only compile of the grouped video prompts (whole-batch prompt gate step 1). Free, no POST.
set -eo pipefail
EP=${1:-E01}
E=${NALU_ENGINE_ROOT:?}; R=${NALU_RUNTIME_ROOT:?}
# CURRENT_PORTABLE here is for this compile subprocess only; never export it in the executor's shell
# (nalu_pipeline S1 would then demand a StoryClaw private project.json and block a clean miniPC).
export NALU_WORK_ROOT=$E/workflow/nalu NALU_POLICY_PROFILE=CURRENT_PORTABLE NALU_SERIES_SCOPES=$R/runtime/series_scopes.json \
  NALU_SERIES_SCOPE_ID=NALU-YEWUJIANG QINGSHAN_VOICE_REGISTRY=$R/runtime/voice_registry.json \
  QINGSHAN_ENTITY_REGISTRY=$R/runtime/nalu_entity_registry.json QINGSHAN_CHARACTER_REGISTRY=$R/runtime/nalu_character_asset_registry.json PYTHONPATH=$E
unset GIGGLE_API_KEY
PRE=$E/workflow/nalu/$EP/preproduction
# MiniMax-H3 episodes compile from the anchor plan copy that also carries the locked identity plates
ANCHOR=$PRE/${EP}_VIDEO_UNIT_ANCHOR_PLAN_H3_COMPILE_V1.json; [ -f "$ANCHOR" ] || ANCHOR=$PRE/${EP}_VIDEO_UNIT_ANCHOR_PLAN_V1.json
cd $E
# Dialogue language: the contract's dialogue_language (else qingshan.json project.language) decides; zh is the
# default.  Every supported language passes through (zh / en / ja / ko / es, "es-ES" -> es): before 2026-12-15 only
# en survived and El hombre de España E01 compiled Spanish lines on the Chinese timing path
# (DIALOGUE_CANNOT_FIT_BEFORE_SAFE_CUT, S5 stopped).
LANG_ARG=$("$E/.qingshan-venv/bin/python" - "$E/workflow/claude_writer_agent/scripts/${EP}_GENERATION_CONTRACT_v1.json" "$R/qingshan.json" <<'PY'
import json, sys
def read(path):
    try: return json.load(open(path, encoding="utf-8"))
    except Exception: return {}
lang = str(read(sys.argv[1]).get("dialogue_language") or (read(sys.argv[2]).get("project") or {}).get("language") or "zh")
code = lang.strip().lower().replace("_", "-").split("-")[0]
print(code if code in ("zh", "en", "ja", "ko", "es") else "zh")
PY
)
# Render style (RENDER_STYLE_PLAN_COMPILE_V1, The Ransom of Red Chief E01 2026-12-15): resolved the way S2 / S6 resolve
# it (contract -> brief -> runtime qingshan.json, render_style.resolve_runtime); before, this planning compile never
# passed it and an anime / us_tv_cartoon series whose contract did not repeat render_style planned live-action prompts
STYLE_ARG=$("$E/.qingshan-venv/bin/python" - "$E" "$R" "$EP" "$E/workflow/claude_writer_agent/scripts/${EP}_GENERATION_CONTRACT_v1.json" <<'PY'
import json, sys
eng, rt, ep, contract = sys.argv[1:5]
sys.path.insert(0, eng + "/lines/nalu/runtime/tools")
try:
    import render_style as rs
    try: c = json.load(open(contract, encoding="utf-8"))
    except Exception: c = None
    print("anime" if rs.resolve_runtime(ep, contract=c, runtime_root=rt) == rs.ANIME else "")
except Exception:
    print("")
PY
)
$E/.qingshan-venv/bin/python tools/compile_grouped_seedance_manifest.py ${STYLE_ARG:+--render-style "$STYLE_ARG"} --grouping-plan $PRE/${EP}_VIDEO_UNIT_GROUPING_PLAN_V1.json \
  --anchor-plan $ANCHOR --editorial-seedance-manifest $PRE/${EP}_EDITORIAL_SEEDANCE_MANIFEST_V1.json \
  --generation-contract $E/workflow/claude_writer_agent/scripts/${EP}_GENERATION_CONTRACT_v1.json \
  --out $PRE/${EP}_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.json --planning-only --planned-prompt-dir $PRE/planned_video_prompts \
  --dialogue-language "$LANG_ARG"
