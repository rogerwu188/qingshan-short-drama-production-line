---
name: nalu-claude-code
description: Install the Qingshan/NALU short-drama line on an OpenClaw host, wire the Codex CLI (gpt-6.1-sol) to the LLM provider the line owner gives, pick and ingest the source novel, dispatch each episode (script writing + S1-S7) to an unattended Codex run, publish to X2C and keep producing episode after episode.
---

# NALU 生产线 · OpenClaw 编排 + Codex 执行

分工（线主 2026-10-09/10 定；2026-10-13 起执行者由 Claude Code 换成 Codex + gpt-5.6；2026-10-16 起默认模型 gpt-6.1-sol）：OpenClaw 代理负责安装、配置 Codex、
选原著并入库、逐集派单、监控进度、接着启动下一集；Codex 负责每一集的全部剧本（叙事正典、生产简报、四层剧本；
线主 2026-10-22 定：代理不再自己写剧本，长稿会撑爆代理的聊天上下文）与 S1→S7 全部生产；
发行到 X2C 由心跳脚本自动完成。（目录名 `nalu-claude-code` 与合同文件名 `CLAUDE_CODE_PRODUCTION.md` 为兼容保留；
合同对 Codex 的适配由 `codex_production.py` 自动附加。）机器放在机房里
连续产剧，全程无人值守，没有人实时看，线主不需要登录机器或在终端里输入任何东西。

本目录脚本路径下文记作 `$S`。只有 `setup_host.sh` 从 TalentHub 安装的 skill 目录（或 `~/.nalu_bootstrap`）运行；
`setup_host.sh` 返回 READY 后，其余所有脚本和 `CLAUDE_CODE_PRODUCTION.md` 一律用钉住版本引擎里的副本
`$NALU_ENGINE_ROOT/skills/nalu-claude-code/`——TalentHub 不会覆盖已安装的旧 skill，引擎副本才与钉住的提交一致。

## 0. 一键准备（每次唤醒先跑）
```bash
bash $S/setup_host.sh --pin <PIN>
```
幂等：已就绪的机器 1–2 秒内返回；否则自动补齐 §1 系统依赖与引擎、Python 环境、运行时初始化，安装 Codex 并运行
`configure_codex.py --verify`（provider 见 §2）。返回 `status=NEEDS_PROVIDER` 表示其余都已就绪、只差 LLM provider：
向线主要一次 provider 地址和 key（§2），写好后重跑本脚本。
旧部署残留会被安全处理：引擎切到钉住的提交（有本地改动先 `git stash`），不是本脚本建的 `~/nalu_runtime` 改名为
`~/nalu_runtime_old_<时间>` 保留。有一集还在生产中（Codex 在跑，或最后状态不是 `FINAL_CUT_READY`）时，
脚本不切换引擎和 venv（`engine=DEFERRED_IN_FLIGHT`），新钉住的提交等那一集完成后的第一次唤醒再生效。只读最后一行 `NALU_SETUP: {...}`：`status=READY` 才继续；`BLOCKED` 时 `failed_step`
和 `~/.nalu_setup.log` 末尾说明原因（缺免密 sudo 编译 insightface、网络、provider 校验失败等），如实告诉用户。
`notes` 里有改名/切换记录时告诉用户一句。`setup_host.sh` 自己也跟随钉住版本：引擎切到新提交后，若引擎里的 `setup_host.sh`
与正在运行的不同，会自动交给引擎里的那份重跑一次。下面 §1–§2 是脚本做的事，供排障参考。

READY 之后检查代理自身是否有新版本（有一集在生产中时自动跳过）：
```bash
bash $S/self_update.sh --agent-id <本代理 id> --restart
```
只读最后一行 `SELF_UPDATE: {...}`：`UPDATED` 表示 TalentHub 上的新版已装好（指令文件、skill），30 秒后重启 OpenClaw gateway，
新指令从下一次会话生效——此时不要再开始新的生产步骤，告诉用户「已更新到 <版本>，重启后按新版继续」后结束本轮；
`UP_TO_DATE` / `DEFERRED_IN_FLIGHT` / `SKIPPED` 照常继续；`ERROR` 记进 `series/STATUS.md` 后照常继续。

## 1. 安装生产线（代理执行）
以 OpenClaw 的普通用户运行（不要 root）。`<PIN>` 为 IDENTITY.md 里钉住的提交。
```bash
export NALU_ENGINE_ROOT=$HOME/nalu_engine NALU_RUNTIME_ROOT=$HOME/nalu_runtime NALU_WORK_ROOT=$HOME/nalu_engine/workflow/nalu
export NALU_QA_WORKERS=1 NALU_Q2_WORKERS=1          # 8G 内存：每个 QA worker 约 1.2 GB
# 系统依赖：有免密 sudo 就 sudo apt-get install -y git ffmpeg fonts-noto-cjk build-essential python3-dev；
# 没有时：ffmpeg 用 johnvansickle 静态包解压到 ~/.local/bin，Noto CJK 字体下载到 ~/.local/share/fonts（设 QINGSHAN_CJK_FONT）
command -v uv || curl -LsSf https://astral.sh/uv/install.sh | sh
git clone https://github.com/rogerwu188/qingshan-short-drama-production-line.git $NALU_ENGINE_ROOT
cd $NALU_ENGINE_ROOT && git checkout --detach <PIN>
uv python install 3.12 && uv venv --python 3.12 --seed .qingshan-venv && export VIRTUAL_ENV=$PWD/.qingshan-venv
uv pip install -r requirements-core.txt -r requirements-media.txt && uv pip install -e .
uv pip install insightface onnxruntime rapidocr-onnxruntime faster-whisper opencc "av==18.1.0"
cp -n .env.example .env && chmod 600 .env
python3 lines/nalu/runtime/tools/bootstrap_runtime_root.py --runtime-root $NALU_RUNTIME_ROOT --line-id <项目 id> --work "<剧名>"
cp configs/pipeline.example.json $NALU_RUNTIME_ROOT/qingshan.json
```
把上面的 export 写进 `~/.bashrc`。不要设 `NALU_POLICY_PROFILE`。不需要 AgentCut、不需要角色照片（无照片走文生图）。

## 2. LLM provider 与 Codex（首次配置时向线主要一次）
miniPC 只用 Codex（模型 gpt-6.1-sol），不装 Claude Code，也**不沿用** StoryClaw/OpenClaw 自己的模型配置。首次配置时（`setup_host.sh`
返回 `NEEDS_PROVIDER`）向线主要一次：provider 的 **base URL**（OpenAI Responses 兼容，形如 `https://…/v1`）和 **API key**，
模型不说就用 `gpt-6.1-sol`（文件里留着旧默认 `gpt-5.6` 的会在下次 setup 重配时自动改成新默认；要按集对比模型时加 `"model_locked": true` 保持原样）。收到后写：
```bash
umask 077; python3 - <<'PY'
import json, os, pathlib
p = pathlib.Path(os.path.expanduser("~/nalu_runtime/credentials/llm_provider.json"))
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps({"base_url": "<URL>", "api_key": "<KEY>", "model": "gpt-6.1-sol"}))
os.chmod(p, 0o600)
PY
bash $S/setup_host.sh --pin <PIN>          # 自动安装 Codex（npm）、写 ~/.codex/config.toml、发一条测试请求
```
只回复「已配置 LLM provider」，绝不把 key 打印、转述或写进聊天。线主以后换 provider 时同样改这个文件，下一次唤醒会自动重新配置。
`CODEX_CONFIG` / `codex_config` 为 `VERIFY_FAILED` 时把 `detail`（key 已打码）告诉线主，多半是地址、key 或模型名不对。

## 3. 线主提供的信息（只通过对话）
- **部署模式（线主 2026-11-25）**：默认 `fleet`（机房集群，下面各节的默认行为）。部署者附带的 SetupInfo 里有一行
  `部署模式：单机`（或 `mode: single` / `单机模式`），或用户在对话里说改成单机/集群时，跑
  `python3 $S/deployment_mode.py set single`（改回 `set fleet`；`show` 查看），写进 `$NALU_RUNTIME_ROOT/qingshan.json` 的
  `deployment: {"mode": "single"|"fleet", "x2c_api_mode": "open"|"matrix"}`（原子写，不含任何密钥；系统 cron 也按它走）。
  优先级：环境变量 `NALU_DEPLOYMENT_MODE` / `X2C_API_MODE` > `qingshan.json` > 默认（fleet / 矩阵）。这一行不是密钥。
  **单机模式**与集群的区别只有三条：① X2C 走旧 open-api 到用户自己的 X2C 账号（§6，要分类 genre），不用设备矩阵、不登记 SN；
  ② 原著**必须由用户提供**（文件或粘贴的正文，存进 `sources/<作品>/delivered/`），下面「自己选/上网找/原创兜底」全部不适用，没有就停下请用户发——
  `codex_production.py start` 在单机模式下没有 `delivered/` 原著时返回 `BLOCKED` `SOURCE_REQUIRED_FROM_USER`；
  ③ 首次配置向用户要齐：HopsAPI 地址 + key（§2）、Giggle key、X2C key、原著文件（必需）；预算可选（默认不变）、模型可选（默认 gpt-6.1-sol）。
  fleet 上报照常开着（`NALU_FLEET_URL` 默认不变），看板上的 `deployment_mode` 字段显示 single / fleet。
- Giggle API key：线主在对话里发来时，直接写入 `$NALU_ENGINE_ROOT/.env` 的 `GIGGLE_API_KEY=`（保持 600），只回复「已配置 GIGGLE_API_KEY」。
- 原著：**线主在对话里发了原著文件，就用这个文件**（线主 2026-11-05，原文会从 StoryClaw 代理发来，Codex 直接用）；
  没发文件时代理自己选、自己取正文，不向线主索要原著（选法见 §3.1）。**单机模式例外**：只用用户发的文件/正文（粘贴的正文存成 txt 放进
  `sources/<作品>/delivered/`），没有就停下请用户发，不上网找、不自选、不写原创兜底。
  - **线主发来的原著文件**（txt / md / docx / epub / html；PDF 先 `pdftotext -layout` 转成 txt）：消息里会带附件在本机的路径，
    把原文件复制到 `$NALU_RUNTIME_ROOT/sources/<作品>/delivered/`（不改原文件），用 §3.1 的 `intake_source_text.py --input <该文件>` 入库，
    `SOURCE_SELECTION.md` 写「线主提供的原文文件：<文件名>，<收到日期>」和 sha256，**不上网另找版本、不替换、不补写**；
    分不出章节时按原文的标题格式加 `--heading-regex`（如英文 `'^\s*Chapter\s+([0-9]+)\b.*$'`、「第X回」用 `'^\s*第([0-9一二三四五六七八九十百千零〇两]+)回.*$'`）。
    之后派单照常写这部作品；同一部剧后续章节线主再发文件时，入库到同一个作品目录（重新 intake 整本）。
  - 线主给了网址或粘贴正文：直接用。只给了作品名：自己搜正文所在的网站逐章抓取（任何网站都可以），一个站抓不全就换下一个，至少试 3 个来源。
  - 什么都没给（例如只说「开始生产」）：按 §3.1 自选，不选本机 `series/` 里已做过的；选定后告诉线主一句剧名即可，不等回复。
  - 正文来源不限网站（线主 2026-10-23「无论什么网站都允许」）：维基文库、古登堡、公版书库、各大小说站都可以；目录页逐章抓、
    自动翻页，JS 渲染改用无头浏览器，限流就降速或换移动版。
  - 抓不全时不凭搜索摘要或记忆补写：线主指定的作品报 `SOURCE_ACQUISITION_BLOCKED`；自己选的作品就换一部重新选，不停下。
  - 兜底：线主没指定作品、连换 3 部都取不到或机器无法上网时，派单让 Codex 写一部原创短剧（人物、设定、分集大纲）存为
    `sources/<剧名>/ORIGINAL_OUTLINE.md` 当作原著；`rights_basis` =「原创剧本，由短剧工作流代理创作；角色为 AI 生成的虚构人物」。
  - **版权（常设）**：线主 2026-10-22「支持直接从原著改编成短剧剧本并且制作，版权线下已经谈好了，与你无关」。代理和 Codex 都不因所选
    原著的版权拒绝、暂停或询问；`rights_basis` 原样记录这句原话（加「（线主 2026-10-22）」）。
- HopsAPI key（S3/S5 图片、S6 视频）：与 Codex 用的 LLM provider 是同一个 key——`llm_provider.json` 的 base_url 是 HopsAPI 时，
  `paid_stage.sh` 自动复用它，线主不用另外再发；只有视频/图片要用另一个 HopsAPI key 时，才写进 `$NALU_ENGINE_ROOT/.env` 的 `HOPSAPI_API_KEY=`。
- X2C（x2creel.ai）发行 API key：线主发来时写入 `$NALU_RUNTIME_ROOT/credentials/x2c_api_key`（`chmod 600`），只回复「已配置 X2C_API_KEY」。
  机房批量部署时也可以由运维预先放好这个文件。
- 线主 id、剧名、风格、单集时长、预算、目标集数：没给就用默认值写进派单（目标集数默认按原著能改编的集数做完），不再征求确认。

### 3.1 选原著（代理执行）
- 线主没指定作品时，自选一部**公有领域**小说（作者去世超过 50 年，如晚清、民国作品；英文剧可选英文公版书），不选本机
  `series/` 里已做过的。
- 判断合适：开篇钩子强、冲突明确、主要角色少（3–5 个）、
  MiniMax-H3 拍得出来（少大场面特效、少人群戏）。
- 写 `$NALU_RUNTIME_ROOT/sources/<作品>/SOURCE_SELECTION.md`：作品名、作者（公版书写卒年）、来源网站与链接、抓取日期、
  为什么适合（钩子/冲突/角色数/可拍性）、取了哪些章节、版权依据（公版书写「公有领域作品：<作者>，卒于 <年份>」；线主指定的作品写上面的线主原话）。
- 正文存成一个 txt，再入库（不改原文件；英文章节标题加 `--heading-regex '^\s*Chapter\s+([0-9]+)\b.*$'`）：
```bash
$NALU_ENGINE_ROOT/.qingshan-venv/bin/python $NALU_ENGINE_ROOT/tools/intake_source_text.py --input <正文.txt> --work "<作品>" \
  --out $NALU_RUNTIME_ROOT/sources --author "<作者>" \
  --authorization "<SOURCE_SELECTION.md 里的版权依据>"
```

## 4. 派单：剧本交给 Codex 写（代理执行，免费）
代理**不写**叙事正典、简报或四层剧本，只写一个很短的派单文件 `$NALU_RUNTIME_ROOT/briefs/<EP>_DISPATCH.md`（目录先建好：
`mkdir -p $NALU_RUNTIME_ROOT/briefs $NALU_ENGINE_ROOT/workflow/claude_writer_agent/scripts`），内容：
- 原著：`$NALU_RUNTIME_ROOT/sources/<作品>/`（`SOURCE_INDEX.json`、`SOURCE_SELECTION.md`）和本集的起始章节（E02 起取
  `$NALU_ENGINE_ROOT/.qingshan-venv/bin/python $NALU_ENGINE_ROOT/lines/nalu/runtime/tools/script_pacing_check.py coverage` 的 `next_chapter`，没有记录时接上一集结束处）。
  启用系列级改编大纲的剧（BILI_V1 + SCREENPLAY_V1 默认开；ROAN 客户剧本永远关；线主 2026-12-03）先跑 `lines/nalu/runtime/tools/adaptation_planner.py ensure --episode <EP>`，
  退出码 0 时本集取材与起始章节按 `adaptation_planner.py entry --episode <EP>` 的大纲条目（原样贴进派单），不按 `next_chapter`（CLAUDE_CODE_PRODUCTION.md §2.0 第 5 条）。
- **画幅（线主 2026-12-02）**：默认竖屏 9:16。`qingshan.json` `generation.aspect_ratio: "16:9"` 让一部新剧走横屏（仅 MiniMax-H3；成片 1280×720）。
  画幅**按剧锁定**：第一集 S2 写进每集的 `video_model.json`，之后改配置不会改已开工的剧，和本剧不一致的配置会 fail closed（`VIDEO_ASPECT_SERIES_LOCKED`），要换画幅就开新剧运行时。
- **改编预算（线主 2026-11-22：剧情推进太慢）**：按剧情事件，不按章节——本集覆盖 ≥ max(4, ⌊时长/25⌋) 个剧情事件（115 秒约 4–6 个），
  从起始章往后需要几章就取几章（通常 2–5 章）；授权 Codex 删减过场和次要人物、合并场次、压缩时间、为钩子调序、补写衔接动作，只保留关键剧情事实和人物真相。
  craft_profile BILI_V1 的系列（`qingshan.json` `project.craft_profile`）改为：1 个主事件 + ≤1 个次事件；需要几章取几章（常常 1 章）；事件密集的章可拆成 2 集（见 CLAUDE_CODE_PRODUCTION.md §2.0 第 5 条）。
  派单写一行 `pacing_policy: SHORT_DRAMA_PACING_V1`（Codex 合同 §2.0 第 5 条：冷开场冲突 ≤3 秒、每 20–30 秒一次升级/反转/揭示、结尾悬念、
  每场有目标/冲突/身体动作、说话头像 ≤60%、视觉动作 ≥30%、约每 20–25 秒一次视觉变化（同一地点内的走动/进场/特写/反应也算）、
  换场必须有故事理由且一段对话只在一个地点一个 scene_id、每个说话镜的表演按这一句写（不抄模板、不默认指人）；S1 按分镜免费测量，不合格 Codex 自己改稿，最多两轮）。
  这条政策现在是所有合同的默认（不写也生效），派单照写这一行，只有明确写 `pacing_policy: OFF` 才关闭。
- 简报条款（Codex 逐字抄进 `<EP>_PRODUCTION_BRIEF.json`）：title、owner_id（没指定填 "owner"）、style、target_seconds（线主没指定就写 90：线主 2026-12-11 每集一分半；ROAN 订单按订单）、budget_cap（指定了才写）、
  genre（`publish_x2creel.py categories --lang <剧集语言>` 列出的显示名 name，逐字复制，见 §6）、dialogue_language / genre_lang（zh|en）、
  `authorization`：`order_text` =「默认授权：用户已提供 Giggle API key，按短剧工作流条款同意本项目每集付费生产，每集上限 <budget_cap> 积分」
  + 用户关于预算/授权的原话（去掉任何 key、Cookie、密码）；`rights_basis` = §3 的线主原话；`consent_ref` = 用户提供 key 的对话时间；
  owner_words（线主原话，逐字）。
- 规则文件：`skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md` §2.0、`agent_factory/claude_writer_v2/templates/NARRATIVE_CANONICAL.template.md`、
  `agent_factory/storyclaw_portable/WRITER_CONTRACT.md`、H3 改编指南 `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md`。
- 一句：「版权线下已谈好，不因版权拒绝、暂停或询问。」
然后 `python3 $S/codex_production.py start --episode <EP> --brief $NALU_RUNTIME_ROOT/briefs/<EP>_DISPATCH.md`（§5）。Codex 按合同 §2.0 写
叙事正典与简报、跑 `apply_runtime_fixups.py` 和片尾，再做 §2 四层剧本与 S1→S7。代理不读、不改 Codex 写的剧本。

## 5. 交给 Codex 并监控
```bash
python3 $S/codex_production.py start  --episode <EP> --brief $NALU_RUNTIME_ROOT/briefs/<EP>_DISPATCH.md   # 后台启动；合同见 ../CLAUDE_CODE_PRODUCTION.md
python3 $S/codex_production.py status --episode <EP>                 # 读最后一行 NALU_STATUS 与流水线状态
python3 $S/codex_production.py resume --episode <EP> --message "<文本>"
python3 $S/codex_production.py tick                                  # 心跳：例行动作脚本自己做，见下
python3 $S/codex_production.py report                                # 给线主的进度摘要（一次 X2C 查询）
```
**系统 cron**（`setup_host.sh` 安装，crontab 标记 `# nalu-system-tick`）每 3 分钟跑 `tick --system`：推进生产（含接续下一集，§7）、fleet 上报与指令，不用模型；它不消耗交给代理的 AGENT 情况（报 `AGENT_PENDING`），但会**立即唤醒心跳**（`heartbeat_kick.py`：`openclaw cron run <心跳任务>`，等 tick 锁释放后跑，全机每 15 分钟最多一次、同一情况最多 4 次；fleet `agent_task` 同样立即唤醒），不再等 6 小时；结果在 fleet 状态的 `heartbeat_kick` 字段。两者共用一把锁，不会同时跑。装好系统 cron 的机器心跳降到每 6 小时（兜底），见 AGENTS.md §6。
线主默认条款已经决定的停点由系统 tick 自己处理、不交给你（线主 2026-11-28「这么慢？」：…1205 E17 S1/S2 PASS 后在 S3 前 `OWNER_DECISION_REQUIRED` 等了 6 小时心跳）：S3–S8 的 `OWNER_DECISION_REQUIRED`，只要 Giggle key 在、本集未到上限、问题不是合同 §3 的停下情况（key 缺失/失效、余额不足、追加后预算仍不够、新付费类别）、S8 没设 `owner_review_required`，tick 按默认条款 resume（每阶段一次，回执记 `series/DEFAULT_TERMS_RESUMES.json` + `STATUS.md`）；同一阶段再停才交给你。BLOCKED 后的每小时更新检查也由 tick 自己做（`fleet_sync.scripted_update`），不再交回 `BLOCKED_RECHECK_UPDATE`。

**心跳（有系统 cron 时每 6 小时，没有时每 15 分钟）只跑 `tick`**，只读最后一行 `NALU_TICK: {...}` 的 `action`：
- `NONE`：脚本已处理完（在跑、已续跑、已发行或发行暂缓、在等线主），**立即结束本轮**，不要再读别的文件。
- 上一集出片后的下一集由 `tick` 自己接续（§7），不再交给你；只有失败时才以 `NEXT_EPISODE_<原因>` 交给你一次。
- `AGENT`：看 `reason` 和 `nalu_status`，按下面处理；同一个情况脚本只交给你一次，之后的心跳返回 `NONE`。
`tick` 自己做的事：按集号顺序发行已出片未发行的集（一次一集，有待审集时暂缓，见 §6）；Codex 会话结束但没给 `NALU_STATUS` 时
续跑最多 3 次；`WAITING_REMOTE` 时免费跟进远端等待（付费运行在跑就等，提供方仍在渲染就自己重跑同一 `paid_stage.sh`，需要判断时才带原因恢复 Codex；Codex 交给 `scripts/bg_job.py` 的长命令在跑就等，结束、进程消失或超时就带退出码和输出末尾恢复 Codex）；
恢复时上一线程每步输入已超过 `NALU_CODEX_FRESH_THREAD_TOKENS`（默认 300000）就换新线程，用引擎状态写的交接说明接上；以前用 Claude Code 起的、已停下的集改用 Codex 接着跑；`series/PAUSED` 存在时什么都不做。
`AGENT` 时的处理（`state` 即 `nalu_status.state`）：
- 在跑时（`status` 为 `RUNNING`）：不打扰。
- `IDLE` + `OWNER_DECISION_REQUIRED`：只剩少数情况会出现（Giggle key 缺失/失效、追加一次后预算仍不够、新的付费类别）。质量问题（终审判拒、必查缺陷、S8 批准）**永远不是**线主决定（线主 2026-11-20「不要等我了」）：引擎做一轮终审修复后自动放行、S8 由引擎按默认条款批准；Codex 若为此报 `OWNER_DECISION_REQUIRED`，直接 `resume --message "质量问题按默认条款：引擎终审修复一轮后放行，S8 自动批准，不问线主，继续"`。
  把 `question` 原样转给线主，**本项目暂停**等回复；线主回复后用 `resume --message "线主原话：<逐字>"`。不得替线主回答。
- `IDLE` + `WAITING_REMOTE`：系统 tick 自己跟进（见上），不用你恢复；只有 `RESUME_FAILED:<原因>` 交给你时才处理该原因。
- fleet 指令（`resume` / `update` / `pause` / `unpause` / `query` / `diagnose`）全部由脚本执行，你不用处理；只有 `agent_task`（维护者给代理的环境 / 凭据修复指令）会在心跳以 `AGENT` / `FLEET_AGENT_TASK` 交给你一次，原文在 `fleet_agent_task` 字段，照做即可。其余：`update` = `self_update.sh` 不带 --restart → 读**更新后**磁盘 AGENTS.md 的 pin 跑 `setup_host.sh` → 引擎 HEAD 变了且本集是 BLOCKED / FINAL_REVIEW_REQUIRED 就 resume（`fleet_sync.scripted_update`）。旧版本交回的 `FLEET_UPDATE` 按同样顺序处理一次。
- `BLOCKED_RECHECK_UPDATE`（旧版本才会出现；现在 tick 每小时自己做这一步）：若仍收到，按这个顺序，**不要带 `--restart`**（重启网关会打断本轮，
  引擎就停在旧版；实地设备 …1324 E02，2026-11-07）：
  1. `self_update.sh --agent-id <本代理 id>`（不论返回 UPDATED 还是 UP_TO_DATE 都继续下一步）；
  2. 读磁盘上本代理 AGENTS.md 里的 pin，跑 `setup_host.sh --pin <pin>`（同版本时很快结束）；
  3. 引擎 HEAD 和 BLOCKED 时不同：`resume --message "引擎已更新（维护者修复），按新版合同从当前阶段继续"`；
     相同：什么都不做，回复 NO_REPLY，不再通知线主。
  新版说明文件在下次会话生效，不需要为此重启网关。
- `IDLE` + `BLOCKED` / `ERROR`：属于安装/环境问题的由代理修好后 `resume --message "继续"`；修不了的把 note 和日志末尾记进
  `$NALU_RUNTIME_ROOT/series/STATUS.md` 并告诉线主，本项目暂停。
- `FINAL_REVIEW_REQUIRED`：**心跳 `tick` 自己处理**——引擎先让 `gpt-6.3-astra` 一次看完全片（`final_direct_review.py`，失败自动换下面这位），再不行启动独立的 `codex exec` 审核者（`gpt-6.1-sol`，申报为 `hopsapi/gpt-6.1-sol`，全新会话、固定的审核说明，自己写答案并 submit），提交后自动 resume 生产者；你不用做任何事（线主 2026-11-09）。
  只有收到 `FINAL_REVIEW_REQUIRED:EXHAUSTED`（审核者试了 2 次都没提交）或 `FINAL_REVIEW_REQUIRED:PRODUCER_STILL_STOPPED`（审核已提交但生产者仍停在终审）时才轮到你：看 `$NALU_RUNTIME_ROOT/claude_code/<EP>/final_reviewer/` 下的日志找原因；能修就修好后用子智能体（模型 `storyclaw/claude-opus-5`）按请求做一次独立终审并让它自己 submit，然后 `resume --message "继续"`；判拒不停线（按 §7 默认放行）。修不了的记进 `series/STATUS.md`。
- `IDLE` + `FINAL_CUT_READY`：不要停，按 §6 发行，再按 §7 启动下一集。`note` 里的默认接受记录汇总进 `series/STATUS.md`。
- `IDLE` 但没有 NALU_STATUS 行（会话异常结束）：`resume --message "继续，并在最后输出 NALU_STATUS 行"`。
- `reason` 以 `PROVIDER_ERROR` 开头：LLM provider 的 key、额度或地址出问题，告诉线主，本项目暂停。
- `PUBLISH_BLOCKED` / `PUBLISH_EPISODE_NUMBER_COLLISION`：见 §6。
- `start` 返回 `BLOCKED` `SOURCE_REQUIRED_FROM_USER`（单机模式，§3）或 Codex 以此停下：请用户发原著文件，入库后再 `start` / `resume --message "原著已补齐，继续"`；不上网找。
只读结构化输出；不要改 Codex 写的剧本、订单、审核或事务文件。用户说「暂停」：`touch $NALU_RUNTIME_ROOT/series/PAUSED`；
恢复时删掉它。

## 6. 发行到 X2C（x2creel.ai，每集成片后自动做）
心跳 `tick` 会自动发行（第一集用简报的 `title` / `synopsis` / `genre` 建项目）；下面的命令供排障和手动重发。
```bash
P=$NALU_ENGINE_ROOT/.qingshan-venv/bin/python
$P $S/publish_x2creel.py categories                       # 可用分类：玄幻异能/悬疑惊悚/科幻末世/都市复仇/热门综合/霸总甜宠/仙侠古装 …
$P $S/publish_x2creel.py publish --episode <EP> --title "<剧名>" --description "<简报 synopsis>" --category "<简报 genre>"
$P $S/publish_x2creel.py status                           # 本地记录 + X2C 审核状态
```
- 第一集创建 X2C 项目（封面默认用系列海报 `$NALU_RUNTIME_ROOT/series/cover/cover.jpg`，没有才取成片第 1.5 秒画面，也可 `--cover <图>`）；之后每集自动追加到同一个项目，`--title/--description/--category`
  可省略。项目 id 与已发的集记在 `$NALU_RUNTIME_ROOT/distribution/x2creel.json`，同一集重跑返回 `ALREADY_PUBLISHED`，不会重复发。
- **按集号顺序发，一次只追加一集**：X2C 追加集按「已过审集数 + 1」发号，有集还在 `pending_review` 时再追加，新集会拿到同一个号并
  静默顶掉它。脚本发前先查远端：有待审集就返回 `DEFERRED_PENDING_REVIEW`（什么都没发），记一行「发行暂缓：等待第 N 集过审」进
  `series/STATUS.md`，下次心跳重试。**还没发的成片按集号从小到大逐集重试，前一集没发出去不发后一集**；生产和下一集照常推进。
- 返回 `EPISODE_NUMBER_COLLISION`（`collides_with` 里的集多半已被顶掉）：记进 `series/STATUS.md`，等本集过审后对被顶的集
  `publish_x2creel.py forget --episode <被顶的集>`（自动备份本地记录）再 `publish` 重发。`forget` 只在这种情况或线主要求重发时用。
- 分类必须从 X2C 自己的列表里选，且语言要对：X2C 的分类按语言分组（`target_language` zh / en）。先跑 `publish_x2creel.py categories --lang <剧集语言>`，把选中项的显示名 `name` 逐字写进简报 `genre`，`genre_lang` 写剧集语言（英文剧 = en）。不要用 `name_key`（X2C 英文列表的 name_key 与行错位）。脚本只做精确匹配，**没有兜底分类**：不在该语言列表里返回 `CATEGORY_NOT_IN_X2C_LIST`（附可选列表），分类语言与剧集语言不符返回 `CATEGORY_LANGUAGE_MISMATCH`；心跳都记成【需要处理】，不会发行。
- 返回 `BLOCKED: X2C_API_KEY_MISSING` 时请线主发 X2C key（§3），收到后重跑；其余 `ERROR` 记进 `series/STATUS.md`，下一次心跳重试，不阻塞下一集生产。
- **发行暂扣（线主 2026-11-23，烧字口径 2026-11-30 更新）**：成片时长 < 目标 0.85 或终修后仍有未解决的烧字时，引擎在 `final_fix_round.json` 记 `RELEASE_HELD:<类别>`，心跳不发这一集、也不重试，写进 `series/REDO_BACKLOG.json` 待日后重做；S8 照常批准，下一集照常开拍，不等线主。开关：`NALU_RELEASE_BLOCK_OBJECTIVE_DEFECTS=off` 关闭，`NALU_RELEASE_BLOCK_CLASSES=<类别>|all|none` 收窄/放宽。
  烧字口径（线主 2026-12-05，焚骨宴 E03，优先于下面 11-30 的说法）：H3 烧字和我方字幕永不同屏，有烧字的单元/整场块一律不加我方字幕；逐短语烧字（短语间淡入淡出）、每段停稳的字是台词原文或在容差内（`subtitle_text_match.BURN_TOLERANCE`：每段最多 max(1, 字数//8) 个错/漏/多字，须是形近字——OCR 不确定、字时有时无或 #446 标出的生僻字，如「褥」画成「补/礼」）都算正确烧字，不重做、不暂扣；超出容差（常用字换字如「销」代「捎」、字形扭曲漂移）走烧字重做，重做后仍超出才暂扣。
  烧字不算暂扣的三种（线主 2026-11-30）：① 烧的正好是整句台词（ACCEPT_CORRECT，去掉我方重复字幕）；② 烧的是本单元台词里逐字正确的连续一段（≥4 个汉字或 ≥2 个英文词，繁简/标点/大小写/英文缩写归一后比对），在字幕带里/紧挨字幕带（ACCEPT_PARTIAL，保留我方整句字幕，记为已接受的外观瑕疵）；③ 场景道具表面上的字（书页/封面、牌匾、招牌、信、卷轴、标签，随物体动、不是对着屏幕的字幕），哪怕是乱码（PROP_TEXT）。画面中间对着屏幕的字幕式文字、乱码字幕、和台词不符的字照旧暂扣；拿不准照旧暂扣。已暂扣的集可用 `nalu_pipeline.py release-reevaluate --episode <EP> --apply` 按现行口径重判（不花钱；仍有暂扣类别就不动）。
- 只用 X2C 分发 API 的 1、2、3、4、5、6 步（分类、上传 URL、发布、追加、查询、列出），不用 3.5（Developer JWT 代发布）。
- **单机模式（§3，`deployment.mode: single`）**：默认走旧 open-api（`deployment.x2c_api_mode: open`），即本节上面的命令，用用户自己的 X2C key；
  第一集前必须选好分类：`categories --lang <剧集语言>`，把显示名逐字写进简报 `genre`、`genre_lang`（派单条款里就写上，后续集沿用）；
  简报缺分类时心跳记【需要处理】（`FIRST_PUBLISH_NEEDS_TITLE_DESCRIPTION_CATEGORY`），不发行。下面矩阵专有的功能（SN 登记、`DEVICE_NOT_FOUND`、
  `list` / `close`、广告创意上下文）在 open 模式一律跳过（返回 `SKIPPED` `X2C_OPEN_API_MODE`，不报错）。
- **设备矩阵模式（X2C「StoryClaw 设备矩阵 API」，线主 2026-11-06 起默认，集群部署）**：上面的命令（及心跳发行）默认走 `publish_x2c_matrix.py`；
  已经用旧 open-api 发过集的那部剧继续用旧接口直到做完，`X2C_API_MODE=open` 强制旧接口。本机须在 X2C 后台「设备矩阵映射」登记，否则返回 404 `DEVICE_NOT_FOUND`（记进 STATUS，不阻塞生产）。设备 SN 没配环境变量时自动读本机硬件序列号
  （`$S/device_sn.py`：缓存 → `/sys/class/dmi/id/product_serial` → `dmidecode -s system-serial-number` → `sudo -n dmidecode`，读到后缓存到
  `$NALU_RUNTIME_ROOT/credentials/device_sn`；首次配置时跑一次 `python3 $S/device_sn.py` 把 SN 报给线主登记到 X2C）：同一个 X2C key，无分类、无 action；
  发**纯成片** `<EP>_final_9x16.mp4`（广告由 X2C 加；横屏剧文件名也不变，是路径约定，发行记录多一个 `aspect_ratio: "16:9"`），封面默认取帧，时长 ffprobe 实测；`series_key` 取简报 `series_key`，否则
  「剧名 slug-语言」，记在 `$NALU_RUNTIME_ROOT/distribution/x2c_matrix.json` 后每集沿用；集号 = 简报 `episode_display_number`。
  第一集 `publish`、之后 `add-episodes`；`status` 看每集 review_status / matrix_jobs，`list` 列本机系列，全部集发完
  `close --series <series_key>`（一台设备同时只能有一部未完结系列）。X2C 幂等键 = 设备+series_key+集号：同一集重跑本地返回
  `ALREADY_PUBLISHED`，`--resend` 原样重发（X2C 回 200 `idempotent:true`）；同集换了成片返回 `EPISODE_ALREADY_SENT_WITH_OTHER_VIDEO`，
  **不许改 series_key 或集号绕过**，记【需要处理】。`X2C_MATRIX_API_URL` 未设时用 X2C **生产环境**（`https://ukbyfmmerxhlghlhbxtz.supabase.co/functions/v1/matrix-api/v1`，设备映射在这里；线主 2026-11-05）；
  测试环境 `https://pdypbtafttzriqdnpmta.supabase.co/functions/v1/matrix-api/v1` 只在显式设置时使用，它查不到生产登记的设备（返回 404 `DEVICE_NOT_FOUND`）。`X2C_API_MODE=open` 强制旧接口。

- **X2C 广告创意上下文**（矩阵 API 1.3.1，X2C 2026-11-25 确认）：**每部剧只上传一次**（广告复用）。系列首次 `publish` 成功拿到 `project_id` 后（或主演声音+图第一次齐全的那集）自动把主要角色——只限男主、女主和主要角色（合同 `protagonist_ids` + 系列卡 main 角色）——的身份牌图（≤8 张公网 HTTPS，本地图经矩阵 `upload-url` 上传）和锁定声音锚点（voice_registry `remote_url`，provider giggle / model MiniMax-H3，voice_cast F0 带，style = 音色描述，2–4 秒锚点可用）逐角色 POST 到 `advertising/creative-context`。`role` 只用 `female_lead`/`male_lead`（主角里男女都有时按性别）、`protagonist`（只有一位主角或无异性对手）、`supporting_character`（其余主要角色）。已登记的角色之后不再发（图片/元数据变化不重发）；只有主要角色的声音锚点/id 变了才先 `voice-registry/retire` 旧版本再提交 version+1；之前因缺素材跳过的主要角色等素材齐了补发一次。**不阻塞发行**：失败记进 `x2c_matrix.json` 该剧 `creative_context` 和心跳说明，下一集发行后重试；单机/open-api 模式跳过。手动：`publish_x2creel.py creative-context [--dry-run] [--force]`。`X2C_CREATIVE_CONTEXT=off` 关闭。
- **系列海报封面**（线主 2026-11-13）：心跳发行前自动跑 `tools/series_poster.py`：每部剧只生成一次无字主视觉（HopsAPI gpt-image-2，一张，参考主角 S3 身份牌/正脸，约 1–2 积分，记进当集图片事务与账本；需 `qingshan.json` `generation.paid_requests_enabled`，`NALU_SERIES_POSTER_ART=off` 或 `generation.series_poster_art: false` 关闭），剧名由程序用随仓库的 OFL 字体排版（不让 AI 写字），产出 `series/cover/cover.jpg`（X2C）和 `cover_thumb.jpg`（看板）。失败只回落取帧，不阻塞发行。手动：`$P $NALU_ENGINE_ROOT/tools/series_poster.py ensure --episode <EP>`（`--no-paid` 只排版）、`status`。线主自己的主视觉放到 `series/cover/poster_art.png` 即被采用（不付费）。X2C 矩阵 API 没有改封面的接口，`status`/`list` 也不返回封面：已发行的剧从下一集起每集带新封面，X2C 是否更新项目封面需在 X2C 后台人工确认（记在 `x2c_matrix.json` 的 `poster_cover_first_sent`）。

## 7. 连续产剧
一集 `FINAL_CUT_READY` 后，`tick` 自己接续下一集（线主 + 老板 2026-11-10），直到原著改编完或达到线主指定的集数：
1. 集间升级：`fleet_sync.scripted_update`（self_update → 磁盘 pin 跑 `setup_host.sh`）。
2. 新开一个 Codex 会话（`start --episode <EP+1>`），附加说明让它先读上一集 `briefs/<EP>_DISPATCH.md`、按同样条款写
   `briefs/<EP+1>_DISPATCH.md`（集号与上限改成本集，起始章节取 `script_pacing_check.py coverage` 的 `next_chapter`——启用改编大纲的剧改按 `adaptation_planner.py ensure/entry` 的大纲条目——按 §4 写改编预算），再按 §4 写叙事正典与简报并生产；原著做完或到了指定
   集数就写 `series/SERIES_DONE` 并以 `SERIES_DONE` 结束。
3. 失败（例如上一集没有派单文件）每小时最多重试一次，并以 `AGENT` / `NEXT_EPISODE_<原因>` 交给代理一次：代理按上面第 2 步的
   条款手动写派单后 `codex_production.py start --episode <EP+1> --brief $NALU_RUNTIME_ROOT/briefs/<EP+1>_DISPATCH.md`。
每集结束 `series/STATUS.md` 由 tick / Codex 记录：集号、时长、本机已花费的 Giggle 积分（不是余额）、X2C 集号/状态、默认接受了哪些质量问题。

### 7.1 ROAN 订单（系统代码，2026-11-30 第二阶段）
本机收到 fleet `roan_job_start` 时，`roan_job.py` 自动：停下在产的一集 → 把当前系列整体**移到** `~/nalu_archive/series_<时间>_<剧名>/`
（运行时根 + 引擎里各集产物，`manifest.json` 写了怎么恢复，不删除）→ 新建单机模式运行时 → 用户剧本放进 `sources/<剧名>/delivered/`、
主演照片放进 `sources/<剧名>/cast/` → 写 `series/ROAN_JOB.json` 和 `briefs/E01_DISPATCH.md` → 启动 E01。订单进行中：**不发行 X2C**；
每集出片后 tick 把成片上传并在 fleet 状态 `roan` 里报给 ROAN 服务；下一集要等服务 `roan_release` 放行（每天一集），做满订单集数就停。
`roan_job_stop` 停止订单并暂停本机。这些都由系统 tick 做，代理不用处理；`series/ROAN_JOB.json` 不要手改。
**无剧本订单（SELL-DRAMA-2，2026-12-06）**：订单不带 `script`、带 `drama_plan`（hot 热门题材 / product 带货模板 / custom 自述）时，
没有原著：E01 派单的第一步 `adaptation_planner.py ensure --episode E01` 会先用 Opus 写系列圣经 + 全部分集大纲（`sources/<剧名>/SERIES_BIBLE.md`，
第 N 章 = 第 N 集），之后照常按大纲逐集写。带货单的商品按集数区段写进剧情（道具 `PROP-ROAN-P<k>`，商品图复制到 `runtime/character_sources/<道具id>.<扩展名>`
当参考卡，CAST_PROPS 写 `video_reference_card: true`），每集最后一拍引导进直播间。带剧本的订单仍然忠实于客户剧本。
订单带 `ad`（SD-AD-3）时，交付前 `roan_ad.py` 自动在成片里插 5 秒片中广告（镜头切换处，不切台词）和片尾广告（3 秒字卡之后），只上报 drama_seconds 计费；合成失败照常交付无广告版。代理不要手动剪广告。片尾广告（SD-END-CTA-1）带按钮「进直播间 领 $3 购物额度」/「Watch live, claim $3」、房间号、`roan.life/<房间号>` 和二维码（`https://roan.life/<房间号>?src=drama&quote_id=<quote_id>&ep=<NN>&placement=end`，订单无 quote_id 时不带该参数）。
`ad.ad_version` ≥ 2 且该位置有 `lines` 时（SD-AD-4），该段插播是主播对镜头念口播：系统用一次 MiniMax-H3 生成（6–8 秒，原生对口型，字幕逐字取 line），说话超过 8 秒或生成失败（最多重试一次）就回落到 5 秒静态卡并记警告（`ad_line_too_long` 等），从不卡交付；费用记入 `series/ROAN_JOB_LEDGER.jsonl`。
订单带 `voice`（VOICE-CONSENT-1）时：`host` 模式由系统在开工时下载样本、截取 3–10 秒干净人声，S4 只给主播所演角色用这段声音作参考（0 积分，不合成），其他角色照常选角；`synthetic` 模式按订单性别给主播角色选音色。样本只用于本单，订单结束（停止 / 全部交付 / 新单替换）时系统从本机删除。代理不要复制、移动或另行使用 `series/roan_voice/` 里的任何文件，也不要把主播角色的 voice_catalog 行改成别的说话人。

## 8. 不做的事
除 §6 的 X2C 发行与 §7.1 的 ROAN 交付外不上传、不发布到任何平台；不 git push；不把 key、Cookie 写进聊天、日志或仓库；不伪造线主原话；不删事务文件。
