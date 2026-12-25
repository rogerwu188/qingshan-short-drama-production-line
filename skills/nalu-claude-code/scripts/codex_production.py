#!/usr/bin/env python3
"""Run the NALU production contract with the OpenAI Codex CLI (the miniPC executor since 2026-10-13).

  start  --episode E02 [--brief <file>]   launch ``codex exec`` in the background with the contract
  resume --episode E02 --message <text>   continue the same Codex thread (``codex exec resume``)
  status --episode E02                    alive?  Codex's last NALU_STATUS?  pipeline stage states
  tick                                    the heartbeat: does every routine step itself and prints one
                                          ``NALU_TICK: {...}`` line telling the agent whether it is needed
  report                                  compact progress summary for the line owner

Line owner 2026-10-12/13: Claude Code is retired on the miniPCs (E01 cost about $208 through the relay);
Codex (gpt-6.1-sol by default) runs S1-S7.  Written and run on 新石头记 E02-E03 by the miniPC agent, folded in here.

Compatibility:
* Runs live in ``$NALU_RUNTIME_ROOT/claude_code/<EP>/`` (session.json + run_<ts>.jsonl).  When Codex exits,
  the runner appends ``{"type":"result","result":<Codex's last message verbatim>,...,"engine":"codex"}``
  so setup_host.sh / self_update.sh (claude_production.parse_log) still recognise an episode in flight.
* Provider: ``$NALU_RUNTIME_ROOT/credentials/llm_provider.json`` (base_url / api_key / model, mode 600,
  written by the agent from the owner's message); ``credentials/codex_api_key`` is the older layout.
  The key reaches codex only as $HOPS_API_KEY (the env_key configure_codex.py writes); the shell
  policy in ~/.codex/config.toml keeps it and GIGGLE_API_KEY out of every command Codex runs.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
STATUS_RE = re.compile(r"NALU_STATUS:\s*(\{.*\})")
KEY_ENV = "HOPS_API_KEY"
QUOTA_RE = re.compile(r"\b(401|402|403|429)\b|quota|insufficient|balance|余额|额度|invalid[_ ]api[_ ]key", re.I)
#: A transient provider throttle, not an exhausted account: the system tick resumes Codex itself after a jittered
#: backoff (fleet 2026-11-14: 19/20 devices exited on "exceeded retry limit, last status: 429 Too Many Requests"
#: and sat idle waiting for the 6-hourly agent heartbeat).  Hard quota / auth errors still go to the agent.
RATE_LIMIT_RE = re.compile(r"\b429\b|too many requests|rate[ _-]?limit", re.I)
HARD_QUOTA_RE = re.compile(r"\b(401|402|403)\b|insufficient|balance|余额|额度|quota exceeded|invalid[_ ]api[_ ]key", re.I)
# A resumed thread the provider refuses outright (device …1485, 2026-11-19: codex-cli 0.170.0 replays its tool
# declarations as an `additional_tools` input item on `exec resume`; HopsAPI's Responses endpoint answers
# invalid_request_error / param input[0].type before the first token).  Resuming that thread can never work, so the
# next resume hands off to a fresh thread instead of burning the no-status resumes.
RESUME_REJECTED_RE = re.compile(r"invalid_request_error.*input\[\d+\]\.type|additional_tools", re.I | re.S)
RATE_LIMIT_MAX_RESUMES = 12
MAX_NO_STATUS_RESUMES = 3


def rate_limit_backoff_s(attempt: int) -> float:
    """Jittered backoff before the n-th (1-based) automatic resume after a provider throttle: 5-15 min, growing
    to at most 30 min, so a throttled fleet does not come back in lockstep."""
    import random  # noqa: PLC0415
    base = 300 * (2 ** max(0, attempt - 1))
    return min(base * random.uniform(1.0, 3.0), 1800 * random.uniform(0.85, 1.0))


def roots() -> tuple[Path, Path]:
    engine = Path(os.environ.get("NALU_ENGINE_ROOT") or "~/nalu_engine").expanduser()
    runtime = Path(os.environ.get("NALU_RUNTIME_ROOT") or "~/nalu_runtime").expanduser()
    return engine, runtime


def contract_path() -> Path:
    pinned = roots()[0] / "skills" / "nalu-claude-code" / "CLAUDE_CODE_PRODUCTION.md"
    return pinned if pinned.is_file() else HERE.parent / "CLAUDE_CODE_PRODUCTION.md"


def run_dir(episode: str) -> Path:
    d = roots()[1] / "claude_code" / episode
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # a zombie (exited, not yet reaped) is not a live run
        if Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].startswith("Z"):
            return False
    except (OSError, IndexError):
        pass
    return True


#: provider keys never handed to Codex (its own key goes in as KEY_ENV, which config.toml excludes from shells)
SECRET_ENV_NAMES = ("GIGGLE_API_KEY", "HOPSAPI_API_KEY", "X2C_API_KEY", "OPENAI_API_KEY")


CODEX_ADAPTER = """
## 执行者适配（编排代理附加，优先于合同里的工具名）
你是 OpenAI Codex CLI，不是 Claude Code；合同正文按 Claude Code 写成，按下面对应：
- 「用 Read 打开图片」= 用你的 view_image 工具打开图片。审核必须真的打开图片/联系表看过再答，不准凭文件名、提示词或日志推断。
- 视频先用 ffmpeg 抽帧拼联系表，再用 view_image 看。
- **只看缩小后的图**：任何图片（关键帧、身份牌、联系表）先用 ffmpeg 缩到长边 ≤1280 px、存成 JPEG（`-q:v 4`）再 view_image；
  不要直接 view_image 原尺寸 PNG（E02 曾被 128 MB 的全尺寸 PNG 请求体卡成死循环）。
- 编辑文件用 apply_patch 或 shell。**不要用 `sleep`/`ps`/`pgrep`/`while` 轮询等待**：付费阶段的最后一行是
  `NEXT: END_TURN_WAIT_FOR_TICK` 时，按合同 §6 报 `WAITING_REMOTE` 结束本轮，系统心跳会免费重跑并在需要你判断时叫醒你；
  要看进行中的工作只跑一次 `./lines/nalu/runtime/tools/paid_stage.sh --status <EP>`（合同 §0.1）。
- **长命令不前台等**（CODEX_IDLE_WAIT_V1；焚骨宴 E10：166 次空轮询 = Codex 费用的 20%，每次轮询都重发整段上下文）：
  预计超过约 1 分钟的命令——`opus_screenplay_writer.py write/revise`、`adaptation_planner.py ensure`、`llm_translate.py`
  及其它长的免费引擎命令——用 `python3 $S/bg_job.py start --episode <EP> -- <原命令及参数>` 启动
  （`paid_stage.sh` / `nalu_pipeline.py run` 照合同原有做法：看 `NEXT:` 行或后台启动后报 WAITING_REMOTE，心跳本来就会跟进）；
  看到 `"status": "STARTED"`（或 `ALREADY_RUNNING`）和 `NEXT: END_TURN_WAIT_FOR_TICK` 就**立即**报 `WAITING_REMOTE` 结束本轮。
  命令结束时系统心跳带着退出码和输出末尾叫醒你（进程消失或超时也会叫醒你），你按该命令原来的退出码约定继续。
  **绝不**用空输入的 `write_stdin`、`wait` 或短 yield 反复查看还在跑的命令；万一某条命令在前台跑久了（工具回报仍在运行），
  只做**一次**长等待（`yield_time_ms` 设到最大，例如 1800000），不要连续短轮询。
- 审核协议 `vlm_review_protocol.py` 在代码里强制 `reviewer` 必须是 `claude-code-nalu-vlm`、`review_method` 必须是
  `CLAUDE_VLM_STRUCTURED_REVIEW`：这是本线「机器审核者」的协议常量，照填；每条审核答案的 observation 末尾加「（执行者：Codex）」以便溯源。
- 记订单时 `--recorded-by codex`（不要写 claude-code）。
- **密钥硬规则**：绝不读取或打印 `.env`/`.env.*`、`credentials/` 下文件、`*.key`/`*.pem`、`~/.codex`、`~/.claude`、`~/.ssh`；不跑 `env`/`printenv`/`set`/`export -p`/`echo $..._API_KEY`，不把 key 写进日志、报告或 NALU_STATUS。要确认 key 在不在只用 `./lines/nalu/runtime/tools/paid_stage.sh --check <EP>`（只报有/无）。付费只走 `paid_stage.sh`（它自己读 `.env`）。
- 必须在 `$NALU_ENGINE_ROOT` 下执行。
- 仓库根的 `AGENTS.md` 不加载给你（那是部署/编排代理的文档，有些已过时，和本合同冲突时一律以本合同为准）；不要去读它。
  其中与你有关的规则只有这几条，已写在这里：身份/关键帧审核里侧脸、背影低分**不能单独**触发付费重做（人物参考与验收细则
  `docs/knowledge/IDENTITY_REFERENCE_POSE_AND_ACCEPTANCE.md`，需要时 `rg` 取段）；线主已明确接受的图保留原 sha 与原测量记录；
  提供方上游超时且账单有扣费却没有 task_id（`CHARGE_STATE_UNRESOLVED_BATCH`）时绝不手动重发，只用 `paid_stage.sh` 重跑（事务存储会对账），仍解不开就写代码阻塞报告、按 §6 报 BLOCKED。
- **工具输出有上限**：单次命令输出超过约 {cap} token 会被截掉中间（看到 `tokens truncated` 字样就是被截了）。
  可能很长的命令（读日志、`jq` 大对象、`ls` 目录、读代码/提示词）用 `$S/cap.sh <命令…>` 包一下：它只回显开头和结尾，
  完整输出存到磁盘并给出路径，之后用 `rg -n` / `sed -n 'A,Bp'` 按需取。不要为了「看全」把同一份大输出再打一遍。
- 本轮最后一条消息的最后一行必须是合同 §6 的 `NALU_STATUS: {...}`（单行 JSON）。
"""


# ---------------------------------------------------------------------------------- independent final review
# Line owner 2026-11-09: the S7 final-audience review is run by an engine-launched, separate `codex exec`
# process (fresh thread, fixed reviewer instructions, gpt-6.1-sol via the line's HopsAPI provider) instead of a
# StoryClaw sub-agent the heartbeat had to remember to spawn (field device …1324 E02/E03: the review sat for
# hours twice).  The producer never sees or writes the answers; the reviewer submits them itself.
REVIEWER_MODEL = "gpt-6.1-sol"
REVIEWER_MODEL_ID = f"hopsapi/{REVIEWER_MODEL}"   # declared in the answers; allow-listed in final_audience_review
#: qingshan.json quality.final_review_model: one of these (final_direct_review.py: one call that sees the frames and
#: hears the sound; the first is the default, line owner 2026-12-16) or REVIEWER_MODEL (Gemini's passes unless
#: NALU_GEMINI_REVIEW=off, then the Codex reviewer), which is also the fall-back when the one call fails
DIRECT_REVIEW_MODELS = ("gpt-6.3-astra",)
MAX_REVIEWER_ATTEMPTS = 2
REVIEW_REQUIRED_CODE = 10   # final_audience_review.py status: request prepared, no submitted review yet


def reviewer_prompt(episode: str, request: Path, answers: Path, process_id: str, submit_cmd: str,
                    gemini: Path | None = None) -> str:
    return f"""你是 NALU 短剧 {episode} 的**独立终审审核者**（观众视角），不是生产者。你只看成片和审核请求，不看、不信任何生产记录里的结论。

1. 读审核请求：`{request}`。里面的 `reviewer_contract`、`viewing_passes_required`、`shots`、`dimension_questions`、
   `subjective_checks_required`、`answer_contract` 就是你要做的全部；`media.path` 是成片（sha 已绑定）。
2. 真看成片（不准凭文件名、日志或解码器退出码推断）：
   - 有声 1x：用 ffmpeg 每 1 秒抽一帧（缩到长边 ≤1280、JPEG `-q:v 4`，放在 `$TMPDIR` 下你自己的目录），按时间顺序用 view_image 看完，
     同时对照 `evidence.asr` 的台词和时间；`evidence.contact_sheet` 也要看。
   - 静音：只凭画面判断动作是否看得懂、连贯、有没有穿帮（人数、手、身份、昼夜、跳变）。
   - 只听：读 ASR，用 `ffmpeg -af ebur128`、`silencedetect`、`volumedetect`、`astats` 等测音频，判断对白清晰度、混音、节奏。
   - 你没有耳朵：上面这套「ASR 文本 + 音频测量 + 逐帧画面」**就是**本审核规定的有声 1x 与只听方式。照做了就把
     `viewing_passes` 的 `full_1x` / `muted` / `sound` 都写 `completed: true`，`observation` 写清你实际看了哪些帧、
     测了哪些量、读到了什么（三项各写各的，不要抄同一段）。不要因为「无法真正听见」而写 false——那只会让提交无效、
     这一集卡死（…1324 E04 2026-11-10 两次提交都因此 INVALID）。拿不准的听感问题写进 problems，并据此打分。
3. 逐镜（`shots` 里每一个 shot_index）写你自己看到的内容；八项打 1–5 分并写依据；整体分单独给（不是平均）；
   每个 `subjective_checks_required` 给布尔值和依据；把观众看得见的剧情事件按时间写进 events；问题按 P0–P3 写进 problems。
   每条 problem 再给 `kb_scope`（知识库用，不影响判定）：换成任何对白语言都会一样出现的问题（画面、运镜、分镜、剪辑、节奏、
   剧情、连贯、身份/服装、模型烧字等）写 `global`；只和这一种对白语言有关的（台词用词、发音/ASR/口型、配音音色、字幕文字/
   断行/标点、翻译腔/敬语/语体、该语种市场的文化习惯）写 `language`；并写一句 `kb_scope_reason`。拿不准写 `global`。
   如实判断：有穿帮就判低分，判拒（REJECT_RECUT）也是正常结论，不要为了通过而改判。
   请求里有 `craft_standard_request` 时，同一遍里再填答案的可选块 `craft_standard`（格式见其 `answer_block`）：两层各 1–5 分，
   每条 CORE 条目 PASS/GAP/NA 加带数字的依据，最多 3 个 top gap（条目 id、时间或镜号、带数字的指标、修法、fix_owner
   writer|engine|S7），以及爽点时间、钩子时间、悬念时间。`measured_pacing` 里的数是在成片上量出来的，直接用，不要自己估。
   修法写成剪辑/写作方向，不引用台词、不写人名。这一块只记分不拦片，填错也不影响提交。
   请求里有 `qa_defect_checklist_request` 时（线主 2026-11-19 必查清单），逐条专门检查并填 `qa_defect_checklist`
   （格式见其 `answer_block`，每条 PASS/DEFECT/NA，DEFECT 必须带时间戳）：QA-BURNED-TEXT 画面里模型烧进的字（如字幕下多出的大字）、
   QA-DIALOGUE-TAIL-CUT 台词尾音被切或句末无停顿、QA-OVERSIZED-MASK 遮挡/模糊框过大、QA-LOOKALIKE-CAST 两个角色长得一样、
   QA-SUBTITLE-WRAP 字幕换行不当（如「！」单独一行）、QA-BGM-DISCONTINUOUS 配乐只响一两个镜头就停或在切点生硬起停、
   QA-SKIN-SHEEN-DRIFT 任何镜头里人物脸油亮/出汗/额头鼻梁脸颊有白亮反光、头发湿亮或质感过锐（前后镜头一样油也算；场景里没有雨水、
   汗水、眼泪的理由），相邻镜头间突然变油也算、
   QA-EDIT-FRAGMENT 剪辑碎片（不到约 1.2 秒的碎镜头、说话的角色一句没说就切走、台词没说完就切、切得太快）、
   QA-CAMERA-WOBBLE 固定机位镜头里背景/整个画面跟着人物小动作一起晃（盯住门框墙角等直线看它相对画框动没动）、
   QA-SILENT-MOUTH 有人嘴在一张一合像在说话却听不到他的台词（`measurements.silent_mouth` 是引擎静音掉模型人声的时间窗，先看那里；
   抽帧 0.25 s 一帧看嘴，同时量那一段音频）、
   QA-EXTRA-SPEECH 有人多念了剧本外的词（常是舞台说明式的词被念出来，如 underneath）或计划台词缺了一整句（`measurements.extra_speech`
   是成片 ASR 对照计划台词量出的多出词/缺句，逐个听核实）、
   QA-LOCATION-CONSISTENCY 同一场里同一个地点画成了不同的地方（一会轿车一会公交车、车内变车外、房间结构变了）、
   QA-STORY-CONTINUITY 镜头/场之间谁在哪、道具、时间、因果、谁知道什么对不上（`measurements.storyboard_review` 是视频生成前
   S5 分镜审核在关键帧上发现但没修好的问题，先看那些镜头）、
   QA-PROCESSING-ARTIFACT 某个镜头比前后明显「油腻」（蜡感、涂抹、过度平滑）或字幕/画面里的字在显示期间漂移晃动（`measurements.processing_detail`
   是成片对照原始视频的细节比，`measurements.av_evidence_pack.subtitle_drift_runs` 是字幕框漂移；线主 2026-12-04：这类镜头必须重做）。画框外伸进来、看不到主人的手/手臂（和角色握手、拉手、递东西）是多出来的人，写进 problems（P1）。
   `measurements` 里是免费量出来的线索（OCR、尾音距切点、遮挡面积、身份牌相似度、字幕分行、配乐段、S6 皮肤油光/锐化漂移的单元、
   `s7_edit` 碎镜头/不说话的说话人镜头/尾音距切点不足 0.15 s/切在台词中间），逐个用眼睛/听感核实；
   确认的缺陷同时按严重度写进 problems。这一块只记录不拦片。
   请求 `evidence.av_evidence_pack` 是本地免费测的证据包（跨帧 OCR 烧字、每个切点的尾音缺口/能量、配乐段、角色对照表
   `evidence.cast_lineup_sheet` 与相似度矩阵、字幕折行、逐镜黑边），摘要也在 `measurements.av_evidence_pack`；当线索用。
{gemini_step(gemini)}4. 按 `answer_contract` 写答案 JSON 到 `{answers}`，其中：
   `reviewer.agent_id` = `storyclaw-final-audience-reviewer`，`reviewer.role` = `independent_final_audience_reviewer`，
   `reviewer.model` = `{REVIEWER_MODEL_ID}`，`reviewer.process_id` = `{process_id}`，`reviewer.reviewed_at` = 当前 UTC ISO 时间；
   `request_sha256` 用 `sha256sum` 算请求文件。
5. 自己提交：`{submit_cmd}`。退出码 0（通过）或 3（判拒）都算完成；其它退出码就读输出、修正答案格式后再提交一次。
6. 只允许写 `{answers}` 和你在 `$TMPDIR` 下的临时目录；不改引擎、剧本、订单、成片或任何其它文件；不读任何密钥文件。
最后一行输出：`REVIEW_SUBMITTED: {{"exit_code": <submit 退出码>, "verdict": "<PASS|REJECT_RECUT|...>"}}`
"""


def gemini_step(gemini: Path | None) -> str:
    """Reviewer step 3b: verify the video-native passes (gemini_video_review.py) finding by finding."""
    if gemini is None:
        return ""
    focus = (read_json(gemini) or {}).get("second_review_focus") or {}
    # owner 2026-12-07: the fix round's second Gemini review re-watches only the redone units, the ending and the sound
    focus_note = (f"""   **这是修片后的二审（聚焦复查）**：Gemini 这次只看了返工重做的单元 {', '.join(map(str, focus.get('units') or [])) or '-'}
   （成片时间窗 {focus.get('windows')}）、片尾 {focus.get('tail_window')}{'和全片声音' if focus.get('sound_full') else ''}。其余单元的画面和一审
   完全相同、没有重看：那里一审确认过的问题引擎自动记为仍存在（PERSISTS），不用为它们重复抽帧；`suspect_checks` 里
   `carried: FIRST_REVIEW` 的是沿用一审的结论。返工单元要像一审一样细看（油光/塑料脸、烧字形变是线主必返工项）。
""" if focus else "")
    return focus_note + f"""3b. **视频原生初审（Gemini，只是线索，不是结论）**：`{gemini}`（`status` 不是 OK 就跳过这一步）。逐条核对 `findings`（G1…）
   和 `suspect_checks`（S1…，本地测量的尾音/配乐/黑边/皮肤油光可疑点及 Gemini 的判断）：到对应时间点用 ffmpeg 抽帧（必要时
   0.25 s 一帧，皮肤/手/脸放大到原分辨率）看画面、量音频，自己判断。确认的：写进 problems（带严重度）和 `qa_defect_checklist`
   对应 QA-* 条目的 DEFECT findings（不属于必查清单的类别只写 problems）。不成立的：说明理由。
   `mode` 是 `multipass` 时，发现来自四个专审（每条的 `pass`）：A 画面/AI 瑕疵（QA-FACE-ARTIFACT 脸眼牙、QA-HAND-ARTIFACT 手指、
   QA-SKIN-SHEEN-DRIFT 皮肤油光/头发变湿、QA-SILENT-MOUTH 嘴动没声音、QA-CAMERA-WOBBLE 背景随人晃、QA-BODY-MORPH、QA-OBJECT-POP、QA-FLICKER、QA-PHYSICS、
   烧字、遮罩、黑边）、
   B 身份与场内连贯（QA-IDENTITY-MISMATCH 对照身份卡、LOOK-DRIFT 服装发型配饰、QA-PROP/LIGHTING/POSITION-CONTINUITY、
   QA-LOOKALIKE-CAST 两个角色看起来是同一个人，见 `cast_compare`）、
   C 声音（QA-LIPSYNC、QA-VOICE-INCONSISTENT、QA-WRONG-SPEAKER、QA-VOICE-GENDER 女角色男声/男角色女声、尾音、QA-LOUDNESS-JUMP、
   配乐、QA-SFX、QA-AUDIO-ARTIFACT）、
   D 导演/剪辑（QA-EDIT-FRAGMENT 碎镜头/不说话就切走、CRAFT-PACING、CRAFT-SHOT-GRAMMAR、CRAFT-BEAT-MISSED、CRAFT-CLARITY、CRAFT-OPENING-HOOK、CRAFT-ENDING-HOOK、
   CRAFT-EMOTION、CRAFT-ACTING-MONOTONY、CRAFT-SUBTITLE-READABILITY，以及 QA-PLAN-MISMATCH 该单元没拍出计划内容——逐单元结论见
   `plan_parity`：主被动反了、地点不对、计划的人不在、多出计划外的人、节拍没发生）。全部都要核对；确认后引擎这样处理（你只管判断真假）：烧字、身份/服装、
   脸与皮肤漂移、背景随人晃、手、声音性别不对、计划不符 → 付费重做该单元；声音类 → 免费 S7 重混/重剪；导演/剪辑类 → 记录并进知识库。
   你自己也必查这两条（Gemini 没报也要看）：**声音性别**——每个说话镜头，画面里开口的人是女性/男性，听到的声音是不是同性别
   （女角色配男声是硬伤，写 problems，带时间点和是谁）；**表演单调**——人物说话时有没有具体的小动作（整理袖口、握住桌沿、移开视线再看回、
   上前半步、抱臂、碰项链、歪头、轻呼一口气），还是干站着念台词、或多个镜头反复同一个手势（如双手向两侧摊开、竖起食指/指着对方；
   不同角色用同一个手势也算），听的人是不是僵住不动；
   单调就写 problems（`CRAFT-ACTING-MONOTONY`，kb_scope 写 global：这是导演问题，不分语言）。
   每一条 G/S 都要在 `qa_defect_checklist.gemini_verification` 里给结论：`[{{"id": "G1", "decision": "CONFIRMED|DISMISSED", "reason": "你看到/测到了什么"}}]`；
   CONFIRMED 的同时给 `"kb_scope": "global|language"` 和一句 `"kb_scope_reason"`（判法同第 3 步 problems 的 kb_scope；
   Gemini 自己的 `scope_hint` 只作参考）。
   Gemini 漏掉的问题照常自己查；它的判语不能代替你的观看，也不能照抄。
"""


def run_gemini_review(episode: str, request: Path, d: Path, env: dict[str, str]) -> dict[str, Any]:
    """The video-native pass before Codex starts: once per request (a recorded OK / over-budget / disabled result is
    reused; an error is retried once on the next attempt).  Never blocks: any failure returns a status."""
    out = d / "gemini_review.json"
    request_sha = _file_sha(request)
    prior = read_json(out)
    if prior.get("request_sha256") == request_sha and (prior.get("status") in ("OK", "SKIPPED")
                                                       or int(prior.get("_attempts") or 1) >= 2):
        return {"status": prior.get("status"), "path": str(out), "reused": True}
    engine, _ = roots()
    venv = engine / ".qingshan-venv" / "bin" / "python"
    tool = engine / "lines" / "nalu" / "runtime" / "tools" / "gemini_video_review.py"
    child = dict(env)
    child.pop(KEY_ENV, None)   # Codex's provider key name; the tool resolves the line's HopsAPI key itself
    p = provider() or {}
    if not child.get("HOPSAPI_API_KEY") and "hopsapi" in str(p.get("base_url") or "").lower() and p.get("api_key"):
        child["HOPSAPI_API_KEY"] = p["api_key"]
    try:
        subprocess.run([str(venv if venv.is_file() else sys.executable), str(tool), "--request", str(request),
                        "--out", str(out)], cwd=engine, env=child, capture_output=True, timeout=900, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "ERROR", "reason": f"{type(exc).__name__}"}
    record = read_json(out)
    if record.get("request_sha256") == request_sha and record.get("status") == "ERROR":
        attempts = int(prior.get("_attempts") or 0) + 1 if prior.get("request_sha256") == request_sha else 1
        write_json(out, {**record, "_attempts": attempts})
    return {"status": record.get("status") or "ERROR", "reason": record.get("reason"), "path": str(out),
            "cost_credits": record.get("cost_credits")}


def _review_paths(episode: str) -> tuple[Path, Path]:
    _, runtime = roots()
    base = runtime / "runtime" / "reviews" / episode
    return base / "final_audience_request.json", base / "final_audience_answers.json"


def review_status_code(episode: str) -> int:
    engine, runtime = roots()
    venv = engine / ".qingshan-venv" / "bin" / "python"
    tool = engine / "lines" / "nalu" / "runtime" / "tools" / "final_audience_review.py"
    # pass the roots explicitly: the heartbeat cron runs tick without NALU_RUNTIME_ROOT, and a machine without
    # .nalu_deployment.json then resolved another runtime and read 4 (PREPARE_REQUIRED) instead of 10
    # (field device …1324 E03, 2026-11-09: the producer was woken instead of the reviewer being launched)
    env = {**os.environ, "NALU_ENGINE_ROOT": str(engine), "NALU_RUNTIME_ROOT": str(runtime),
           "NALU_WORK_ROOT": os.environ.get("NALU_WORK_ROOT") or str(engine / "workflow" / "nalu")}
    try:
        return subprocess.run([str(venv if venv.is_file() else sys.executable), str(tool), "status", "--episode", episode],
                              cwd=engine, capture_output=True, text=True, timeout=600, env=env).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


def final_review_model() -> str:
    """``quality.final_review_model``; anything missing or unknown is the default, DIRECT_REVIEW_MODELS[0]."""
    quality = read_json(roots()[1] / "qingshan.json").get("quality")
    model = str((quality if isinstance(quality, dict) else {}).get("final_review_model") or "").strip()
    return model if model in (*DIRECT_REVIEW_MODELS, REVIEWER_MODEL) else DIRECT_REVIEW_MODELS[0]


def launch_direct_review(episode: str, request: Path, answers: Path, d: Path, state: dict[str, Any], model: str,
                         env: dict[str, str]) -> dict[str, Any] | None:
    """Start the one-call review ONCE per request; None = it already had its turn (failed, crashed, could not
    start), so the caller runs the default review.  It does not use up a default attempt."""
    request_sha = state.get("request_sha256")
    if state.get("direct_review_request") == request_sha:
        return None
    engine, _ = roots()
    tool = engine / "lines" / "nalu" / "runtime" / "tools" / "final_direct_review.py"
    if not tool.is_file():
        return None
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    process_id = f"direct-final-reviewer-{episode}-{ts}"
    venv = engine / ".qingshan-venv" / "bin" / "python"
    step3, log, record = d / f"direct_{ts}.step3.md", d / f"direct_{ts}.log", d / f"direct_{ts}.json"
    prompt = reviewer_prompt(episode, request, answers, process_id, "")
    step3.write_text(prompt[prompt.index("3. 逐镜（"):prompt.index("4. 按 `answer_contract`")].rstrip(), encoding="utf-8")
    child = dict(env)
    child.pop(KEY_ENV, None)   # Codex's provider key name; the tool resolves the line's HopsAPI key itself
    p = provider() or {}
    if not child.get("HOPSAPI_API_KEY") and "hopsapi" in str(p.get("base_url") or "").lower() and p.get("api_key"):
        child["HOPSAPI_API_KEY"] = p["api_key"]
    argv = [str(venv if venv.is_file() else sys.executable), str(tool),
            "--request", str(request), "--answers", str(answers), "--record", str(record), "--step3", str(step3),
            "--process-id", process_id, "--model", model, "--submit"]
    state["direct_review_request"] = request_sha
    try:
        with open(log, "w", encoding="utf-8") as out:
            proc = subprocess.Popen(with_follow_up_tick(argv), cwd=engine, stdout=out, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, env=child, start_new_session=True)
    except OSError:
        return None
    state.update({"pid": proc.pid, "log": str(log), "process_id": process_id, "model": f"hopsapi/{model}",
                  "direct_review": str(record), "started_at": datetime.now(timezone.utc).isoformat()})
    write_json(d / "reviewer.json", state)
    note(f"{episode} 独立终审：引擎启动 hopsapi/{model} 直接看片终审（pid {proc.pid}；失败自动改走原来的终审）")
    return {"status": "STARTED", "pid": proc.pid, "attempt": 0, "log": str(log)}


#: bump when reviewer_prompt changes in a way that can turn an EXHAUSTED review into a valid one; an updated
#: engine then gets a fresh set of reviewer attempts for the same request (…1324 E04: the sound pass rule)
REVIEWER_PROMPT_VERSION = "4"   # 3: video-native Gemini pass + local evidence pack (2026-11-19); 4: multi-pass (11-20)


def launch_reviewer(episode: str) -> dict[str, Any]:
    """Start (at most MAX_REVIEWER_ATTEMPTS times) the independent final-audience reviewer for one episode."""
    env = codex_env()
    exe = codex_exe(env)
    if not exe or env is None:
        return {"status": "BLOCKED", "reason": "CODEX_OR_PROVIDER_MISSING"}
    engine, _ = roots()
    d = run_dir(episode) / "final_reviewer"
    d.mkdir(parents=True, exist_ok=True)
    state = read_json(d / "reviewer.json")
    if alive(state.get("pid")):
        return {"status": "RUNNING", "pid": state.get("pid"), "log": state.get("log")}
    request, answers = _review_paths(episode)
    if not request.is_file():
        return {"status": "BLOCKED", "reason": f"REVIEW_REQUEST_MISSING:{request}"}
    request_sha = _file_sha(request)
    if state.get("request_sha256") != request_sha or state.get("prompt_version") != REVIEWER_PROMPT_VERSION:
        # a new cut / new request, or a fixed reviewer prompt from an engine update: a fresh set of attempts
        state = {"request_sha256": request_sha, "prompt_version": REVIEWER_PROMPT_VERSION,
                 "resumes": state.get("resumes") or {}}
    attempts = int(state.get("attempts") or 0)
    if attempts >= MAX_REVIEWER_ATTEMPTS:
        return {"status": "EXHAUSTED", "attempts": attempts, "log": state.get("log")}
    model = final_review_model()
    if model in DIRECT_REVIEW_MODELS and not attempts:
        started = launch_direct_review(episode, request, answers, d, state, model, env)
        if started:
            return started
        note(f"{episode} 独立终审：{model} 直接看片终审没有完成，改走原来的终审（{REVIEWER_MODEL_ID}）")
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    process_id = f"codex-final-reviewer-{episode}-{ts}"
    venv = engine / ".qingshan-venv" / "bin" / "python"
    submit_cmd = (f"{venv} {engine}/lines/nalu/runtime/tools/final_audience_review.py submit --episode {episode} "
                  f"--request {request} --answers {answers}")
    pfile, log, last = d / f"review_{ts}.prompt.md", d / f"review_{ts}.jsonl", d / f"review_{ts}.last.txt"
    # video-native pass first (line owner 2026-11-19): advisory, never blocks the Codex reviewer
    gemini = run_gemini_review(episode, request, d, env)
    state["gemini_review"] = gemini
    if gemini.get("status") == "OK":
        note(f"{episode} 独立终审：Gemini 视频初审完成（{gemini.get('cost_credits')} credits），交 Codex 逐条核实")
    pfile.write_text(reviewer_prompt(episode, request, answers, process_id, submit_cmd,
                                     gemini=Path(gemini["path"]) if gemini.get("status") == "OK" else None),
                     encoding="utf-8")
    argv = [exe, "exec", "--json", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check",
            "-m", REVIEWER_MODEL, "-o", str(last), *cache_relay_args(), "-c", "project_doc_max_bytes=0", "-"]
    with open(log, "w", encoding="utf-8") as out, open(pfile, encoding="utf-8") as stdin:
        proc = subprocess.Popen(with_follow_up_tick(argv), cwd=engine, stdout=out, stderr=subprocess.DEVNULL,
                                stdin=stdin, env=env, start_new_session=True)
    state.update({"pid": proc.pid, "attempts": attempts + 1, "log": str(log), "process_id": process_id,
                  "model": REVIEWER_MODEL_ID, "started_at": datetime.now(timezone.utc).isoformat()})
    write_json(d / "reviewer.json", state)
    note(f"{episode} 独立终审：引擎启动审核者（{REVIEWER_MODEL_ID}，第 {attempts + 1} 次，pid {proc.pid}）")
    return {"status": "STARTED", "pid": proc.pid, "attempt": attempts + 1, "log": str(log)}


MAX_RESUMES_AFTER_REVIEW = 2


def _file_sha(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def final_review_step(episode: str) -> dict[str, Any]:
    """FINAL_REVIEW_REQUIRED: launch / wait for the reviewer; RESUME once a review is on record (twice at most
    per request, so a producer that keeps stopping here goes to the agent instead of looping)."""
    path = run_dir(episode) / "final_reviewer" / "reviewer.json"
    state = read_json(path)
    if alive(state.get("pid")):
        return {"status": "RUNNING"}
    code = review_status_code(episode)
    if code != REVIEW_REQUIRED_CODE:
        request_sha = _file_sha(_review_paths(episode)[0])
        resumes = state.get("resumes") or {}
        if int(resumes.get(request_sha) or 0) >= MAX_RESUMES_AFTER_REVIEW:
            return {"status": "PRODUCER_STILL_STOPPED", "review_status_code": code}
        resumes[request_sha] = int(resumes.get(request_sha) or 0) + 1
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {**state, "resumes": resumes})
        return {"status": "RESUME_PRODUCER", "review_status_code": code}
    return launch_reviewer(episode)


# ---------------------------------------------------------------------------------- independent script review (S1)
# E28 (device …1101, 2026-11-25): S1 stopped on WRITER_CAPABILITY_STEP_OWED:SCRIPT_REVIEW_MISSING for ~4 h.  The
# writer must not review its own script (writer_capability.review_independence), and nothing launched the
# independent reader -- the writer waited for a reviewer prompt file nobody wrote, until a maintainer authored one by
# hand.  The engine now does it the way it runs the final review: it writes the request (script_review.py request),
# writes the reviewer prompt, starts a separate `codex exec` (fresh thread, REVIEWER_MODEL) that submits its own
# answers, then resumes the writer once to respond.  Free (no paid provider call), bounded attempts.
SCRIPT_REVIEW_OWED = ("WRITER_CAPABILITY_STEP_OWED:SCRIPT_REVIEW_MISSING",
                      "WRITER_CAPABILITY_STEP_OWED:SCRIPT_REVIEW_NOT_INDEPENDENT")
MAX_SCRIPT_REVIEWER_ATTEMPTS = 2
SCRIPT_REVIEWER_PROMPT_NAME = "independent_reviewer_prompt.txt"
SCRIPT_REVIEWER_ID = "claude-code-nalu-vlm"   # nalu_qa_common.REVIEWER_ID: the protocol constant the validator demands


def script_review_owed(episode: str) -> bool:
    return any(str(b).startswith(SCRIPT_REVIEW_OWED) for b in _s1_blockers(episode))


def _engine_env() -> dict[str, str]:
    engine, runtime = roots()
    return {**os.environ, "NALU_ENGINE_ROOT": str(engine), "NALU_RUNTIME_ROOT": str(runtime),
            "NALU_WORK_ROOT": os.environ.get("NALU_WORK_ROOT") or str(engine / "workflow" / "nalu")}


def script_review_requests(episode: str) -> list[Path]:
    """The episode's script-review requests, oldest first (vlm_review_protocol names them <EP>-script_review-<run>)."""
    base = roots()[1] / "runtime" / "reviews" / episode
    return sorted(base.glob(f"{episode}-script_review-*_request.json"), key=lambda p: (p.stat().st_mtime, p.name))


def script_review_submitted(request: Path) -> Path | None:
    """The validated submission bound to ``request`` (same sha), or None."""
    path = request.with_name(request.name.replace("_request.json", "_submitted.json"))
    record = read_json(path)
    if ((record.get("validation") or {}).get("status") == "PASS"
            and record.get("request_sha256") == _file_sha(request)):
        return path
    return None


def write_script_review_request(episode: str) -> tuple[Path | None, str]:
    """script_review.py request --episode <EP> (offline, free).  Returns (request, error)."""
    engine, _ = roots()
    venv = engine / ".qingshan-venv" / "bin" / "python"
    tool = engine / "lines" / "nalu" / "runtime" / "tools" / "script_review.py"
    try:
        done = subprocess.run([str(venv if venv.is_file() else sys.executable), str(tool), "request",
                               "--episode", episode], cwd=engine, env=_engine_env(), capture_output=True,
                              text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"{type(exc).__name__}"
    try:
        out = json.loads((done.stdout or "").strip().splitlines()[-1])
        path = Path(out["request"])
    except (IndexError, ValueError, KeyError, TypeError):
        return None, f"exit={done.returncode}:{(done.stderr or done.stdout or '')[-200:]}"
    return (path, "") if path.is_file() else (None, f"REQUEST_NOT_WRITTEN:{path}")


def script_reviewer_prompt(episode: str, request: Path, answers: Path, process_id: str, submit_cmd: str,
                           template_cmd: str) -> str:
    return f"""你是 NALU 短剧 {episode} 的**独立剧本审核者**（读者视角），不是写手。你只读审核请求里的匿名梗概，不看、不信任何生产记录或写手的说法。

1. 读审核请求：`{request}`。`reviewer_contract` 的规则、`questionnaire`（每题的 enum）、`observed_fields` 和每个 item 的
   `media[].path`（匿名梗概，sha 已绑定）、`closed_vocabulary`、`scene_labels` 就是你要做的全部。
2. 从头到尾读完梗概（`media[].path` 指向的文件）再作答。梗概末尾的「Places」列表是剧本声明的每个地点（L1、L2…）的原话和在场人数：
   逐个判断它是不是一个画得出来、每个镜头都一样的具体地点（车要写清什么车、几座、车内还是车外），每场有没有不换场就跑到别处
   （比如车内场里有人「走到路边」）；再检查故事连贯：谁在哪、道具在谁手里、时间、场与场的因果、角色知道什么。问题都写进 confusion_points。
3. 先生成空模板看格式：`{template_cmd}`（它写出 `*_answers_TEMPLATE.json`，那只是模板，不能提交）。
   按模板格式把你自己的答案写到 `{answers}`：
   - `schema` 用模板里的值；删掉模板标记字段 `__NOT_A_REVIEW_FILL_EVERY_NULL__` 和 `_refusal`，`reviewer` = `{SCRIPT_REVIEWER_ID}`，
     `reviewed_at` = 当前 UTC ISO 时间，`request_path` = 请求路径，`request_sha256` 用 `sha256sum` 算请求文件；
   - 每个 item：`answers` 每题只填它 enum 里的一个值（FAIL 表示文字没给你这题要的东西，是给写手的问题，不是否决）；
     `observation` 写你实际读到了什么（至少几十个字，具体到场景和事件）；`observed` 的每个字段都给列表（闭合词表里的值，
     词表外的写 `UNDECLARED:<你读到的>`）；每个 item 都要加 `confusion_points`（模板里没有这个键）：列出每个让你困惑的点（`scene` 用 `scene_labels` 里的标签，
     `question` 用你自己的话，`why` 说明文字为什么没交代清楚），没有就写空列表 `[]`；`defects` 写 `[]` 或你发现的问题。
   如实判断，不要为了通过而改答案；也不要打分。
4. 自己提交：`{submit_cmd}`。退出码 0 就完成；退出码 2（INVALID）就读输出里的 failures，修正答案格式后再提交一次。
5. 只允许写 `{answers}`、模板文件和你在 `$TMPDIR` 下的临时目录；不改剧本、合同、引擎、订单或任何其它文件；不读任何密钥文件。
   审核者 id `{process_id}` 只用于记录。
最后一行输出：`SCRIPT_REVIEW_SUBMITTED: {{"exit_code": <submit 退出码>}}`
"""


def launch_script_reviewer(episode: str) -> dict[str, Any]:
    """Start (at most MAX_SCRIPT_REVIEWER_ATTEMPTS times per request) the independent script reviewer."""
    env = codex_env()
    exe = codex_exe(env)
    if not exe or env is None:
        return {"status": "BLOCKED", "reason": "CODEX_OR_PROVIDER_MISSING"}
    engine, _ = roots()
    d = run_dir(episode) / "script_reviewer"
    d.mkdir(parents=True, exist_ok=True)
    state = read_json(d / "reviewer.json")
    if alive(state.get("pid")):
        return {"status": "RUNNING", "pid": state.get("pid"), "log": state.get("log")}
    requests = script_review_requests(episode)
    request = requests[-1] if requests else None
    if request is None:  # the writer never asked: the engine writes the request (binds the current narrative)
        request, error = write_script_review_request(episode)
        if request is None:
            return {"status": "BLOCKED", "reason": f"SCRIPT_REVIEW_REQUEST_FAILED:{error}"}
    request_sha = _file_sha(request)
    if state.get("request_sha256") != request_sha:
        state = {"request_sha256": request_sha}
    attempts = int(state.get("attempts") or 0)
    if attempts >= MAX_SCRIPT_REVIEWER_ATTEMPTS:
        return {"status": "EXHAUSTED", "attempts": attempts, "log": state.get("log")}
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    process_id = f"codex-script-reviewer-{episode}-{ts}"
    venv = engine / ".qingshan-venv" / "bin" / "python"
    tools = engine / "lines" / "nalu" / "runtime" / "tools"
    answers = request.with_name(request.name.replace("_request.json", "_answers.json"))
    submit_cmd = f"{venv} {tools}/script_review.py submit --request {request} --answers {answers}"
    template_cmd = f"{venv} {tools}/vlm_review_protocol.py example-answers --request {request}"
    prompt = script_reviewer_prompt(episode, request, answers, process_id, submit_cmd, template_cmd)
    # the same file name a maintainer once wrote by hand (E28): the prompt is the engine's, on disk, every time
    work = Path(env.get("NALU_WORK_ROOT") or engine / "workflow" / "nalu") / episode / "script_review"
    try:
        work.mkdir(parents=True, exist_ok=True)
        (work / SCRIPT_REVIEWER_PROMPT_NAME).write_text(prompt, encoding="utf-8")
    except OSError:
        pass
    pfile, log, last = d / f"review_{ts}.prompt.md", d / f"review_{ts}.jsonl", d / f"review_{ts}.last.txt"
    pfile.write_text(prompt, encoding="utf-8")
    argv = [exe, "exec", "--json", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check",
            "-m", REVIEWER_MODEL, "-o", str(last), *cache_relay_args(), "-c", "project_doc_max_bytes=0", "-"]
    with open(log, "w", encoding="utf-8") as out, open(pfile, encoding="utf-8") as stdin:
        proc = subprocess.Popen(with_follow_up_tick(argv), cwd=engine, stdout=out, stderr=subprocess.DEVNULL,
                                stdin=stdin, env=env, start_new_session=True)
    state.update({"pid": proc.pid, "attempts": attempts + 1, "log": str(log), "process_id": process_id,
                  "request": str(request), "model": REVIEWER_MODEL_ID,
                  "started_at": datetime.now(timezone.utc).isoformat()})
    write_json(d / "reviewer.json", state)
    note(f"{episode} 独立剧本审核：引擎启动审核者（{REVIEWER_MODEL_ID}，第 {attempts + 1} 次，pid {proc.pid}）")
    return {"status": "STARTED", "pid": proc.pid, "attempt": attempts + 1, "log": str(log), "request": str(request)}


SCRIPT_REVIEW_RESPOND_MESSAGE = (
    "S1 的 WRITER_CAPABILITY_STEP_OWED:SCRIPT_REVIEW_* 已由引擎处理：引擎启动的独立剧本审核者已提交审核 {submitted}"
    "（你没有写、也不要改）。现在正式回应：读它的 items[].confusion_points，按 lines/nalu/runtime/tools/script_review.py "
    "写回应 JSON（schema nalu.script_review_writer_responses.v1，responder 写 codex-writer，submitted_sha256 = 该文件 sha256，"
    "每个困惑点一条 REVISED/EXPLAINED，没有困惑点就 items: []；地点/连贯类困惑点按 LOCATION_SPECIFICITY_V1 改："
    "CAST_PROPS locations[].description(+description_en) 写成唯一具体的地点（车：车型、颜色、几座、车内/车外），"
    "一场只在一个地点的一侧，人物出车/出门就另起一场新地点），然后跑 "
    "`script_review.py respond --submitted {submitted} --responses <你的回应> --out {report}`，"
    "改了剧本就先改再回应；之后重跑 S1→S3 照常生产。免费，不问线主，不要自己审自己的剧本，不报 BLOCKED。")


def script_review_step(episode: str, session: dict[str, Any]) -> dict[str, Any]:
    """S1 owes an independent script review: launch / wait for the reviewer; once its submission is on record,
    RESUME the writer to respond (once per submission)."""
    state = read_json(run_dir(episode) / "script_reviewer" / "reviewer.json")
    if alive(state.get("pid")):
        return {"status": "RUNNING", "pid": state.get("pid")}
    for request in reversed(script_review_requests(episode)):
        submitted = script_review_submitted(request)
        if submitted is None:
            continue
        sha = _file_sha(submitted)
        if sha in (session.get("script_review_resumed") or []):
            return {"status": "WRITER_STILL_OWES_RESPONSE", "submitted": str(submitted)}
        return {"status": "RESUME_WRITER", "submitted": str(submitted), "submitted_sha256": sha}
    return launch_script_reviewer(episode)


def provider() -> dict[str, str] | None:
    _, runtime = roots()
    cred = runtime / "credentials"
    p = read_json(cred / "llm_provider.json")
    if p.get("api_key"):
        return {k: str(v) for k, v in p.items()}
    try:
        key = (cred / "codex_api_key").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return {"api_key": key} if key else None


def codex_env() -> dict[str, str] | None:
    p = provider()
    if not p:
        return None
    engine, runtime = roots()
    env = dict(os.environ)
    # provider keys stay out of Codex's process; paid_stage.sh loads them from .env for the paid child
    for name in SECRET_ENV_NAMES:
        env.pop(name, None)
    env[KEY_ENV] = p["api_key"]
    env.setdefault("NALU_ENGINE_ROOT", str(engine))
    env.setdefault("NALU_RUNTIME_ROOT", str(runtime))
    env.setdefault("NALU_WORK_ROOT", str(engine / "workflow" / "nalu"))
    env.setdefault("NALU_QA_WORKERS", "1")
    env.setdefault("NALU_Q2_WORKERS", "1")
    env.setdefault("NALU_COMPACT_OUTPUT", "1")   # nalu_pipeline prints stage lines only; the run log keeps the rest
    lookup = ":".join([*tool_dirs(), env.get("PATH", "")])
    # codex is `#!/usr/bin/env node`: the first node on PATH runs it, so the newest node's directory goes first.
    # …1101: a recorded /usr/bin (node v12) sat ahead of nvm's v22 and every cron resume died at codex.js:2.
    # The codex executable itself is still resolved in the original order (CODEX_LOOKUP_PATH).
    best = newest_node_dir(lookup.split(":"))
    env["PATH"] = ":".join([best, lookup]) if best else lookup
    env[CODEX_LOOKUP_ENV] = lookup
    return env


CODEX_LOOKUP_ENV = "NALU_CODEX_LOOKUP_PATH"


def cache_relay_args() -> list[str]:
    """``-c model_providers.nalu.base_url=<local relay>`` when the prompt-cache relay is up (codex_cache_relay.py:
    adds ``prompt_cache_retention: "24h"`` so an idle wait on remote work does not re-bill the whole context; owner
    2026-12-02).  [] -- Codex talks to the provider directly, as before -- when the Codex config is not the NALU one,
    the relay is disabled (NALU_CODEX_CACHE_RELAY=off) or does not answer its health check.  Never raises."""
    try:
        cfg = (codex_home() / "config.toml").read_text(encoding="utf-8")
        if not cfg.startswith("# NALU") or not re.search(r'^model_provider\s*=\s*"nalu"', cfg, re.M):
            return []
        m = re.search(r'^\s*base_url\s*=\s*"([^"]+)"', cfg, re.M)
        if not m:
            return []
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        import codex_cache_relay  # noqa: PLC0415
        url = codex_cache_relay.ensure(roots()[1], m.group(1))
    except Exception:  # noqa: BLE001 -- the relay is an optimisation; direct always works
        return []
    return ["-c", f'model_providers.nalu.base_url="{url}"'] if url else []


def codex_exe(env: dict[str, str] | None) -> str | None:
    """The first codex on the lookup path that actually starts (`codex --version` exits 0).  Field device …1101
    2026-11-11: ~/.npm-global/bin/codex was a broken install ("Missing optional dependency
    @openai/codex-linux-x64") ahead of the working nvm one, so every cron resume died at once."""
    env = env or dict(os.environ)
    lookup = env.get(CODEX_LOOKUP_ENV) or env.get("PATH") or ""
    candidates = [str(Path(d) / "codex") for d in dict.fromkeys(lookup.split(":"))
                  if d and os.access(Path(d) / "codex", os.X_OK) and not (Path(d) / "codex").is_dir()]
    for exe in candidates:
        try:
            if subprocess.run([exe, "--version"], env=env, capture_output=True, timeout=30).returncode == 0:
                return exe
        except (OSError, subprocess.SubprocessError):
            continue
    return candidates[0] if candidates else None


def tool_dirs() -> list[str]:
    """Where codex / node live on this host: the user bins, the directories setup_host.sh recorded in
    ~/.nalu_tool_path while the agent's full PATH was visible, and any nvm node bin (the system cron runs with a
    bare PATH; …1037 / …0899 2026-11-10 fleet resume failed CODEX_NOT_INSTALLED)."""
    home = Path.home()
    dirs = [str(home / ".local/bin"), str(home / ".npm-global/bin")]
    try:
        dirs += [d for d in (home / ".nalu_tool_path").read_text(encoding="utf-8").strip().split(":") if d]
    except OSError:
        pass
    dirs += sorted((str(p) for p in home.glob(".nvm/versions/node/*/bin")), reverse=True)
    dirs += gateway_path_dirs()
    return list(dict.fromkeys(dirs))


def newest_node_dir(candidates: list[str]) -> str:
    """The directory holding the highest-version `node` among the candidates ("" if none answers)."""
    best, best_version = "", (0,)
    for d in dict.fromkeys(c for c in candidates if c):
        node = Path(d) / "node"
        if not node.exists():
            continue
        try:
            out = subprocess.run([str(node), "-v"], capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        m = re.match(r"v(\d+)\.(\d+)\.(\d+)", out)
        version = tuple(int(x) for x in m.groups()) if m else (0,)
        if version > best_version:
            best, best_version = d, version
    return best


def gateway_path_dirs() -> list[str]:
    """PATH entries of this user's running OpenClaw gateway (Linux /proc).  The gateway runs the agent with the
    node that codex needs; under the system cron /usr/bin/node was an old one and codex.js died at line 2
    (…0899 / …1037 / …1101 2026-11-10: every cron resume "STARTED" and exited at once)."""
    out: list[str] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return out
    uid = os.getuid()
    for pid_dir in proc.iterdir():
        if not pid_dir.name.isdigit():
            continue
        try:
            if pid_dir.stat().st_uid != uid:
                continue
            cmd = (pid_dir / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="ignore")
            if "openclaw" not in cmd:
                continue
            env = (pid_dir / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        for item in env:
            if item.startswith(b"PATH="):
                out += [d for d in item[5:].decode(errors="ignore").split(":")
                        if d and (Path(d) / "node").exists()]
        if out:
            break
    return out


# --------------------------------------------------------------------------------- follow-up tick (wall time)
# Line owner 2026-11-28 「每集时长比以前翻倍了都不止」: an S6 chain link is render -> paid run stops for a review ->
# tick resumes Codex -> Codex reviews -> tick re-runs S6.  Every hand-off waited for the next 3-min system cron
# (~1.5 min on average, 30-50 hand-offs per BILI_V1 episode on …1101 E30 / …1205 E17).  The process that ends a
# step -- a Codex turn, a tick-launched paid re-run, an engine-launched reviewer -- now starts ONE system tick a few
# seconds after it exits.  It is the very tick the cron runs (same lock, same decisions, same budget / order /
# durable-store path, nothing bypassed); a tick that finds the lock held simply exits.  NALU_FOLLOW_UP_TICK=0
# switches it off.
FOLLOW_UP_TICK_ENV = "NALU_FOLLOW_UP_TICK"
FOLLOW_UP_TICK_DELAY_S = 5


def follow_up_tick_enabled() -> bool:
    """On unless switched off, and only where the system cron tick runs (it writes runtime/system_tick.log): a host
    without the cron (a lab checkout, a test runtime) never gets a tick it did not have before."""
    if str(os.environ.get(FOLLOW_UP_TICK_ENV, "1")).strip().lower() in ("0", "off", "false", "no"):
        return False
    return (roots()[1] / "runtime" / "system_tick.log").is_file()


def follow_up_tick_snippet() -> str | None:
    """A detached ``sleep; tick --system`` shell fragment (ending in ``&``), or None when switched off."""
    if not follow_up_tick_enabled():
        return None
    import shlex  # noqa: PLC0415
    engine, runtime = roots()
    log = runtime / "runtime" / "system_tick.log"
    work = os.environ.get("NALU_WORK_ROOT") or str(engine / "workflow" / "nalu")
    unset = " ".join(f"-u {n}" for n in (KEY_ENV, *SECRET_ENV_NAMES))
    cmd = (f"env {unset} NALU_ENGINE_ROOT={shlex.quote(str(engine))} NALU_RUNTIME_ROOT={shlex.quote(str(runtime))} "
           f"NALU_WORK_ROOT={shlex.quote(work)} NALU_TICK_FOLLOW_UP=1 "
           f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} tick --system")
    return (f"( sleep {FOLLOW_UP_TICK_DELAY_S}; cd {shlex.quote(str(engine))} && exec {cmd} ) "
            f">> {shlex.quote(str(log))} 2>&1 < /dev/null &")


def with_follow_up_tick(argv: list[str]) -> list[str]:
    """``argv`` wrapped so that one follow-up tick starts once it exits (its exit code is kept)."""
    snippet = follow_up_tick_snippet()
    if not snippet:
        return list(argv)
    return ["/bin/sh", "-c", f'"$@"; rc=$?; {snippet} exit $rc', "nalu-follow-up-tick", *[str(a) for a in argv]]


def spawn_follow_up_tick() -> bool:
    """Start the follow-up tick now (detached; it sleeps first, so the caller has exited by then)."""
    snippet = follow_up_tick_snippet()
    if not snippet:
        return False
    try:
        (roots()[1] / "runtime").mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["/bin/sh", "-c", snippet], cwd=str(roots()[0]), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def runner(episode: str, log: str, last: str, argv_json: str) -> int:
    """Background runner: run codex, then append its last message verbatim as a Claude-compatible result line."""
    argv = json.loads(argv_json)
    env = codex_env() or dict(os.environ)
    engine, _ = roots()
    began = time.time()
    with open(log, "a", encoding="utf-8") as out:
        rc = subprocess.call(argv, cwd=engine, stdout=out, stderr=subprocess.DEVNULL, env=env,
                             stdin=subprocess.DEVNULL)
    thread_id = None
    usage: dict[str, int] = {}
    err_msg = None
    for line in Path(log).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "thread.started":
            thread_id = ev.get("thread_id")
        if ev.get("type") == "turn.completed":
            for k, v in (ev.get("usage") or {}).items():
                if isinstance(v, int):
                    usage[k] = usage.get(k, 0) + v
        if ev.get("type") == "turn.failed":
            err_msg = json.dumps(ev.get("error"), ensure_ascii=False)[:500]
    try:
        last_text = Path(last).read_text(encoding="utf-8")
    except FileNotFoundError:
        last_text = ""
    result = {"type": "result", "engine": "codex", "session_id": thread_id, "exit_code": rc,
              "is_error": bool(rc != 0 or err_msg), "error": err_msg,
              "result": last_text[-3000:], "usage": usage,
              "finished_at": datetime.now(timezone.utc).isoformat()}
    with open(log, "a", encoding="utf-8") as out:
        out.write(json.dumps(result, ensure_ascii=False) + "\n")
    d = run_dir(episode)
    s = read_json(d / "session.json")
    if thread_id and not s.get("codex_thread_id"):
        s["codex_thread_id"] = thread_id
        s["session_id"] = thread_id
        write_json(d / "session.json", s)
    record_wakeup(episode, log, thread_id, began)
    spawn_follow_up_tick()   # the turn ended: the tick decides now instead of at the next 3-min cron
    return rc


# ------------------------------------------------------------------------- per-wake-up context accounting
# Owner 2026-12-07: make the context slimming measurable.  After every producer turn the runner appends one row to
# claude_code/<EP>/wakeups.jsonl from Codex's own rollout (per model request: input / cached / output tokens), and
# every stop the heartbeat answers without waking Codex goes to heartbeat_handled.jsonl; llm_spend.py sums both.
WAKEUPS = "wakeups.jsonl"
HEARTBEAT_HANDLED = "heartbeat_handled.jsonl"


def _rollout_files(thread_id: str) -> list[Path]:
    if not thread_id or not re.fullmatch(r"[A-Za-z0-9_-]+", thread_id):
        return []
    try:
        return sorted((codex_home() / "sessions").rglob(f"rollout-*{thread_id}.jsonl"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return []


def turn_requests(thread_id: str, since: float) -> list[dict[str, int]]:
    """``last_token_usage`` of every model request the thread made at or after ``since`` (epoch seconds)."""
    rows: list[dict[str, int]] = []
    for path in _rollout_files(thread_id):
        prev = None
        try:
            with path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"token_count"' not in line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    info = (ev.get("payload") or {}).get("info") if isinstance(ev.get("payload"), dict) else None
                    if not isinstance(info, dict) or not isinstance(info.get("last_token_usage"), dict):
                        continue
                    total = json.dumps(info.get("total_token_usage"), sort_keys=True)
                    if total == prev:   # Codex repeats a token_count without a new request (rate-limit refresh)
                        continue
                    prev = total
                    ts = _epoch(ev.get("timestamp"))
                    if ts is not None and ts < since - 1:
                        continue
                    last = info["last_token_usage"]
                    rows.append({k: int(last.get(k) or 0) for k in ("input_tokens", "cached_input_tokens",
                                                                     "output_tokens")})
        except OSError:
            continue
    return rows


def record_wakeup(episode: str, log: str, thread_id: str | None, began: float) -> dict[str, Any] | None:
    """One row per producer turn: requests, per-request context (avg / max / first), tokens and credits.  Never
    raises (accounting must not break the runner)."""
    try:
        reqs = turn_requests(str(thread_id or ""), began)
        ctx = [r["input_tokens"] for r in reqs]
        tokens = {k: sum(r[k] for r in reqs) for k in ("input_tokens", "cached_input_tokens", "output_tokens")}
        session = read_json(run_dir(episode) / "session.json")
        model = str(session.get("turn_model") or "") if session.get("log") == str(log) else ""
        spend = _load_engine_tool("llm_spend")
        model = model or (spend._provider_model(roots()[1]) if spend is not None else "")
        # per request: a request over the long-context threshold is charged the long tier in full
        credits = (float(spend.requests_credits(reqs, model)) if hasattr(spend, "requests_credits")
                   else float(spend.codex_credits(tokens, model))) if spend is not None else None
        row = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "log": Path(log).name,
               "thread": thread_id, "model": model or None, "fresh_thread": not session.get("resumed_from"),
               "requests": len(reqs),
               "context_avg": round(sum(ctx) / len(ctx)) if ctx else 0, "context_max": max(ctx) if ctx else 0,
               "context_first": ctx[0] if ctx else 0, "tokens": tokens, "credits": credits,
               "seconds": round(time.time() - began)}
        with (run_dir(episode) / WAKEUPS).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row
    except Exception:  # noqa: BLE001
        return None


def log_heartbeat_handled(episode: str, kind: str, **detail: Any) -> None:
    """A stop the heartbeat answered itself instead of waking Codex (counted by llm_spend.py).  Never raises."""
    try:
        row = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": kind, **detail}
        with (run_dir(episode) / HEARTBEAT_HANDLED).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001
        pass


#: owner 2026-12-10 (Codex cost cut item 3): a resume that only relays (the episode finished S8; the producer just
#: reports) runs this turn on gpt-6-luna (`codex exec resume -m`); every judgement turn stays on the thread's sol model.
#: NALU_RELAY_MODEL=off keeps relays on sol too.
RELAY_MODEL_ENV = "NALU_RELAY_MODEL"
DEFAULT_RELAY_MODEL = "gpt-6-luna"


def relay_model() -> str | None:
    m = str(os.environ.get(RELAY_MODEL_ENV) or DEFAULT_RELAY_MODEL).strip()
    return None if m.lower() in ("", "0", "off", "false", "no") else m


def launch(episode: str, prompt: str, resume_id: str | None, *, keep_counters: bool = False,
           model: str | None = None) -> dict[str, Any]:
    env = codex_env()
    exe = codex_exe(env)
    if not exe:
        return {"status": "BLOCKED", "reason": "CODEX_NOT_INSTALLED"}
    if env is None:
        return {"status": "BLOCKED", "reason": "LLM_PROVIDER_MISSING"}
    d = run_dir(episode)
    session = read_json(d / "session.json")
    if alive(session.get("pid")):
        return {"status": "ALREADY_RUNNING", "pid": session.get("pid"), "log": session.get("log")}
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log = d / f"run_{ts}.jsonl"
    last = d / f"run_{ts}.last.txt"
    pfile = d / f"run_{ts}.prompt.md"
    pfile.write_text(prompt, encoding="utf-8")
    common = ["--json", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check", "-o", str(last),
              *cache_relay_args(), *context_config_args(), *(["-m", model] if model and resume_id else [])]
    argv = [exe, "exec", "resume", *common, resume_id, "-"] if resume_id else [exe, "exec", *common, "-"]
    # the contract is long: feed the prompt on stdin from a file instead of argv
    argv = ["/bin/sh", "-c", 'exec "$0" "$@" < "$NALU_CODEX_PROMPT_FILE"', *argv]
    env["NALU_CODEX_PROMPT_FILE"] = str(pfile)
    log.write_text("", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_run", "--episode", episode,
                             "--log", str(log), "--last", str(last), "--argv", json.dumps(argv)],
                            cwd=roots()[0], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL, env=env, start_new_session=True)
    first_run = not session.get("log")
    session.update({"episode": episode, "engine": "codex", "pid": proc.pid, "log": str(log),
                    "started_at": datetime.now(timezone.utc).isoformat(), "resumed_from": resume_id,
                    "turn_model": model if model and resume_id else None})
    if not resume_id:
        # the engine the episode's work starts on (engine_restart.episode_engine), recorded on its FIRST run only
        # (no earlier log) and kept across hand-off threads and resumes, so a later setup that moves the HEAD under
        # the episode does not hide it
        if first_run and not re.fullmatch(r"[0-9a-f]{40}", str(session.get("engine_sha") or "")):
            try:
                head = subprocess.run(["git", "-C", str(roots()[0]), "rev-parse", "HEAD"], capture_output=True,
                                      text=True, timeout=10).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                head = ""
            if re.fullmatch(r"[0-9a-f]{40}", head):
                session["engine_sha"] = head
        session.pop("codex_thread_id", None)
        session["session_id"] = None
        # what this thread's opening prompt was built on: a resume after an engine / contract change opens a new
        # thread instead (a resumed thread replays its first prompt, so new rules would never reach it)
        session["thread_engine_sha"] = engine_head()
        session["thread_contract_sha"] = contract_fingerprint()
        session["thread_started_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not keep_counters:  # a fresh hand-off thread continues the same episode: its resume caps still count
            session["no_status_resumes"] = 0
    write_json(d / "session.json", session)
    return {"status": "STARTED", "engine": "codex", "pid": proc.pid, "log": str(log), "resumed_from": resume_id}


def parse_log(log: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"session_id": None, "result": None, "is_error": None, "nalu_status": None,
                            "last_assistant_text": None, "events": 0, "usage": {}, "last_error": None}
    if not log.is_file():
        return info
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        info["events"] += 1
        t = ev.get("type")
        if t == "thread.started":
            info["session_id"] = ev.get("thread_id")
        elif t == "item.completed":
            it = ev.get("item") or {}
            if it.get("type") == "agent_message" and it.get("text"):
                info["last_assistant_text"] = it["text"][-1500:]
        elif t == "turn.completed":
            for k, v in (ev.get("usage") or {}).items():
                if isinstance(v, int):
                    info["usage"][k] = info["usage"].get(k, 0) + v
        elif t in ("error", "turn.failed"):
            info["last_error"] = (ev.get("message") or json.dumps(ev.get("error"), ensure_ascii=False))[:300]
        elif t == "result":
            info["result"] = str(ev.get("result") or "")[-3000:]
            info["is_error"] = ev.get("is_error")
            info["session_id"] = ev.get("session_id") or info["session_id"]
            if ev.get("engine") != "codex":  # a Claude Code run (before the switch)
                for k in ("input_tokens", "output_tokens"):
                    v = (ev.get("usage") or {}).get(k)
                    if isinstance(v, int):
                        info["usage"][k] = info["usage"].get(k, 0) + v
    text = info["result"] or info["last_assistant_text"] or ""
    found = STATUS_RE.findall(text)
    if found:
        try:
            info["nalu_status"] = json.loads(found[-1])
        except ValueError:
            info["nalu_status"] = {"raw": found[-1]}
    return info


def pipeline_status(episode: str) -> dict[str, Any]:
    _, runtime = roots()
    state = read_json(runtime / "runtime" / "pipeline_state" / f"{episode}.json")
    stages = state.get("stages") or {}
    return {sid: {"status": row.get("status"), "blockers": (row.get("blockers") or [])[:3]}
            for sid, row in stages.items()}


def render_style_for(episode: str | None) -> str:
    """The series' render style for the start prompt (render_style.py: contract field is not written yet at start,
    so the episode brief, then the runtime qingshan.json project.render_style).  Never raises."""
    mod = _load_engine_tool("render_style")
    if mod is None:
        return "live_action"
    try:
        return str(mod.resolve_runtime(episode, runtime_root=roots()[1]))
    except Exception:  # noqa: BLE001
        return "live_action"


def anime_look_for(episode: str | None) -> str:
    """The anime-family look for the start prompt (render_style.resolve_look_runtime: the episode brief, then the
    runtime qingshan.json project.anime_look / a cartoon render_style; jp_tv_anime by default).  Never raises."""
    mod = _load_engine_tool("render_style")
    if mod is None or not hasattr(mod, "resolve_look_runtime"):
        return "jp_tv_anime"
    try:
        return str(mod.resolve_look_runtime(episode, runtime_root=roots()[1]))
    except Exception:  # noqa: BLE001
        return "jp_tv_anime"


def craft_profile_for(episode: str | None) -> str:
    """The series' craft profile for the start prompt (craft_profile.py: brief, then runtime qingshan.json
    project.craft_profile; LEGACY by default).  Never raises."""
    mod = _load_engine_tool("craft_profile")
    if mod is None:
        return "LEGACY"
    try:
        return str(mod.profile_of(None, episode=episode, runtime_root=roots()[1]))
    except Exception:  # noqa: BLE001
        return "LEGACY"


def episode_aspect_for(episode: str | None) -> str:
    """The episode's frame aspect ('9:16' default / '16:9'), from the engine's tools/frame_aspect.  Never raises."""
    if not episode:
        return "9:16"
    try:
        engine_tools = str(roots()[0] / "tools")
        if engine_tools not in sys.path:
            sys.path.append(engine_tools)
        import frame_aspect as _fa  # noqa: PLC0415
        return str(_fa.episode_aspect_ratio(episode))
    except Exception:  # noqa: BLE001
        return "9:16"


def craft_standard_section(episode: str | None = None) -> str:
    """NALU_CRAFT_STANDARD_v1 (line owner 2026-11-17, option A): the compressed zh standard as its OWN section of the
    start prompt (<= 1500 chars, lines/nalu/runtime/tools/nalu_craft_standard.codex_section), separate from the
    collective 「本集导演经验」 section and its own 1500-char cap.  '' when the engine has no standard or
    NALU_CRAFT_STANDARD=off.  Never raises."""
    mod = _load_engine_tool("nalu_craft_standard")
    if mod is None:
        return ""
    try:
        style = render_style_for(episode) if episode else "live_action"
        # BILI_V1 series (craft_profile.py, CHANGE_SPEC WP4): the BILI_V1 compressed standard; LEGACY call unchanged
        bili = {"craft_profile": "BILI_V1"} if episode and craft_profile_for(episode) == "BILI_V1" else {}
        if bili and episode_aspect_for(episode) == "16:9":  # landscape series: the 16:9 shot block (2026-12-02)
            bili["aspect"] = "16:9"
        if style == "anime":  # the short anime note (anime acting, one consistent character design)
            look = anime_look_for(episode)  # us_tv_cartoon: the 2D TV-cartoon note (jp_tv_anime: call unchanged)
            extra = {"anime_look": look} if look == "us_tv_cartoon" else {}
            base = str(mod.codex_section(roots()[0], render_style=style, **bili, **extra) or "")
        else:
            base = str(mod.codex_section(roots()[0], **bili) or "")
        # BILI_V1 (CHANGE_SPEC WP6): the setup/payoff ledger note after the craft standard
        note = craft_ledger_section(episode) if episode else ""
        return f"{base}\n\n{note}" if base and note else (base or note)
    except Exception:  # noqa: BLE001 -- the start prompt must never fail on an advisory section
        return ""


def craft_ledger_section(episode: str) -> str:
    """BILI_V1 only (CHANGE_SPEC WP6): the ledger / irony / signature-business note plus the series' open threads
    (lines/nalu/runtime/tools/craft_ledger.codex_note_zh).  '' under LEGACY, so the prompt is byte-identical.
    Never raises."""
    try:
        profile = _load_engine_tool("craft_profile")
        if profile is None or not profile.is_bili_v1(None, episode=episode, runtime_root=roots()[1]):
            return ""
        ledger = _load_engine_tool("craft_ledger")
        return str(ledger.codex_note_zh(roots()[1], episode) or "") if ledger is not None else ""
    except Exception:  # noqa: BLE001
        return ""


#: CLAUDE_CODE_PRODUCTION.md carries the SCREENPLAY_V1 writer section (CHANGE_SPEC WP2) between these markers; the
#: start prompt keeps it only for a BILI_V1 + writer_format SCREENPLAY_V1 series, so every other prompt is byte-identical
SCREENPLAY_V1_BEGIN = "<!-- BILI_V1_SCREENPLAY_V1:BEGIN -->"
SCREENPLAY_V1_END = "<!-- BILI_V1_SCREENPLAY_V1:END -->"


def writer_format_for(episode: str | None) -> str:
    """``SCREENPLAY_V1`` | ``CONTRACT_JSON`` for the episode (craft_profile.py; brief, then qingshan.json).  Never
    raises; anything unreadable is CONTRACT_JSON."""
    mod = _load_engine_tool("craft_profile")
    if mod is None or not episode:
        return "CONTRACT_JSON"
    try:
        return str(mod.writer_format(None, episode=episode, runtime_root=roots()[1]))
    except Exception:  # noqa: BLE001
        return "CONTRACT_JSON"


def production_contract_text(episode: str | None = None, *, writer_format: str | None = None) -> str:
    """The production contract as the prompt carries it: the SCREENPLAY_V1 section only for that writer format
    (markers dropped), removed with its markers otherwise."""
    text = contract_path().read_text(encoding="utf-8")
    if SCREENPLAY_V1_BEGIN not in text:
        return text
    keep = (writer_format or writer_format_for(episode)) == "SCREENPLAY_V1"
    pattern = re.compile(re.escape(SCREENPLAY_V1_BEGIN) + r"\n(.*?)" + re.escape(SCREENPLAY_V1_END) + r"\n",
                         re.DOTALL)
    return pattern.sub((lambda m: m.group(1)) if keep else "", text)


def revise_message(base: str, episode: str) -> str:
    """The revise resume message; a SCREENPLAY_V1 episode is revised in its screenplay, never in the layers."""
    if writer_format_for(episode) != "SCREENPLAY_V1":
        return base
    opus = ""
    if writer_model_for(episode) == OPUS_WRITER_MODEL:
        opus = (f"本集编剧是 {OPUS_WRITER_MODEL}（writer_model）：**先**跑一次 "
                f"`$P lines/nalu/runtime/tools/opus_screenplay_writer.py revise --episode {episode}`（把 S1 结果交给 Opus 改这一轮；"
                "每一轮改稿都先交给 Opus，每集最多 3 轮；约 5–15 分钟，用 `python3 $S/bg_job.py start --episode <EP> -- <这条命令>` 启动后报 WAITING_REMOTE 结束本轮，"
                "心跳带结果叫醒你；被打断或退出码 11 就原样再交给 bg_job 跑，它会接上同一个后台写手、不会重复付费）。"
                "退出码 0 = Opus 已改好文件，你只做编译、答英文请求、重跑 S1，**不要再自己改戏或改节奏**；"
                "退出码 10 = 由你自己按下面改稿：**只改 S1 结果点名的那几场**（定向补丁，其余场次一字不动），"
                "不要为这一轮重读整份合同或重写整部剧本。")
    return base + opus + ("（本系列 writer_format SCREENPLAY_V1：改 <EP>_SCREENPLAY.md / <EP>_OUTLINE.md / <EP>_CAST_PROPS.yaml，"
                          "补 <EP>_SCREENPLAY_EN.json，然后跑 lines/nalu/runtime/tools/screenplay_compile.py <EP> 重编译；"
                          "不手改四层，不写 build_<ep>_layers.py。）")


# ---------------------------------------------------------------------------------- the Opus screenplay writer
# Owner 2026-12-02 (0899 E24 A/B, blind judges 8.6 vs 6.6/6.9): the screenplay + shot-writing layer of a SCREENPLAY_V1
# series is written by claude-opus-5-5 via HopsAPI (lines/nalu/runtime/tools/opus_screenplay_writer.py); Codex keeps
# orchestrating and runs everything else.  qingshan.json project.writer_model = claude-opus-5-5 | codex.
OPUS_WRITER_MODEL = "claude-opus-5-5"


def writer_model_for(episode: str | None) -> str:
    """``claude-opus-5-5`` | ``codex`` for the episode (opus_screenplay_writer.writer_model).  Never raises."""
    mod = _load_engine_tool("opus_screenplay_writer")
    if mod is None or not episode:
        return "codex"
    try:
        return str(mod.writer_model(roots()[1], episode))
    except Exception:  # noqa: BLE001
        return "codex"


def opus_writer_running(episode: str) -> bool:
    mod = _load_engine_tool("opus_screenplay_writer")
    try:
        return bool(mod is not None and mod.worker_running(roots()[1], episode))
    except Exception:  # noqa: BLE001
        return False


def planner_on(episode: str | None) -> bool:
    """The series adaptation planner runs for this episode (adaptation_planner.planner_enabled; never on a ROAN
    customer script).  Never raises."""
    mod = _load_engine_tool("adaptation_planner")
    if mod is None or not episode:
        return False
    try:
        return bool(mod.planner_enabled(roots()[1], episode)[0])
    except Exception:  # noqa: BLE001
        return False


def planner_section(episode: str) -> str:
    """The start-prompt note for the series adaptation planner (owner 2026-12-03); '' when it is off."""
    if not planner_on(episode):
        return ""
    return f"""## 系列级改编大纲（ADAPTATION_PLANNER，线主 2026-12-03；优先于「起始章节取 next_chapter」）
本剧不再逐章改编：先跑 `$P lines/nalu/runtime/tools/adaptation_planner.py ensure --episode {episode}`（约 5–15 分钟：用
`python3 $S/bg_job.py start --episode {episode} -- <这条命令>` 启动后报 WAITING_REMOTE 结束本轮，心跳带结果叫醒你；
退出码 11 就原样再交给 bg_job 跑——它接上同一个后台规划，绝不重复付费）。
- 退出码 0：把 `$P lines/nalu/runtime/tools/adaptation_planner.py entry --episode {episode}` 的输出**原样**贴进派单
  `briefs/{episode}_DISPATCH.md`（一节「本集改编大纲」）；本集的原著素材就是条目里的 `source.chapters`，不写「只用第 N 章」。
- 退出码 3 / 10：照旧按 `script_pacing_check.py coverage` 的 `next_chapter` 派单；退出码 4：原著已用完，按 SERIES_DONE 处理。
- 写剧本时必须打到大纲的核心冲突、反转和结尾钩子；真要偏离（大纲与正典矛盾）就跑
  `$P lines/nalu/runtime/tools/adaptation_planner.py flag --episode {episode} --reason "<偏离了什么>"`，下一集起自动重做大纲。
"""


def writer_section(episode: str) -> str:
    """The start-prompt note that hands the four SCREENPLAY_V1 files to the Opus writer; '' for a Codex-written
    series (the prompt is then byte-identical to before)."""
    if writer_format_for(episode) != "SCREENPLAY_V1" or writer_model_for(episode) != OPUS_WRITER_MODEL:
        return ""
    if planner_on(episode):
        step1 = "1. 照常写派单 `briefs/{ep}_DISPATCH.md`（续集），含上面「系列级改编大纲」的本集条目。".format(ep=episode)
        step2 = (f"2. 跑 `$P lines/nalu/runtime/tools/opus_screenplay_writer.py write --episode {episode}`（不带 --chapters："
                 "写手自动取大纲条目的原著章节；免费给你，积分记在本集账本 llm_writer；")
    else:
        step1 = f"1. 照常写派单 `briefs/{episode}_DISPATCH.md`（续集），读本集章节，定起始章。"
        step2 = (f"2. 跑 `$P lines/nalu/runtime/tools/opus_screenplay_writer.py write --episode {episode} --chapters <起始章>,<下一章>`"
                 "（免费给你，积分记在本集账本 llm_writer；")
    return f"""## 编剧模型：{OPUS_WRITER_MODEL}（writer_model，线主 2026-12-02；优先于 §2.0/§2 里「你写四个文件」）
本系列的四个编剧文件（SERIES_CARD.yaml、{episode}_OUTLINE.md、{episode}_SCREENPLAY.md、{episode}_CAST_PROPS.yaml）由 Opus 写手写，你负责其余一切。顺序：
{step1}
{step2}
   约 5–15 分钟：用 `python3 $S/bg_job.py start --episode {episode} -- <这条命令>` 启动后报 WAITING_REMOTE 结束本轮，心跳带结果叫醒你；
   被打断或退出码 11 就原样再交给 bg_job 跑——它接上同一个后台写手，绝不重复付费；不用 sleep/ps/轮询）。
3. 退出码 0：四个文件已写好。**不要重写、不要润色剧情和台词**；按 `{episode}_CAST_PROPS.yaml` 的 cast/locations 写生产简报
   `briefs/{episode}_PRODUCTION_BRIEF.json`（characters/locations 与它一致），跑 §2.0 第 4 步，再跑 `screenplay_compile.py {episode}`、答完英文请求、跑 S1。
   编译报错（退出码 2）只做最小的机械修复（ID 拼写、标记格式、缺的道具声明），不改戏。
4. 退出码 10（FALLBACK：接口失败、预算、输出残缺，或 writer_model=codex）：先读 `docs/knowledge/screenwriter_brief/BRIEF.md`（写法和格式以它为准），自己写四个文件，编译和英文照 §2，照常生产；在 NALU_STATUS 的 note 里写 `writer fallback codex`。
5. S1 退回改稿（SCRIPT_INTEGRITY_REVISE / SCRIPT_PACING_REVISE）时每一轮都先跑 `opus_screenplay_writer.py revise --episode {episode}`（每集最多 3 轮，Opus 改，你不改戏）；退出码 10 再自己改。
"""


def deployment_section() -> str:
    """The single-machine note for the start prompt (deployment_mode.py); '' in fleet mode.  Never raises."""
    try:
        sys.path.insert(0, str(HERE))
        import deployment_mode as dm  # noqa: PLC0415  (same folder)
        return dm.codex_section(roots()[1])
    except Exception:  # noqa: BLE001
        return ""


def build_prompt(episode: str, brief: str, guidance: str = "", craft: str | None = None, *,
                 slim: bool = False) -> str:
    """The thread's opening prompt.  ``slim`` (a hand-off thread after S2 PASS, owner 2026-12-07 context study):
    the screenplay-writing sections (§2.0/§2, the Opus writer and adaptation-planner notes) are left out -- the
    script is final by then and they were ~16K tokens re-sent on every model step."""
    craft = craft_standard_section(episode) if craft is None else craft
    single = deployment_section()
    writer = "" if slim else writer_section(episode)
    planner = "" if slim else planner_section(episode)
    contract = production_contract_text(episode)
    if slim:
        contract = slim_contract_text(contract)
    return (f"你是 NALU 短剧生产线的生产执行者。严格按照下面的生产合同执行集 {episode}。\n\n"
            + contract + "\n" + codex_adapter() + "\n" + work_note_section(episode)
            + (f"\n\n{planner}" if planner else "")
            + (f"\n\n{writer}" if writer else "")
            + (f"\n\n{single}" if single else "")
            + (f"\n\n## 本次线主/编排代理附加说明\n{brief}" if brief else "")
            + (f"\n\n{craft}" if craft else "")
            + (f"\n\n{guidance}" if guidance else ""))


# ---------------------------------------------------------------------------------- collective knowledge
# 2026-11-16 (owner-approved): the collective knowledge base reaches the AUTHOR, not only the S2 video prompts.
# tools/collective_learning/authoring.py (run with the engine venv: it verifies signed bundles) runs the S1
# line-upgrade preflight early -- which writes this episode's knowledge briefing and its run knowledge lock, kept
# unchanged by S1 -- and returns the 「本集导演经验」 section (directing rules + 成功样例库 exemplars + the briefing
# path, <= 1500 chars).  No COLLECTIVE_LEARNING_CONFIG.json, no applicable knowledge or any error: no section,
# the prompt is byte-identical to before.
GUIDANCE_TIMEOUT_S = 180


def _engine_python(engine: Path) -> str:
    venv = engine / ".qingshan-venv" / "bin" / "python"
    return str(venv) if venv.is_file() else sys.executable


def _collective_configured(runtime: Path) -> bool:
    rt = runtime / "runtime"
    return any((d / "COLLECTIVE_LEARNING_CONFIG.json").is_file()
               for d in (rt / "runtime" / "reports", rt / "reports"))


def knowledge_guidance(episode: str) -> dict[str, Any]:
    """The prepared guidance for ``episode`` (``section`` may be empty).  Never raises."""
    engine, runtime = roots()
    tool = engine / "tools" / "collective_learning" / "authoring.py"
    if not _collective_configured(runtime) or not tool.is_file():
        return {"status": "INACTIVE", "section": ""}
    out = run_dir(episode) / "knowledge_guidance.prepared.json"
    try:
        out.unlink(missing_ok=True)
        proc = subprocess.run([_engine_python(engine), str(tool), "prepare", "--engine-root", str(engine),
                               "--runtime-root", str(runtime), "--episode", episode, "--out", str(out)],
                              cwd=str(engine), capture_output=True, text=True, timeout=GUIDANCE_TIMEOUT_S)
        prepared = read_json(out)
        if proc.returncode != 0 or not prepared:
            return {"status": "ERROR", "section": "", "error": (proc.stderr or proc.stdout or "")[-300:]}
        prepared["_path"] = str(out)
        return prepared
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "ERROR", "section": "", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}


def record_guidance(episode: str, prepared: dict[str, Any], prompt_with: str, prompt_without: str) -> dict[str, Any]:
    """APPLIED receipts for the injected rules (the prompt was actually sent).  Never raises."""
    if not prepared.get("section") or not prepared.get("_path"):
        return {"status": "NOTHING_INJECTED"}
    engine, _ = roots()
    d = run_dir(episode)
    with_path, without_path = d / "knowledge_guidance.prompt_with.md", d / "knowledge_guidance.prompt_without.md"
    try:
        with_path.write_text(prompt_with, encoding="utf-8")
        without_path.write_text(prompt_without, encoding="utf-8")
        proc = subprocess.run([_engine_python(engine), str(engine / "tools" / "collective_learning" / "authoring.py"),
                               "record", "--prepared", prepared["_path"], "--prompt-with", str(with_path),
                               "--prompt-without", str(without_path)],
                              cwd=str(engine), capture_output=True, text=True, timeout=GUIDANCE_TIMEOUT_S)
        lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
        return json.loads(lines[-1]) if lines else {"status": "ERROR", "error": (proc.stderr or "")[-300:]}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"status": "ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}
    finally:
        without_path.unlink(missing_ok=True)  # the receipt keeps its digest; the copy is not needed


def start(episode: str, brief: str = "") -> dict[str, Any]:
    if not contract_path().is_file():
        return {"status": "BLOCKED", "reason": f"CONTRACT_MISSING:{contract_path()}"}
    try:  # single-machine mode (owner 2026-11-25): the user must provide the novel; nobody scrapes the web
        sys.path.insert(0, str(HERE))
        import deployment_mode as dm  # noqa: PLC0415
        blocked = dm.source_check(roots()[1])
    except Exception:  # noqa: BLE001 -- an unreadable mode is fleet mode
        blocked = None
    if blocked:
        return {**blocked, "episode": episode}
    guidance = knowledge_guidance(episode)
    section = str(guidance.get("section") or "")
    craft = craft_standard_section(episode)
    prompt = build_prompt(episode, brief, section, craft)
    out = launch(episode, prompt, None)
    if out.get("status") == "STARTED":
        save_start_context(episode, brief, section)
        series = roots()[1] / "series"
        series.mkdir(parents=True, exist_ok=True)
        (series / "CURRENT_EPISODE").write_text(episode + "\n", encoding="utf-8")
        if section:
            out["knowledge_guidance"] = {"chars": len(section), "status": guidance.get("status"),
                                         "rules": [r.get("rule_id") for r in guidance.get("rules") or []],
                                         "exemplars": guidance.get("exemplar_ids") or [],
                                         "record": record_guidance(episode, guidance, prompt,
                                                                   build_prompt(episode, brief, "", craft))}
        if craft:
            out["craft_standard"] = {"chars": len(craft)}
    return out


def next_episode_id(episode: str) -> str:
    m = re.fullmatch(r"([A-Za-z]*)(\d+)", episode.strip())
    if not m:
        return ""
    return f"{m.group(1)}{int(m.group(2)) + 1:0{len(m.group(2))}d}"


NEXT_EPISODE_BRIEF = """本集由引擎在上一集出片后自动接续（线主 + 老板 2026-11-10：下一集的派单与叙事正典交给你写，不再由编排代理写）。先写派单，再生产：
1. 读上一集派单 `{prev}`，以及上一集 {ep} 的叙事正典与剧本层的结尾、`{status}` 最近几条。
2. 按上一集派单的条款写 `{brief}`：`order_text` 里的集号与上限改成 {nxt}；起始章节取
   `{coverage_cmd}` 的 `next_chapter`（没有记录时从上一集派单的结束章接上），派单写**改编预算**（按剧情事件，不按章节：
   本集覆盖 ≥ max(4, ⌊时长/25⌋) 个剧情事件，需要几章取几章，通常 2–5 章；授权删减/合并/压缩/调序/补衔接动作，只保留关键剧情事实和人物真相）
   和一行 `pacing_policy: SHORT_DRAMA_PACING_V1`（合同 §2.0 第 5 条，所有合同默认生效：冷开场冲突 ≤3 秒、每 20–30 秒一次转折、结尾悬念、每场有身体动作、
   视觉动作 ≥30%、场景与地点要变）；生产简报里的
   `episode_display_number`（片头片尾与 X2C 发行用的「本剧第几集」）必须是 **{display}**，不得沿用上一集的值；
   单集时长 `target_seconds` 必须写 **{target}**（{target_note}），派单和生产简报都写这个数，不沿用上一集的时长；
   剧名、风格、X2C 分类与简介、语言、预算上限等其它条款逐字沿用，不自行改动。
3. 原著已经改编完，或已达到线主在派单里指定的总集数：不生产，写 `{done}`（一行说明），在 `{status}` 记一行「SERIES_DONE」，
   最后一行输出 `NALU_STATUS: {{"episode":"{nxt}","state":"SERIES_DONE"}}`。
4. 否则按 `{skill}` §4 写本集叙事正典与生产简报（承接上一集结尾，角色、地点沿用，按合同 §8），然后按合同生产 {nxt}。
"""

#: craft profile BILI_V1 (CHANGE_SPEC WP1, owner 2026-11-23): an episode is allocated by plot events with a cap
NEXT_EPISODE_BRIEF_BILI_V1 = NEXT_EPISODE_BRIEF.replace(
    "本集覆盖 ≥ max(4, ⌊时长/25⌋) 个剧情事件，需要几章取几章，通常 2–5 章；",
    "本集 1 个主事件 + ≤1 个次事件（adaptation_plan.plot_events 标 role: MAIN / SECONDARY），需要几章取几章（常常 1 章），"
    "事件密集的章可拆成 2 集；节奏靠场内转折，不靠加事件；每场写借用的原著细节（pacing.scene_plan[].source_detail_ids，"
    "2026-12-03 起只作提示）；成片效果高于忠实原著，可补写对峙/打脸/交易/揭穿，只要不违背本系列正典；").replace(
    "的 `next_chapter`（没有记录时从上一集派单的结束章接上）",
    "的 `next_chapter`（没有记录时从上一集派单的结束章接上；启用了系列级改编大纲的剧（线主 2026-12-03）改按开工提示里"
    "「系列级改编大纲」一节，起始章节与取材按大纲条目）")


def next_episode_brief_template(runtime: Path, episode: str) -> str:
    """The dispatch template for ``episode``: BILI_V1 series get the event-cap wording; LEGACY is unchanged."""
    try:
        here = str(Path(__file__).resolve().parents[3] / "lines" / "nalu" / "runtime" / "tools")
        if here not in sys.path:
            sys.path.insert(0, here)
        import craft_profile as _cp  # noqa: PLC0415
        if _cp.is_bili_v1(Path(runtime), episode=episode):
            return NEXT_EPISODE_BRIEF_BILI_V1
    except Exception:  # noqa: BLE001 -- an unreadable profile is LEGACY
        pass
    return NEXT_EPISODE_BRIEF


#: EPISODE_90S_V1 (owner 2026-12-11): why the next episode gets its length (the dispatch line Codex writes)
TARGET_NOTES = {
    "ROAN_ORDER": "ROAN 订单按集计时长，沿用订单的时长",
    "SERIES_OVERRIDE": "本剧 qingshan.json project.target_seconds 指定的单集时长",
    "EXPLICIT_ORDER": "沿用上一集派单里线主指定的单集时长",
    "DEFAULT_90S": "线主 2026-12-11：每集一分半（90 秒），opus 写手加快剧情节奏",
}


def next_episode_target(runtime: Path, episode: str, prev_brief: dict | None = None) -> tuple[float, str]:
    """(seconds, dispatch note) of the episode after ``episode`` (lines/nalu/runtime/tools/episode_length.py): ROAN
    order > series override > an explicit non-default length the previous brief / dispatch carried > 90 s."""
    previous = (prev_brief or {}).get("target_seconds")
    if previous in (None, ""):
        try:
            text = (Path(runtime) / "briefs" / f"{episode}_DISPATCH.md").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
        m = re.search(r"target_seconds[`*\s:：=]*(\d+(?:\.\d+)?)", text)
        previous = m.group(1) if m else None
    try:
        here = str(Path(__file__).resolve().parents[3] / "lines" / "nalu" / "runtime" / "tools")
        if here not in sys.path:
            sys.path.insert(0, here)
        import episode_length as _el  # noqa: PLC0415
        seconds, reason = _el.next_episode_target(runtime, previous)
    except Exception:  # noqa: BLE001 -- the owner's default
        seconds, reason = 90.0, "DEFAULT_90S"
    return seconds, TARGET_NOTES.get(reason, TARGET_NOTES["DEFAULT_90S"])


def series_stop_marker(runtime: Path) -> str:
    """'SERIES_DONE' / 'PAUSED' when the series' stop marker exists (no next episode may open), else ''."""
    for name in ("SERIES_DONE", "PAUSED"):
        if (Path(runtime) / "series" / name).exists():
            return name
    return ""


def start_next_episode(episode: str) -> dict[str, Any]:
    """FINAL_CUT_READY -> scripted engine update (between episodes is the only safe moment), then a new Codex
    session that writes the next dispatch from the previous one and produces it.  No model on the routine path."""
    engine, runtime = roots()
    nxt = next_episode_id(episode)
    briefs = runtime / "briefs"
    prev = briefs / f"{episode}_DISPATCH.md"
    stop = series_stop_marker(runtime)
    if stop:
        return {"status": "NOT_STARTED", "reason": stop, "episode": nxt}
    if not nxt:
        return {"status": "BLOCKED", "reason": "EPISODE_ID_UNPARSEABLE", "episode": episode}
    if read_json(run_dir(nxt) / "session.json"):
        return {"status": "BLOCKED", "reason": "NEXT_EPISODE_ALREADY_HAS_A_SESSION", "episode": nxt}
    if not prev.is_file():
        return {"status": "BLOCKED", "reason": "PREVIOUS_DISPATCH_MISSING", "episode": nxt, "expected": str(prev)}
    update: dict = {}
    try:
        import fleet_sync  # noqa: PLC0415
        ok, update, _ = fleet_sync.scripted_update(sys.modules[__name__], "")
        note(f"{episode}→{nxt} 集间升级：{'OK' if ok else 'SETUP_NOT_READY'} 引擎 {update.get('before')}→{update.get('after')}"
             f"（pin {str(update.get('pin') or '')[:7]}）")
    except Exception as exc:  # noqa: BLE001 -- an update failure must not stop the line; the old engine keeps working
        update = {"error": f"{type(exc).__name__}: {exc}"}
    briefs.mkdir(parents=True, exist_ok=True)
    # 本剧第几集: the previous brief's display number + 1 (…1284 E04 copied E03's 3 and X2C refused the release as
    # EPISODE_NUMBER_TAKEN); without a previous number, the EP number
    prev_brief = read_json(briefs / f"{episode}_PRODUCTION_BRIEF.json")
    try:
        display = int(prev_brief.get("episode_display_number")) + 1
    except (TypeError, ValueError):
        display = int(re.sub(r"\D", "", nxt) or 0)
    target, target_note = next_episode_target(runtime, episode, prev_brief)
    brief = next_episode_brief_template(runtime, nxt).format(display=display, target=f"{target:g}",
        target_note=target_note,
        prev=prev, ep=episode, nxt=nxt, brief=briefs / f"{nxt}_DISPATCH.md", done=runtime / "series" / "SERIES_DONE",
        status=runtime / "series" / "STATUS.md", skill=engine / "skills" / "nalu-claude-code" / "SKILL.md",
        coverage_cmd=(f"{_engine_python(engine)} {engine / 'lines/nalu/runtime/tools/script_pacing_check.py'} coverage "
                      f"--runtime-root {runtime}"))
    # SERIES_STOP_RECHECK_V1 (焚骨宴 .11, 2026-12-10): the tick checked SERIES_DONE before the between-episode update,
    # which can take minutes; E09 opened at 17:19Z although SERIES_DONE / PAUSED were written meanwhile -- the markers
    # are read again right before the new session starts
    stop = series_stop_marker(runtime)
    if stop:
        note(f"{nxt} 未启动：{stop}（集间升级期间写入，不开下一集）")
        return {"status": "NOT_STARTED", "reason": stop, "episode": nxt,
                "update": {k: update.get(k) for k in ("before", "after", "setup_status", "error")}}
    out = start(nxt, brief)
    if out.get("status") == "STARTED":
        note(f"{nxt} 由引擎自动启动（Codex 写派单与叙事正典后生产），上一集 {episode}")
    return {**out, "episode": nxt, "update": {k: update.get(k) for k in ("before", "after", "setup_status", "error")}}


def resume(episode: str, message: str, model: str | None = None) -> dict[str, Any]:
    """Resume the producer thread.  ``model``: this turn only (a pure relay on gpt-6-luna); ignored when the resume
    opens a fresh thread (a hand-off thread is real work and stays on the provider's model)."""
    d = run_dir(episode)
    session = read_json(d / "session.json")
    if session.get("engine") != "codex":
        return {"status": "BLOCKED", "reason": "EPISODE_WAS_NOT_STARTED_WITH_CODEX_USE_start"}
    sid = session.get("codex_thread_id") or parse_log(Path(session.get("log") or "")).get("session_id")
    if not sid:
        return {"status": "BLOCKED", "reason": "NO_CODEX_SESSION_TO_RESUME_RUN_start_FIRST"}
    session["codex_thread_id"] = sid
    write_json(d / "session.json", session)
    fresh = fresh_thread_decision(sid)
    last_err = str(parse_log(Path(session.get("log") or "")).get("last_error") or "")
    if not fresh["fresh"] and RESUME_REJECTED_RE.search(last_err):
        fresh = {"fresh": True, "reason": "RESUME_REJECTED_BY_PROVIDER", "error": last_err[:200],
                 "last_input_tokens": None, "threshold": None}
    if not fresh["fresh"]:
        changed = thread_change_decision(session)
        if changed:
            fresh = {**fresh, "fresh": True, **changed}
    if fresh["fresh"]:
        return resume_in_fresh_thread(episode, message, sid, fresh)
    return launch(episode, message + "\n（提醒：本轮最后一行仍须是 NALU_STATUS 单行 JSON。）", sid, model=model)


def status(episode: str) -> dict[str, Any]:
    session = read_json(run_dir(episode) / "session.json")
    info = parse_log(Path(session.get("log") or ""))
    return {"status": "RUNNING" if alive(session.get("pid")) else "IDLE", "episode": episode,
            "engine": session.get("engine") or "claude", "pid": session.get("pid"), "log": session.get("log"),
            "session_id": session.get("codex_thread_id") or session.get("session_id"),
            "codex": info, "pipeline": pipeline_status(episode)}


# ------------------------------------------------------------------------------------- remote waits (no model)
# Device …1144 E08/E09 (2026-11-16): ~half of Codex's ~650 round trips per episode were an S6 wait loop -- re-run
# `paid_stage.sh <EP> S6 S6` after `sleep 240`, probe the pipeline's children with ps/pgrep, tail the run log --
# and every round trip re-sent the whole conversation.  Now Codex ends its turn at WAITING_REMOTE as soon as
# paid_stage.sh prints `NEXT: END_TURN_WAIT_FOR_TICK`; the system tick (every 3 min, no model) follows the paid run
# and re-runs the SAME `paid_stage.sh <EP> <FROM> <UNTIL>` (same order, cap, durable store: nothing is bypassed)
# until the stage needs judgement, then resumes Codex.
REMOTE_WAIT_QUIET = ("IN_FLIGHT", "BACKOFF", "RERUN_STARTED", "RERUN_STARTING")
RERUN_START_GRACE_S = 120   # paid_stage.sh's own preflight (reconciliation, budget check) before it takes the lock


def _load_engine_tool(name: str) -> Any:
    """An engine line tool as a module (``lines/nalu/runtime/tools/<name>.py``), or None."""
    import importlib.util  # noqa: PLC0415
    engine, _ = roots()
    path = engine / "lines" / "nalu" / "runtime" / "tools" / f"{name}.py"
    if not path.is_file():  # the engine this script ships in
        path = HERE.parents[2] / "lines" / "nalu" / "runtime" / "tools" / f"{name}.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(f"_nalu_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:  # noqa: BLE001 -- a broken tool must not stop the tick; the old path (resume) still works
        return None
    return mod


def _epoch(stamp: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def launch_paid_rerun(episode: str, from_stage: str, until_stage: str) -> dict[str, Any]:
    """Re-run ``paid_stage.sh <EP> <FROM> <UNTIL>`` detached (the command Codex re-ran after ``sleep 240``)."""
    if not re.fullmatch(r"S[1-8]", str(from_stage)) or not re.fullmatch(r"S[1-8]", str(until_stage)):
        return {"status": "REFUSED", "reason": f"STAGE_RANGE:{from_stage}..{until_stage}"}
    engine, runtime = roots()
    script = engine / "lines" / "nalu" / "runtime" / "tools" / "paid_stage.sh"
    if not script.is_file():
        return {"status": "REFUSED", "reason": "PAID_STAGE_MISSING"}
    out_dir = runtime / "runtime" / "paid_runs" / episode
    out_dir.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != KEY_ENV}
    env.setdefault("NALU_ENGINE_ROOT", str(engine))
    env.setdefault("NALU_RUNTIME_ROOT", str(runtime))
    with open(out_dir / "tick_rerun.out", "a", encoding="utf-8") as fh:
        fh.write(f"--- {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} tick re-run "
                 f"{episode} {from_stage}..{until_stage}\n")
        fh.flush()
        proc = subprocess.Popen(with_follow_up_tick(["/bin/bash", str(script), episode, from_stage, until_stage]),
                                cwd=str(engine),
                                stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                                start_new_session=True)
    return {"status": "STARTED", "pid": proc.pid, "output": str(out_dir / "tick_rerun.out")}


def _tail(path: Path, n: int = 5) -> list[str]:
    try:
        return [ln[:300] for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()][-n:]
    except OSError:
        return []


def remote_wait_step(ep: str, session: dict[str, Any]) -> dict[str, Any]:
    """The tick's free WAITING_REMOTE step.  Returns ``action`` in REMOTE_WAIT_QUIET (stay quiet), ``NO_RECORD``
    (nothing recorded by a paid run this turn: resume Codex as before) or ``RESUME`` (``reason``: wake Codex)."""
    prs = _load_engine_tool("paid_run_status")
    if prs is None:
        return {"action": "NO_RECORD", "reason": "PAID_RUN_STATUS_UNAVAILABLE"}
    _, runtime = roots()
    d = run_dir(ep)
    rw = session.get("remote_wait") if isinstance(session.get("remote_wait"), dict) else {}
    if rw.get("key") != session.get("log"):   # a new Codex turn: a fresh wait
        rw = {"key": session.get("log"), "reruns": 0}
    dec = prs.tick_decision(runtime, ep, since=_epoch(session.get("started_at")), reruns_done=int(rw["reruns"]))
    if dec["action"] != "IN_FLIGHT" and rw.get("last_rerun_at"):
        rec = prs.last_record(runtime, ep)
        if float(rec.get("finished_at") or 0) < float(rw["last_rerun_at"]):   # our re-run has not recorded yet
            if time.time() - float(rw["last_rerun_at"]) < RERUN_START_GRACE_S:
                return {"action": "RERUN_STARTING"}
            tail = _tail(runtime / "runtime" / "paid_runs" / ep / "tick_rerun.out")
            dec = {"action": "RESUME", "reason": "TICK_RERUN_ENDED_WITHOUT_A_RECORD", "output_tail": tail}
    if dec["action"] == "RERUN":
        out = launch_paid_rerun(ep, str(dec.get("from")), str(dec.get("until")))
        if out.get("status") == "STARTED":
            rw.update(reruns=int(rw["reruns"]) + 1, last_rerun_at=time.time())
            session["remote_wait"] = rw
            write_json(d / "session.json", session)
            return {"action": "RERUN_STARTED", "from": dec.get("from"), "until": dec.get("until"),
                    "reruns": rw["reruns"], "pid": out.get("pid"), "reason": dec.get("reason")}
        dec = {"action": "RESUME", "reason": f"TICK_RERUN_NOT_STARTED:{out.get('reason')}"}
    if session.get("remote_wait") != rw:
        session["remote_wait"] = rw
        write_json(d / "session.json", session)
    return {**dec, "reruns": int(rw["reruns"])}


# ------------------------------------------------------------------------------- engine-side mechanical steps
# Owner 2026-12-02 (cost study item 4): a wake-up whose answer is fixed by the contract does not need the producer's
# judgement -- the tick does it and re-runs the stage itself (the same order Codex would record under §5, the same
# translation tool Codex would run).  Each step runs at most once per (stage, blocker set) per producer turn; anything
# else, or a step that fails, wakes Codex exactly as before.
H3_EN_RE = re.compile(r"H3_ENGLISH_CONTRACT_REQUIRED:\d+_units:(\S+?\.REQUEST\.json)")
DEFAULT_TERMS_ORDER = "默认条款自动接受：质量问题不阻塞连续生产（短剧工作流）"
#: gates whose detectors name a measurement, not a finding (the loudness / audience gates measure subtitles too)
OWNER_EXCLUSION_EXEMPT_GATES = ("RELEASE-AUDIO-LOUDNESS", "FINAL-CUT-AUDIENCE-DETECTORS", "FINAL-CUT-CAMERA-MOTION")
ENGINE_RECORDED_BY = "codex_production.tick（合同 §5 默认条款，引擎代记）"
TRANSLATE_TIMEOUT_S = 900


def _dotenv(name: str) -> str:
    """A NON-secret setting from the engine .env (orders path, owner id); never used for keys.

    The LAST assignment wins, as when paid_stage.sh sources the file: each ROAN order appends its own owner, and the
    first line belonged to the previous customer -- the default acceptance the tick recorded for 0430 E01 carried that
    other account and was ignored, so Codex had to be woken to record it again (2026-12-16)."""
    try:
        rows = re.findall(rf"^\s*(?:export\s+)?{re.escape(name)}=(.*)$",
                      (roots()[0] / ".env").read_text(encoding="utf-8", errors="ignore"), re.M)
    except OSError:
        return ""
    return rows[-1].strip().strip("'\"") if rows else ""


def orders_inbox() -> Path:
    _, runtime = roots()
    return Path(os.environ.get("NALU_SUPERVISOR_ORDERS_PATH") or _dotenv("NALU_SUPERVISOR_ORDERS_PATH")
                or runtime / "runtime" / "SUPERVISOR_ORDERS.json")


def line_owner_id() -> str:
    auth = read_json(roots()[1] / "qingshan.json").get("authorization") or {}
    return str(os.environ.get("NALU_LINE_OWNER_ID") or _dotenv("NALU_LINE_OWNER_ID")
               or auth.get("line_owner_id") or "owner")


def _next_order_seq(path: Path) -> int:
    rows = read_json(path).get("orders") or []
    return max((int(r.get("seq") or 0) for r in rows if isinstance(r, dict)), default=0) + 1


def record_default_order(episode: str, gate_id: str, detectors: list[str], media: list[str], context: str
                         ) -> dict[str, Any]:
    """record_supervisor_order.py with the §5 default-terms text, the private inbox and the next seq."""
    if any(owner_excluded(d) for d in detectors) and gate_id not in OWNER_EXCLUSION_EXEMPT_GATES:
        return {"status": "REFUSED", "reason": "OWNER_EXCLUDED_FINDING"}   # never default-accepted (owner rules)
    engine, runtime = roots()
    tool = engine / "lines" / "nalu" / "runtime" / "tools" / "record_supervisor_order.py"
    inbox = orders_inbox()
    argv = [_engine_python(engine), str(tool), "--owner-id", line_owner_id(), "--seq", str(_next_order_seq(inbox)),
            "--order", DEFAULT_TERMS_ORDER, "--episode", episode, "--gate-id", gate_id, "--context", context[:900],
            "--orders", str(inbox), "--recorded-by", ENGINE_RECORDED_BY]
    for d in detectors:
        argv += ["--detector", d]
    for m in media:
        argv += ["--media", m]
    try:
        done = subprocess.run(argv, cwd=str(engine), capture_output=True, text=True, timeout=120, env=_engine_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "ERROR", "error": f"{type(exc).__name__}"}
    try:
        out = json.loads((done.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        out = {"status": "UNREADABLE", "stderr": (done.stderr or "")[-300:]}
    return out if isinstance(out, dict) else {"status": "UNREADABLE"}


def run_translator(argv_tail: list[str]) -> dict[str, Any]:
    """lines/nalu/runtime/tools/llm_translate.py (gpt-6-luna, sol fallback) -- {status, exit_code, ...}."""
    engine, _ = roots()
    tool = engine / "lines" / "nalu" / "runtime" / "tools" / "llm_translate.py"
    if not tool.is_file():
        return {"status": "TOOL_MISSING"}
    try:
        done = subprocess.run([_engine_python(engine), str(tool), *argv_tail], cwd=str(engine), capture_output=True,
                              text=True, timeout=TRANSLATE_TIMEOUT_S, env=_engine_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "ERROR", "error": type(exc).__name__}
    try:
        out = json.loads((done.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        out = {"status": "UNREADABLE"}
    out["exit_code"] = done.returncode
    return out


def _stage_row(episode: str, stage: str) -> dict[str, Any]:
    state = read_json(roots()[1] / "runtime" / "pipeline_state" / f"{episode}.json")
    row = (state.get("stages") or {}).get(stage)
    return row if isinstance(row, dict) else {}


def mechanical_plan(episode: str, stage: str) -> dict[str, Any] | None:
    """What the tick can do itself for this BLOCKED stage, or None (the producer decides)."""
    row = _stage_row(episode, stage)
    if row.get("status") != "BLOCKED":
        return None
    blockers = [str(b) for b in row.get("blockers") or []]
    details = row.get("details") if isinstance(row.get("details"), dict) else {}
    return stop_default_plan(episode, stage, blockers, details)


def stop_default_plan(episode: str, stage: str, blockers: list[str], details: dict[str, Any]
                      ) -> dict[str, Any] | None:
    """The tick's answer to a stop with these blockers / details (mechanical_plan without the state-file read), so
    the engine can ask the same question in-run (INLINE_DEFAULT_ORDERS_V1)."""
    blockers = [str(b) for b in blockers or []]
    details = details if isinstance(details, dict) else {}
    if not blockers:
        return None
    h3 = [H3_EN_RE.search(b) for b in blockers]
    if all(h3):
        requests = sorted({m.group(1) for m in h3 if m})
        return {"kind": "H3_ENGLISH_CONTRACTS", "requests": requests, "blockers": blockers}
    if stage == "S7":
        gate_plan = s7_gate_default_plan(blockers, details)
        if gate_plan is not None:
            return gate_plan
    if stage == "S7" and set(blockers) == {"RELEASE_AUDIO_LEVELLING_FAILED"}:
        look = details.get("release_audio_loudness_acceptance_lookup") or {}
        failing = [str(f) for f in look.get("failing") or [] if str(f)]
        media = str(look.get("media") or "")
        if failing and media and Path(media).is_file():
            codes = sorted({f.split(":", 1)[0] for f in failing})
            return {"kind": "RELEASE_AUDIO_LOUDNESS", "gate_id": str(look.get("gate_id") or "RELEASE-AUDIO-LOUDNESS"),
                    "detectors": failing, "media": [f"{c}={media}" for c in codes], "blockers": blockers,
                    "context": f"S7 响度门 FAIL（{'; '.join(failing)[:400]}）；响度失败无法靠重做解决，按 §5 默认接受"}
        return None
    if stage == "S6":
        review_plan = review_default_plan(blockers, details)
        if review_plan is not None:
            return review_plan
        qa = details.get("post_generation_qa") if isinstance(details.get("post_generation_qa"), dict) else {}
        needed = [n for n in qa.get("postgen_orders_needed") or [] if isinstance(n, dict)]
        only_postgen = all(b.startswith("POST_GENERATION_QA_") or ":REROLL_" in b for b in blockers)
        if (needed and only_postgen
                and all(str(n.get("reroll") or "").startswith("NOT_EXECUTABLE")
                        or postgen_content_only(episode, n) for n in needed)
                and not any(owner_excluded(d) for n in needed for d in n.get("detectors") or [])
                and all(n.get("detectors") and n.get("media") and Path(str(n["media"])).is_file() for n in needed)):
            spent = [n["unit_id"] for n in needed if str(n.get("reroll") or "").startswith("NOT_EXECUTABLE")]
            return {"kind": "POST_GENERATION_QA", "gate_id": "POST-GENERATION-QA-ADMISSION",
                    "detectors": sorted({str(d) for n in needed for d in n["detectors"]}),
                    "media": [f"{n['unit_id']}={n['media']}" for n in needed], "blockers": blockers,
                    "context": "S6 生成后 QA 仍 REJECT（" + "; ".join(
                        f"{n['unit_id']}: {n.get('reason') or ','.join(n['detectors'])}" for n in needed)[:500]
                               + f"）；已重做一次（reroll NOT_EXECUTABLE）的单元 {','.join(spent) or '无'}；其余单元技术检查通过、"
                                 "只有内容类原因（声线/时长/对白/剧情），按 §5「AVAILABLE_ONCE 可直接记单」默认接受，不做视频重做"}
    if stage == "S6":
        q2_plan = q2_default_plan(episode, blockers, details)
        if q2_plan is not None:
            return q2_plan
    return None


# Owner 2026-12-10 (Codex cost cut 「都ok」 item 2): the remaining §5 orders Codex still wrote by copying the engine's
# own lists -- E08 orders 338 (postgen, redo still available, content-only reasons), 339 / 340 (video Q2 after the one
# redo or with detail-only failures).  The tick records them under the same default terms.  Never accepted here,
# whatever the stop: an 「油腻」 / skin-sheen finding, a burned or drifting caption / text finding (owner 2026-12-04 /
# 12-05: fixed or recorded OWNER_REDO_UNFUNDED by the S7 final-fix round), OWNER_REDO_UNFUNDED / BURN_UNRESOLVED,
# a §5 redo-first Q2 failure (cast / identity / wardrobe / extra scene ...) whose one redo is not spent yet.
OWNER_EXCLUDED_RE = re.compile(r"OILY|油腻|SKIN[_-]?SHEEN|SKIN_FINISH|GREASY|DRIFT|漂移|OWNER_REDO_UNFUNDED|"
                               r"BURN_UNRESOLVED|WRONG_BURN|BURNED[_-]?IN|BURNED[_-]?TEXT|烧字", re.I)
Q2_NEVER_QUESTIONS = ("skin_finish_natural", "no_burned_in_text_or_subtitle")
#: a Q2 defect code about the skin finish (q2_auto_redo._SKIN_CODE)
_SKIN_DEFECT_RE = re.compile(r"SKIN|OIL|SHEEN|SHIN|WAX|GLOSS|SPECULAR|PLASTIC", re.I)
Q2_REDO_FIRST_QUESTIONS = ("cast_exactly_as_declared", "each_visible_character_identity_recognisable",
                           "wardrobe_matches_bible", "no_extra_scene_or_replayed_beat",
                           "creature_locomotion_matches_card", "visible_group_count_matches_declared")
Q2_STOP_RE = re.compile(r"^Q2_PARTIAL_\d+_OF_\d+_ADMITTED$")
Q2_GATE_ID = "VIDEO-Q2-ASSEMBLY-ADMISSION"
Q2_GATE_RE = re.compile(r"([A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+)")
POSTGEN_CONTENT_STATUS = "TECHNICAL_PASS_CONTENT_UNREVIEWED"


def owner_excluded(text: Any) -> bool:
    return bool(OWNER_EXCLUDED_RE.search(str(text or "")))


def q2_oily_mild(item: dict[str, Any] | None) -> bool:
    """OILY_BAR_V1 (owner rule B 2026-12-11) as the engine judges it (q2_auto_redo.q2_oily_mild): every skin defect of
    the Q2 item is P2 / P3.  Such a unit gets no redo and no S7 deferral -- it is recorded under the default terms.
    False when the engine module cannot be read (the old refusal stands)."""
    try:
        import importlib.util  # noqa: PLC0415
        path = Path(__file__).resolve().parents[3] / "lines" / "nalu" / "runtime" / "tools" / "q2_auto_redo.py"
        spec = importlib.util.spec_from_file_location("_nalu_q2_auto_redo", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        return bool(mod.q2_oily_mild(item))
    except Exception:  # noqa: BLE001
        return False


def work_root() -> Path:
    return Path(os.environ.get("NALU_WORK_ROOT") or roots()[0] / "workflow" / "nalu")


def postgen_content_only(episode: str, needed: dict[str, Any]) -> bool:
    """A postgen REJECT with its redo still available whose technical QA passed (content reasons only: voice band,
    duration, dialogue, plot) -- the §5 "AVAILABLE_ONCE: redo or record" choice Codex made in E08 (order 338)."""
    if not str(needed.get("reroll") or "").startswith("AVAILABLE_ONCE"):
        return False
    uid = str(needed.get("unit_id") or "")
    row = read_json(work_root() / episode / "preproduction" / "reports" / "qa" / "post_generation" / uid
                    / f"{uid}_POST_GENERATION_QA.json")
    return bool(uid) and (row.get("technical_qa") or {}).get("status") == POSTGEN_CONTENT_STATUS


def q2_redo_spent(episode: str, uid: str) -> bool:
    """The unit's one paid video redo is used: a superseded clip on disk or the engine's Q2 auto-redo record."""
    video = work_root() / episode / "video"
    try:
        if any(video.glob(f"_superseded_*/{uid}.mp4")):
            return True
    except OSError:
        pass
    state = read_json(work_root() / episode / "preproduction" / "reports" / f"{episode}_S6_WAVE_STATE.json")
    return uid in (state.get("q2_auto_redo") or {})


def q2_default_plan(episode: str, blockers: list[str], details: dict[str, Any]) -> dict[str, Any] | None:
    """S6 stopped only on Q2 admission (``Q2_PARTIAL_N_OF_M_ADMITTED`` + the rejected units' gate lines): one
    VIDEO-Q2-ASSEMBLY-ADMISSION order for every rejected unit, detectors = every failing registered gate
    (video_q2_builder._q2_acceptance_detectors), bound to the clip's current sha.  None = the producer decides."""
    adm = details.get("q2_admission") if isinstance(details.get("q2_admission"), dict) else {}
    rejected = [str(u) for u in adm.get("rejected_unit_ids") or [] if str(u)]
    if not rejected or not any(Q2_STOP_RE.match(b) for b in blockers):
        return None
    if not all(Q2_STOP_RE.match(b) or b.split(":", 1)[0] in rejected for b in blockers):
        return None
    held = (adm.get("owner_deferral") or {}).get("held_for_redo") if isinstance(adm.get("owner_deferral"), dict) else {}
    if held or adm.get("oily_redo_owed_to_final_fix") and set(adm["oily_redo_owed_to_final_fix"]) & set(rejected):
        return None
    review = read_json(Path(str(adm.get("review_file") or "")))
    items = {str((i.get("request_item") or {}).get("unit_id") or i.get("item_id")): i
             for i in review.get("items") or [] if isinstance(i, dict)}
    detectors: list[str] = []
    media: list[str] = []
    notes: list[str] = []
    for uid in rejected:
        res = read_json(work_root() / episode / "preproduction" / "reports" / "qa" / "q2" / uid / "admission_result.json")
        failures = [str(f) for f in res.get("failures") or []]
        clip = str(res.get("asset_path") or "")
        if not failures or not clip or not _media_ok(f"{uid}={clip}", res.get("asset_sha256")):
            return None
        item = items.get(uid) or {}
        answers = item.get("answers") if isinstance(item.get("answers"), dict) else {}
        failing = sorted(q for q, a in answers.items() if str(a or "").upper() == "FAIL")
        codes = [str(d.get("code") or "") for d in item.get("defects") or [] if isinstance(d, dict)]
        # MILD_OILY_DEFAULT_V1 (焚骨宴 E11-VU-009, 2026-12-13): a skin failure that is only P2 / P3 is OILY_BAR_V1's
        # "mild" -- the engine neither redoes it nor defers it to S7, so refusing here left the unit with no path at
        # all (S6 stopped, the producer wrote a CODE_BLOCKER).  It is recorded with the unit's other failures.
        mild = q2_oily_mild(item)
        if mild:
            failing = [q for q in failing if q != "skin_finish_natural"]
            codes = [c for c in codes if not _SKIN_DEFECT_RE.search(c)]
        if any(q in Q2_NEVER_QUESTIONS for q in failing) or any(owner_excluded(c) for c in codes + failures):
            return None
        redo_first = [q for q in failing if q in Q2_REDO_FIRST_QUESTIONS]
        spent = q2_redo_spent(episode, uid)
        if redo_first and not spent:
            return None
        gates = sorted({(Q2_GATE_RE.search(f).group(1) if Q2_GATE_RE.search(f) else f) for f in failures})
        detectors += [f"{uid}:{g}" for g in gates]
        media.append(f"{uid}={clip}")
        notes.append(f"{uid}: {', '.join(gates)}（{', '.join(c for c in codes if c)[:120] or '见审核'}；"
                     f"{'已付费重做一次' if spent else '只有构图/动作/道具细节类失败'}"
                     f"{'；皮肤油光仅 P2/P3，按 OILY_BAR_V1 轻微油腻默认条款记录' if mild else ''}）")
    return {"kind": "Q2_DEFAULTS", "blockers": blockers, "orders": [{
        "gate_id": Q2_GATE_ID, "detectors": sorted(set(detectors)), "media": media,
        "context": "S6 视频 Q2 仍不准入：" + "；".join(notes)[:700]
                   + "。按 §5 默认接受（引擎代记）；油腻、烧字/字幕漂移、OWNER_REDO_UNFUNDED 不在本单内，原 REJECT 与观察保留"}]}


# Owner 2026-12-03 (0899 E25 cost review item 3): the review stops whose §5 answer is fixed -- a derived start frame's
# failing START-FRAME-SEMANTIC-EVIDENCE receipt, a derived start frame's Q1 rejection, a failing ACTION-ROLE-EVIDENCE
# receipt -- woke the producer only to copy the engine's own ``*_orders_needed`` into record_supervisor_order.py.
# The derived frame is the previous unit's real tail (no redo exists for it, §5), the action-role / start-frame
# bullets of §5 name no redo step, and the engine names the exact detectors, so the tick records the same order.
# Never: an integrity blocker (KEYFRAME_MISSING / KEYFRAME_CHANGED_SINCE_REVIEW), a script gap
# (CONTRACT_INITIATOR_OR_TARGET_UNDECLARED), a gate the engine marks not acceptable, an own keyframe's Q1 (S5 /
# S6.q1_own: a redo is the producer's call), identity -- those still wake Codex.  A video Q2 / post_gen_plot REJECT
# is only re-run by the tick so the engine reads the verdict (REVIEW_VERDICT_RERUN below); its decision still wakes Codex.
START_FRAME_GATE_ID = "START-FRAME-SEMANTIC-EVIDENCE"
ACTION_ROLE_GATE_ID = "ACTION-ROLE-EVIDENCE"
START_FRAME_NEVER = ("KEYFRAME_MISSING", "KEYFRAME_CHANGED_SINCE_REVIEW")
ACTION_ROLE_NEVER = START_FRAME_NEVER + ("CONTRACT_INITIATOR_OR_TARGET_UNDECLARED",)
SFE_STOP_RE = re.compile(r"^S6\.sfe_derived:START_FRAME_EVIDENCE_NOT_PASS:")   # not sfe_own: a redo is possible
Q1_DERIVED_STOP_RE = re.compile(r"^S6\.q1_derived:NOT_ADMITTED:")
#: the S6 review stops the tick may answer for the producer once the reviewer sub-thread has judged them
#: REVIEW_VERDICT_RERUN (Mac lines L03 E03 / L02 E04, 2026-12-09): a post_gen_plot / video_q2 REJECT woke Codex 8 times
#: in L03 E03 (~6.5 cr) only to re-run S6 so the engine reads the verdict -- the engine itself applies the §5 terms on
#: that re-run (q2_auto_redo within its cap, ENGINE_DEFAULT_ACCEPTANCE of content-only post-gen failures, or a stop
#: naming postgen_orders_needed / the units still owing a decision).  The tick re-runs; whatever that re-run stops on
#: still wakes the producer (a redo-or-accept choice is never made here).
AUTO_REVIEW_STOP_RE = re.compile(r"^S6\.(?:are|q1_derived|sfe_derived|qa|q2):REVIEW_REQUIRED:")
AUTO_REVIEW_KINDS = ("action_role", "keyframe", "start_frame", "post_gen_plot", "video_q2")


def blocker_detectors(unit_id: str, blockers: list[str]) -> list[str]:
    """start_frame_evidence_writer.blocker_detectors: one detector per gap, list-valued blockers split per item."""
    out: list[str] = []
    for blocker in blockers:
        code, sep, items = blocker.partition(":")
        if sep and code.startswith("REQUIRED_") and items:
            out.extend(f"{unit_id}:{code}:{item}" for item in items.split(",") if item)
        else:
            out.append(f"{unit_id}:{blocker}")
    return sorted(set(out))


def _media_ok(spec: str, sha: Any = None) -> bool:
    """``<item>=<file>``: the file exists and (when the engine named one) still has the judged sha256."""
    item, sep, path = str(spec).partition("=")
    if not sep or not item or not path or not Path(path).is_file():
        return False
    if sha:
        try:
            return hashlib.sha256(Path(path).read_bytes()).hexdigest() == str(sha)
        except OSError:
            return False
    return True


def review_default_plan(blockers: list[str], details: dict[str, Any]) -> dict[str, Any] | None:
    """S6 stopped only on derived start-frame receipts (``start_frame_orders_needed``) or only on derived Q1
    admissions (``q1_orders_needed``) the engine says a default order admits: the orders, else None."""
    if all(SFE_STOP_RE.match(b) for b in blockers):
        needed = [n for n in details.get("start_frame_orders_needed") or [] if isinstance(n, dict)]
        if not needed or any(n.get("not_acceptable") or not n.get("detectors")
                             or str(n.get("gate_id") or START_FRAME_GATE_ID) != START_FRAME_GATE_ID
                             or not _media_ok(str(n.get("media") or ""), n.get("media_sha256")) for n in needed):
            return None
        if any(str(d).split(":", 2)[1] in START_FRAME_NEVER for n in needed for d in n["detectors"]
               if str(d).count(":")):
            return None
        return {"kind": "START_FRAME_EVIDENCE", "blockers": blockers, "orders": [{
            "gate_id": START_FRAME_GATE_ID, "detectors": sorted({str(d) for n in needed for d in n["detectors"]}),
            "media": [str(n["media"]) for n in needed],
            "context": "S6 派生起始帧语义证据 FAIL（" + "; ".join(
                f"{n.get('unit_id')}: {', '.join(str(d).split(':', 1)[-1] for d in n['detectors'])}"
                for n in needed)[:500] + "）；承接尾帧无法靠重做解决，按 §5 默认接受（start_frame_orders_needed）"}]}
    if all(Q1_DERIVED_STOP_RE.match(b) for b in blockers):
        needed = [n for n in details.get("q1_orders_needed") or [] if isinstance(n, dict)]
        if not needed or any(n.get("not_acceptable") or not n.get("orders")
                             or not _media_ok(str(n.get("media") or ""), n.get("media_sha256")) for n in needed):
            return None
        gates: dict[str, dict[str, Any]] = {}
        for n in needed:
            for o in n["orders"]:
                if not isinstance(o, dict) or not o.get("acceptable") or not o.get("detectors") or not o.get("gate_id"):
                    return None
                g = gates.setdefault(str(o["gate_id"]), {"detectors": set(), "media": [], "units": []})
                g["detectors"] |= {str(d) for d in o["detectors"]}
                if str(n["media"]) not in g["media"]:
                    g["media"].append(str(n["media"]))
                g["units"].append(str(n.get("unit_id")))
        return {"kind": "Q1_DERIVED", "blockers": blockers, "orders": [{
            "gate_id": gate, "detectors": sorted(g["detectors"]), "media": g["media"],
            "context": f"S6 派生起始帧 Q1 {gate} FAIL（{', '.join(g['units'])[:300]}）；承接上一单元真实尾帧，"
                       "无法靠重做解决，按 §5 默认接受（q1_orders_needed）"} for gate, g in sorted(gates.items())]}
    return None


# S7_GATE_ORDERS_NEEDED (Mac lines L02 E04 / L03 E03, 2026-12-09): the S7 camera-motion gate, the final-cut audience
# detectors and the final-release default acceptance are §5 default-terms orders with no redo and no judgement (the
# fix round already ran before the release order is asked for), yet each woke Codex: L02 E04 ~8 cr over six turns,
# two of them re-recording an order with the wrong detector names / media key.  The engine now names the exact order
# (``details.s7_gate_orders_needed`` / ``details.final_release_acceptance.order_needed``); the tick records it bound
# to the candidate's current sha and re-runs S7.  Never: a metrics / evidence gap (``acceptable`` false), a candidate
# whose bytes moved since the stop, or any other blocker in the same stop.
S7_GATE_STOPS = {"FINAL_CUT_CAMERA_MOTION_FAIL:": "FINAL-CUT-CAMERA-MOTION",
                 "FINAL_CUT_AUDIENCE_DETECTORS_FAIL:": "FINAL-CUT-AUDIENCE-DETECTORS"}
FINAL_RELEASE_STOP = "FINAL_RELEASE_DEFAULT_ACCEPTANCE_ORDER_REQUIRED:"


def _order_needed_ok(n: Any) -> bool:
    return (isinstance(n, dict) and n.get("acceptable") is True and bool(n.get("gate_id"))
            and bool(n.get("detectors")) and bool(n.get("media")) and bool(n.get("media_sha256"))
            and all(_media_ok(str(m), n["media_sha256"]) for m in n["media"]))


def s7_gate_default_plan(blockers: list[str], details: dict[str, Any]) -> dict[str, Any] | None:
    """The S7 stop is only on §5 default-terms gates the engine named an exact order for: the orders, else None."""
    if not blockers:
        return None
    if len(blockers) == 1 and blockers[0].startswith(FINAL_RELEASE_STOP):
        release = details.get("final_release_acceptance") if isinstance(details.get("final_release_acceptance"),
                                                                            dict) else {}
        needed = [release.get("order_needed")]
        what = "S7 二次终审后成片仍有 FAIL（" + ", ".join(str(d) for d in (needed[0] or {}).get("detectors") or [])[:400]
        what += "）；终审修复轮已用过，按 §5 / §7 默认接受放行（引擎代记）"
    else:
        gates = []
        for b in blockers:
            gate = next((g for prefix, g in S7_GATE_STOPS.items() if b.startswith(prefix)), None)
            if gate is None:
                return None
            gates.append(gate)
        by_gate = {str(n.get("gate_id")): n for n in details.get("s7_gate_orders_needed") or [] if isinstance(n, dict)}
        needed = [by_gate.get(g) for g in gates]
        what = "S7 成片门禁 FAIL（" + "; ".join(f"{g}: {', '.join(str(d) for d in (n or {}).get('detectors') or [])}"
                                            for g, n in zip(gates, needed))[:500] + "）；无法靠重做解决，按 §5 默认接受（引擎代记）"
    if not needed or not all(_order_needed_ok(n) for n in needed):
        return None
    return {"kind": "S7_GATE_DEFAULTS", "blockers": blockers, "orders": [
        {"gate_id": str(n["gate_id"]), "detectors": [str(d) for d in n["detectors"]],
         "media": [str(m) for m in n["media"]], "context": what} for n in needed]}


def action_role_default_order(result: dict[str, Any]) -> dict[str, Any] | None:
    """A judged action_role REJECT: the §5 ACTION-ROLE-EVIDENCE order for its failing receipts (from the submission's
    own materialisation), or None when one of them may not be accepted (the producer decides)."""
    sub = read_json(Path(str(result.get("request") or "")).with_name(
        Path(str(result.get("request") or "")).name.replace("_request.json", "_submitted.json")))
    mat = sub.get("materialisation") if isinstance(sub.get("materialisation"), dict) else {}
    rows = [r for r in mat.get("units") or [] if isinstance(r, dict)
            and r.get("status") not in ("PASS", "ACCEPTED_BY_LINE_OWNER_ORDER")]
    if not rows:
        return None
    frames: dict[str, str] = {}
    for item in sub.get("items") or []:
        media = [m for m in ((item.get("request_item") or {}).get("media") or [])
                 if isinstance(m, dict) and m.get("role") == "START_FRAME_KEYFRAME"]
        if media and media[0].get("path"):
            frames[str(item.get("item_id"))] = str(media[0]["path"])
    detectors: set[str] = set()
    media: list[str] = []
    for r in rows:
        uid, blockers = str(r.get("unit_id") or ""), [str(b) for b in r.get("blockers") or []]
        if not uid or not blockers or any(b.split(":")[0] in ACTION_ROLE_NEVER for b in blockers):
            return None
        spec = f"{uid}={frames.get(uid, '')}"
        if not _media_ok(spec, r.get("reviewed_asset_sha256")):
            return None
        detectors |= set(blocker_detectors(uid, blockers))
        media.append(spec)
    return {"gate_id": ACTION_ROLE_GATE_ID, "detectors": sorted(detectors), "media": media,
            "context": "S6 动作归属证据 FAIL（" + "; ".join(
                f"{r.get('unit_id')}: {', '.join(str(b) for b in r.get('blockers') or [])}" for r in rows)[:500]
                       + "）；审核子线程如实判 REJECT，按 §5 默认接受（引擎代记）"}


VERDICT_RERUN_KINDS = ("post_gen_plot", "video_q2")


def review_verdict_text(st: dict[str, Any]) -> str:
    """The reviewer sub-thread's verdict lines (review_subthread.summary_message without its closing instruction)."""
    lines = ["审核子线程已答完（答案已提交）；心跳已重跑该阶段让引擎读取结论，下面是审核结论："]
    for r in st.get("results") or []:
        if not isinstance(r, dict):
            continue
        rejects = [x for x in r.get("rejects") or [] if isinstance(x, dict)]
        lines.append(f"- {Path(str(r.get('request') or '')).name}：{r.get('status')}"
                     + ("；REJECT：" + "；".join(f"{x.get('item')}（{', '.join(str(d) for d in x.get('defects') or [])}）"
                                                for x in rejects) if rejects else ""))
    return "\n".join(lines)[:2000]


def review_reject_step(ep: str, session: dict[str, Any], st: dict[str, Any]) -> dict[str, Any] | None:
    """The reviewer sub-thread judged an S6 derived-frame / action-role stop with REJECTs whose §5 answer is fixed:
    record the action-role order(s) now, re-run the stage (its derived Q1 / start-frame stops then come back to
    ``mechanical_step`` with the engine's own orders_needed).  None = the producer decides, exactly as before."""
    rerun = st.get("rerun") or []
    results = [r for r in st.get("results") or [] if isinstance(r, dict)]
    if len(rerun) != 2 or not rerun[0] == "S6" or not results:
        return None
    if any(r.get("status") not in ("PASS", "REJECT") for r in results):
        return None
    rejects = [r for r in results if r.get("status") == "REJECT"]
    if not rejects or any(r.get("kind") not in AUTO_REVIEW_KINDS for r in rejects):
        return None
    row = _stage_row(ep, "S6")
    blockers = [str(b) for b in row.get("blockers") or []]
    if row.get("status") != "REVIEW_REQUIRED" or not blockers or not all(AUTO_REVIEW_STOP_RE.match(b) for b in blockers):
        return None
    orders = []
    for r in rejects:
        if r.get("kind") == "action_role":
            order = action_role_default_order(r)
            if order is None:
                return None
            orders.append(order)
    sig = hashlib.sha256(json.dumps([session.get("log"), "review", st.get("id"),
                                     sorted(str(r.get("request")) for r in rejects)]).encode()).hexdigest()[:16]
    done = list(session.get("mechanical_done") or [])
    if sig in done:
        return None
    recorded = []
    for o in orders:
        out = record_default_order(ep, o["gate_id"], o["detectors"], o["media"], o["context"])
        if out.get("status") != "RECORDED":
            return None
        recorded.append(f"{o['gate_id']} seq={out.get('seq')}（{len(o['detectors'])} 项）")
    started = launch_paid_rerun(ep, rerun[0], rerun[1])
    if started.get("status") != "STARTED":
        return None
    session["mechanical_done"] = (done + [sig])[-50:]
    rw = session.get("remote_wait") if isinstance(session.get("remote_wait"), dict) else {}
    rw.update(key=session.get("log"), reruns=int(rw.get("reruns") or 0) + 1, last_rerun_at=time.time())
    session["remote_wait"] = rw
    if any(r.get("kind") in VERDICT_RERUN_KINDS for r in rejects):
        # REVIEW_VERDICT_RERUN: if the re-run still needs the producer, its wake-up carries what the reviewer found
        session["review_verdict_note"] = {"key": session.get("log"), "text": review_verdict_text(st)}
    write_json(run_dir(ep) / "session.json", session)
    kinds = ",".join(sorted({str(r.get("kind")) for r in rejects}))
    what = (("默认接受订单 " + "；".join(recorded) + " 由引擎代记，") if recorded else "") + f"REJECT 种类 {kinds}"
    note(f"{ep} 审核子线程 REJECT 按 §5 由心跳处理（不唤醒 Codex）：{what}，重跑 {rerun[0]}..{rerun[1]}")
    log_heartbeat_handled(ep, "REVIEW_DEFAULT", what=what, rerun=rerun)
    return {"action": "RERUN_STARTED", "from": rerun[0], "until": rerun[1], "kind": "REVIEW_DEFAULT", "what": what}


STAGE_OK = ("PASS", "SKIPPED_ALREADY_PASS", "SKIPPED")


def record_stage(ep: str, rec: dict[str, Any]) -> str:
    """The stage of a paid-run record that needs the answer: the record's own stage, or -- when that stage is PASS /
    SKIPPED (E08 2026-12-10: an S6..S8 run recorded "S6 SKIPPED_ALREADY_PASS" while S7 stopped on its camera /
    audience gates, and Codex was woken to copy s7_gate_orders_needed) -- the first stage of the run's range that
    is not."""
    stage, frm, until = str(rec.get("stage") or ""), str(rec.get("from") or ""), str(rec.get("until") or "")
    if not all(re.fullmatch(r"S[1-8]", x) for x in (stage, frm, until)):
        return stage
    if _stage_row(ep, stage).get("status") not in STAGE_OK:
        return stage
    for n in range(int(frm[1]), int(until[1]) + 1):
        if _stage_row(ep, f"S{n}").get("status") not in STAGE_OK:
            return f"S{n}"
    return stage


def mechanical_step(ep: str, session: dict[str, Any], wait: dict[str, Any]) -> dict[str, Any] | None:
    """Run the mechanical answer to this wake-up and re-run the paid range; None = wake the producer."""
    rec = wait.get("record") or {}
    stage, frm, until = record_stage(ep, rec), str(rec.get("from") or ""), str(rec.get("until") or "")
    if not re.fullmatch(r"S[1-8]", stage) or not re.fullmatch(r"S[1-8]", frm) or not re.fullmatch(r"S[1-8]", until):
        return None
    plan = mechanical_plan(ep, stage)
    if plan is None:
        return None
    sig = hashlib.sha256(json.dumps([session.get("log"), stage, sorted(plan["blockers"])]).encode()).hexdigest()[:16]
    done = list(session.get("mechanical_done") or [])
    if sig in done:
        return None   # the same stop came back after our step: the producer looks at it
    if plan["kind"] == "H3_ENGLISH_CONTRACTS":
        outs = [run_translator(["h3", "--request", r]) for r in plan["requests"]]
        if not all(o.get("status") in ("OK", "NOTHING_TO_DO") for o in outs):
            return None
        what = f"H3 英文合同 {sum(int(o.get('answered') or 0) for o in outs)} 个单元由 llm_translate 翻译"
    else:
        parts = []
        for o in plan.get("orders") or [plan]:
            out = record_default_order(ep, o["gate_id"], o["detectors"], o["media"], o["context"])
            if out.get("status") != "RECORDED":
                return None
            parts.append(f"{o['gate_id']} 默认接受订单 seq={out.get('seq')}（{len(o['detectors'])} 项）")
        what = "；".join(parts) + " 由引擎代记"
    started = launch_paid_rerun(ep, frm, until)
    if started.get("status") != "STARTED":
        return None
    session["mechanical_done"] = (done + [sig])[-50:]
    rw = session.get("remote_wait") if isinstance(session.get("remote_wait"), dict) else {}
    rw.update(key=session.get("log"), reruns=int(rw.get("reruns") or 0) + 1, last_rerun_at=time.time())
    session["remote_wait"] = rw
    write_json(run_dir(ep) / "session.json", session)
    note(f"{ep} {stage} 机械停点由心跳处理（不唤醒 Codex）：{what}，重跑 {frm}..{until}")
    log_heartbeat_handled(ep, f"MECHANICAL:{plan['kind']}", stage=stage, rerun=[frm, until])
    return {"action": "MECHANICAL_RERUN", "kind": plan["kind"], "what": what, "from": frm, "until": until}


INLINE_ORDERS_LEDGER = "inline_default_orders.jsonl"
INLINE_KINDS = ("RELEASE_AUDIO_LOUDNESS", "S7_GATE_DEFAULTS", "Q2_DEFAULTS")


def inline_default_orders(episode: str, stage: str, blockers: list[str], details: dict[str, Any]) -> dict[str, Any]:
    """INLINE_DEFAULT_ORDERS_V1 (ROAN job_da7519b5, 2026-12-23: seven S6/S7 re-runs of 4-13 min each only to read an
    order the tick had just recorded).  The engine asks, at the stop itself, the tick's own question
    (:func:`stop_default_plan`) and records the same §5 default-terms orders with the same tool and text; the stage
    then reads them and goes on instead of stopping and being re-run.  Only where the tick would have answered: a
    producer session exists, the line does not wait for the owner, the plan is one of INLINE_KINDS.  At most once per
    stop (signature ledger) -- if the stage still stops, the tick sees it exactly as before.
    ``{"status": "RECORDED", "seqs": [...]}`` or ``{"status": <why not>}``.  Never raises."""
    try:
        if str(os.environ.get("NALU_INLINE_DEFAULT_ORDERS") or "").strip().lower() in ("0", "off", "false", "no"):
            return {"status": "OFF"}
        if not (run_dir(episode) / "session.json").is_file():
            return {"status": "NO_PRODUCER_SESSION"}
        if _owner_review_required():
            return {"status": "OWNER_REVIEW_REQUIRED"}
        plan = stop_default_plan(episode, stage, blockers, details)
        if plan is None or plan.get("kind") not in INLINE_KINDS:
            return {"status": "NO_PLAN", "kind": (plan or {}).get("kind")}
        orders = plan.get("orders") or [plan]
        sig = hashlib.sha256(json.dumps([episode, stage, sorted(str(b) for b in blockers),
                                         [[o["gate_id"], sorted(o["detectors"]), sorted(o["media"])] for o in orders]],
                                        ensure_ascii=False).encode()).hexdigest()[:16]
        ledger = run_dir(episode) / INLINE_ORDERS_LEDGER
        try:
            seen = {json.loads(x).get("sig") for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip()}
        except (OSError, ValueError):
            seen = set()
        if sig in seen:
            return {"status": "ALREADY_TRIED", "sig": sig}
        seqs, parts = [], []
        for o in orders:
            out = record_default_order(episode, o["gate_id"], o["detectors"], o["media"], o["context"])
            if out.get("status") != "RECORDED":
                return {"status": "RECORD_FAILED", "gate_id": o["gate_id"], "record": out, "seqs": seqs}
            seqs.append(out.get("seq"))
            parts.append(f"{o['gate_id']} 默认接受订单 seq={out.get('seq')}（{len(o['detectors'])} 项）")
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "sig": sig,
                                 "stage": stage, "kind": plan["kind"], "seqs": seqs}, ensure_ascii=False) + "\n")
        note(f"{episode} {stage} 机械停点在运行中处理（不重跑）：{'；'.join(parts)} 由引擎代记，本次运行接着往下走")
        log_heartbeat_handled(episode, f"INLINE:{plan['kind']}", stage=stage, seqs=seqs)
        return {"status": "RECORDED", "seqs": seqs, "kind": plan["kind"]}
    except Exception as exc:  # noqa: BLE001 -- the stop then goes to the tick exactly as before
        return {"status": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def direct_run_mechanical_step(ep: str, session: dict[str, Any]) -> dict[str, Any] | None:
    """S7_GATE_ORDERS_NEEDED (Mac lines L02 E04 / L03 E03, 2026-12-09): the producer starts S7 with
    ``nalu_pipeline.py run --from S7 --until S8`` (contract §4), which leaves no paid-run record, so an S7 stop
    always came back as NO_RECORD and woke Codex with "继续" -- the S7 mechanical answers (loudness, camera, audience,
    final release) were never reached (L03 E03: 0 of 5 S7 orders recorded by the tick).  When no run is in flight
    (tick_decision checked) and S7 stopped BLOCKED during this producer turn, the same mechanical step runs with the
    range S7..S8.  None = wake the producer as before."""
    row = _stage_row(ep, "S7")
    since, finished = _epoch(session.get("started_at")), _epoch(row.get("finished_at"))
    if row.get("status") != "BLOCKED" or since is None or finished is None or finished < since:
        return None
    if _stage_row(ep, "S8").get("status") in ("PASS", "SKIPPED_ALREADY_PASS"):
        return None
    return mechanical_step(ep, session, {"action": "RESUME", "record": {"stage": "S7", "from": "S7", "until": "S8"}})


# ------------------------------------------------------------------------------- review sub-thread (item 3)
def background_job_step(ep: str, session: dict[str, Any]) -> dict[str, Any] | None:
    """Follow a long command the producer started with bg_job.py and then ended its turn on (CODEX_IDLE_WAIT_V1,
    焚骨宴 E10: 166 empty polls = 20 % of Codex while foreground commands ran).  RUNNING (stay quiet), RESUME
    (``message``: exit code + output tail, also when the runner died or overran), or None.  Never raises."""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    try:
        import bg_job  # noqa: PLC0415  (same folder)
        return bg_job.background_job_step(ep, session)
    except Exception:  # noqa: BLE001 -- a broken helper must not stop the tick; the old WAITING_REMOTE path runs
        return None


def review_subthread_step(ep: str, session: dict[str, Any]) -> dict[str, Any] | None:
    """Follow the producer's review sub-thread (review_subthread.py): RUNNING (stay quiet), RERUN_STARTED (all PASS:
    the tick re-runs the stage), RESUME (message for the producer), or None (none for this producer turn)."""
    path = run_dir(ep) / "review_subthreads" / "state.json"
    st = read_json(path)
    if not st or st.get("consumed") or st.get("producer_log") != session.get("log"):
        return None
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import review_subthread as rs  # noqa: PLC0415
    if st.get("status") == "RUNNING":
        if alive(st.get("pid") if isinstance(st.get("pid"), int) else None):
            return {"action": "RUNNING", "pid": st.get("pid")}
        res = rs.results(st)   # the runner died: judge from what was submitted
        st.update(status="DONE", exit_code="RUNNER_GONE", results=res,
                  all_pass=bool(res) and all(r["status"] == "PASS" for r in res))
    st["consumed"] = datetime.now(timezone.utc).isoformat()
    write_json(path, st)
    if not st.get("all_pass"):
        auto = review_reject_step(ep, session, st)   # §5 answers that need no judgement (cost review item 3)
        if auto is not None:
            return auto
    rerun = st.get("rerun") or []
    if st.get("all_pass") and len(rerun) == 2:
        started = launch_paid_rerun(ep, rerun[0], rerun[1])
        if started.get("status") == "STARTED":
            rw = session.get("remote_wait") if isinstance(session.get("remote_wait"), dict) else {}
            rw.update(key=session.get("log"), reruns=int(rw.get("reruns") or 0) + 1, last_rerun_at=time.time())
            session["remote_wait"] = rw
            write_json(run_dir(ep) / "session.json", session)
            note(f"{ep} 审核子线程全部 PASS，心跳直接重跑 {rerun[0]}..{rerun[1]}（不唤醒 Codex）")
            log_heartbeat_handled(ep, "REVIEW_SUBTHREAD_ALL_PASS", rerun=rerun)
            return {"action": "RERUN_STARTED", "from": rerun[0], "until": rerun[1]}
    return {"action": "RESUME", "message": rs.summary_message(st)}


# ------------------------------------------------------------- D0: review hand-offs by the heartbeat (2026-12-07)
# Codex context study: 20 of E06's 62 producer wake-ups (22.9 cr, ~1 cr each at 200K+ context) only did
# `paid_stage.sh --status` -> `review_subthread.py start --request <the stop's vlm requests> --rerun <same range>` ->
# WAITING_REMOTE.  No judgement: the heartbeat now starts the reviewer sub-thread itself (the same tool, the same
# requests, the same re-run range) and review_subthread_step follows it as before -- all PASS re-runs the stage, a
# REJECT wakes Codex with the results.  The same for a stop on the independent final review (launch_reviewer).
# Never: a prompt-finalization diff review, a request with missing media, a request already submitted, a request
# set the heartbeat already handed off once in this producer turn, any blocker that is not a review request.
VLM_REVIEW_KINDS = ("identity", "keyframe", "start_frame", "action_role", "post_gen_plot", "video_q2")
REVIEW_STOP_RE = re.compile(r"^S[1-8](?:\.[a-z0-9_]+)?:REVIEW_REQUIRED:")
FINAL_REVIEW_BLOCKER = "FINAL_AUDIENCE_REVIEW_REQUIRED"
FINAL_REVIEW_RESUME_MESSAGE = (
    "独立终审已由引擎启动的审核者提交（runtime/reviews/<EP>/final_audience_answers.json，"
    "你没有写、也不要改）。按合同继续 S7：通过就放行；第一次判拒或有确认缺陷时引擎自动做一轮修复"
    "（final_fix_round，按 S7 输出继续，S6 重做用 paid_stage.sh <EP> S6 S8）；第二次终审后仍判拒才按 §7 "
    "记 FINAL-RELEASE-DEFAULT-ACCEPTANCE 订单后放行。S8 由引擎按默认条款自动批准，不问线主。")


def open_review_requests(episode: str, stage: str) -> list[Path] | None:
    """The stage's unanswered vlm review requests when the stage stopped ONLY on them, else None."""
    row = _stage_row(episode, stage)
    blockers = [str(b) for b in row.get("blockers") or []]
    if row.get("status") != "REVIEW_REQUIRED" or not blockers:
        return None
    if not all(REVIEW_STOP_RE.match(b) and "prompt_finalization" not in b for b in blockers):
        return None
    found: dict[str, Path] = {}
    for step in row.get("steps") or []:
        if not isinstance(step, dict) or not str(step.get("name") or "").endswith("_review_request"):
            continue
        for line in str(step.get("stdout_tail") or "").splitlines():
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            if not isinstance(payload, dict) or payload.get("status") != "REVIEW_REQUIRED" or not payload.get("request"):
                continue
            if payload.get("kind") not in VLM_REVIEW_KINDS or int(payload.get("media_missing") or 0):
                return None
            req = Path(str(payload["request"]))
            if not req.is_file() or not req.name.endswith("_request.json"):
                return None
            sha = hashlib.sha256(req.read_bytes()).hexdigest()
            if payload.get("request_sha256") and payload["request_sha256"] != sha:
                return None   # rewritten since the stop: the producer looks
            sub = read_json(req.with_name(req.name.replace("_request.json", "_submitted.json")))
            if sub.get("request_sha256") == sha:
                continue      # already answered: the stop is about something else
            found[str(req)] = req
    return list(found.values()) or None


def review_handoff_step(ep: str, session: dict[str, Any], wait: dict[str, Any]) -> dict[str, Any] | None:
    """Hand this stop's vlm review requests to the reviewer sub-thread (or follow the final reviewer) instead of
    waking the producer; None = wake the producer as before."""
    rec = wait.get("record") or {}
    stage, frm, until = record_stage(ep, rec), str(rec.get("from") or ""), str(rec.get("until") or "")
    if not all(re.fullmatch(r"S[1-8]", x) for x in (stage, frm, until)):
        return None
    if stage == "S7" and [str(b) for b in _stage_row(ep, "S7").get("blockers") or []] == [FINAL_REVIEW_BLOCKER]:
        step = final_review_step(ep)
        if step.get("status") in ("STARTED", "RUNNING"):
            if step["status"] == "STARTED":
                log_heartbeat_handled(ep, "FINAL_REVIEW_LAUNCH", attempt=step.get("attempt"))
            return {"action": f"FINAL_REVIEW_{step['status']}"}
        if step.get("status") == "RESUME_PRODUCER":
            # owner 2026-12-10 (Codex cost cut item 3): continuing S7 after the submitted review is the same
            # `paid_stage.sh <EP> S7 <UNTIL>` every time (E07/E08: 4 wake-ups, ~4 cr) -- the engine re-runs it; S7 itself
            # starts the fix round or the default release.  A stop that comes back after this re-run wakes the producer.
            started = launch_paid_rerun(ep, "S7", until if until >= "S7" else "S8")
            if started.get("status") == "STARTED":
                _note_rerun(ep)
                note(f"{ep} 独立终审已提交，心跳直接接续 S7..{until if until >= 'S7' else 'S8'}（不唤醒 Codex）")
                log_heartbeat_handled(ep, "FINAL_REVIEW_RERUN", rerun=["S7", until if until >= "S7" else "S8"])
                return {"action": "FINAL_REVIEW_RERUN"}
            return {"action": "RESUME", "message": FINAL_REVIEW_RESUME_MESSAGE}
        return None
    requests = open_review_requests(ep, stage)
    if not requests:
        return None
    sig = hashlib.sha256(json.dumps([session.get("log"), "handoff", sorted(hashlib.sha256(r.read_bytes()).hexdigest()
                                                                          for r in requests)]).encode()).hexdigest()[:16]
    done = list(session.get("mechanical_done") or [])
    if sig in done:
        return None   # the same requests came back after a hand-off: the producer looks
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import review_subthread as rs  # noqa: PLC0415
    out = rs.start(ep, requests, [frm, until])
    if out.get("status") != "STARTED":
        return None
    session = read_json(run_dir(ep) / "session.json")
    session["mechanical_done"] = (list(session.get("mechanical_done") or []) + [sig])[-50:]
    write_json(run_dir(ep) / "session.json", session)
    kinds = sorted({r.name.split("-")[1] if r.name.count("-") >= 2 else r.name for r in requests})
    note(f"{ep} {stage} 审核停点由心跳直接交审核子线程（不唤醒 Codex）：{len(requests)} 份请求，重跑 {frm}..{until}")
    log_heartbeat_handled(ep, "REVIEW_HANDOFF", stage=stage, requests=len(requests), kinds=kinds, rerun=[frm, until])
    return {"action": "REVIEW_HANDOFF", "requests": len(requests), "from": frm, "until": until, "pid": out.get("pid")}


def _note_rerun(ep: str) -> None:
    """Book a heartbeat re-run on the producer turn's remote wait (remote_wait_step then follows its record)."""
    session = read_json(run_dir(ep) / "session.json")
    rw = session.get("remote_wait") if isinstance(session.get("remote_wait"), dict) else {}
    rw.update(key=session.get("log"), reruns=int(rw.get("reruns") or 0) + 1, last_rerun_at=time.time())
    session["remote_wait"] = rw
    write_json(run_dir(ep) / "session.json", session)


def stale_record_mechanical_step(ep: str, session: dict[str, Any]) -> dict[str, Any] | None:
    """NO_RECORD (nothing recorded in this producer turn): the last paid run's ACT record is still the stop on disk
    (the producer ended its turn on it) -- answer it like a fresh record when the contract fixes the answer."""
    prs = _load_engine_tool("paid_run_status")
    if prs is None:
        return None
    rec = prs.last_record(roots()[1], ep)
    if not rec or rec.get("verdict") == "WAIT":
        return None
    return mechanical_step(ep, session, {"action": "RESUME", "record": rec})


#: 焚骨宴 E09 (2026-12-10 21:04-21:08Z): Codex started a translation itself and ended its turn at WAITING_REMOTE with
#: nothing the tick can follow (no paid run, no pipeline log); every follow-up tick answered NO_RECORD with "继续" at
#: once -- 9 wake-ups 20 s apart.  Consecutive NO_RECORD resumes now back off: the first is immediate as before, then
#: 3, 6, 12, 24, 30 min.  Any other wake-up resets the streak.
NO_RECORD_BACKOFF_S = (0, 180, 360, 720, 1440, 1800)


def no_record_backoff_due(ep: str, now: float | None = None) -> float:
    """Seconds until the next NO_RECORD resume is allowed (0 = now)."""
    streak = read_json(run_dir(ep) / "session.json").get("no_record_streak") or {}
    n = int(streak.get("n") or 0)
    if n <= 0:
        return 0.0
    wait_s = NO_RECORD_BACKOFF_S[min(n, len(NO_RECORD_BACKOFF_S) - 1)]
    return max(0.0, float(streak.get("at") or 0) + wait_s - (time.time() if now is None else now))


def note_no_record_streak(ep: str, no_record: bool) -> None:
    session = read_json(run_dir(ep) / "session.json")
    streak = session.get("no_record_streak") or {}
    session["no_record_streak"] = ({"n": int(streak.get("n") or 0) + 1, "at": time.time()} if no_record
                                   else {"n": 0, "at": time.time()})
    write_json(run_dir(ep) / "session.json", session)


def pure_relay(ep: str, wait: dict[str, Any]) -> bool:
    """The wake-up only relays: the run passed through S8 (the producer reports the finished episode)."""
    rec = wait.get("record") or {}
    return (wait.get("action") == "RESUME" and str(rec.get("reason") or "").startswith("STAGES_PASS:")
            and str(rec.get("until") or "") == "S8" and _stage_row(ep, "S8").get("status") in STAGE_OK)


def wake_message(ep: str, wait: dict[str, Any]) -> str:
    rec = wait.get("record") or {}
    lines = [f"系统心跳在你结束上一轮后替你跟进了远端等待（免费重跑 {wait.get('reruns', 0)} 次，没有经过你）。"
             f"现在需要你判断：{wait.get('reason')}。"]
    if rec:
        lines.append(f"最近一次付费运行：{rec.get('from')}..{rec.get('until')} exit={rec.get('exit_code')}，"
                     f"阶段 {rec.get('stage')} {rec.get('status')}，阻塞 {', '.join(rec.get('blockers') or []) or '无'}；"
                     f"完整日志 {rec.get('log')}（只用 `tail -n 40` 或 `rg` 取需要的行，不要整份读）。")
    if wait.get("output_tail"):
        lines.append("心跳重跑的输出末尾：\n" + "\n".join(wait["output_tail"]))
    session = read_json(run_dir(ep) / "session.json")
    verdict = session.get("review_verdict_note") if isinstance(session.get("review_verdict_note"), dict) else {}
    if verdict.get("text") and verdict.get("key") == session.get("log"):   # REVIEW_VERDICT_RERUN, this turn only
        lines.append(str(verdict["text"]))
    lines.append(f"先跑一次 `./lines/nalu/runtime/tools/paid_stage.sh --status {ep}`（不要 ps/pgrep/sleep），然后按合同继续。")
    return "\n".join(lines)


# --------------------------------------------------------------------------------- fresh thread on resume
# Same study: resuming one Codex thread 4 times grew every model step from ~217K to 650-720K input tokens, so the
# later steps cost ~3x.  A resume whose previous thread already sends more than NALU_CODEX_FRESH_THREAD_TOKENS
# (default 300K, 0 = never) per step starts a NEW thread seeded with the contract and a compact hand-off built from
# engine state.  Nothing durable lives in the thread: paid tasks are bound in the transaction store, orders and
# receipts on disk, and the pipeline skips PASS stages -- so a fresh thread repeats no paid work.
FRESH_THREAD_ENV = "NALU_CODEX_FRESH_THREAD_TOKENS"
#: 300K -> 150K (owner 2026-12-07, Codex context study option c: E06 main thread 176 cr at ~205K average context;
#: every request re-sends the whole context at ~1.59 cr per 1M tokens under HopsAPI's 92 % cache cap)
DEFAULT_FRESH_THREAD_TOKENS = 150_000
ROLLOUT_TAIL_BYTES = 8 * 1024 * 1024
HANDOFF_BRIEF_MAX = 6000


# ------------------------------------------------------------------ context slimming (owner 2026-12-07, option c)
#: Codex auto-loads the repository AGENTS.md (the deployment / orchestrator notes, cut at 32 KB ~ 8-9K tokens) into
#: every request; the production contract carries everything the producer needs (CODEX_ADAPTER names the few
#: AGENTS.md rules that concern it), so the producer thread is started without it.
#: Tool outputs are capped before they enter the thread's history (Codex ``tool_output_token_limit``): one 9K-token
#: `sed -n` early in a thread was re-sent ~300 times (4.3 cr).  ``$S/cap.sh`` keeps a long output on disk instead.
TOOL_OUTPUT_TOKENS_ENV = "NALU_CODEX_TOOL_OUTPUT_TOKENS"
DEFAULT_TOOL_OUTPUT_TOKENS = 3000
WORK_NOTE = "WORK_NOTE.md"
WORK_NOTE_HANDOFF_MAX = 3000          # bytes of the note's tail a hand-off thread gets
WORK_NOTE_KEEP_MAX = 8000             # the engine trims the note to its newest entries beyond this
SLIM_AFTER_STAGES = ("PASS", "SKIPPED_ALREADY_PASS")
SLIM_BEGIN, SLIM_END = "\n## 2.0 ", "\n## 3. "


#: CODEX_IDLE_WAIT_V1: one empty ``write_stdin`` may wait up to 30 min (Codex default 5 min) -- the safety net when a
#: long command still runs in the foreground: one long blocking wait instead of a string of short polls.  An older
#: codex without the key ignores it.
BACKGROUND_WAIT_MAX_MS = 1_800_000


def tool_output_tokens() -> int:
    try:
        return max(0, int(os.environ.get(TOOL_OUTPUT_TOKENS_ENV) or DEFAULT_TOOL_OUTPUT_TOKENS))
    except ValueError:
        return DEFAULT_TOOL_OUTPUT_TOKENS


def context_config_args() -> list[str]:
    """``codex exec`` config for the producer thread: no AGENTS.md auto-load, capped tool outputs in history."""
    args = ["-c", "project_doc_max_bytes=0", "-c", f"background_terminal_max_timeout={BACKGROUND_WAIT_MAX_MS}"]
    cap = tool_output_tokens()
    if cap:
        args += ["-c", f"tool_output_token_limit={cap}"]
    return args


def codex_adapter() -> str:
    return CODEX_ADAPTER.replace("{cap}", str(tool_output_tokens() or "无上限"))


def engine_head() -> str:
    try:
        head = subprocess.run(["git", "-C", str(roots()[0]), "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        head = ""
    return head if re.fullmatch(r"[0-9a-f]{40}", head) else ""


def contract_fingerprint() -> str:
    """sha256 of what every opening prompt carries verbatim: the contract file and the Codex adapter."""
    try:
        text = contract_path().read_text(encoding="utf-8")
    except OSError:
        text = ""
    return hashlib.sha256((text + "\0" + CODEX_ADAPTER).encode("utf-8")).hexdigest()


def thread_change_decision(session: dict[str, Any]) -> dict[str, Any] | None:
    """A resumed thread replays its opening prompt from the episode start (E06b resumed for 11 h without the §7 rule
    added at 07:31Z): after an engine pin move or a contract change the next resume opens a fresh thread.  A thread
    started before this was recorded counts as changed once a real engine HEAD is known."""
    head = engine_head()
    if head and session.get("thread_engine_sha") != head:
        return {"reason": "ENGINE_CHANGED", "from_engine": session.get("thread_engine_sha") or None, "to_engine": head}
    recorded = session.get("thread_contract_sha")
    if recorded and recorded != contract_fingerprint():
        return {"reason": "CONTRACT_CHANGED"}
    return None


def slim_contract_text(text: str) -> str:
    """The contract without §2.0/§2 (screenplay writing), with a pointer to the full text on disk."""
    i = text.find(SLIM_BEGIN)
    j = text.find(SLIM_END, i + 1) if i >= 0 else -1
    if i < 0 or j < 0:
        return text
    pointer = (f"\n## 2.0 / 2. 编剧与四层剧本（本线程省略）\nS2 已 PASS，剧本已定稿，所以本线程的合同里省掉了 §2.0/§2 的写作章节"
               f"（约 60 KB）。受控重做要改镜头文字、或合同其它地方引用 §2.0/§2 的某一条时，用 "
               f"`rg -n '<关键词>' {contract_path()}` 找行号再 `sed -n 'A,Bp'` 只取那一段；不要整份重读合同。\n")
    return text[:i] + pointer + text[j:]


def slim_prompt_due(episode: str) -> bool:
    """A hand-off thread may leave the writing sections out once S1 and S2 passed."""
    stages = pipeline_status(episode)
    return all(str((stages.get(s) or {}).get("status") or "") in SLIM_AFTER_STAGES for s in ("S1", "S2"))


def work_note_path(episode: str) -> Path:
    return run_dir(episode) / WORK_NOTE


def work_note_section(episode: str) -> str:
    return (f"\n## 工作笔记（跨轮、跨线程的排查记忆，线主 2026-12-07）\n"
            f"线程会换（上下文到阈值、引擎或合同更新后都会开新线程，只带一份交接摘要），线程里的记忆会丢。"
            f"所以**每轮结束前**（输出 NALU_STATUS 之前），把本轮排查或改稿中下一轮还用得上的要点追加到 "
            f"`{work_note_path(episode)}`：一条以 `- <UTC 时间> <阶段>：` 开头，写已查明的原因（文件与行号）、排除了的假设、"
            f"改到一半的文件和下一步。只写结论，不贴日志或大段输出；本轮只是例行转手就不写。文件超过 3 KB 时删掉最旧的条目。"
            f"新线程的交接摘要会带上它的结尾。\n")


def work_note_tail(episode: str) -> str:
    """The newest part of the work note for a hand-off (whole lines), trimming the file itself when it grew past
    WORK_NOTE_KEEP_MAX."""
    path = work_note_path(episode)
    text = _read_text(path).strip()
    if not text:
        return ""
    if len(text.encode("utf-8")) > WORK_NOTE_KEEP_MAX:
        text = _tail_lines(text, WORK_NOTE_KEEP_MAX // 2)
        try:
            path.write_text(text + "\n", encoding="utf-8")
        except OSError:
            pass
    return _tail_lines(text, WORK_NOTE_HANDOFF_MAX)


def _tail_lines(text: str, max_bytes: int) -> str:
    out: list[str] = []
    size = 0
    for line in reversed(text.splitlines()):
        size += len(line.encode("utf-8")) + 1
        if size > max_bytes and out:
            break
        out.append(line)
    return "\n".join(reversed(out))


def fresh_thread_threshold() -> int:
    try:
        return max(0, int(os.environ.get(FRESH_THREAD_ENV) or DEFAULT_FRESH_THREAD_TOKENS))
    except ValueError:
        return DEFAULT_FRESH_THREAD_TOKENS


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def thread_last_input_tokens(thread_id: str) -> tuple[int | None, str | None]:
    """Input tokens of the thread's LAST model step, from Codex's own rollout file
    (``~/.codex/sessions/**/rollout-*-<thread_id>.jsonl``, ``token_count`` events with ``last_token_usage``)."""
    if not thread_id or not re.fullmatch(r"[A-Za-z0-9_-]+", thread_id):
        return None, None
    try:
        files = sorted((codex_home() / "sessions").rglob(f"rollout-*{thread_id}.jsonl"),
                       key=lambda p: p.stat().st_mtime)
    except OSError:
        return None, None
    for path in reversed(files):
        try:
            with path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - ROLLOUT_TAIL_BYTES))
                lines = fh.read().decode("utf-8", "replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if '"token_count"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
            info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
            last = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else {}
            if isinstance(last.get("input_tokens"), int):
                return last["input_tokens"], str(path)
    return None, None


def fresh_thread_decision(thread_id: str) -> dict[str, Any]:
    threshold = fresh_thread_threshold()
    if not threshold:
        return {"fresh": False, "threshold": 0}
    tokens, source = thread_last_input_tokens(thread_id)
    return {"fresh": bool(tokens and tokens > threshold), "last_input_tokens": tokens, "threshold": threshold,
            "source": source}


def save_start_context(episode: str, brief: str, section: str) -> None:
    """Keep the start brief and the 本集导演经验 section so a fresh hand-off thread carries them again."""
    d = run_dir(episode)
    for name, text in (("start_brief.md", brief), ("knowledge_guidance.section.md", section)):
        path = d / name
        if text:
            path.write_text(text, encoding="utf-8")
        else:
            path.unlink(missing_ok=True)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def build_handoff(episode: str, message: str, old_thread: str, decision: dict[str, Any]) -> str:
    """A compact (~3-8 KB) hand-off from engine state: where the episode stands, what is open, where things are."""
    engine, runtime = roots()
    d = run_dir(episode)
    session = read_json(d / "session.json")
    info = parse_log(Path(session.get("log") or ""))
    why = {"ENGINE_CHANGED": f"引擎已更新（{str(decision.get('from_engine') or '未记录')[:12]} → "
                             f"{str(decision.get('to_engine') or '')[:12]}），新规则只在新线程里生效",
           "CONTRACT_CHANGED": "生产合同已更新，新规则只在新线程里生效",
           "RESUME_REJECTED_BY_PROVIDER": "提供方拒绝续接上一线程"}.get(
        str(decision.get("reason") or ""),
        f"最后一步的输入已有 {decision.get('last_input_tokens')} tokens（阈值 {decision.get('threshold')}），为省费用")
    out = [f"## 新线程接手（引擎自动生成）",
           f"上一线程 `{old_thread}`：{why}，换成新线程。你是在**继续**生产 {episode}，不是从头开始：已 PASS 的阶段"
           "流水线会跳过，已绑定的付费任务只收割不重提，订单与回执都在磁盘上。上面的合同就是全文——不要再去读合同文件、"
           "SKILL.md、`configs/ENGINEERING_KNOWLEDGE_V1.json` 或 `knowledge/failure_memory.jsonl` 全文；要查哪条用 `rg` 按行取。",
           "", "### 本次恢复的原因", message.strip()]
    ns = info.get("nalu_status")
    if ns:
        out += ["", "### 上一线程最后的 NALU_STATUS", json.dumps(ns, ensure_ascii=False)[:800]]
    last = (info.get("result") or info.get("last_assistant_text") or "").strip()
    if last:
        out += ["", "### 上一线程最后一条消息（节选）", last[-1500:]]
    stages = pipeline_status(episode)
    if stages:
        out += ["", f"### 流水线状态（runtime/pipeline_state/{episode}.json）"]
        for sid, row in stages.items():
            blockers = ", ".join(str(b) for b in row.get("blockers") or [])
            out.append(f"- {sid} {row.get('status')}" + (f"：{blockers[:300]}" if blockers else ""))
    prs = _load_engine_tool("paid_run_status")
    if prs is not None:
        try:
            out += ["", "### 付费运行（paid_stage.sh --status）"] + prs.status_lines(runtime, episode)
        except Exception:  # noqa: BLE001 -- the hand-off is best effort
            pass
    orders = read_json(runtime / "runtime" / "SUPERVISOR_ORDERS.json").get("orders") or []
    mine = [o for o in orders if isinstance(o, dict)
            and episode in json.dumps(o.get("decision") or o.get("scope") or {}, ensure_ascii=False)][-6:]
    if mine:
        out += ["", f"### 本集最近的订单（runtime/SUPERVISOR_ORDERS.json，latest seq "
                    f"{read_json(runtime / 'runtime' / 'SUPERVISOR_ORDERS.json').get('latest_order_seq')}）"]
        for o in mine:
            dec = o.get("decision") or {}
            out.append(f"- seq={o.get('seq')} {o.get('type') or dec.get('kind')} gate={dec.get('gate_id')} "
                       f"detectors={len(dec.get('detectors') or [])} status={o.get('status')}")
    note_tail = work_note_tail(episode)
    if note_tail:
        out += ["", f"### 工作笔记（{work_note_path(episode)} 结尾，上一线程留下的排查要点）", note_tail]
    reports = engine / "workflow" / "nalu" / episode / "preproduction" / "reports"
    blockers = sorted(reports.glob("*CODE_BLOCKER*.md"), key=lambda p: p.stat().st_mtime) if reports.is_dir() else []
    if blockers:
        out += ["", "### 最近的代码阻塞报告", str(blockers[-1])]
    out += ["", "### 关键路径",
            f"- 派单 {runtime / 'briefs' / f'{episode}_DISPATCH.md'}；简报 {runtime / 'briefs' / f'{episode}_PRODUCTION_BRIEF.json'}",
            f"- 叙事正典 {engine / 'workflow' / 'claude_writer_agent' / 'scripts' / f'{episode}_NARRATIVE_CANONICAL_v1.md'}",
            f"- 报告 {reports}；审核 {runtime / 'runtime' / 'reviews' / episode}",
            f"- 流水线日志 {runtime / 'runtime' / 'pipeline_logs' / episode}；付费运行 {runtime / 'runtime' / 'paid_runs' / episode}",
            f"- 进度 {runtime / 'series' / 'STATUS.md'}"]
    brief = _read_text(d / "start_brief.md").strip()
    if brief:
        out += ["", "### 开工附加说明（原文）",
                brief if len(brief) <= HANDOFF_BRIEF_MAX else brief[:HANDOFF_BRIEF_MAX] + f"\n…（全文 {d / 'start_brief.md'}）"]
    out += ["", f"先跑一次 `./lines/nalu/runtime/tools/paid_stage.sh --status {episode}` 和 "
                f"`env -u GIGGLE_API_KEY -u HOPSAPI_API_KEY $NALU_ENGINE_ROOT/.qingshan-venv/bin/python "
                f"lines/nalu/runtime/tools/nalu_pipeline.py status --episode {episode}`，然后从当前阶段按合同继续。",
            "（提醒：本轮最后一行仍须是 NALU_STATUS 单行 JSON。）"]
    return "\n".join(out)


def resume_in_fresh_thread(episode: str, message: str, old_thread: str, decision: dict[str, Any]) -> dict[str, Any]:
    d = run_dir(episode)
    handoff = build_handoff(episode, message, old_thread, decision)
    section = _read_text(d / "knowledge_guidance.section.md").strip()
    slim = slim_prompt_due(episode)
    prompt = build_prompt(episode, "", handoff + (f"\n\n{section}" if section else ""), slim=slim)
    out = launch(episode, prompt, None, keep_counters=True)
    if out.get("status") == "STARTED":
        session = read_json(d / "session.json")
        reason = str(decision.get("reason") or "CONTEXT_THRESHOLD")
        session.setdefault("fresh_threads", []).append(
            {"from_thread": old_thread, "reason": reason, "last_input_tokens": decision.get("last_input_tokens"),
             "threshold": decision.get("threshold"), "slim_prompt": slim, "prompt_chars": len(prompt),
             "log": out.get("log"), "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        write_json(d / "session.json", session)
        note(f"{episode} Codex 换新线程（{reason}；上一线程 {decision.get('last_input_tokens')} tokens；"
             f"{'瘦身合同' if slim else '完整合同'}，提示 {len(prompt)} 字）")
        out["fresh_thread"] = {"from_thread": old_thread, "reason": reason,
                               "last_input_tokens": decision.get("last_input_tokens"),
                               "handoff_chars": len(handoff), "slim_prompt": slim}
    return out


# ------------------------------------------------------------------------------------------------ tick
def note(line: str) -> None:
    path = roots()[1] / "series" / "STATUS.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:  # a deferral repeats every heartbeat: write it once, not every 15 minutes
        last = [x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()][-1]
        if last.split(" ", 3)[-1] == line:
            return
    except (FileNotFoundError, IndexError):
        pass
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"- {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%MZ')} {line}\n")


def finish_paused_restart() -> dict[str, Any] | None:
    """An engine restart archived while the line was paused starts its episode on the first unpaused tick
    (engine_restart.finish leaves a paused line alone).  Never raises."""
    try:
        import engine_restart  # noqa: PLC0415
        engine, runtime = roots()
        ep = current_episode() or ""
        row = engine_restart.pending_restart(runtime, ep) if ep else None
        # only an episode the archive emptied (no session): one started any other way is never started again
        if not row or (run_dir(ep) / "session.json").exists():
            return None
        return engine_restart.finish(engine, runtime, ep, str(row.get("pin") or ""))
    except Exception as exc:  # noqa: BLE001
        return {"phase": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def episode_key(ep: str) -> tuple[int, str]:
    m = re.search(r"(\d+)", ep)
    return (int(m.group(1)) if m else 0, ep)


def current_episode() -> str | None:
    runtime = roots()[1]
    try:
        ep = (runtime / "series" / "CURRENT_EPISODE").read_text(encoding="utf-8").strip()
        if ep:
            return ep
    except FileNotFoundError:
        pass
    eps = [p.parent.name for p in (runtime / "claude_code").glob("*/session.json")]
    return max(eps, key=episode_key) if eps else None


def ensure_poster(ep: str, brief: dict[str, Any]) -> dict[str, Any] | None:
    """The series poster cover (tools/series_poster.py) right before an episode goes to X2C: key art once per
    series (one paid gpt-image-2 image, only with generation.paid_requests_enabled + HopsAPI), the title set
    locally.  Never blocks the publish: without a cover the publisher falls back to its frame grab."""
    engine, runtime = roots()
    try:
        if str(engine / "tools") not in sys.path:
            sys.path.insert(0, str(engine / "tools"))
        import series_poster  # noqa: PLC0415
        result = series_poster.ensure_series_cover(engine, runtime, ep, brief)
    except Exception as exc:  # noqa: BLE001
        result = {"status": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    art = (result.get("art") or {}).get("status") if isinstance(result.get("art"), dict) else None
    if art in ("ART_GENERATED", "ART_ADOPTED") or result.get("status") == "RENDERED":
        note(f"系列海报封面 {ep}：{result.get('status')}（{art or '缓存'}，{result.get('placement') or ''}）")
    elif art in ("ART_RESPONSE_LOST", "ART_FAILED") or result.get("status") == "ERROR":
        note(f"系列海报封面 {ep} 未生成（{art or result.get('error')}），本集用成片取帧作封面")
    return result


def release_hold(ep: str) -> str:
    """'RELEASE_HELD:<classes>' when the engine held the episode's X2C release (final_fix_round.json
    ``release_hold``, owner 2026-11-23: a short runtime or unresolved burned text), else ''.  Never raises."""
    engine, _ = roots()
    try:
        work = Path(os.environ.get("NALU_WORK_ROOT") or (engine / "workflow" / "nalu"))
        hold = (read_json(work / ep / "assembly" / "final_qa" / "final_fix_round.json") or {}).get("release_hold")
        return str(hold.get("hold") or "") if isinstance(hold, dict) and hold.get("status") == "RELEASE_HELD" else ""
    except Exception:  # noqa: BLE001
        return ""


def publish_next() -> dict[str, Any] | None:
    """Send the earliest finished-but-unsent episode (one per tick, in episode order).

    The file sent is publish_x2creel.default_video: <EP>_final_9x16_AD.mp4 (S7 tail-ad version) when
    present, else <EP>_final_9x16.mp4; the result carries published_video / published_variant."""
    _, runtime = roots()
    sys.path.insert(0, str(HERE))
    import roan_job  # noqa: E402
    if roan_job.load_job(runtime):  # a ROAN order (phase 2, 2026-11-30): X2C off, the cut goes to ROAN (deliver_tick);
        return None                 # also once the job is STOPPED -- its episodes are the customer's, never X2C's
    import publish_x2creel as px  # noqa: E402
    import publish_x2c_matrix as mx  # noqa: E402
    matrix = mx.matrix_mode()  # X2C 设备矩阵 API: clean final, series_key + episode_number from the brief
    sent = mx.sent_episodes() if matrix else (px.load_state().get("episodes") or {})
    ready = []
    for sess in (runtime / "claude_code").glob("*/session.json"):
        ep = sess.parent.name
        s = read_json(sess)
        st = (parse_log(Path(s.get("log") or "")).get("nalu_status") or {}).get("state")
        mp4 = runtime / "deliverables" / ep / f"{ep}_final_9x16.mp4"
        if st == "FINAL_CUT_READY" and mp4.is_file() and ep not in sent and not alive(s.get("pid")):
            if release_hold(ep):  # held (redo candidate): never sent, never retried, the line goes on
                continue
            ready.append(ep)
    if not ready:
        return None
    ep = min(ready, key=episode_key)
    brief = read_json(runtime / "briefs" / f"{ep}_PRODUCTION_BRIEF.json")
    poster = ensure_poster(ep, brief)
    args = argparse.Namespace(episode=ep, title=str(brief.get("title") or ""),
                              description=str(brief.get("synopsis") or ""), category=str(brief.get("genre") or ""),
                              lang=str(brief.get("genre_lang") or brief.get("dialogue_language") or "zh"), video="", cover="")
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            out = mx.cmd_publish(args) if matrix else px.cmd_publish(args)
    except SystemExit as exc:  # the publisher reports API failures as SystemExit(<json>)
        try:
            out = json.loads(str(exc.code))
        except ValueError:
            out = {"status": "ERROR", "detail": str(exc.code)[:300]}
    out.setdefault("episode", ep)
    if poster is not None:
        out.setdefault("series_poster", {k: poster.get(k) for k in ("status", "placement") if poster.get(k)}
                       | ({"art": poster["art"].get("status")} if isinstance(poster.get("art"), dict) else {}))
    st = out.get("status")
    if st == "PUBLISHED":
        variant = "含尾贴广告版" if out.get("published_variant") == "AD" else "正片版（无广告版）"
        note(f"X2C 发行 {ep}：第 {out.get('episode_number')} 集（{out.get('x2c_status')}），{variant} "
             f"{Path(str(out.get('published_video') or '')).name}")
        cc = out.get("creative_context") if isinstance(out.get("creative_context"), dict) else {}
        if cc.get("status") in ("FAILED", "PARTIAL", "ERROR"):  # X2C 广告创意上下文: never blocks; retried next episode
            note(f"X2C 广告创意上下文 {ep} 未全部提交（{cc.get('status')}，下集发行后重试）："
                 f"{json.dumps(cc.get('failed') or cc.get('error'), ensure_ascii=False)[:200]}")
    elif st == "DEFERRED_PENDING_REVIEW":
        nums = [str(v.get("episode_number")) for v in out.get("pending_videos") or [] if isinstance(v, dict)]
        note(f"X2C 发行暂缓 {ep}：等待第 {','.join(nums) or '?'} 集过审，避免追加时重复发号顶掉它")
    elif st == "EPISODE_NUMBER_COLLISION":
        note(f"【需要处理】X2C {ep} 拿到第 {out.get('episode_number')} 集，与 {out.get('collides_with')} 撞号（见 SKILL.md §6）")
    elif out.get("reason") == "FIRST_PUBLISH_NEEDS_TITLE_DESCRIPTION_CATEGORY":
        note(f"【需要处理】X2C {ep} 未发行（open-api）：简报缺 title / synopsis / genre，"
             f"按 publish_x2creel.py categories --lang <剧集语言> 选显示名写进简报 genre 与 genre_lang 后再发（见 SKILL.md §6）")
    elif str(out.get("reason") or "").startswith("CATEGORY_NOT_IN_X2C_LIST"):
        note(f"【需要处理】X2C {ep} 未发行：简报 genre「{brief.get('genre')}」不在 X2C 该语言的分类列表里，"
             f"按 publish_x2creel.py categories --lang <剧集语言> 的显示名改简报后再发（见 SKILL.md §6）")
    elif str(out.get("reason") or "").startswith("CATEGORY_LANGUAGE_MISMATCH"):
        note(f"【需要处理】X2C {ep} 未发行：分类「{brief.get('genre')}」的语言与剧集语言不符，"
             f"从 categories --lang <剧集语言> 里重选（见 SKILL.md §6）")
    else:
        note(f"X2C 发行 {ep} 失败：{json.dumps(out, ensure_ascii=False)[:300]}（下次心跳重试）")
    return out


def engine_modification() -> dict[str, Any] | None:
    """Tracked engine files changed on this host (the executor must never patch the engine).

    The full diff is kept in ``$NALU_RUNTIME_ROOT/engine_patches/<sha12>.patch`` so it survives the
    ``git stash`` setup_host.sh does at the next engine switch and can be reported upstream.  Returns
    {files, patch, sha} or None when the checkout is clean."""
    engine, runtime = roots()
    try:
        files = subprocess.run(["git", "-C", str(engine), "diff", "--name-only", "HEAD"],
                               capture_output=True, text=True, timeout=60).stdout.split()
        if not files:
            return None
        diff = subprocess.run(["git", "-C", str(engine), "diff", "HEAD"], capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    import hashlib
    sha = hashlib.sha256(diff).hexdigest()[:12]
    out = runtime / "engine_patches" / f"{sha}.patch"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(diff)
    return {"files": files, "patch": str(out), "sha": sha}


# ------------------------------------------------------------------ owner's standing terms, applied by the tick
# Line owner 2026-11-28「这么慢？」: device …1205 E17 (restart on 68e0e22) passed S1/S2 at ~10:05Z, Codex stopped at
# OWNER_DECISION_REQUIRED before the paid S3 with no question, and nothing moved until the 6-hourly agent heartbeat
# at 16:02Z resumed it 「已按线主默认条款授权」.  That decision is not the agent's: the default terms (AGENTS.md §4,
# contract §3/§5: providing the key authorises every episode's paid production; quality and S8 never wait for the
# owner) already made it.  The system tick now resumes such a stop itself, once per stage, and writes the receipt
# (runtime/series/DEFAULT_TERMS_RESUMES.json + a STATUS.md line).  The contract's real stops stay with the agent:
# key missing / invalid, balance, budget still short after the one automatic top-up, a new paid category, source
# acquisition, owner_review_required, or the same stage stopping again after the default-terms resume.
DEFAULT_TERMS_STAGES = ("S3", "S4", "S5", "S6", "S7", "S8")
GENUINE_OWNER_STOP_RE = re.compile(
    r"(api[ _-]?key|key|密钥)[^。；;\n]{0,24}(缺|没有|未配置|无效|失效|过期|错误|被拒|missing|invalid|expired|rejected|\b40[13]\b)"
    r"|(缺|没有|未配置|missing|no |请[^。；;\n]{0,8}(发|提供|配置|更换)|send|provide)[^。；;\n]{0,12}(api[ _-]?key|key|密钥)"
    r"|余额|balance|insufficient|积分不足|额度不足|充值|recharge|\b402\b"
    r"|追加[^。；;\n]{0,40}(仍|还|依然)[^。；;\n]{0,8}(不够|不足|超)|仍不够|HARD_STOP"
    r"|budget[^.;\n]{0,40}(exceed|exhaust|insufficient|still)"
    r"|新付费类别|订单范围外|new paid categor|out of (order )?scope"
    r"|SOURCE_|线主原话|暂停|停止花费|owner_review_required|AWAITING_LINE_OWNER_APPROVAL",
    re.I)
DEFAULT_TERMS_MESSAGE = (
    "系统心跳按线主默认条款处理本次停点（AGENTS.md §4、合同 §1/§3/§5：用户提供 Giggle API key 即授权本项目每一集的付费生产；"
    "预算按本集上限、超支自动追加一次；质量问题默认接受；S8 由引擎按默认条款批准）——这不是需要线主回答的问题，不要再等线主。"
    "本集还没有付费订单时，按合同 §3 第 2–3 步用简报 authorization / budget_cap 记订单（`--recorded-by codex`）并同步 "
    "qingshan.json 与 .env 的授权坐标，然后从 {stage} 继续生产。只有合同明确写了「停下」的情况（key 缺失/失效、余额不足、"
    "追加一次后预算仍不够、订单范围外的新付费类别）才再报 OWNER_DECISION_REQUIRED，并在 question 里写清是哪一种。")


def _first_open_stage(pipeline: dict[str, Any]) -> str:
    return next((sid for sid in ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")
                 if (pipeline.get(sid) or {}).get("status") not in ("PASS", "SKIPPED_ALREADY_PASS")), "")


def giggle_key_present() -> bool:
    """GIGGLE_API_KEY= non-empty in the engine .env (presence only; the value is never read out)."""
    try:
        text = (roots()[0] / ".env").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return re.search(r"^(export\s+)?GIGGLE_API_KEY=['\"]?[^'\"\s]+", text, re.M) is not None


def _episode_budget_exhausted(episode: str) -> bool:
    ledger = read_json(roots()[1] / "runtime" / "budget" / "ledger.json")
    rows = [r for r in ledger.get("entries") or [] if isinstance(r, dict) and r.get("episode") == episode]
    if not rows:
        return False
    spent, cap = rows[-1].get("recorded_total_credits"), rows[-1].get("cap_credits")
    return isinstance(spent, (int, float)) and isinstance(cap, (int, float)) and cap > 0 and spent >= cap


def _owner_review_required() -> bool:
    project = read_json(roots()[1] / "qingshan.json").get("project") or {}
    return project.get("owner_review_required") is True


def default_terms_resume_due(episode: str, session: dict[str, Any], ns: dict[str, Any]) -> tuple[str, str]:
    """(stage, '') when this OWNER_DECISION_REQUIRED is one the owner's default terms already answer, else
    ('', why it stays with the agent)."""
    stage = _first_open_stage(pipeline_status(episode))
    text = " ".join(str(ns.get(k) or "") for k in ("question", "note", "stage", "reason"))
    if stage not in DEFAULT_TERMS_STAGES:
        return "", f"STAGE_{stage or 'NONE'}"   # S1/S2 stops (source, script) are the agent's / owner's
    if GENUINE_OWNER_STOP_RE.search(text):
        return "", "CONTRACT_STOP"
    if not giggle_key_present():
        return "", "NO_GIGGLE_KEY"
    if _episode_budget_exhausted(episode):
        return "", "BUDGET_AT_CAP"
    if stage == "S8" and _owner_review_required():
        return "", "OWNER_REVIEW_REQUIRED"
    if stage in (session.get("default_terms_resumed") or []):
        return "", "ALREADY_RESUMED_ONCE"   # stopped again at the same stage: a person looks at it
    return stage, ""


def record_default_terms_resume(episode: str, stage: str, ns: dict[str, Any], out: dict[str, Any]) -> None:
    path = roots()[1] / "series" / "DEFAULT_TERMS_RESUMES.json"
    data = read_json(path)
    rows = data.get("resumes") if isinstance(data.get("resumes"), list) else []
    rows.append({"episode": episode, "stage": stage, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "state": "OWNER_DECISION_REQUIRED", "question": str(ns.get("question") or "")[:300],
                 "note": str(ns.get("note") or "")[:300], "resume": out.get("status"),
                 "basis": "AGENTS.md §4 / CLAUDE_CODE_PRODUCTION.md §3,§5 默认条款（用户提供 Giggle key 即授权每集付费生产）",
                 "by": "codex_production.tick"})
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"schema": "nalu.default_terms_resumes.v1", "resumes": rows[-200:]})
    note(f"{episode} {stage} 前停在 OWNER_DECISION_REQUIRED（{str(ns.get('question') or ns.get('note') or '无问题')[:80]}），"
         f"系统心跳按线主默认条款授权并 resume（{out.get('status')}），不等代理心跳")


def blocked_recheck(episode: str, session: dict[str, Any], notify_key: str) -> dict[str, Any] | None:
    """Hourly, model-free update check for a BLOCKED episode: self_update -> setup on the disk pin -> resume when the
    engine moved (fleet_sync.scripted_update, the same steps the agent's BLOCKED_RECHECK_UPDATE duty did by hand;
    …1324 E02 2026-11-07: a fix only lands when someone checks).  None when not due."""
    d = run_dir(episode)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rec = session.get("blocked_recheck") or {}
    if rec.get("key") != notify_key:
        session["blocked_recheck"] = {"key": notify_key, "at": now}
        write_json(d / "session.json", session)
        return None
    if _hours_since(rec.get("at")) < BLOCKED_RECHECK_HOURS:
        return None
    session["blocked_recheck"] = {"key": notify_key, "at": now}
    write_json(d / "session.json", session)
    try:
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        import fleet_sync  # noqa: PLC0415
        ok, result, _ = fleet_sync.scripted_update(sys.modules[__name__], "")
    except Exception as exc:  # noqa: BLE001 -- a failed check is retried next hour
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    return {"ok": ok, **{k: result.get(k) for k in ("pin", "before", "after", "resumed", "setup_status", "error")
                         if result.get(k) is not None}}


# 0.9, not 1.0: the heartbeat fires every 15 min, so a strict hour slipped a whole extra cycle when the previous hand-off
# was a few seconds late (field device …1324, 2026-11-08: a fix took ~2 h to land)
BLOCKED_RECHECK_HOURS = 0.9
#: idle states handed back to the agent every BLOCKED_RECHECK_HOURS (state -> reason the agent receives)
#: BLOCKED is no longer handed back: the tick does the update check itself (blocked_recheck, 2026-11-28)
RECHECK_STATES = {"FINAL_REVIEW_REQUIRED": "FINAL_REVIEW_REQUIRED"}


def _hours_since(stamp: Any) -> float:
    try:
        then = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return float("inf")
    return (datetime.now(timezone.utc) - then).total_seconds() / 3600


PACING_REVISE_MESSAGE = ("S1 的 SCRIPT_PACING_REVISE 不是阻塞，是给你的免费改稿要求（SHORT_DRAMA_PACING_V1，合同 §2.0 第 5 条）："
                         "读 runtime/pipeline_state/<EP>.json 的 stages.S1.details.script_pacing（failures 与 fixes），"
                         "改本集叙事正典和四层剧本（压缩/合并/删场、加转折、把说明台词改成动作与反应、结尾停在悬念上），"
                         "然后重跑 S1→S3；最多两轮，之后引擎自动放行。不要问线主，不要报 BLOCKED。")


INTEGRITY_REVISE_MESSAGE = ("S1 的 SCRIPT_INTEGRITY_REVISE 是剧本结构完整性问题（不是口味，不会被自动放行）："
                            "读 runtime/pipeline_state/<EP>.json 的 stages.S1.blockers 与 details（script_length / "
                            "character_entity_contract / script_structure_contract_gate / direction_policy_gate / "
                            "script_pacing.integrity_failures 及 fixes），按 WRITER_CONTRACT.md 改本集叙事正典和四层剧本"
                            "（补足时长、两人互动的动作把双方都写进 cast、未定义的角色 id、每场自己的地点/环境声/轴线、"
                            "多人场至少两个双人或群像镜头），然后重跑 S1→S3。免费，不问线主；同一份剧本重跑不算一轮，"
                            "4 轮仍不完整时引擎记录 SCRIPT_INTEGRITY_ADMITTED_AFTER_EXHAUSTION 后自动放行；"
                            "某一轮和上一轮规则码相同、失败数没降时引擎记录 SCRIPT_INTEGRITY_ADMITTED_NO_PROGRESS 直接放行"
                            "（不再改稿），不要报 BLOCKED。")


def _s1_blockers(episode: str) -> list[Any]:
    try:
        state = read_json(roots()[1] / "runtime" / "pipeline_state" / f"{episode}.json")
        return ((state.get("stages") or {}).get("S1") or {}).get("blockers") or []
    except Exception:  # noqa: BLE001
        return []


def pacing_revision_pending(episode: str, session: dict[str, Any]) -> str:
    """The pacing revision round ('round=1/2') S1 is waiting on that the session was not yet resumed for, or ''."""
    blockers = _s1_blockers(episode)
    rnd = next((str(b).split("SCRIPT_PACING_REVISE:", 1)[1] for b in blockers
                if str(b).startswith("SCRIPT_PACING_REVISE:round=")), "")
    return rnd if rnd and rnd not in (session.get("pacing_revise_resumed") or []) else ""


def integrity_revision_pending(episode: str, session: dict[str, Any]) -> str:
    """The S1 integrity round ('round=1/4') the session was not yet resumed for, or ''.  The engine caps the loop
    (nalu_pipeline.S1_INTEGRITY_MAX_ROUNDS) and then admits the script (SCRIPT_INTEGRITY_ADMITTED_AFTER_EXHAUSTION,
    no round marker left), and
    each round label is resumed once -- an unrevised script never resumes twice, so this cannot repeat forever."""
    blockers = _s1_blockers(episode)
    rnd = next((str(b).split("SCRIPT_INTEGRITY_REVISE:", 1)[1] for b in blockers
                if str(b).startswith("SCRIPT_INTEGRITY_REVISE:round=")), "")
    return rnd if rnd and rnd not in (session.get("integrity_revise_resumed") or []) else ""


NO_PROGRESS_DIAGNOSE_MESSAGE = (
    "S1 完整性改稿没有进展（S1_INTEGRITY_NO_PROGRESS_V1）：第 {rounds} 轮的规则码集合相同（{rules}）、失败数没降"
    "（{counts}）。引擎已放行剧本并记录 SCRIPT_INTEGRITY_ADMITTED_NO_PROGRESS，不再买写手改稿轮。"
    "这是一次免费的诊断唤醒，不是停线、不是 BLOCKED：只读排查写手为什么改不动——多半是门禁误判或引擎缺陷。"
    "对照 {ledger}、runtime/pipeline_state/<EP>.json 的 stages.S1（blockers / details）和对应门禁的报告，"
    "把结论、复现命令、文件与行号写进 {report}（像 CODE_BLOCKER 报告那样写给维护者）。"
    "不改引擎、不改剧本、不跑写手、不重跑任何阶段、不提交任何付费任务。写完就以和上一轮相同的 NALU_STATUS 结束本轮"
    "（state 仍是 {state}），心跳会照常接着处理。")


def no_progress_diagnosis_pending(episode: str, session: dict[str, Any]) -> dict[str, Any] | None:
    """The newest S1 integrity NO_PROGRESS event (nalu_pipeline.S1_INTEGRITY_NO_PROGRESS_REQUEST) that Codex was not
    yet woken to diagnose, or None.  Each event is woken for once."""
    try:
        req = read_json(roots()[1] / "runtime" / "pipeline_logs" / episode / "S1_INTEGRITY_NO_PROGRESS.json")
        done = set(session.get("no_progress_diagnosed") or [])
        events = [e for e in req.get("events") or [] if isinstance(e, dict) and e.get("key")]
        return next((e for e in reversed(events) if str(e["key"]) not in done), None)
    except Exception:  # noqa: BLE001 -- the diagnosis wake is best effort
        return None


def no_progress_message(episode: str, event: dict[str, Any], state: str) -> str:
    engine, runtime = roots()
    rounds = "、".join(str(r) for r in event.get("rounds") or [])
    counts = " → ".join(f"{c:g}" if isinstance(c, (int, float)) else str(c) for c in event.get("failure_counts") or [])
    report = (engine / "workflow" / "nalu" / episode / "preproduction" / "reports"
              / f"{episode}_S1_NO_PROGRESS_DIAGNOSIS_r{event.get('round')}.md")
    return NO_PROGRESS_DIAGNOSE_MESSAGE.format(
        rounds=rounds, rules=", ".join(str(r) for r in event.get("rule_codes") or [])[:300], counts=counts,
        ledger=runtime / "runtime" / "pipeline_logs" / episode / "S1_INTEGRITY_ROUNDS.json", report=report,
        state=state)


TRANSLATION_REQUEST_MESSAGE = ("S1 的 SCREENPLAY_EN_TRANSLATION_REQUIRED 是翻译请求，不是阻塞、也不算改稿轮次（writer_format SCREENPLAY_V1，"
                               "WP4 要求每个中文字段都有英文孪生字段）：先跑 `$P $T/llm_translate.py screenplay --episode <EP>`（引擎翻译，"
                               "合同 §0.1；退出码 0 就直接跳到重编译）；工具不可用时才打开 workflow/claude_writer_agent/scripts/<EP>_SCREENPLAY_EN_REQUEST.json，"
                               "把每一行的 zh 直译成一句英文（保留物件、哪只手、动词和谁对谁，不改写成情绪词），按 key 写进 "
                               "<EP>_SCREENPLAY_EN.json（{\"schema\": \"nalu.screenplay_en.v1\", \"rows\": {key: english}}，保留已有行）；"
                               "field=perf / arc 的行（写手的表演）照 instruction_by_field 翻成看得见的行为或意图，不引用、不指向台词里的字、声音或时间；"
                               "field=delivery 的行照 instruction_by_field 写成导演给演员的一句声音指令（情绪 + 音高/音量/语速/气息怎么走），"
                               "然后跑 lines/nalu/runtime/tools/screenplay_compile.py <EP> 直到退出码 0，再重跑 S1→S3。免费，不问线主，不报 BLOCKED。")


TRANSLATION_DONE_MESSAGE = ("S1 的 SCREENPLAY_EN_TRANSLATION_REQUIRED 已由引擎答完（lines/nalu/runtime/tools/llm_translate.py，"
                            "gpt-6-luna、不合格的批次由 gpt-6.1-sol 重答，写进 <EP>_SCREENPLAY_EN.json）：不要自己翻译、不要打开请求文件。"
                            "直接跑 lines/nalu/runtime/tools/screenplay_compile.py <EP> 到退出码 0（仍报缺英文就先跑 "
                            "`$P $T/llm_translate.py screenplay --episode <EP>`），再重跑 S1→S3。免费，不问线主，不报 BLOCKED。")
#: an unanswered English-twin request is resumed this many times, at least this far apart; then the tick writes
#: <EP>_SCREENPLAY_EN_FALLBACK.json and S1 fills the missing twins with compiler English (never stall the line)
TRANSLATION_MAX_RESUMES = 3
TRANSLATION_RESUME_SPACING_S = 30 * 60
TRANSLATION_FALLBACK_MESSAGE = ("英文孪生字段请求已经恢复你 3 次仍未回答。引擎改用编译器自带的英文兜底（标 fallback，S1 记录 "
                                "SCREENPLAY_EN_FALLBACK_USED）：现在直接重跑 S1→S3 即可；之后改剧本时仍要答新的翻译请求。")


def translation_request_key(episode: str) -> str:
    blockers = _s1_blockers(episode)
    return next((str(b).split(":", 2)[1] for b in blockers
                 if str(b).startswith("SCREENPLAY_EN_TRANSLATION_REQUIRED:")), "")


def translation_request_pending(episode: str, session: dict[str, Any], now: float | None = None) -> str:
    """The SCREENPLAY_V1 English-twin request key to act on now, or ''.  A key is resumed up to
    TRANSLATION_MAX_RESUMES times, each at least TRANSLATION_RESUME_SPACING_S after the last; one more step after that
    is the fallback (``translation_step``).  An answered or edited request changes the key or clears the blocker."""
    key = translation_request_key(episode)
    if not key:
        return ""
    stamps = [float(t) for t in (session.get("translation_resumes") or {}).get(key) or []]
    if key in (session.get("translation_fallback") or []):
        return ""
    now = time.time() if now is None else now
    if stamps and now - stamps[-1] < TRANSLATION_RESUME_SPACING_S:
        return ""
    return key


def translation_step(episode: str, session: dict[str, Any]) -> str:
    """``RESUME`` (ask the writer again) or ``FALLBACK`` (resumes exhausted: write the fallback marker the pipeline
    reads, then resume once to rerun S1) for the pending key."""
    key = translation_request_pending(episode, session)
    stamps = (session.get("translation_resumes") or {}).get(key) or []
    return "" if not key else ("FALLBACK" if len(stamps) >= TRANSLATION_MAX_RESUMES else "RESUME")


def write_translation_fallback(episode: str, key: str) -> Path:
    """``<scripts>/<EP>_SCREENPLAY_EN_FALLBACK.json`` -- the pipeline's S1 pre-step uses compiler English for this
    request key (nalu_pipeline.s1_screenplay_en_fallback)."""
    path = roots()[0] / "workflow" / "claude_writer_agent" / "scripts" / f"{episode}_SCREENPLAY_EN_FALLBACK.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"schema": "nalu.screenplay_en_fallback.v1", "episode": episode, "key": key,
                      "reason": f"TRANSLATION_REQUEST_UNANSWERED_AFTER_{TRANSLATION_MAX_RESUMES}_RESUMES",
                      "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return path


def tick(system: bool = False) -> dict[str, Any]:
    _, runtime = roots()
    did: list[str] = []
    res: dict[str, Any] = {"action": "NONE", "did": did}
    if not system:  # the agent heartbeat sees the full PATH: remember where codex / node live for the cron
        found = [str(Path(w).parent) for w in (shutil.which("codex"), shutil.which("node")) if w]
        if found:
            try:
                (Path.home() / ".nalu_tool_path").write_text(":".join(dict.fromkeys(found)) + "\n", encoding="utf-8")
            except OSError:
                pass
    task_path = runtime / "series" / "FLEET_AGENT_TASK.json"
    if not system and task_path.is_file():  # a maintainer instruction for the agent (fleet agent_task)
        task = read_json(task_path)
        if task.get("message") and not task.get("delivered"):
            task.update(delivered=True, delivered_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            write_json(task_path, task)
            res.update(action="AGENT", reason="FLEET_AGENT_TASK", fleet_agent_task=task["message"])
            return res
    if (runtime / "series" / "PAUSED").exists():
        res["reason"] = "PAUSED"
        return res
    sys.path.insert(0, str(HERE))
    restarted = finish_paused_restart()
    if restarted:
        did.append(f"engine_restart:{restarted.get('phase')}")
    import roan_job  # noqa: PLC0415  (ROAN order: upload a finished episode for the ROAN service)
    roan = roan_job.deliver_tick(sys.modules[__name__])
    if roan:
        did.append(f"roan_deliver:{roan.get('episode') or roan.get('error')}")
        res["roan_delivery"] = roan
    modified = engine_modification()
    if modified:
        seen = runtime / "engine_patches" / ".reported"
        reported = set(seen.read_text(encoding="utf-8").split()) if seen.is_file() else set()
        if modified["sha"] not in reported and system:  # the agent's to report: leave it, wake the heartbeat
            res.update(action="AGENT_PENDING", reason="ENGINE_MODIFIED_ON_HOST", hand_off=f"engine:{modified['sha']}")
        elif modified["sha"] not in reported:
            seen.write_text("\n".join(sorted(reported | {modified["sha"]})) + "\n", encoding="utf-8")
            note(f"【需要处理】引擎源码被改（{len(modified['files'])} 个文件），完整 diff 已存 {modified['patch']}；"
                 "不要在本机保留补丁，交给维护者修上游")
            res.update(action="AGENT", reason="ENGINE_MODIFIED_ON_HOST", engine_modification=modified)
    pub = publish_next()
    if pub:
        did.append(f"publish:{pub.get('episode')}:{pub.get('status')}")
        if pub.get("status") in ("BLOCKED", "EPISODE_NUMBER_COLLISION"):
            res.update(action="AGENT", reason=f"PUBLISH_{pub.get('status')}", publish=pub)
    ep = current_episode()
    res["episode"] = ep
    if not ep:
        res.setdefault("reason", "NO_EPISODE_STARTED")
        return res
    d = run_dir(ep)
    session = read_json(d / "session.json")
    if alive(session.get("pid")):
        res["state"] = "RUNNING"
        return res
    if session.get("engine") != "codex":  # an earlier Claude Code run, now idle: continue it with Codex
        out = start(ep, "本集此前由 Claude Code 生产、已中断；已完成的阶段流水线会自动跳过，从第一个未 PASS 的阶段继续。")
        did.append(f"start_codex:{out.get('status')}")
        if out.get("status") != "STARTED":
            res.update(action="AGENT", reason=f"START_FAILED:{out.get('reason')}")
        return res
    info = parse_log(Path(session.get("log") or ""))
    ns = info.get("nalu_status") or {}
    state = ns.get("state")
    if state != "FINAL_CUT_READY" and roan_job.received(runtime, ep):  # the customer has it: go on to the next episode
        res["state_from_codex"] = state
        state = "FINAL_CUT_READY"
    res["state"] = state
    res["nalu_status"] = ns or None
    notify_key = f"{session.get('log')}|{state}"
    if state is not None and (session.get("no_status_resumes") or session.get("rate_limit_resumes")):
        session["no_status_resumes"] = 0
        session["rate_limit_resumes"] = 0
        write_json(d / "session.json", session)
    if state is None:
        err = " ".join(str(x) for x in (info.get("last_error"), info.get("result")) if x)
        if RATE_LIMIT_RE.search(err) and not HARD_QUOTA_RE.search(err):
            n = int(session.get("rate_limit_resumes") or 0)
            if n < RATE_LIMIT_MAX_RESUMES:
                due = session.get("rate_limit_resume_after")
                if due is None:
                    session["rate_limit_resume_after"] = time.time() + rate_limit_backoff_s(n + 1)
                    write_json(d / "session.json", session)
                if time.time() < float(session["rate_limit_resume_after"]):
                    res["reason"] = f"PROVIDER_RATE_LIMIT_BACKOFF:{int(float(session['rate_limit_resume_after']) - time.time())}s"
                    return res
                out = resume(ep, "上一轮模型接口限流（429）退出，属临时限流。请从当前阶段继续，已完成/已绑定的任务只收割不重提。")
                session = read_json(d / "session.json")
                session["rate_limit_resumes"] = n + 1
                session.pop("rate_limit_resume_after", None)
                write_json(d / "session.json", session)
                did.append(f"resume_after_rate_limit:{out.get('status')}")
                return res
            reason = f"PROVIDER_ERROR:{err[:200]}"
        elif QUOTA_RE.search(err):
            reason = f"PROVIDER_ERROR:{err[:200]}"
        elif int(session.get("no_status_resumes") or 0) < MAX_NO_STATUS_RESUMES:
            out = resume(ep, "继续，并在最后输出 NALU_STATUS 行")
            session = read_json(d / "session.json")
            session["no_status_resumes"] = int(session.get("no_status_resumes") or 0) + 1
            write_json(d / "session.json", session)
            did.append(f"resume_no_status:{out.get('status')}")
            return res
        else:
            reason = f"NO_STATUS_AFTER_{MAX_NO_STATUS_RESUMES}_RESUMES"
    elif state in ("BLOCKED", "WAITING_REMOTE") and no_progress_diagnosis_pending(ep, session):
        # S1_INTEGRITY_NO_PROGRESS_V1 (焚骨宴 E12): the engine admitted a script the writer could not move instead of
        # buying another Opus round; Codex is woken once per event, free, to diagnose it (a report, never a stop).
        # Codex ends the turn with the same NALU_STATUS, so the next tick carries on exactly as before.
        event = no_progress_diagnosis_pending(ep, session) or {}
        out = resume(ep, no_progress_message(ep, event, str(state)))
        session = read_json(d / "session.json")
        session["no_progress_diagnosed"] = sorted(set(session.get("no_progress_diagnosed") or [])
                                                  | {str(event.get("key"))})
        write_json(d / "session.json", session)
        note(f"{ep} S1 完整性改稿无进展（第 {'、'.join(str(r) for r in event.get('rounds') or [])} 轮），已放行；"
             "免费唤醒 Codex 诊断")
        did.append(f"resume_no_progress_diagnosis:{event.get('key')}:{out.get('status')}")
        if out.get("status") == "STARTED":
            return res
        reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
    elif state == "BLOCKED" and pacing_revision_pending(ep, session):
        # SHORT_DRAMA_PACING_V1: a pacing revision request is the writer's own free work, never a maintainer fix;
        # a session that stopped on it is resumed once per revision round (the loop itself ends after
        # script_pacing_check.MAX_REVISIONS rounds, so this cannot repeat forever)
        rnd = pacing_revision_pending(ep, session)
        out = resume(ep, revise_message(PACING_REVISE_MESSAGE, ep))
        session = read_json(d / "session.json")
        session["pacing_revise_resumed"] = sorted(set(session.get("pacing_revise_resumed") or []) | {rnd})
        write_json(d / "session.json", session)
        did.append(f"resume_pacing_revision:{rnd}:{out.get('status')}")
        if out.get("status") == "STARTED":
            return res
        reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
    elif state == "BLOCKED" and translation_request_pending(ep, session):
        # SCREENPLAY_V1 English twins (WP2/WP4): the writer's own free work, resumed up to TRANSLATION_MAX_RESUMES
        # times >= 30 min apart; then the fallback marker lets S1 proceed on compiler English (never stall the line)
        key = translation_request_pending(ep, session)
        step = translation_step(ep, session)
        message = TRANSLATION_FALLBACK_MESSAGE if step == "FALLBACK" else TRANSLATION_REQUEST_MESSAGE
        if step == "FALLBACK":
            write_translation_fallback(ep, key)
        else:   # cost item 3 (owner 2026-12-02): the engine translates (gpt-6-luna, sol fallback), not the thread
            tr = run_translator(["screenplay", "--episode", ep])
            res["translation"] = {k: tr.get(k) for k in ("status", "answered", "requested", "credits", "exit_code")}
            if tr.get("status") in ("OK", "NOTHING_TO_DO"):
                message = TRANSLATION_DONE_MESSAGE
                note(f"{ep} 英文孪生由引擎翻译（llm_translate，{tr.get('answered')} 行，{tr.get('credits')} credits）")
        out = resume(ep, message)
        session = read_json(d / "session.json")
        if step == "FALLBACK":
            session["translation_fallback"] = sorted(set(session.get("translation_fallback") or []) | {key})
        else:
            resumes = dict(session.get("translation_resumes") or {})
            resumes[key] = list(resumes.get(key) or []) + [time.time()]
            session["translation_resumes"] = resumes
        write_json(d / "session.json", session)
        did.append(f"resume_translation_{step.lower()}:{key}:{out.get('status')}")
        if out.get("status") == "STARTED":
            return res
        reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
    elif state == "BLOCKED" and integrity_revision_pending(ep, session):
        # S1 integrity (E24 2026-11-23): a structurally broken script goes back to its writer, free; resumed once per
        # integrity round, the engine stops issuing rounds after S1_INTEGRITY_MAX_ROUNDS
        rnd = integrity_revision_pending(ep, session)
        out = resume(ep, revise_message(INTEGRITY_REVISE_MESSAGE, ep))
        session = read_json(d / "session.json")
        session["integrity_revise_resumed"] = sorted(set(session.get("integrity_revise_resumed") or []) | {rnd})
        write_json(d / "session.json", session)
        did.append(f"resume_integrity_revision:{rnd}:{out.get('status')}")
        if out.get("status") == "STARTED":
            return res
        reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
    elif state == "BLOCKED" and script_review_owed(ep):
        # E28 2026-11-25: the independent script review is launched by the engine, never waited for (see
        # launch_script_reviewer); the writer is resumed once per submission to respond
        step = script_review_step(ep, session)
        res["script_review"] = step
        if step["status"] in ("STARTED", "RUNNING"):
            did.append(f"script_reviewer:{step['status']}")
            return res
        if step["status"] == "RESUME_WRITER":
            report = (Path(os.environ.get("NALU_WORK_ROOT") or roots()[0] / "workflow" / "nalu") / ep
                      / "writer_capability" / f"{ep}_SCRIPT_REVIEW_REPORT.json")
            out = resume(ep, SCRIPT_REVIEW_RESPOND_MESSAGE.format(submitted=step["submitted"], report=report))
            session = read_json(d / "session.json")
            session["script_review_resumed"] = sorted(set(session.get("script_review_resumed") or [])
                                                      | {step["submitted_sha256"]})
            write_json(d / "session.json", session)
            did.append(f"resume_script_review_response:{out.get('status')}")
            if out.get("status") == "STARTED":
                return res
            reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
        else:
            reason = f"SCRIPT_REVIEW_REQUIRED:{step['status']}"  # reviewer exhausted / blocked: the agent takes over
    elif state == "WAITING_REMOTE":
        # remote work (S6 rendering, H3 queue, zero-cost provider outage) is followed here for free; Codex is woken
        # only when the stage needs judgement (paid_run_status.tick_decision; device …1144 E08/E09 cost study)
        if opus_writer_running(ep):  # the Opus screenplay writer is still working (a detached worker): stay quiet
            res["reason"] = "REMOTE_WAIT_OPUS_WRITER"
            return res
        bg = background_job_step(ep, session)   # a long command the producer handed to bg_job.py (CODEX_IDLE_WAIT_V1)
        sub = review_subthread_step(ep, session) if bg is None else None
        if bg is not None:
            res["background_job"] = {k: v for k, v in bg.items() if k != "message"}
            if bg["action"] == "RUNNING":
                res["reason"] = "REMOTE_WAIT_BACKGROUND_JOB"
                return res
            note_no_record_streak(ep, False)
            out = resume(ep, bg["message"])
            did.append(f"resume_after_background_job:{bg.get('exit_code')}:{out.get('status')}")
            if out.get("status") == "STARTED":
                return res
            reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
        elif sub is not None:   # the producer handed this stop's image reviews to a sub-thread (review_subthread.py)
            res["review_subthread"] = {k: v for k, v in sub.items() if k != "message"}
            if sub["action"] == "RUNNING":
                res["reason"] = "REMOTE_WAIT_REVIEW_SUBTHREAD"
                return res
            if sub["action"] == "RERUN_STARTED":
                did.append(f"review_subthread_rerun:{sub['from']}..{sub['until']}")
                res["reason"] = "REMOTE_WAIT_RERUN_STARTED"
                return res
            out = resume(ep, sub["message"])
            did.append(f"resume_after_review_subthread:{out.get('status')}")
            if out.get("status") == "STARTED":
                return res
            reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
        else:
            wait = remote_wait_step(ep, session)
            res["remote_wait"] = {k: v for k, v in wait.items() if k != "record"}
            if wait["action"] in REMOTE_WAIT_QUIET:
                res["reason"] = f"REMOTE_WAIT_{wait['action']}"
                if wait["action"] == "RERUN_STARTED":
                    did.append(f"paid_rerun:{wait.get('from')}..{wait.get('until')}:{wait.get('reruns')}")
                return res
            if wait["action"] == "RESUME" and wait.get("record"):
                # a stop whose answer the contract fixes (§5 default order, a translation): the tick does it
                mech = mechanical_step(ep, read_json(d / "session.json"), wait)
                if mech is not None:
                    res["mechanical"] = mech
                    did.append(f"mechanical:{mech['kind']}:{mech['from']}..{mech['until']}")
                    res["reason"] = "REMOTE_WAIT_MECHANICAL_RERUN"
                    return res
                hand = review_handoff_step(ep, read_json(d / "session.json"), wait)
                if hand is not None and hand["action"] != "RESUME":
                    res["review_handoff"] = hand
                    did.append(f"review_handoff:{hand['action']}")
                    res["reason"] = f"REMOTE_WAIT_{hand['action']}"
                    return res
                if hand is not None:   # the final reviewer submitted: the producer continues S7
                    wait = {**wait, "message": hand["message"]}
            elif wait["action"] == "NO_RECORD":
                # an S7 stop of a run the producer started directly (no paid-run record): its §5 answer, if fixed
                mech = (direct_run_mechanical_step(ep, read_json(d / "session.json"))
                        or stale_record_mechanical_step(ep, read_json(d / "session.json")))
                if mech is not None:
                    res["mechanical"] = mech
                    did.append(f"mechanical:{mech['kind']}:{mech['from']}..{mech['until']}")
                    res["reason"] = "REMOTE_WAIT_MECHANICAL_RERUN"
                    return res
            if wait["action"] == "NO_RECORD":
                due = no_record_backoff_due(ep)
                if due > 0:
                    res["reason"] = f"REMOTE_WAIT_NO_RECORD_BACKOFF:{int(due)}s"
                    return res
            note_no_record_streak(ep, wait["action"] == "NO_RECORD")
            relay = relay_model() if not wait.get("message") and pure_relay(ep, wait) else None
            message = wait.get("message") or ("继续" if wait["action"] == "NO_RECORD" else wake_message(ep, wait))
            out = resume(ep, message, model=relay) if relay else resume(ep, message)
            if relay:
                log_heartbeat_handled(ep, "RELAY_ON_CHEAP_MODEL", model=relay, reason=(wait.get("record") or {}).get("reason"))
            did.append(f"resume_waiting_remote:{wait['action']}:{out.get('status')}")
            if out.get("status") == "STARTED":
                return res
            # the resume itself failed (e.g. CODEX_NOT_INSTALLED under the cron): surface it instead of silently
            # retrying every 3 min (…1101 sat at WAITING_REMOTE for hours)
            reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
    elif state == "OWNER_DECISION_REQUIRED" and default_terms_resume_due(ep, session, ns)[0]:
        stage = default_terms_resume_due(ep, session, ns)[0]
        out = resume(ep, DEFAULT_TERMS_MESSAGE.format(stage=stage))
        session = read_json(d / "session.json")
        session["default_terms_resumed"] = sorted(set(session.get("default_terms_resumed") or []) | {stage})
        write_json(d / "session.json", session)
        record_default_terms_resume(ep, stage, ns, out)
        did.append(f"resume_default_terms:{stage}:{out.get('status')}")
        if out.get("status") == "STARTED":
            res["reason"] = f"DEFAULT_TERMS_RESUMED:{stage}"
            return res
        reason = f"RESUME_FAILED:{out.get('reason') or out.get('status')}"
    elif state == "FINAL_REVIEW_REQUIRED":
        step = final_review_step(ep)
        res["final_review"] = step
        if step["status"] in ("STARTED", "RUNNING"):
            did.append(f"final_reviewer:{step['status']}")
            return res
        if step["status"] == "RESUME_PRODUCER":
            out = resume(ep, FINAL_REVIEW_RESUME_MESSAGE)
            did.append(f"resume_after_final_review:{out.get('status')}")
            return res
        reason = f"FINAL_REVIEW_REQUIRED:{step['status']}"  # reviewer exhausted / blocked: the agent takes over
    elif state == "FINAL_CUT_READY" or state == "SERIES_DONE":
        if state == "SERIES_DONE" or (runtime / "series" / "SERIES_DONE").exists():
            res["reason"] = "SERIES_DONE"
            return res
        import roan_job  # noqa: PLC0415
        gate = roan_job.next_episode_gate(runtime, ep)
        if gate:  # ROAN order: the service releases one episode per UTC day; the job ends at its episode count
            res["reason"] = gate
            return res
        last = session.get("next_episode_attempt_at")
        if last and _hours_since(last) < 1:
            res["reason"] = "NEXT_EPISODE_RETRY_WAIT"
            return res
        session["next_episode_attempt_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_json(d / "session.json", session)
        out = start_next_episode(ep)
        res["next_episode"] = out
        did.append(f"next_episode:{out.get('episode')}:{out.get('status')}")
        if out.get("status") == "STARTED":
            res["reason"] = "NEXT_EPISODE_STARTED"
            return res
        if out.get("status") == "NOT_STARTED" and out.get("reason") in ("SERIES_DONE", "PAUSED"):
            res["reason"] = out["reason"]  # a stop marker written during the update: nothing to hand over
            return res
        reason = f"NEXT_EPISODE_{out.get('reason') or out.get('status')}"  # the agent takes over once
    else:
        reason = state
    if state == "BLOCKED" and reason == "BLOCKED":
        check = blocked_recheck(ep, session, notify_key)
        if check is not None:
            res["blocked_recheck"] = check
            did.append(f"blocked_recheck:{check.get('resumed') or ('no_engine_change' if check.get('ok') else 'failed')}")
            if check.get("resumed") == "STARTED":
                res["reason"] = "BLOCKED_RECHECK_RESUMED"
                return res
        session = read_json(d / "session.json")
    if session.get("tick_notified") == notify_key:  # already handed to the agent once; wait
        # BLOCKED waits on a maintainer fix that arrives as a new agent version.  An idle heartbeat never runs
        # self_update, so a blocked machine would never pick the fix up (field device …1324 E02, 2026-11-07):
        # hand BLOCKED back once an hour; the agent checks for an update and resumes when the engine changed.
        # FINAL_REVIEW_REQUIRED the same way: the review is the agent's job and a missed hand-off left E02 idle for
        # hours (field device …1324, 2026-11-07).
        if not (state in RECHECK_STATES and _hours_since(session.get("tick_notified_at")) >= BLOCKED_RECHECK_HOURS):
            res["reason"] = f"WAITING_ON_AGENT_OR_OWNER:{reason}"
            return res
        reason = RECHECK_STATES[state]
    if system:  # the system cron never consumes a hand-off meant for the agent heartbeat; main() wakes it
        res.update(action="AGENT_PENDING", reason=reason, hand_off=notify_key)
        return res
    session["tick_notified"] = notify_key
    session["tick_notified_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json(d / "session.json", session)
    res.update(action="AGENT", reason=reason)
    return res


def report() -> dict[str, Any]:
    _, runtime = roots()
    ep = current_episode()
    out: dict[str, Any] = {"episode": ep}
    if ep:
        st = status(ep)
        out.update(run=st["status"], nalu_status=st["codex"].get("nalu_status"),
                   tokens=st["codex"].get("usage"), pipeline={k: v["status"] for k, v in st["pipeline"].items()})
    spent: dict[str, Any] = {}
    for row in read_json(runtime / "runtime" / "budget" / "ledger.json").get("entries") or []:
        if row.get("episode"):
            spent[row["episode"]] = row.get("recorded_total_credits")
    out["local_spent_credits"] = spent
    sys.path.insert(0, str(HERE))
    try:
        import deployment_mode as dm  # noqa: PLC0415
        out["deployment_mode"] = dm.mode(runtime)
    except Exception:  # noqa: BLE001
        out["deployment_mode"] = "fleet"
    import publish_x2creel as px  # noqa: E402
    import publish_x2c_matrix as mx  # noqa: E402
    if mx.matrix_mode():
        out["x2c_local"] = {e: {"number": r.get("episode_number"), "status": (r.get("receipt") or {}).get("review_status")}
                            for e, r in mx.sent_episodes().items()}
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                st = mx.cmd_status(argparse.Namespace(series=None))
            out["x2c_remote"] = {"routing": st.get("routing_status"), "blocked": st.get("blocked_reason"),
                                 "episodes": [(e.get("episode_number"), e.get("review_status"),
                                               (e.get("matrix_jobs") or {}).get("status")) for e in st.get("episodes") or []]}
        except SystemExit as exc:
            out["x2c_remote"] = {"error": str(exc.code)[:200]}
        x2c: dict[str, Any] = {}
    else:
        x2c = px.load_state()
        out["x2c_local"] = {e: {"number": r.get("episode_number"), "status": r.get("status")}
                        for e, r in (x2c.get("episodes") or {}).items()}
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            if x2c.get("project_id"):
                q = px.call("distribution/query", project_id=x2c["project_id"])
                out["x2c_remote"] = {"episodes": [(e.get("episode_number"), e.get("status")) for e in q.get("episodes") or []],
                                     "pending": [(e.get("episode_number"), e.get("status")) for e in q.get("pending_videos") or []
                                                 if isinstance(e, dict)]}
    except SystemExit as exc:
        out["x2c_remote"] = {"error": str(exc.code)[:200]}
    try:
        lines = (runtime / "series" / "STATUS.md").read_text(encoding="utf-8").splitlines()
        out["status_md_tail"] = [x for x in lines if x.strip()][-5:]
    except FileNotFoundError:
        out["status_md_tail"] = []
    return out


#: system-tick results that are handed to the agent and recur every tick until it acts (START_FAILED, PUBLISH_*)
KICK_AGENT_REASONS = re.compile(r"^(START_FAILED|PUBLISH_|NEXT_EPISODE_)")


def heartbeat_kick_for(res: dict[str, Any]) -> dict[str, Any] | None:
    """Wake the agent heartbeat now when the system tick left it something (rate-limited, heartbeat_kick.py):
    an AGENT_PENDING hand-off, an undelivered fleet agent_task, or a recurring system AGENT result."""
    runtime = roots()[1]
    task_path = runtime / "series" / "FLEET_AGENT_TASK.json"
    key = reason = ""
    task = read_json(task_path) if task_path.is_file() else {}
    if task.get("message") and not task.get("delivered"):
        sys.path.insert(0, str(HERE))
        import fleet_sync  # noqa: PLC0415
        key, reason = fleet_sync.agent_task_kick_key(task_path), "FLEET_AGENT_TASK"
    elif res.get("action") == "AGENT_PENDING":
        key, reason = f"{res.get('episode')}|{res.get('hand_off') or res.get('reason')}", str(res.get("reason") or "")
    elif res.get("action") == "AGENT" and KICK_AGENT_REASONS.match(str(res.get("reason") or "")):
        key, reason = f"{res.get('episode')}|{res.get('reason')}", str(res.get("reason"))
    if not key:
        return None
    try:
        sys.path.insert(0, str(HERE))
        import heartbeat_kick  # noqa: PLC0415
        return heartbeat_kick.request(key, reason, lock=runtime / "claude_code" / ".tick.lock")
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": type(exc).__name__}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("--episode", required=True); s.add_argument("--brief", default="")
    r = sub.add_parser("resume"); r.add_argument("--episode", required=True); r.add_argument("--message", required=True)
    t = sub.add_parser("status"); t.add_argument("--episode", required=True)
    k = sub.add_parser("tick")
    k.add_argument("--system", action="store_true",
                   help="run by the system cron (setup_host.sh): advance production, fleet report/commands; "
                        "AGENT hand-offs are left for the agent heartbeat")
    sub.add_parser("report")
    x = sub.add_parser("_run")
    for k in ("--episode", "--log", "--last", "--argv"):
        x.add_argument(k, required=True)
    a = ap.parse_args()

    if a.cmd == "_run":
        return runner(a.episode, a.log, a.last, a.argv)
    if a.cmd == "tick":
        # one tick at a time: the system cron (every 3 min) and the agent heartbeat share this lock
        import fcntl  # noqa: PLC0415
        lock_dir = roots()[1] / "claude_code"
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock = open(lock_dir / ".tick.lock", "w")  # noqa: SIM115
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("NALU_TICK: " + json.dumps({"action": "NONE", "reason": "TICK_ALREADY_RUNNING"}))
            return 0
        res = tick(system=a.system)
        # fleet channel (line owner 2026-11-09): report this machine and run the superadmin's whitelisted commands
        sys.path.insert(0, str(HERE))
        import fleet_sync  # noqa: PLC0415
        res.update(fleet_sync.sync(sys.modules[__name__], res))
        if a.system:
            kick = heartbeat_kick_for(res)
            if kick:
                res["heartbeat_kick"] = kick
        print("NALU_TICK: " + json.dumps(res, ensure_ascii=False))
        return 0
    if a.cmd == "start":
        out = start(a.episode, Path(a.brief).read_text(encoding="utf-8") if a.brief else "")
    elif a.cmd == "resume":
        out = resume(a.episode, a.message)
    elif a.cmd == "status":
        out = status(a.episode)
    else:
        out = report()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 2 if out.get("status") == "BLOCKED" else 0


if __name__ == "__main__":
    sys.exit(main())
