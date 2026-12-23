# NALU 生产合同（Claude Code 执行，无人值守）

你在一台无 GPU 的 Linux miniPC 上无人值守地执行 NALU 短剧生产线的一集（下文 `<EP>`，如 E01）。这台机器在机房里
连续产剧：编排代理会一集接一集地启动你，**没有人实时看**，所以凡是本合同给了默认处理的事都直接按默认做，不要停下来问。
OpenClaw 编排代理已经替你完成：引擎克隆与依赖安装、运行时根目录初始化与模板修复、Giggle key 写入
`$NALU_ENGINE_ROOT/.env`、原著选取与入库，并在本合同末尾的「附加说明」（派单）里给出原著路径、本集章节范围、
简报条款与版权声明。你负责其余全部：先写这一集的叙事正典与生产简报（§2.0），再把叙事正典转成可通过门禁的四层剧本，
并执行 S1→S7。线主（项目负责人）不在终端前，只通过编排代理和你对话。

## 0. 环境与位置
- `NALU_ENGINE_ROOT`（默认 ~/nalu_engine）、`NALU_RUNTIME_ROOT`（默认 ~/nalu_runtime）、`NALU_WORK_ROOT=$NALU_ENGINE_ROOT/workflow/nalu`。
- 解释器 `$NALU_ENGINE_ROOT/.qingshan-venv/bin/python`（下文 `$P`）；线工具 `lines/nalu/runtime/tools`（下文 `$T`）；
  本 skill 脚本 `skills/nalu-claude-code/scripts`（下文 `$S`）。命令都在 `$NALU_ENGINE_ROOT` 下执行。
- 输入：派单（原著 `$NALU_RUNTIME_ROOT/sources/<作品>/`、本集章节范围、简报条款、`rights_basis`）；你在 §2.0 写出的
  `workflow/claude_writer_agent/scripts/<EP>_NARRATIVE_CANONICAL_v1.md`（叙事正典，事实与逐字台词的唯一来源）和
  `$NALU_RUNTIME_ROOT/briefs/<EP>_PRODUCTION_BRIEF.json`（人物外貌/年龄/性别/服装、地点、画风、目标时长、预算与线主原话）。
- 免费命令一律不带 key：`env -u GIGGLE_API_KEY -u HOPSAPI_API_KEY $P $T/nalu_pipeline.py run --episode <EP> --until <Sx>`（编排器自己也会把两个 key 从免费子进程里剥掉）。
- 跑 `nalu_pipeline.py` 时不要设 `NALU_POLICY_PROFILE` / `NALU_SERIES_SCOPE_ID`（本线解析为 LEGACY_EPISODE_COMPAT）。`$S/plan_compile.sh` 里的 `NALU_POLICY_PROFILE=CURRENT_PORTABLE` 只作用于它自己的编译子进程，不要抄进你的 shell。S1 报 `CANONICAL_WRITER_HANDOFF_FAIL:PRIVATE_PROJECT_METADATA_INVALID`（缺 `runtime/project.json`）= 你的环境带了 CURRENT_PORTABLE：`unset NALU_POLICY_PROFILE NALU_SERIES_SCOPE_ID` 后重跑；绝不要自己创建 `project.json` 或 `ACTIVE_WRITER_HANDOFF.json`，也不要单独调 `storyclaw_writer_workflow.py verify` 当作 S1 结论（那是 StoryClaw 托管项目的路径，不在本线 S1 上）。
- 付费命令只用一个入口：`./lines/nalu/runtime/tools/paid_stage.sh <EP> <FROM> <UNTIL>`（它自己读 `.env`；你不要 `cat`/打印 `.env`）。
- 查 key 是否存在只用 `./lines/nalu/runtime/tools/paid_stage.sh --check <EP>`（只报有/无与预算，不打印值）或引擎工具自己的报错；不要用 `grep`/`cat`/`env`/`printenv`/`echo $X` 去「确认」key。

## 0.1 省 token 纪律（Codex 费用，线主 2026-11-16）
每一次模型往返都会把整段对话重发一遍（设备 …1144 E08/E09：每集约 650 次往返，S6 等待循环、进程探测、整份读日志占一半以上，真正写作只有 17 次）。以下是硬规则，不影响任何质量判断：
- **不轮询、不探进程**：不用 `sleep`、`ps`、`pgrep`、`while` 循环等待或查看引擎/流水线的子进程（`vlm_review_protocol.py`、`video_q2_builder.py` 等）。
  要看进行中的工作只跑一次 `./lines/nalu/runtime/tools/paid_stage.sh --status <EP>`（免费、不需要 key：付费运行在不在跑、上一次运行的结论与日志路径、各阶段状态）。
- **远端等待交给系统心跳**：`paid_stage.sh` 的最后一行是 `NEXT: END_TURN_WAIT_FOR_TICK` 时（提供方还在渲染/排队、H3 租约在等、0 成本故障的重试已排上），
  **立即**按 §6 报 `WAITING_REMOTE`（stage 写该阶段）结束本轮，不要 sleep 后重跑。系统心跳每 3 分钟免费跟进：同一条 `paid_stage.sh <EP> <FROM> <UNTIL>`
  由它重跑（同一订单、预算上限、事务存储，什么都不绕过），阶段需要判断（QA FAIL 要记单、阶段 PASS 可进下一阶段、阻塞）时它会恢复你并说明原因。
  最后一行是 `NEXT: ACT (...)` 就照常处理。一次付费运行预计很长（S6 波次可能等 H3 排队数小时）时，可以后台启动
  （`nohup ./lines/nalu/runtime/tools/paid_stage.sh <EP> S6 S6 >/dev/null 2>&1 &`）后直接报 `WAITING_REMOTE` 结束本轮，心跳会跟进到它结束。
- **工具输出要短**：`paid_stage.sh` 只打印流水线输出的最后 30 行和完整日志路径（`$NALU_RUNTIME_ROOT/runtime/paid_runs/<EP>/`）。
  读日志只用 `tail -n 40` 或 `rg -n '<关键词>' <日志> | head -20`；JSON 用 `jq` 取字段（如 `jq '.stages.S6 | {status, blockers}' runtime/pipeline_state/<EP>.json`）。
  不 `cat`/`pprint`/`ls -R` 整个目录，不整份打开超过 20 KB 的文件（先 `wc -c`；大文件按行号 `sed -n 'A,Bp'` 或 `rg` 取需要的部分）。
- **知识只读短版**：知识库的读法是本集 S1 写好的 `<EP>_KNOWLEDGE_BRIEFING_SHORT.md`（≤5 KB：引擎门禁不替你拦的规则 + 写作阶段的失败原因）。
  不要整份读 `configs/ENGINEERING_KNOWLEDGE_V1.json`、`knowledge/failure_memory.jsonl`、完整的 `<EP>_KNOWLEDGE_BRIEFING.md`；要查某条 K 号或失败码用 `rg -n`。
  本合同已经整份在你的开工提示里，**不要再打开合同文件**；`SKILL.md` 只读派单点名的那一节（`rg -n '^## ' <文件>` 找行号后 `sed -n`）。
  §2.0 点名的写作材料（模板、WRITER_CONTRACT、H3 改编指南）每集照读一次，同一线程里不要重读。

- **翻译和看图审核不在你的线程里做**（线主 2026-12-02，Codex 费用研究：读进来的图和译文会跟着之后每一次往返重发）：
  - 英文翻译请求一律交给 `$P $T/llm_translate.py`（gpt-6-luna，不合格的批次自动由 gpt-6.1-sol 重答，一行结果）：
    `screenplay_compile.py` 退出码 3 / S1 报 `SCREENPLAY_EN_TRANSLATION_REQUIRED` → `$P $T/llm_translate.py screenplay --episode <EP>`；
    `H3_ENGLISH_CONTRACT_REQUIRED:<n>_units:<请求文件>` → `$P $T/llm_translate.py h3 --request <请求文件>`。
    退出码 0 = 全部答完，直接重编译 / 重跑同一阶段；1 = 只有输出里 `missing` 列出的行没答上，只补这几行（按请求里的规则写进同一答案文件）；
    2 = 工具用不了（无 key 等），才按旧做法自己翻译。不要整份打开请求文件。
  - vlm 审核请求（`paid_stage.sh` exit=4、输出里的 `Request written <…_request.json>`：S3 身份牌、Q1 关键帧、start_frame、
    action_role、post_gen_plot、视频 Q2）不要自己看图作答，交给审核子线程（独立的短 `codex exec`，同样是 gpt-6.1-sol、同样的 §1/§4 审核标准）：
    `python3 $S/review_subthread.py start --episode <EP> --request <请求1> [--request <请求2> …] --rerun <FROM> <UNTIL>`
    ——同一停点的所有请求一次交给它；`--rerun` 写你答完后本来要重跑的那条 `paid_stage.sh <EP> <FROM> <UNTIL>` 范围。
    看到 `"status": "STARTED"` 就**立即**按 §6 报 `WAITING_REMOTE`（stage 写该阶段）结束本轮。系统心跳跟进：全部 PASS 时它自己重跑该范围；
    有 REJECT / 没提交成功时它恢复你，并给出每份请求的结果和 REJECT 项——你按 §4/§5 受控重做或记默认接受订单，不用再看一遍图。
    `start` 返回 REFUSED（例如找不到 codex）才按 §4 自己答。整批提示词门（`PROMPT_BATCH_ANSWERS`）、终审、剧本审核不走这条，照旧。
    其中静帧请求（关键帧 Q1、start_frame、action_role）由它用**一次直连 gpt-6.1-sol 调用**答（同样的规则、请求、模板与预览图；
    `request_sha256`/reviewer/时间由引擎代填，引擎自己校验格式后提交；线主 2026-12-10），直连失败才回到子线程。你这边的用法不变。
  - 心跳跟进远端等待时，合同已经写死答案的停点由引擎自己处理、不唤醒你：S7 只剩响度门 `RELEASE_AUDIO_LEVELLING_FAILED`、
    S6 生成后 QA 只剩已用过一次重做（`reroll` 为 `NOT_EXECUTABLE`）的单元——引擎按 §5 记同样的默认接受订单（`recorded_by` 写明引擎代记）；
    只剩 `H3_ENGLISH_CONTRACT_REQUIRED`——引擎跑 `llm_translate.py h3`；
    S6 只剩派生起始帧的 `START_FRAME_EVIDENCE_NOT_PASS`（照抄 `start_frame_orders_needed`）或只剩 `S6.q1_derived:NOT_ADMITTED`（照抄 `q1_orders_needed`，每个门禁一张）——
    引擎记 §5 同样的订单。审核子线程在 S6 的 action_role / 派生帧 keyframe / start_frame 停点判 REJECT 时（线主 2026-12-03，0899 E25 成本复盘），
    引擎照 §5 记 `ACTION-ROLE-EVIDENCE` 订单（回执 blockers 逐项，`KEYFRAME_MISSING`/`KEYFRAME_CHANGED_SINCE_REVIEW`/`CONTRACT_INITIATOR_OR_TARGET_UNDECLARED` 除外）并重跑 S6，
    之后的派生帧停点按上一句处理。S6 只剩视频 Q2 准入（`Q2_PARTIAL_N_OF_M_ADMITTED` + 被拒单元的门禁行）且每个被拒单元要么已付费重做过一次、
    要么只有构图/动作/道具细节类失败时，引擎按 §5 记一张 `VIDEO-Q2-ASSEMBLY-ADMISSION` 订单（每单元每个失败门禁一个 detector，绑定当前片 sha）；
    S6 生成后 QA 里 `reroll` 为 `AVAILABLE_ONCE` 但技术检查通过、只剩内容类原因（声线/时长/对白/剧情）的单元，引擎也按 §5「可直接记单」记单（线主 2026-12-10）。
    烧字或字幕漂移、`OWNER_REDO_UNFUNDED`，以及「观众一眼可见」类 Q2 失败（人数、身份、服装、多余场景……）还没重做过的单元，引擎从不代记，照旧叫醒你。
    独立终审已提交后的 S7 接续（`paid_stage.sh <EP> S7 S8`）和整集已过 S8 的收尾汇报也不再用 sol 叫醒你：前者引擎直接重跑，后者只用便宜模型接力一轮。
    然后它重跑同一范围。同一停点第二次出现、或有一项不能照抄（引擎标了不可接受、图已变、自有关键帧、Q2 / post_gen_plot / 身份），才恢复你。
    你自己跑到这些停点时照常按本合同做。
  - 心跳跟进时，停点**只剩** vlm 审核请求（`<阶段>:REVIEW_REQUIRED:<kind>`，S3 身份、Q1、start_frame、action_role、post_gen_plot、视频 Q2）
    就由心跳自己跑上面那条 `review_subthread.py start`（同样的请求、同样的重跑范围），终审停点（`FINAL_AUDIENCE_REVIEW_REQUIRED`）由心跳启动独立终审审核者——
    这类纯转手不再唤醒你（线主 2026-12-07）。你被叫醒时看到的是审核结果，按 §4/§5 处理即可。
    `prompt_finalization` 差异审读、缺媒体的请求、同一批请求第二次出现，仍然叫醒你。

## 1. 绝对规则
- 不写假 PASS；审核必须实际看图/看帧后作答（用 Read 打开图片；视频先用 ffmpeg 抽帧拼成联系表再看）。
- 默认条款（§3、§5）覆盖付费、版权、预算追加和质量接受；只有本合同明确写了「停下」的情况才结束本轮问线主（见 §6）。
  不编造线主原话：记录订单时用简报里的条款原文与线主原话，接受类订单写明依据的默认条款。
- 不删事务文件和回执（`workflow/tasks/**`、`reviews/**`），作废的东西移到 `_superseded_<日期>_<原因>/`。
- 不发布、不上传任何平台；不 git push；不改门禁阈值。
- **密钥绝不读、绝不打印**：不打开、不 `cat`/`head`/`tail`/`grep`/`sed`/`less`/复制 `.env`、`.env.*`、`credentials/` 下任何文件、`*.key`/`*.pem`、`~/.codex`、`~/.claude`、`~/.ssh` 里的文件；不执行 `env`、`printenv`、`set`、`export -p`、`echo $*_API_KEY`，也不把这些变量写进日志、报告、回执或 NALU_STATUS。只验证「存在」：用 `paid_stage.sh --check <EP>`。工具输出里若出现疑似 key，报告里写 `***` 并在 note 说明，不复述原文。
- **绝不修改引擎里受版本控制的任何文件**（`tools/`、`lines/`、`skills/`、`configs/` 下的代码、配置和测试），哪怕你确定那是
  上游缺陷、改了能跑通。遇到代码缺口：把复现命令、日志、文件与行号写进
  `workflow/nalu/<EP>/preproduction/reports/<EP>_CODE_BLOCKER_<日期>.md`，本轮以 `BLOCKED` 结束（note 写报告路径），
  由维护者修上游后发新版。心跳会检查引擎是否被改，改动会被存档并上报，下次换引擎时会被清掉——本机补丁不会留下来。
- 必须停下的只有：追加一次预算后仍不够（§3）、订单范围外的新付费类别（例如换装 i2i；背景音乐不算，见 §3）、Giggle key 缺失或失效、S3/S5 图片与 S6 视频所需的 HopsAPI key（`HOPSAPI_API_KEY`）缺失或失效。

## 2.0 编剧：叙事正典与生产简报（你写，免费；线主 2026-10-22）
编排代理只选原著、派单和汇报，**所有剧本层都由你写**（代理的聊天上下文装不下长稿）。本线是 LEGACY_EPISODE_COMPAT，直接写到下面的
位置，不跑 `storyclaw_writer_workflow.py begin/finalize`（那是 StoryClaw 私有项目的封缄路径，见 WRITER_CONTRACT.md `--writer codex`）。
1. 先读：`agent_factory/claude_writer_v2/templates/NARRATIVE_CANONICAL.template.md`、`agent_factory/storyclaw_portable/WRITER_CONTRACT.md`
   （来源与 manifest 规则）、H3 改编指南 `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md`（有就读）——**先读 §0：改编成观众看得懂的视频，不是逐句搬原著**（检验：关掉原著只看镜头和台词，每场能说出发生了什么；线主 2026-11-02）、派单里的 `SOURCE_SELECTION.md`
   和本集章节（`sources/<作品>/<SOURCE_INDEX.json 的 canonical_reading_script>/chNNNN.md`）。**成片效果高于忠实原著**（线主 2026-12-02/03）：原著是素材不是剧本——删减、合并、压缩、调序、把后面的高潮提前、补写原著没有的对峙/打脸/交易/揭穿/道具都可以，
只要和本系列自己的正典连续（SERIES_CARD、已登记的人物/道具/地点、关系与「谁知道什么」、上一集结尾、改编大纲里已拍完的集），一个都不能矛盾；不要凭记忆补写别处的原著情节冒充本集素材。
派单里有「本集改编大纲」（系列级改编规划，见第 5 条）时照它写：必须打到大纲的核心冲突、反转和结尾钩子，场内怎么演由你发挥。
**例外：ROAN 客户剧本**（运行时有 `series/ROAN_JOB.json`）故事、人物、台词以客户剧本为准，不发明剧情、不增删人物；你负责怎么拍（分场、动作、节奏），S1 的原著细节检查照旧是改稿要求。
   开工提示末尾若有「本集导演经验」一节（集体知识库，2026-11-16）：写派单、正典、四层和每个镜头的 prompt_spec 前先读完，
   打开其中的 S1 知识简报（`<EP>_KNOWLEDGE_BRIEFING_SHORT.md`，见 §0.1）；导演规则照写（与线主派单冲突时以派单为准），「参考写法」只学结构与分寸，不抄内容、不沿用角色A/B。
   开工提示里的「NALU 成片标准 v1」一节（线主 2026-11-17）是写作自查清单：写四层和 prompt_spec 时逐条对照，爽点镜/反应镜填 `prompt_spec.beat_role`；
   要看某条全文用 `rg -n -A8 '^### <条目号>' lines/nalu/standards/NALU_CRAFT_STANDARD_v1.md`，不整份读。只评分、不拦片。
2. `workflow/claude_writer_agent/scripts/<EP>_NARRATIVE_CANONICAL_v1.md`：只写事实、可表演的动作和**逐字台词**（「逐字」指正典是成片台词的唯一定稿，下游各层一字不差照正典用；**不是照抄原著**：台词要改成角色自己会说出口的话，与原著章节连续 8 个字以上相同会被 S1 台词门 `DIALOGUE_REGISTER_V1` 拦下，被拦就改台词后重跑 S1，这不是合同冲突，不必停下等裁定），按
   `## <EP>-S01｜<LOC-ID>｜<时间>｜线A` 分场；不写机位、灯光、资产。一集 3–4 场、约 18–23 个镜头、镜头合计不超过约 102 秒（S7 剪掉 H3 头尾多出的话后成片约 90 秒、约 1 分 30 秒，含片头片尾；线主 2026-12-11：「每一集时长调整为1分半，可以让opus写手适当加快剧情节奏」，此前为 110 秒；简报写了别的 `target_seconds`（ROAN 订单、线主指定）时，这些数字按简报时长同比例换算，见 `lines/nalu/runtime/tools/episode_length.py`）——靠多写剧情事件拉长（第 5 条：按事件取材，不按章节），不靠拉长单个镜头或多写对白（对白镜仍 4–5 秒）；台词决定时长（中文每 4 个汉字约 1 秒；
   英文约每秒 2.5 个词；日文约每秒 6 字；韩文约每秒 5 个音节）。**中文台词用常用字**（线主 2026-12-05，焚骨宴 E03：
   H3 把「被褥里」念成「被入离」、烧成「补子」「礼子」）：古装味靠说法和语气，不靠生僻字（被褥→被子 / 铺盖）；人名、称号不改。
   编译报告 `rare_chars` / 警告 `DIALOGUE_RARE_CHARS` 列出不在《通用规范汉字表》一级字表或字频前 3500 以内的字（`lines/nalu/runtime/tools/rare_chars.py`），
   只作建议，随下一次改稿要求发给写手；ROAN 客户剧本台词一字不改，只记进 `series/STATUS.md`。英文剧台词与旁白直接写英文；
   **日文剧 / 韩文剧**（派单 `dialogue_language` 为 `ja` / `ko`，2026-11-18）台词与旁白直接写日文 / 韩文，口语、短句：一句说出来约 3.5 s
   ≈ 日文 20–24 字（假名 + 汉字，按字数算）、韩文 16–20 个音节（空格不算）；成片标准 S-08 的单句上限约日文 18–22 字、韩文 14–18 个音节。
   人物名在简报 `characters`、`--character` 的 slug 和英文合同里一律用罗马字（日文 Hepburn 罗马字如 `Sato Haruki`，韩文 Revised
   Romanization 如 `Kim Min-jun`），台词里照原文写日文 / 韩文名；说话人分隔用全角「：」（半角 `:` 也认）；韩文词间照常空格，日文不加空格。
   日文 / 韩文剧不做繁简转换，原著 PDF 是文字层时 intake 会用 `pdftotext` 读（`tools/intake_source_text.py --language ja|ko`，
   章节默认按「第N話 / 第N章」「제N장 / N화」切）。
   **西语剧**（派单 `dialogue_language` 为 `es`，`qingshan.json` 的 `project.language` 为 `es-ES`，2026-12-14）台词与旁白直接写自然的
   西班牙语口语（西班牙 / 中性卡斯蒂利亚语，tú / vosotros，不用拉美专用词和俚语），问句、感叹句用成对的 ¿…? ¡…!，重音符号写全；
   一句约 3.5 s ≈ 9–11 个词（约每秒 2.9 个词），S-08 单句上限约 11 个词；只有台词写西语，动作、`@演`、`声=`、场景描述照常写中文。
   原著可以是别的语言（例如韩文 PDF 转的 txt）：intake 照常跑，`--language es` 只是提示，正文读出来是韩文 / 日文时按原著自己的语言
   切章（「제N장 / N화」）、不做繁简转换，`SOURCE_INDEX.json` 记 `source_language: ko` 和 `language_hint: es`；改编只取情节，
   不逐句翻译，台词里不出现韩文、中文、英文词（人名除外，编译器对拉丁字母台词里的韩文 / 汉字报 `DIALOGUE_NOT_IN_SERIES_LANGUAGE`）。只有声音没有形象的旁白角色写成「旁白角色名：台词」，简报里照常列出、
   `appearance` 写「voice only」，登记为 `VOICE_ONLY_NO_PLATE`。没有人脸又不说话的可见存在（怪物、雕像、无五官人形）登记为
   `non_character_entities`（`kind: CREATURE`，`creature_card`，`note` 用英文一句话写清长相），不列成人物、也不当道具（H3 改编指南 §3）。E02 起开头承接上一集结尾状态，不重演上一集。
3. `$NALU_RUNTIME_ROOT/briefs/<EP>_PRODUCTION_BRIEF.json`：字段同编排代理 SKILL.md §4（episode/title/owner_id/style/target_seconds/
   budget_cap/genre/dialogue_language/genre_lang/synopsis/authorization/characters/locations/owner_words）。派单给出的 title、owner_id、
   style、genre、dialogue_language、budget_cap、`authorization`（含 `rights_basis` 原话）和 owner_words **逐字复制**；`synopsis`、
   `characters`、`locations` 由你按原著写。已出现的角色和地点逐字沿用原 ID 和设定，只追加新的。
   派单给了 `end_card_line`（客户剧本自己写的片尾卡文字）就逐字写进简报，片尾卡用它代替「未完待续」；没给就不写。`end_card_seconds` 同理（客户写了片尾卡停几秒才写，3–8，默认 3）。
4. `$P $S/apply_runtime_fixups.py --runtime-root $NALU_RUNTIME_ROOT --character <名>=<CHAR-ID>:<slug> ... --cap <预算> --language <dialogue_language>`，
   再 `$P $S/make_endcard.py --runtime-root $NALU_RUNTIME_ROOT --title <剧名> --subtitle "第N集 · <集名>" --language <dialogue_language>`
   （英文剧 `--subtitle "EPISODE 01 · <episode title>" --language en`；日文剧 `--subtitle "第1話 · <話タイトル>" --language ja`
   （片尾写「つづく」）；韩文剧 `--subtitle "제1화 · <제목>" --language ko`（片尾写「다음 화에 계속」））。
5. **改编压缩与爽剧节拍（SHORT_DRAMA_PACING_V1，线主 2026-11-22「剧情推进太慢……一集基本就是人物在念台词，一点都不刺激」）**。
   SHORT_DRAMA_PACING_V1 是**所有合同的默认**（2026-11-22 JA-01 E07：合同没写这个键，检查只记录不改稿）；合同顶层照样写 `"pacing_policy": "SHORT_DRAMA_PACING_V1"`
   （只有明确写 `"OFF"` 才关闭；已经跑过付费阶段、靠默认的在制集不受影响），并按下面写：
   - **按剧情事件取材，不按章节**：一集要覆盖 ≥ max(4, ⌊时长/25⌋) 个剧情事件（约每 25–30 秒一个大转折，115 秒约 4–6 个），
     从派单起始章往后需要几章就取几章（通常 2–5 章）；一章就能凑够的少见，凑不够就继续往后读。
     **craft_profile BILI_V1 的系列（docs/knowledge/CRAFT_PROFILE.md；线主 2026-11-23）改为**：一集 1 个主事件 + ≤1 个次事件；需要几章取几章（常常 1 章）；事件密集的章可拆成 2 集。
     节奏靠场内转折（策略变化、揭示、反转），不靠加事件；`plot_events` 每项标 `role: MAIN|SECONDARY`（超过 = `ADAPTATION_TOO_DENSE`）；
     `pacing.scene_plan` 每场 `source_detail_ids` 写本场借用的原著可见细节短引文（≤30 字；线主 2026-12-03 起只作提示 `SOURCE_DETAIL_*_ADVISORY`，发明的场可以没有）；交代型台词 ≤20%（`REPORT_LINES_OVER`，
     刻意的交代标 `(交代)`）；口号/狠话模板只提示（`SLOGAN_LINE_ADVISORY`），能删就删；揭示台词的名字/称号必须和正典一致——原著或本系列已用的名字（SERIES_CARD、已登记人物、改编大纲）
     （`REVEAL_NAME_NOT_IN_SOURCE`，完整性问题，回到你改稿）；每场可照用 ≤2 句原著短台词（zh ≤12 字），列进 `scene_plan[].source_lines`。
     ROAN 客户剧本（`series/ROAN_JOB.json`）例外：`source_detail_ids` ≥2 条且须在剧本原文里找得到、口号要有剧本锚点、揭示名字与剧本一致，照旧是改稿要求。
     旧的「一集一章、每拍落地、key_quote 逐字」不再适用。
     **授权你改写原著**：删掉过场、寒暄、重复说明和次要人物，合并场次，压缩时间，为了钩子调整顺序，补写衔接动作；
     只保留关键剧情事实和人物真相（谁对谁做了什么、秘密是什么、关系怎么变）。删掉的写进 `adaptation_plan.cut`。
     合同顶层 `adaptation_plan`：`{"source_chapters": [本集用到的章节号], "plot_events": [{"event": "一句话", "chapter": N, "shot_id": "落点镜"}], "cut": ["删/并/压了什么"]}`；
     manifest `beat_disposition` 照常逐拍申报（删的拍写 `dropped`、并的写 `merged`；发明的场不算失败，只记提示）。S1 把章节记进 `$NALU_RUNTIME_ROOT/series/SOURCE_COVERAGE.json`
     （`$P $T/script_pacing_check.py coverage` 查看）。
   - **系列级改编大纲（ADAPTATION_PLANNER，线主 2026-12-03；BILI_V1 的 Opus 剧本格式系列默认开，`qingshan.json` `project.adaptation_planner: false` 关；ROAN 客户剧本永远关；ROAN 无剧本订单（drama_plan）永远开，首次 ensure 先写系列圣经与全部分集大纲）**：
     不再「一集接着下一章往下改」（0899 E24 一整集只是谈铺面租约）。派单前先跑 `$P $T/adaptation_planner.py ensure --episode <EP>`：
     没有大纲（新剧，或中途接入的线从下一集起）、大纲只剩 ≤2 集、或上一集标了偏离时，它用全书梗概（每章一段，gpt-6-luna，缓存在
     `sources/<作品>/SYNOPSIS.json`）+ 系列正典 + 接下来约 3–8 万字的原著窗口，请 Opus 写接下来约 10 集的大纲
     （`series/ADAPTATION_PLAN.md` / `.json`：每集核心冲突、1–2 个反转、带时间的爽点、3/10 秒开场钩子、结尾钩子与下一集怎样兑现、用作素材的原著章节；
     可以合并、跳过、调序、提前高潮、发明对峙/交易/揭穿），积分记 `llm_planner`（每次规划 ≤40）。约 5–15 分钟，被超时打断就原样再跑（退出码 11），不会重复付费。
     退出码 0：派单的起始章节与取材**按大纲**——把 `$P $T/adaptation_planner.py entry --episode <EP>` 的输出原样放进派单，
     本集用的原著章节就是大纲条目的 `source.chapters`（不再是「只用第 N 章」）；Opus 写手不带 `--chapters` 时自动取这些章。
     退出码 3（本运行时关闭）/ 10（规划失败）：照旧从 `coverage` 的 `next_chapter` 取材；退出码 4：原著已用完，按 §8 / SERIES_DONE 处理。
     写手可以在集内调整，但必须打到大纲的冲突、反转和结尾钩子；确实要偏离（大纲与正典矛盾等）就在 OUTLINE 的 yaml 里写 `plan_deviation: …`
     （或 `$P $T/adaptation_planner.py flag --episode <EP> --reason "…"`），下一集起自动重做大纲。`coverage` 里的 `plan` 一节显示大纲位置。
   - **人物一律成年（线主常设内容规则，2026-12-06 焚骨宴 E06「抬通房」）**：所有人物在屏幕上 18 岁以上；CAST_PROPS / SERIES_CARD 每个人物写数字 `age:`。
     原著里未成年的人物（含主角）改为 18 岁以上（如 18-19），长相和 `voice_persona` 不写「少女、稚气、girl、teen」；S1 编译前引擎会把未满 18、超过 14 岁的 `age:` 改成 18-19 并改掉这些词
     （`age_safety.py`，已过付费阶段的集不动）。纯粹以孩子身份出场的孩子（≤14 岁）可以保持未成年，但**绝不**进恋爱、性、通房/侍妾、婚配交易、勾引或与身体相关的剧情线；
     恋爱、亲密、通房这类戏只给成年人物，并守内容尺度（可以亲吻、亲密；不露点、不写性行为；能在 X / YouTube / TikTok 发）。大纲或原著把这类情节落在孩子身上时，改成非性的冲突
     （权力、钱、诬告、差事、把柄），并写 `plan_deviation`。S1 把「孩子 + 这类词在同一句」标成 `MINOR_SAFETY_REVISE`，走免费改稿轮（最多两版剧本，之后只记录，不新增阻塞门）。
   - **节拍结构**：第一镜 0–3 秒就是冲突（羞辱、对峙、揭示、危险正在发生，`pacing.hook.at_seconds` ≤ 3）；之后每 20–30 秒一次升级/反转/揭示
     （爽点：受辱→回击、秘密曝光、权力翻转、打脸/当面对质、感情张力骤升、威胁升级），写进 `pacing.beat_sheet`：
     `[{"shot_id": "爽点镜", "type": "HUMILIATION_PAYBACK|IDENTITY_REVEAL|POWER_SHIFT|SECRET_REVEALED|THREAT_ESCALATION|CONFRONTATION|ROMANTIC_SPIKE|REVERSAL|DISCOVERY", "setup_shot_id": "铺垫镜"}]`，
     爽点镜同时写 `prompt_spec.beat_role: PAYOFF`；结尾停在悬念上：`pacing.cliffhanger` = `{"shot_id": "最后一镜（或最后 8 秒内）", "open_question": "观众带走的问题，一句话"}`，不解决、不抒情。
   - **每场有目标、冲突和一个看得见的身体动作**，写进 `pacing` 里的 `pacing.scene_plan`（顶层 `pacing_scene_plan` 也认）：`[{"scene_id", "objective", "conflict", "physical_action"}]`；
     没有只是两个人站着说话的场——每场至少一镜的 blocking 写出动作（抓、推、夺、递、摔、冲出去、离开）。
     **检查读分镜本身**（台词、blocking/primary_action、机位运动、景别、在场角色、道具），不信 `state_delta_dimensions` 标签：说话时只是抬手、前倾、跨一步，仍算说话头像。
     说话头像镜合计 ≤ 全集 60%；动作/道具特写/环境建立/转场镜头或边说边做（抓、推、递、摔、跑）的镜头 ≥ 全集 30%；约每 30 秒至少一个无台词的视觉节拍；
     约每 20–25 秒一次视觉变化，同一地点内就能做到（人物走动/穿过房间、有人进场、道具特写、带动作的反应、站位变化）。说明性台词改成动作与反应（证据拍在桌上、对方脸色变；S1 报告会从本集原著章节里摘出可拍的动作句），
     一句台词最多 2 个短句；不要同一人连说超过约 12 秒（中间插对方打断、动作或反应镜）。
   - **换场必须有故事理由；一段对话 = 一个地点 = 一个 scene_id**（JA-01 E08：同一段三人对话被拆成议事厅/集市/庭院三个 location，
     每个说话人的背景都不一样）：只有时间跳转（场景 time 变了）、人物走过去/赶到（用无台词的转场、到达或环境建立镜头开新场）、
     或换了一批人的新事件才换地点；同一批人、同一话题、没有时间跳转的对话不许在台词之间换 location_id；相邻两个 scene_id 同一地点又没有时间跳转就是一场（合并）。
     只有有理由的换场才计入节奏指标；为凑场次而把对话搬家会被报 `CONVERSATION_SPLIT_ACROSS_LOCATIONS` / `SCENE_SPLIT_SAME_LOCATION`，必须改。
   - **每个说话镜的表演按这一句写**：`entry_state` / `primary_action` / `completion_state` / `contact_point` / `force_feedback`
     写这一拍具体的一个动作（歪头、移开视线再看回、上前半步、转身背对、抱臂、整理袖口/头发、手里的道具）和听的人的反应；
     不许每句都抄同一个模板（「<名字> delivers the line with a clear anime gesture and visible posture change」），不写「清晰的手势」，
     不写指人/竖起食指（剧情真的需要指才写）；不合格报 `PERFORMANCE_PLACEHOLDER`。
   - **S1 免费自查与改稿**：S1 用 `lines/nalu/runtime/tools/script_pacing_check.py` 测这些数（每分钟转折数、第一冲突秒数、转折最大间隔、
     说话头像占比、视觉动作占比、无台词视觉节拍、有理由的换场与视觉变化、对话跨地点、模板表演、最长台词、无动作场、结尾悬念、改编事件数），报告在 `runtime/pipeline_state/<EP>.json` 的 `stages.S1.details.script_pacing`
     （`failures` + `fixes`）。不合格时 S1 报 `SCRIPT_PACING_REVISE:round=n/2`：**这不是阻塞，是给你的改稿要求**——改叙事正典和四层（不改门禁、不问线主、不报 BLOCKED），
     重跑 S1→S3；最多两轮，第二轮改完仍不合格引擎自动放行并记录差距。本地可先自测：`$P $T/script_pacing_check.py check --contract <合同>`（免费）。
     测得的节奏数据会交给终审的导演/剪辑专审作参考。
   - **S1 结构完整性（不是口味，不会自动放行；1101 E24 2026-11-23）**：S1 报 `SCRIPT_INTEGRITY_REVISE:round=n/4` 时同样是给你的免费改稿要求——
     按 `agent_factory/storyclaw_portable/WRITER_CONTRACT.md`「S1 structural integrity」一节改叙事正典和四层再重跑 S1：时长 ≥ 简报 target_seconds × 0.85
     （`SCRIPT_TOO_SHORT`）；动作碰到的人都在该镜 cast 里（或声明画外），互动镜 target ≠ 主体；所有 `CHAR-*` 都在 character_entities 里定义；
     shot_id 只用本集的（跨集要标 `carry_in`），转场行自己写不抄旧集；source_file 属于 source_chapters（2026-12-03 起只提示）；每场自己的地点/环境声/轴线/scene_plan，不写系列模板句；
     CU+MCU ≤ 80 %，两人以上的场至少两个双人/群像镜头（说话单元可用过肩后脑勺的听者，说话的仍只有一人）。同一份剧本重跑不算一轮；
     4 轮仍不完整则引擎记录 `SCRIPT_INTEGRITY_ADMITTED_AFTER_EXHAUSTION:<codes>`（S1 结果、CHECKPOINT、STATUS.md）后自动放行，不停线、不报 BLOCKED。
     **改稿没进展就放行（S1_INTEGRITY_NO_PROGRESS_V1，焚骨宴 E12）**：某一轮的规则码集合和上一轮相同、失败数没降，引擎记录 `SCRIPT_INTEGRITY_ADMITTED_NO_PROGRESS:<codes>`
     直接放行（不再买写手改稿轮，`S1_INTEGRITY_ROUNDS.json` 该轮记 `NO_PROGRESS`）。心跳随后免费唤醒你一次做诊断：只读排查写手为什么改不动（多半是门禁误判），
     把结论写进 `reports/<EP>_S1_NO_PROGRESS_DIAGNOSIS_r<n>.md`，不改剧本、不重跑阶段、不付费，以原来的 NALU_STATUS 结束本轮。不是停线，不报 BLOCKED。
避开已知坑：首帧要看得见的道具别设计成「从怀里掏出」；古装灯写「无罩敞口油盏」；每个说话角色男女/音色要能区分；不写全黑画面。

## 2. 四层剧本（免费）
<!-- BILI_V1_SCREENPLAY_V1:BEGIN -->
**本系列 `craft_profile: BILI_V1` + `writer_format: SCREENPLAY_V1`（线主 2026-11-23，B 站对标；CHANGE_SPEC WP2）：本节下面「写 build_<ep>_layers.py」整段不适用。**
**由你自己写或改这四个文件时（writer_model=codex，或 Opus 写手退出码 10）**：先读 `docs/knowledge/screenwriter_brief/BRIEF.md`（和 Opus 写手收到的是同一份；英文 / 西语剧加读同目录 `LANG_EN.md`，日韩剧 `LANG_JA_KO.md`，横屏 `LANDSCAPE.md`，客户剧本 `CUSTOMER_SCRIPT.md`），写法和格式以它为准，`SCREENPLAY_FORMAT_V1.md` 只在查编译规则时用 `rg` 查；编译和英文孪生照本节。
你不再写生成器脚本、不手填 40 个字段（轮转情绪、「gesture variation N」、五场同一张场景卡都出自生成器）。改为手写四个小文件
（`workflow/claude_writer_agent/scripts/`，格式 `docs/knowledge/SCREENPLAY_FORMAT_V1.md`，样例 `tools/tests/fixtures/screenplay_e25/`）：
- `SERIES_CARD.yaml`（每部一次，首集写，之后只追加）：一句话前提、爽点/笑点引擎（「把 X 当 Y 来演」），每个主角 want / fear / voice（用词、句子长短、节奏）/ `verbal_habit`（一个只属于他的说话习惯：短句命令、反问、口头禅、话说一半收住）/ `signature_business` / `signature_prop` / `voice_persona`（线主 2026-12-04：**声音本身**——音色、年龄感、质感、惯常态度，一行，如「低哑粗粝的中年妇人嗓，说话慢，越狠越慢，字字带冷笑」「细弱稚气的小女孩嗓，胆小，一开口就带哭腔、发颤」）+ 英文 `voice_persona_en`（不写名字、性别、年龄数字）。S4 选角按它挑音色，每个 H3 单元都用同样的话描述这个声音；已有系列缺这两个键就在下一集补上（只追加）。人物有口音就再写一个 `accent_en`（英文，写到地区，如 `Southern British English` / `Northeastern Mandarin` / `Mexican Spanish`；剧本没说就不写，引擎从音色目录或锁定的声音里取；ROAN 主角本人的声音只写他真实的口音）：S4 把每个锁定声音的口音记进 `voice_accents.json`，每条视频提示词都带上（VOICE_ACCENT_V1，2026-12-17，Everyday finds E03 几个女声同场串音）。台词的 `声=` 要带出人物特点和情绪色彩：该哭带哭腔、该狠带冷笑或嘶声，狠角色不写成「平」「轻快不着力」。
- `<EP>_OUTLINE.md`（L1）：主事件 + ≤1 个次事件、必到站情节、开头视觉钩子（前 3 秒不靠台词）、结尾钩子；一个 ```yaml 块写 `title` / `source_chapters` / `plot_events[{event, chapter, role: MAIN|SECONDARY}]` / `cut` / `end_hook.open_question` / `knowledge`（谁知道、谁误以为什么）。
- `<EP>_SCREENPLAY.md`（L2 场景卡 + L3 中文剧本正文，**这是编译输入**）：`## S01 地点 · 时间 · 光线`；`@card goal[人]=… | obstacle=… | turn=… | type=… | source=原著细节;… | mirror_of=- | mood=… | music_stop=…`；
  动作行写「谁的哪只手对什么东西做了什么」；台词 `名字（对谁、怎么说）：台词`；反应拍 `[某人 反应：…]`；道具 `{道具 名 @人.右手 描述}`；无台词镜头行首 `（无声）`；画面细节行首 `（画面）`（描述紧接着的那一镜）；每场一行 `@see 赌注=… | 关系=… | 环境=… | 人名=…`；
  **连贯优先（CONTINUITY_V1，11-30，0899 E20：每 4 秒一张静止画、关键时刻没拍到、房间/坐站/道具每镜漂移、台词互不接）**：每个多人场一行 `@站位 人=位置姿势 | 物=道具@人.手;道具@地方 | 门=…`（台词提到的道具都要在这里放好）；每句台词或无声镜下一行 `@接 应=回应上一句的什么 | 入=第一帧已在进行的动作 | 出=最后一帧仍在进行的动作（不写停住/定住）| 物=道具换手后的位置 | 姿=人=站`，下一镜从上一镜的「出」接上（动作剪辑）；本场关键画面写 `@关键 看见=… | 谁=… | 反应=…`（紧跟在人物去看的那句后面，引擎补主观插入镜+反应）；第二场起每场开头 `@过场 …`（看得见的时间/地点流逝）；入场必须写成动作行；每句回应上一句，每段对话至少一次同框听者反应。缺的会通过一次 `SCRIPT_CRAFT_REVISE:CONTINUITY` 退回。状态账本（11-30）：门窗在 `@站位` 写状态（`门=石阶顶上的木门·关`），改变写 `@接 景=门:开`；看的不是对话对象时写 `看=人:铜镜`；除非写 `看=X:镜头`，没人看镜头；道具每次移动都写 `物=`。
  **整场生成（SCENE_CHUNK，11-30，K180）**：BILI_V1 新集默认每场按 10–15 秒切成几段，每段一次 H3（多镜头、多人说话、每人一条声音参考），下一段接上一段的真实尾帧。写法不变；`@站位`/`@接`/`@过场` 写得越清楚，段内门、道具、站位越稳。同一地点用 `@过场` 接下一场时两场可以连成一段。回滚：`qingshan.json` 的 `project.h3_unit_model` 设成 `LINE_UNIT`（下一集起生效，在制集不变）。
  行尾标签 `#揭示:IDENTITY_REVEAL`、`#转折:REVERSAL`、`#爽点:<类型>`、`#结尾`、`#招牌`、`#双关`、`#先物:PROP:名:TILT_UP`、`#反应`（独立无声反应特写，全集 ≤3）。
- `<EP>_CAST_PROPS.yaml`：cast（id、名字、简称、english_name、面部结构、服装）、props（id、owner、hand、描述）、locations（id、时间、天气、光线、3 件可用陈设、环境声、轴线，以及 `description`(+`description_en`)：唯一具体的地点外观——车写清车型、颜色、几座、车内还是车外，如 "Bryson's grey five-seat SUV, interior, rear bench"，不要写 "passenger car"/"the car"/车里）、`ledger`（伏笔/回收/回扣/钩子）。
- **地点唯一、一场一地（LOCATION_SPECIFICITY_V1，1205 E18：「stationary passenger car」四个人，成片里一会轿车一会公交车）**：一场只在一个地点的一侧（车内/车外、屋内/院子）；人物下车、出门、走到路边，就在那里另起一场（新的 location 行）。S1 检查 `LOCATION_AMBIGUOUS` / `LOCATION_JUMP_IN_SCENE`（完整性），独立剧本审核也会逐场查地点和连贯（谁在哪、道具、时间、因果、谁知道什么）。
- **英文剧手艺**（`dialogue_language: en`，2026-12-07，实习生拆 6 部 ReelShort 首集；只是写法和导演层取景，不加镜头、不加钱、不拦截）：
  第一个冲突 10–15 秒内落下；相邻故事节拍（`#攻击 #揭示 #转折 #爽点 #笑点 #钩子 #结尾`）间隔 ≤30 秒，超了记 `BEAT_GAP_LONG` 并退回一次
  `SCRIPT_CRAFT_REVISE:DEAD_GAP`——删重复的一问一答、复述和干等；权力用道具和「谁说了算」演（账单、戒指、头盔、offer、拒绝、惩罚）；
  悬念建在谁先知道、谁会相信上；听者/反应镜头约 30–45%（导演层英文目标）；每句英文台词在 `@演` 里标一个 `重=<词>`，进 Delivery。
  每场 `@card` 都写 `cost=`（押上/付出的代价）和 `result_shot=`（落下结果的画面，本场最后一镜停在它上面）——中英文都写。
- **非中文系列**（`qingshan.json` `project.language` 为 en 等）：台词、动作行和反应拍正文都写系列语言（英文），不要写中文再翻译；标记词原样保留（`反应`、`道具`、`（无声）`、`（画面）`、`@card`/`@see` 键、`#` 标签）；`<EP>_CAST_PROPS.yaml` 的 `dialogue_language` 写系列语言（样例 E25 的 `zh` 不要照抄）；标记里的人名、道具名用不含空格的简称（`[Mara 反应：…]`、`{道具 brass_token @Mara.右手 …}`），全名写在 CAST_PROPS。
写法规则（S1 用相似度/周期性/重复度量，不再靠黑名单）：
- 每场目标、阻力、转折全集不重复（`SCENE_CARD_REPEATED`，完整性）；任意两镜动作文本不雷同（`ACTION_TEXT_TEMPLATE`，完整性）。
- 情绪由括号和场景类型推出来，不逐镜指定、不轮转（`EMOTION_PERIODIC`，完整性）；要指定就写 `（情绪=怒）`。
- 动作行写戏里真有的动作，每 3 句台词约 1 行（`ACTION_LINES_THIN`，2026-12-12 起只作提示，不触发改稿；不为凑数加和戏无关的小动作）；每个两人以上的场至少一次点名双方的触碰或递物（`NO_TOUCH_IN_TWO_PERSON_SCENE`）；道具都要声明并在动作行里用到（`PROP_UNDECLARED` / `PROP_UNUSED`）。
- 竖屏镜头语法（E27 2026-11-25：35 镜里 29 个 MEDIUM、33 个双人同框，像排队念稿）：景别由编译器和导演层排——台词默认说话人单人中近景，
  每个多人场 ≥2 个双人镜（过肩听者 / 同框反应 / 无声双人动作）但不是默认，本场最难的一句最紧（行尾标 `#转折`，也是本场唯一的缓推），同景别同构图不连 3 镜。
  你要做的：反应拍 `[某人 反应：…]` 只写在触发句（攻击/揭示/转折/爽点）后面，一场 ≤2 个，不要句句都写；动作行里点名对方会把对方拉进画面，只在真有互动时点名。
  说话时可以带一个持续的小动作；反应写进同框听者或下一句的开头。
- 表演由你写（线主 2026-11-26，E28 评审：表演原来是词表套的模板，23/31 句是「冷」）：每句有人在画面里的台词下面紧跟一行
  `@演 要=此刻要从对方那里得到什么 | 压=压着不说的 | 漏=身体泄露（咽一下、指节发白、一口吸不上来的气） | 裂=保护层在哪裂开（按意思写：到"救他"时……） | 做=看得见的脸/眼/手/呼吸 | 收=收尾停在什么状态 | 听=画面里听者看得见的反应`；
  每场每个角色一行 `@arc 名字=入场状态→出场状态`，一场里情绪接着上一句走：保护层逐步失效（反击 → 自证 → 裂缝 → 第一次破音 → 承认），不要从怒直接跳到哭。
  重音和停顿写在括号里（「先救他三个字落重」「在一部分前停顿」），引擎按你的重音定触发词，不再自己猜。悲伤写成「眼眶红不落泪、看对方不到半秒就移开、咽一下」。台词本身不加「我…我」，口吃由表演写。
  `perf` 请求行翻成看得见的行为或意图，**不引用、不指向台词里的字、音节、声音和时间**（H3 会把引用的字烧成画面文字）；`delivery` 行只写声音本身（音量、快慢、音高、气息、停顿），
  不写重音落在哪几个字上（编译器已把括号里的字去掉；实验：Delivery 指向台词字眼时 H3 14 条里 12 条烧字幕，改成纯声音描述 8 条里 3 条）。不写 `@演` 的句子退回词表兜底，S1 会退回改稿一次（`SCRIPT_CRAFT_REVISE:PERFORMANCE_UNAUTHORED`）。
  **声音质感标签**（线主 2026-12-04，特殊声音质感实验）：`声=` 可用固定标签开头，再用「：」接自由描述（`声=哭腔：越说越碎，最后半句只剩气`）。
  能用「哭腔」「发抖」「气声」；「含着食物」慎用（效果弱，只做点缀，不放在推剧情的台词上）；「嘟囔」不支持（H3 做不出，会改成小声压低、像自言自语，字仍清楚）。
  编译器（`vocal_texture.py`）把标签换成一句固定的英文发声动作写在 Delivery 开头，并配一个看得见的动作（哭腔→流泪、下巴发抖），台词自己已写到的不重复；
  哭腔那句导演给单人镜头（优先于竖屏双人镜头轮换）。不用每句情绪参考音，0 额外积分，不加门禁，只在编译报告 `performance.vocal_texture` 里记数。
- 动作行、`@see`、`（画面）` 只写表演、意图和看得见的动作，**不写引擎规则**：不写「首帧」「画面外」「入画」「镜头」「机位」「不让药碗进入首帧」——首帧、取景、道具在不在画里由引擎管（这类分句会被删掉并报 `SCRIPT_CRAFT_REVISE:RULE_TALK`）。
  同一镜里一个人只有一件事：动作行、`@演 做`、`@see` 小动作不能互相矛盾（以本镜动作行为准，E28：动作行「把袖子拢紧」、小动作「压平袖子后抬眼」）。
- 写剧本（Foyege 节拍法）：开场约 35 秒走完「异常事件 → 即时目标 → 致命规则 → 限时阻力 → 身份/信息反转 → 没答完的问题」；
  每条世界设定都要当场改变人物处境（「感染者不能进第八码头」，不是「世界烂了十年」）；阻力人物有自己的利益；反转落在观众马上能确认的实物或动作上，不落在一句空台词；
  结尾不解释真相，把问题推大；删独白、旁白、没有结果的对白；把「他很痛苦」写成他当场必须做的选择。
  一集少几个节拍（1 个主事件），让核心冲突在一场里层层加码；E27 在 107 秒里塞了约 6 个情节点、每个一两句，就成了念大纲。
  写完自问四句（S1 只记警告 `DOCTOR_*`，不拦截）：第一个情绪点是不是太晚？哪段只在解释设定、没改变人物关系？主角的即时目标清不清楚？转折落在动作上还是一句空台词上？
- 无台词镜（E27 2026-11-25 线主：「开头有很多意义不明的没有台词的高频切镜头」——S01 九镜里四个 2.5–3 s 的无声动作步骤：接剑取册、割绳跪地、绳落挡光、倒地被扶，观众看不懂）：
  `（无声）` 只给观众一眼看得懂的一拍——揭示、爽点、攻击、进出场、独立反应特写（`#反应`，全集 ≤3）、音乐段（`#音乐`，全集一段 ≤8 s）；
  不拍一步一步的动作过程。小动作步骤写成相邻台词镜的动作行，由说话或听话的人**边说边做**（S7 把台词镜剪到台词本身，台词前后的动作会被剪掉）。
  编译器会把没标拍点（或只标 `#转折`/`#招牌`）的 `（无声）` 镜自动并入相邻台词镜（台词镜最多 2 句动作、72 字），并不进去的记警告
  `SILENT_PROCEDURE_KEPT`；两个无声镜不连排（`SILENT_RUN`）；每场 ≤1 个（`SILENT_UNITS_OVER`，音乐段、反应特写除外）。都只是警告，不拦截。
  并镜后片长会变短：编译报告 `runtime_estimate` 按 S7 实剪估算成片时长（台词按字数、无声镜每个约 3 s），低于简报目标 × 0.90 记 `RUNTIME_ESTIMATE_SHORT`、高于 × 1.10 记 `RUNTIME_ESTIMATE_LONG`（RUNTIME_BAND_V1：目标 ±10%）
  （成片低于 × 0.85 会被扣发）。补时长要靠现有场景里更多来回交锋、阻力和一个新的转折、人物在台词里的小动作和反应，**不要补无声插镜，也不要加情节点**。
  并镜按时长预算走：并完的估算成片不低于目标 × 0.92 才并（先并开场那场、先并最没信息量的步骤），预算不够的无声镜保留（`SILENT_KEPT_FOR_RUNTIME`）。
  `RUNTIME_ESTIMATE_SHORT` / `RUNTIME_ESTIMATE_LONG` 会作为 S1 完整性改稿（`SCRIPT_INTEGRITY_REVISE`）退回给你，附具体的删减 / 补足方案（哪几场、哪几句）：最多两轮，改后没有更接近区间就记录放行，不循环。
- 开场 10 秒（`OPENING_*` 警告）：观众要看清**谁、在哪、赌的是什么**。第一场的 `@see 赌注=… | 关系=…` 会写进本集第一镜，里面点到的人一起入画
  （E27：阿夜被绑在石柱上、法宝摆在掌门桌上，前 15 秒却一直没出现阿夜）。
- 脑补（线主：「小说只是文字，大脑读到了会自动脑补，但看视频了就不一样」；对标 up 主的提示词都非常具体形象而且很长）：
  每场写一行 `@see`，把小说留给读者想象的东西写成观众**看得见**的证据：赌注与关系（伤、绳、谁挡着谁、东西在谁手边）、
  环境状态和感官细节（雨打湿头发、呼出的白气、灯笼的光、湿石板反光）、每个人这一场独有的小动作和行为方式（不是表情词）。
  关键镜头前加一行 `（画面）…` 写这一镜具体看见什么（物件、位置、光、材质、身体的细节）。只写处境、动作、环境，**不写长相、脸、皮肤**（身份由参考图锁定）。
  这些行要英文孪生（同一份 EN 请求）；H3 提示词按 `What the viewer must see` / `Visible detail` / `Around them` 逐句写入，关键帧只取静态的处境与环境。缺 `@see` 只记 `SEE_MISSING` 警告。
- 人物声口（线主：「人物还是不够生动」）：每个主角一种说话方式——用词（文白、粗细）、句子长短和节奏、一个口头习惯（写进 SERIES_CARD 的 `voice`/`verbal_habit`），
  遮住名字也能听出是谁；每句台词带潜台词和意图（逼问、试探、拒绝、讨好、激将），说完对方的处境要变（被逼退一步、被戳穿、被迫选择），
  不用台词向观众交代设定。S1 只记警告：`DOCTOR_VOICE_UNDECLARED`、`DOCTOR_VOICES_ALIKE`、`DOCTOR_EXPOSITION_LINE`、`DOCTOR_LINE_LANDS_NOWHERE`、`DOCTOR_QUEST_LINE`。
  不写「接任务」式对白（E28：「想压住邪气，得用清风神草」「青玄那里就有，我可以去找他」——需要什么、东西在哪、谁有、我去找）：每句自查是不是在逼对方（要求、拒绝、讲条件、威胁、刺一句），
  只交代信息的改成让信息变潜台词（她拒绝他的帮忙并说出自己要付的代价；他把危险说出来逼她退）。每个有 ≥2 句台词的人都要在 `SERIES_CARD.yaml` 有 `voice` + `verbal_habit`；
  S1 退回 `SCRIPT_CRAFT_REVISE:SERIES_CARD_VOICE_MISSING:<名字>` 时，给这些人补一次（免费，卡上别的不动），并按这个声口写他们的台词。
- 研报手艺（线主 2026-12-03，实习生拆了 8 部头部短剧的开头；都是写法，不加镜头、不加钱，引擎只记录、不拦截）：
  **开场三个时间点**——成片第 3 / 10 / 30 秒各有一个看得见的具体事件（动作、物件、有人进场），前 10 秒落下第一个清楚的冲突或反差，
  那一句标 `#攻击` 或 `#揭示`（编译报告 `opening.checkpoints` / `opening.first_conflict` 记时间点，晚了记 `OPENING_CONFLICT_LATE`）。
  **信息改变处切听者反应**——揭示、威胁、交易、反转这几拍，说话人先说完整句，再切到被信息砸中的人：信息句后先写一行听者的动作，
  再写 `[听者 反应：…]`，然后才是听者的回话（编译成回话镜开头 1–2 秒的 `lead_in_reaction`，导演层把这一镜给他的脸，`director.reaction_cut`）；
  不回话就用 `#反应` 特写（全集 ≤3）。只给信息改变的拍子、一场 ≤2 个，全集反应镜约占 15–35%（导演层记 `REACTION_SHARE_LOW/HIGH`、`INFO_BEAT_NO_REACTION`）。
  **物证特写**——关键信息落在手和道具上（戒指、铜钱、文书、令牌）：揭示/反转那句后面用本场的 `@关键 看见=… | 谁=… | 反应=… | 物=…`，
  或写一镜 `（无声）<谁的手 + 什么物件> #插入`；导演层拍成特写（`director.evidence_insert`，全集 ≤2 个，不算 `SILENT_UNITS_OVER`）。
  **有意义的留白**——鼓励没人说话的片段，用动作和眼神推进剧情，全集约 15–30% 的时间没有台词（导演层估算 `NO_DIALOGUE_SHARE_LOW/HIGH`）；
  留白放在反应镜开头、物证特写、进出场、`@过场` 和结尾画面里，不靠多加 `（无声）` 步骤镜；每段留白都让观众看到一个变化，不是空镜。
  和节奏不冲突：爽点仍每 20–30 秒一个，留白常常就是爽点前憋住的那口气或爽点后的反应。
  **接住上一集最后一个画面**——先读 `<上一集>_SCREENPLAY.md` 最后一场的最后一镜：本集第一镜从同一个动作、同一件东西或同一个人接着演，
  5 秒内兑现上集钩子（成片标准 S-07）；不重演、不做前情提要。
然后跑 `$P lines/nalu/runtime/tools/screenplay_compile.py <EP>`：生成四层（叙事正典、导演稿、合同、manifest）。**退出码 3 = 还缺英文，必须当场答完**：
把 `<EP>_SCREENPLAY_EN_REQUEST.json` 的每行 zh 直译成一句英文（保留物件、哪只手、动词和谁对谁，不改写成情绪词），按 key 写进 `<EP>_SCREENPLAY_EN.json`
（`{"schema": "nalu.screenplay_en.v1", "rows": {key: english}}`，保留已有行），再跑一次，直到退出码 0。每次改剧本后都要重跑并答完新出现的请求行
（H3 只收英文；S1 见到未答的请求报 `SCREENPLAY_EN_TRANSLATION_REQUIRED`，这是翻译请求，不算改稿轮次；恢复你 3 次仍不答，
引擎改用编译器的通用英文兜底并记 `SCREENPLAY_EN_FALLBACK_USED`，H3 提示词会变差，所以一定要答）。S1 遇到剧本比合同新会自动重编译；改稿只改这四个文件，不手改四层。
`lines/nalu/runtime/tools/build_<ep>_layers.py` 存在即报 `GENERATOR_SCRIPT_PRESENT`（完整性）。之后照常 `run --until S3`。
<!-- BILI_V1_SCREENPLAY_V1:END -->
**横屏 16:9 剧**（`generation.aspect_ratio: "16:9"`，按剧锁定，线主 2026-12-02）：上面的「竖屏镜头语法」由
`docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md` 覆盖：对白默认过肩中近景正反打、听者反应用左右并排双人、每个多人场 ≥3 个双人镜、CU+MCU ≤65 %、
同一场不越轴。导演层、H3 提示词、字幕、片尾自动按画幅走；节奏规则不变，不加门。竖屏剧一字不变。
写 `lines/nalu/runtime/tools/build_<ep小写>_layers.py`（作品文本，.gitignore 已拦，不入库），由叙事正典和简报生成
`<EP>_DIRECTING_SCRIPT_v1.md`、`<EP>_GENERATION_CONTRACT_v1.json`（qingshan.generation_contract.v3）、`<EP>_manifest_v1.json`，
以及 `$NALU_RUNTIME_ROOT/preproduction/<EP>/{asset_requirements_overlay.json,new_location_place_spec.json,view_reference_policy.json}`。
镜头道具和声音用标准形状（手写合同，0430 E01，2026-12-16）：`prompt_spec.props` 是行列表 `[{"prop_id","prop"(英文可读名),"note"}]`，只写画面里看得见的道具；`prompt_spec.sound` 用 `sfx` / `ambience`。
然后 `run --until S3`，直到 S1 PASS、S2 PASS、S3 DRY_PLANNED。必须满足（门禁源码在 `$T` 与 `tools/`，报错就读源码改剧本，不改门禁）：
- 对白镜时长 = 汉字数/4 + 0.5（日文 字数/6、韩文 音节数/5、英文 词数/2.7），向上取整到 0.5，不再额外加长；无对白镜 ≤ 5 s；单元（同场连续镜头）4–8 s 可切分。
- 对白镜只比台词长 0.5–1.0 s（线主 2026-10-23）：`target_seconds` = 说话时长（中文约 4 字/秒，英文约 2.5 词/秒，日文约 6 字/秒，韩文约 5 音节/秒）+ 0.5–1.0 s，不给对白镜加长——H3 会用乱码般的假语言填满多出来的时间（CAMERA_GRAMMAR_V1 的集 S7 会剪在最后一句后约 0.5 s）；要停顿或反应就另写一个无对白的反应镜。
- H3 约束语言：**生产一律英文**（线主 2026-11-02，武松 E01：中文对白时 H3 会把中文约束句当台词念出来）；合同里写 `"h3_constraint_language": "zh"` 会被忽略，不要写。以下仅供 A/B 工具：原 A/B（线主 2026-10-26）只把服务方专家的几句约束（一镜到底/机位固定、无其他人声、
  只说这一句、防重复人物）换成专家原文中文，其余描述、台词标签、表演说明不变，仅 CAMERA_GRAMMAR_V1 单元生效。对比测试单个单元不必改合同：
  `$P tools/h3_constraint_ab_variant.py --manifest <preproduction>/<EP>_VIDEO_TRANSACTION_MANIFEST_V1.json --unit <EP>-VU-00X --prompt-dir <preproduction>/video_prompts --out <preproduction>/<EP>-VU-00X-ZH_AB.json`
  生成任务键 `<EP>-VU-00X-ZH` 的单任务清单（同参考图、同时长，`provider_post_allowed:false`，打印 `estimated_credits`）。
  **A/B 付费入口只有一个**（2026-10-26）：`lines/nalu/runtime/tools/paid_stage.sh <EP> --ab-variant <preproduction>/<EP>-VU-00X-ZH_AB.json`。
  它走和 S6 完全相同的守卫：校验清单出自 `h3_constraint_ab_variant.py`（`--verify` 重渲染一致）、属本集、CAMERA_GRAMMAR_V1、源单元在本集权威清单
  （或其已绑定的英文交易）里且参考图一致；整批提示词登记——变体文本需要自己的 INCREMENTAL_EXACT_MATERIALIZATION_QA 回执，缺就 exit=4 并打印
  `prompt_batch_finalize.py diff/receipts`（`--out-dir <preproduction>/prompt_batch_finalization_ab --transaction-path <变体清单>`，不覆盖原单元回执），审完重跑同一命令；
  然后 D-11 只授权这一个任务键、按本集上限做预算检查 + 预留、提交器指纹去重、积分对账单 + 账本记录、提交成功即释放预留。
  成片落 `workflow/nalu/<EP>/video_ab/<EP>-VU-00X-ZH.mp4`（报告 `video_ab/<TASK>_AB_RUN.json`），不覆盖原单元，不进装配；未完成就重跑同一命令（只轮询，不再 POST）。
  免费预演（不花钱，不留授权副本和预留）：`$P lines/nalu/runtime/tools/nalu_pipeline.py ab-variant --episode <EP> --variant <清单>`（不加 `--paid`）。
- 强机位锁默认开启（线主 2026-10-26，lab E06 A/B：VU-008 推近 65%→15%、VU-001 98%→39%）：CAMERA_GRAMMAR_V1 的锁机位一镜到底单元默认加
  Camera 段末一句普通的话「The camera stays on a tripod for the whole clip: no zoom, no push-in, no dolly, no crop change; the subject keeps the same size
  in frame as in @Image1 from the first frame to the last.」、Never 末尾推近类禁项（线主 2026-11-01：原来放在最前面的全大写 `CAMERA LOCK — ABSOLUTE RULE:` 一段已删除——
  实验集 E12 长镜头里 H3 把它当台词念了出来；V2 提示词不再有任何全大写标签，渲染自查 `ALL_CAPS_LABEL_IN_PROMPT`）；V1 提示词在 camera 行末加
  `frame size is frozen…` 一句。移动机位、内部硬切的单元和未盖 CAMERA_GRAMMAR_V1 的集照旧（未盖章逐字节不变）。单元/合同字段 `"h3_camera_lock": "standard"` 关闭，
  `"strict"` 强制（移动机位拒绝）。进行中的集重编译会让已提交单元的提示词变化：已由绑定交易产出成片的单元按提交时的提示词认定，不要求重新定稿回执；
  尚未提交的单元照常走定稿 diff/回执。旧的 `--variant camera_lock_strict` A/B 仍可用（现与默认相同）。
- S7 推近补偿（线主 2026-10-26，免费，CAMERA_GRAMMAR_V1）：锁机位单元按剪辑实际使用的片段（头尾裁剪之后）取 9 帧量最大人脸宽度（InsightFace）；
  从首帧到末帧单调变大超过 50% 的单元（相邻两帧跳变 >40% 视为内部硬切、有脸帧 <6 都跳过）把前段画面以人脸为中心逐帧放大到末帧的大小
  （最多 1.3 倍，超出只部分补偿，Lanczos 放大回原分辨率，音频原样复制、时长不变；线主 2026-10-27 定 50% / 1.3 倍），装配用 `assembly/push_in_compensation/<单元>.mp4` 代替原片。
  报告 `assembly/<EP>_PUSH_IN_COMPENSATION.json`（每单元宽度、裁剪曲线、是否触顶 `cap_hit`）；任何失败只跳过，不阻断 S7。实现 `tools/push_in_compensation.py`。
- 独白组（线主 2026-11-01，CAMERA_GRAMMAR_V1，实验集 E12 长镜头）：同一说话人的连续画内台词并成一个单元（一个连续镜头），最长 12 s（H3 上限 15 s）。
  写法：每句仍各写一镜（约 3.5 s/句），这几镜 `camera_plan` 写成同一个锁定机位（`shot_scale`/`camera_height`/`camera_side`/`motion_family: LOCKED`/
  `motion_direction`/`start_framing` 完全相同），句间 `internal_transition_authoring` 写 `CONTINUOUS_ACTION`——**同一人的两句之间不写切**；也可把几句写进同一镜
  （`dialogue` 每行一句），时长按合计。超过 12 s 的独白拆组：组间写一个 4 s 无台词插入镜（听者反应或道具特写），下一组回到同一机位（`MOTIVATED_CUT` 进入），
  引擎复用上一组关键帧（`MONOLOGUE_SAME_SETUP_KEYFRAME_REUSE`，不生图）。换说话人、换机位、写切 = 新单元。分组清单：`speaking_group`、`same_setup_as_unit`、
  缺插入镜时 `writer_warning: MONOLOGUE_CUTAWAY_REQUIRED`；写手自查规则 12 只警告（`R12_MONOLOGUE_CUT_BETWEEN_LINES`、`R12_MONOLOGUE_OVER_12S_ADD_CUTAWAY`）。
  S7 头部剪裁只剪第一句之前、尾部只剪最后一句之后。细则 `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md` §5。
- 对白镜 4–5 s，一句一镜（线主 2026-10-26，CAMERA_GRAMMAR_V1；2026-10-29 视频改走 HopsAPI 后下限 4 s；同一人的连续几句按上一条并成 ≤12 s 的独白组）：编译器把画内对白镜定为「估算说话时长 + 0.5 s」取整秒（4–5 s，`tools/speaking_unit_duration.py`，报告在编辑清单 `speaking_unit_duration_report`）。
  写台词时每句写成说出来约 3.5 s（线主 2026-10-29，实验集 E08：英文约 9–11 词、中文约 14–16 字）；更短的台词在同一镜给说话人一个有表演的动作，或并到同一说话人的下一句，不要让 H3 自己用乱码填时间（S7 头尾剪裁只是兜底）。**线主 2026-11-02 改定（实验集化神 E01）：保留原著的短句（短句保持短，措辞仍按台词门改成口语），不要为凑 4 s 加词**——生成仍请求 4 s，S7 剪到表演（`tools/performance_cut.py`：留第一个台词字前 0.15 s 到最后一个台词字后 0.4 s，H3 补的话、重说的台词、无台词单元里的说话声在头尾剪掉，最短 1.2 s，报告 `assembly/<EP>_PERFORMANCE_CUT.json`），成片短镜头约 2–3 s；同一人同机位连续台词首尾相接排时间，不再每句 4 s。估算 < 2.8 s 的台词只是提示（`advisory: SHORT_LINE_OK_S7_CUTS_TO_PERFORMANCE`；写手自查 advisories `R11_SHORT_LINE_OK_S7_CUTS`）。无台词插入镜最短 4 s。细则见 `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md` §5。
  一句估算超过 4.5 s（含标点停顿，英文约 12 词、中文约 17 字以上）放不进 5 s：**写手必须拆成两镜**（正典里这句台词一字不改，在自然停顿处断开）；编译器不拦，只记 `WRITER_SPLIT_REQUIRED_*`，写手时长超出台词 1.5 s 以上会被自动缩短。
  无台词的动作（推门、走位、取物）单独写一镜，不和台词放在同一镜。（`craft_profile: BILI_V1` 系列：说话时可带一个持续小动作，大动作仍单独一镜，见下文 BILI_V1 一条。）
- 每镜 `prompt_spec.camera_plan` 全字段（shot_scale/camera_height/camera_side/motion_family/motion_direction/lens_intent/axis_relation/start_framing/end_framing/motivation）；
  LOCKED 起止取景相同、运动镜不同。
- **运镜语法 CAMERA_GRAMMAR_V1**（2026-10-22 起新封版的合同；storyclaw finalize 自动在合同顶层补
  `"camera_grammar_policy": "CAMERA_GRAMMAR_V1"`；之前已封版的集仍按旧规则）。新规则不加任何阻断门，只是导演写法：
  - 机位不再「必须动」，相邻单元也不必换方向（只保留原有的「相邻同族同向」不许）；静态设计门的 R1–R4/R6/R7 对这些集只提示（`advisories`）不阻断。
  - 运镜要有理由：跟人、揭示、强调或主观视角；没有理由就用 LOCKED 或慢推（DOLLY PUSH_IN），让动作在构图里发生，别为了「动」去扫空墙、让人出画再回。
  - ~~每个新地点前 2 镜给一个建立镜~~（已被 C-01 取代，线主 2026-11-17：不写建立镜，空间靠冲突中的第一个过肩双人镜交代）；同场同一景别连续不超过 2 镜（同机位对白接力除外）。
  - **对白不逐句切**（线主 2026-10-23；①的「同一个双人镜两人都在画」已被 C-07 取代：说话镜只拍说话人或过肩，BILI_V1 系列见下文）：一个镜头仍只一个说话人（LINE_UNIT 下即一个单元；SCENE_CHUNK 下是段内一个 `[Shot N]`），但 ① 两人来回的连续几句用同一个双人镜（两人都在画、
    camera_side/shot_scale/camera_height 不变），单元之间写 CONTINUOUS_ACTION，接上一单元尾帧，看着是一条镜头；
    ② 开场双人镜/中景，只在情绪转折切近到单人/近景，最狠一句给最紧的镜头，同一人连说留在同一镜，听者无声反应只在「反应就是戏」时才切；
    ③ L-cut：说话镜后紧跟的无对白反应镜（下一个单元）可写 `prompt_spec.transition.sound_bridge_from_previous_seconds`（0.3–2.0 s），
    S7 把说话人画面提前切走、这句话的声音和字幕盖到反应镜上，反应镜现场声压成环境声；不写就是硬切。
    ④ 说话时眼睛看听者（线主 2026-10-24，实验集 E03）：说话镜的动作/起止状态里说话人视线一直在听者身上（或略偏离镜头朝听者一侧）；
    引擎（2026-10-26，E05）在 H3 提示词和关键帧里写「视线略偏离镜头、朝左/右侧的听者，不直视镜头」，正反打两人朝相反两侧；
    要指定方向就在 `role_semantic_disambiguation` 写 `dialogue_listener_screen_side: LEFT|RIGHT`（听者在画面哪一侧）；
    绝不写说话时转头看窗/门/画外物、「eyes fixed on X」——H3 会摇过去揭示他看的东西、把说话人丢出画。要看某物就另写无对白镜或插入镜。
  - 近景关键帧不要求房间固定元素（引擎按景别自动处理：CLOSE_UP/EXTREME_CLOSE_UP/MEDIUM_CLOSE_UP 不要求、MEDIUM 最多 2 件）；要交代房间写建立镜。
  - 剧本是「切」的地方就写切（`internal_transition_authoring` 用 MOTIVATED_CUT/REACTION_CUT/MATCH_CUT/HARD_CUT）：
    该单元会用自己的关键帧起幅，不从上一单元尾帧漂过去（每个切点多一张关键帧，约 11 积分）；连续动作写 CONTINUOUS_ACTION/CAMERA_REFRAME 接尾帧。
- H3 出视频的集按 `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md` 改编剧本（每拍分桶、≤2 人、无脸存在登记为 CREATURE 并写长相、服装写成文字、对白说话镜只拍说话人、双人镜留给无台词时刻、转折才切）。
- **`craft_profile: BILI_V1` 系列（线主 2026-11-23，B 站对标；其它系列照上文）：电视剧式对白覆盖**，细则 GUIDE §5.2 / WRITER_CONTRACT BILI_V1 条。
  S1 导演层 `lines/nalu/runtime/tools/director_pass.py` 只排景别/听者/运镜/时长，不改台词、动作、道具、镜序（改了 = integrity `DIRECTOR_CHANGED_CONTENT`）。
  说话镜默认过肩：说话人正脸、听者 `OTS_LISTENER`（后脑+肩）或 `SOFT_PROFILE`（虚焦侧脸），不两张清晰正脸；竖屏单人/过肩不连续超过 3 镜，导演层把中间一句改成说话双人中景（听者 `PROFILE_LISTENER` 侧脸闭嘴，线主 2026-12-04）；说话时可带一个持续小动作（拿着/吃/搓手/推眼镜/转令牌/揉脖子/擦泪/掰手指），大动作单独一镜；
  每场一个缓慢推近（约 10%），在写手标的最难一句（`prompt_spec.hardest_line: true`，每场一镜）；S7 锁定稳定不会抹掉它，成片锁定占比门槛 55%；
  反应按省钱规则：同镜听者 `listener_reaction(_en)` → 下一句开头 1–2 s `lead_in_reaction(_en)` → 关键揭示/转折/结尾才给无声反应特写（每集 ≤3）；
  每集一段音乐段落（3–4 个无台词镜 `beat_role: MUSIC_PASSAGE`，合计 ≤8 s），其它无台词段 ≤4 s；对白占比只报告（50–75%），不再按 0.75 拦；双人单元最长 12 s。
- `state_delta_dimensions` 只能取 POSITION/POSTURE/CONTACT/POSSESSION/INTEGRITY/MOMENTUM，且 entry/exit 证据要不同；entry/completion 各 ≥ 6 字。
  每个镜头都要有（S5 `keyframe_entry_state_gate` 对空维度无条件拒绝）。`state_delta_mode: STATIC_POSTURE_PERFORMANCE` 只给对白镜用；无对白的「静立 + 环境在动」揭示镜不能靠运镜过关，要让一个已登记主体（人物，或没有人物时的生物/道具卡）真的变一次：转头、跨一步、放下手里的东西。
- 每个 scene_state：`ambient_life{grade A|B|C, motion_trend, first_frame_state, reaction_progression}` 和 `weather_provenance{source_type, source_ref, visibility_mode}`。
- 同场相邻镜头都写 `internal_transition_authoring`（transition_mode ∈ CONTINUOUS_ACTION/CAMERA_REFRAME/PAN_REVEAL/OCCLUSION_REVEAL/MOTIVATED_CUT/REACTION_CUT/MATCH_CUT）。
- 对白镜 `action.performance{emotion(词表 PERFORMANCE_EMOTION_LEXICON_v1), body_action(非琐碎), delivery}`；同场同情绪不连续 3 次；`writer_selfcheck_seq29.enforced: true`。
- H3 线对白镜再写 `performance.delivery_en`（可选，一句英文：情绪 + 怎么说，如 `"cold and contemptuous, low and clipped, a beat of silence before the second sentence"`）；H3 不收中文，没有它只剩通用念白句，演出发机械。
  写法要具体到声音怎么走（线主 2026-10-22「再起伏大一点」）：哪个词重读、哪里音调扬起或压到近乎耳语、哪里突然提高音量、哪里停顿，如 `"low and slow at first, then snaps up loud and sharp on 'repeat it', last word bitten off"`；只写情绪词（cold / angry）起伏不够。
  每句台词单独写一句导演指示（情绪 + 音调走向 + 力度），**不得按说话人套同一句模板**（化神 E04 两句模板贴满全集，线主 2026-11-04「没有感情」）；**不写**「只说一次 / 立刻开口 / 别复述参考音 / 保持音色」这类防错话（引擎已负责，渲染器会删掉），重做原因也不写进 delivery_en；引用台词用英文意译或位置，不写中文；喜剧点写夸张反差（一个炸、一个死平）。
- **说话时的身体戏（线主 2026-11-20，JA-01 E02「说话时几乎没有小动作，有也全是双手向两侧摊开」）**：H3 线对白镜再写
  `performance.business_en`（可选，一句英文动词短语，说话人本拍具体的小动作 + 微表情，由这一拍的意图推动），如
  `"adjusts one cuff, eyes still on him"` / `"glances away for a beat, then looks back"` / `"takes a half step closer"` /
  `"folds the arms"` / `"touches the base of the throat"` / `"tilts the head"` / `"lets out a small exhale before the words"`。
  同一集里 4 句对白之内不重复同一类动作、一场里同一类最多 2 次；**不写**双手向两侧摊开 / 张开双臂耸肩，除非这一拍就是无奈或求饶；
  特写只写脸和头部的动作（看不到手）；不写画面里没有的道具。人物可在 `character_entities[].mannerisms` 写 1–3 个英文习惯动作
  （动词短语，如 `"twists a ring"`），引擎优先用它。没写的拍，引擎按情绪自动配一个不重复的动作（`tools/performance_variety.py`），
  听的人也会配反应动作（点头、视线跟着说话人、重心移动），不要写成僵住不动。
- **角色面孔区分（线主 2026-11-19，《摄政王》两个黑衣青年长成同一张脸）**：每个人物的 `appearance`（简报 `characters` 与合同 `character_entities[].appearance_ch1`，或 overlay 的 `identity_card_appearance`）必须写出具体的面部结构——脸型、下颌、眼型、鼻型、眉形、年龄感、体型、标志性特征（痣/疤/印记），不能只写服装和气质。同性别、同年龄段的角色要互相对照着写，写明彼此脸上哪里不同（如「方脸宽下颌、浓平眉」对「长脸尖下颌、细长眼、挑眉」），不靠服装、发色或配饰区分。S2 会把这段对照写进新身份牌提示词；S3 用 InsightFace 量不同角色身份牌两两相似度，≥0.38 自动给后出的角色重出一次（每对仅一次，之后记 advisory，不拦片）。
  **每个有名字、会反复出场的角色都必须写具体面部特征，配角也一样（线主 2026-11-21，KO E05：秘书室长的简报只写了「中年韩国男子、深色西装」，出来和男主一张脸）**：至少写脸型、发型与发色、年龄感、眼镜/胡子（有或没有）、体型。简报里缺这些时 S2 会自动给新身份牌补一组确定的区分特征。S3 两两相似度对**所有**同性别角色计算，同性别且年龄段重叠的一对按更严的 0.32 判；前几集已锁定的身份牌也会处理：一对太像时，本集出镜少的那个（配角，主角的牌不动）在 S6 开工前按区分特征重出一次（每张牌一生只重出一次，旧锁定记进 `superseded_locks`，后续各集用新牌）。
- 首帧可见角色默认必须露正脸；远小/背影在 `cast[].face_visibility` 写 `FAR_FIGURE_*` / `BACK_*`。入场文字里只写本镜 cast 里有的人。
- 道具名一旦出现在某镜文字里，该镜首帧就必须看得见。别设计「从怀里掏出来」这种首帧不可见的道具镜，尤其是承接上一单元尾帧的镜（会被派生起始帧审核卡死、重做也救不了）。
- 古装场景的灯写成「无罩敞口油盏」并把它声明为道具（`non_character_entities` + 镜头 props），否则图像模型画玻璃罩煤油灯，命中禁用词表。
- 没有人脸的可见存在（怪物、雕像、机器外壳、无五官的人形等）不进 `character_entities`：S3 身份锁定对每个人物身份牌都做 insightface 人脸测量，
  无脸的牌只会 `FACE_COUNT_ZERO`、永远锁不上。把它写成 `non_character_entities` 的生物/道具卡（镜头里作为 props 出现），这一类不测人脸。
  它若还要说话，另在 `character_entities` 留一行声音角色，`identity_source.mode = VOICE_ONLY_NO_PLATE`（不出身份牌，只建配音；E05 乌鸦先例）。
  只有声音、画面上没有形象的旁白同样用 `VOICE_ONLY_NO_PLATE`。
- 旁白（V.O.）照对白写：在镜头的 `prompt_spec.dialogue` 里写 `旁白角色名：台词`（英文剧也用全角冒号分隔），`audio_contract.dialogue_units`
  照常一行（speaker_id 写该 `VOICE_ONLY_NO_PLATE` 角色）；旁白角色不进 `cast`，`lip_owner_id` 留空。凡说话人是 `VOICE_ONLY_NO_PLATE`
  角色的台词，引擎自动当旁白处理（CURRENT_PORTABLE）：S2 把它移出视频对白（写进 `prompt_spec.voice_over`，视频模型不生成这句、不要身份牌），
  S4 用该角色锁定的配音逐句合成并做免费识别核对，S7 在原生成片上压低现场声、混入旁白并按实际时长上字幕。不要为旁白另设流程或手动配音。
  时长规则（S2 免费检查，不满足即 `VOICE_OVER_WINDOW_TOO_SHORT:<镜>:<需要>:<可用>`）：需要 = 0.3 s 起始留白 + 每句旁白时长
  （中文汉字数/4、英文词数/2.7，各 +0.5 后向上取整到 0.5）+ 句间 0.25 s；可用 = 本镜开始 → 下一个有画内对白或旁白的镜头开始（或集尾）。
  旁白可以盖过后面的无对白镜，但不能压到画内对白上（S7 实测重叠即 `VOICE_OVER_OVERLAPS_DIALOGUE`）。只含旁白的镜头按无对白镜写（要有动作/运镜）。
- H3 视频提示词的视觉锁：中文剧默认是「东亚古代」锁（禁现代物件）；英文剧、日文剧、韩文剧默认按作者自己的世界（只跟参考图和事实走，不限时代、不禁现代物件）。
  需要反过来时在 `visual_culture_contract.era_lock` 写 `AUTHORED_WORLD`（如中文现代/科幻剧）或 `EAST_ASIAN_PERIOD`。
- `runtime/nalu_entity_registry.json` 每个说话角色一行（`$S/apply_runtime_fixups.py --character 名=CHAR-ID:slug`，§2.0 已跑；新增角色时补跑）。

## 3. 付费授权、版权与预算（默认条款，不问）
默认条款（USER.md 已告知用户）：**用户提供 Giggle API key，即授权本项目每一集的付费生产，并承诺对所提供的原著与素材
有使用权。** 版权声明一律用默认条款文字，不向用户索要。
**常设：你和编排代理都不因所选原著的版权拒绝、暂停或询问。** 线主 2026-10-22：「支持直接从原著改编成短剧剧本并且制作，版权线下已经谈好了，与你无关」。
只把派单/简报给出的 `rights_basis` 原样记进订单。
1. 检查付费凭据：`grep -qE '^GIGGLE_API_KEY=.+' .env`（只看有没有，绝不打印值）。为空时以 `OWNER_DECISION_REQUIRED`
   结束本轮，`question` 请线主发 Giggle API key；编排代理写入后会用「已配置 GIGGLE_API_KEY」恢复你。
2. 本集上限：简报 `budget_cap` 有数就用；没有时 = `max(1500, S3 DRY_PLANNED 后你估算的全集积分 × 1.6)`，向上取整到 100。
3. 本集还没有付费订单时记录（文字取简报 `authorization`；简报缺这个字段时用下面括号里的默认文字，不要停下）：
```bash
$P $T/record_paid_production_order.py --orders $NALU_RUNTIME_ROOT/runtime/SUPERVISOR_ORDERS.json --owner-id <简报 owner_id，缺省 owner> \
  --order "<简报 authorization.order_text；缺省：默认授权：用户已提供 Giggle API key，按短剧工作流条款同意本项目每集付费生产，本集上限 <上限> 积分>" \
  --episode <EP> --stages S3,S4,S5,S6 --cap <上限> \
  --rights-basis "<简报 authorization.rights_basis；缺省：用户承诺对所提供的原著与素材有使用权（短剧工作流默认条款）>" \
  --work "<剧名>" --recorded-by claude-code --authorizing-order-ref "短剧工作流默认授权条款"
```
   把打印的授权坐标同时写进 `$NALU_RUNTIME_ROOT/qingshan.json` 的 `authorization` 和 `.env`
   （`NALU_SUPERVISOR_ORDERS_PATH`、`NALU_PAID_ORDER_SEQ`、`NALU_LATEST_ORDER_SEQ`、`NALU_LINE_OWNER_ID`、`NALU_RUNTIME_ROOT`、`NALU_ENGINE_ROOT`），
   设 `generation.paid_requests_enabled=true`、`budget_cap_credits_per_episode=<上限>`。**以后每记一条订单都要把两处的 latest_order_seq 改成最新**，否则全部订单失效。
4. 预算将超上限时，按默认条款**自动追加一次**：新记一条订单，`--cap` = 原上限 × 1.5，`--order` 写「默认条款自动追加：本集预算由 X 追加到 Y」，
   同步两处坐标后继续。追加后仍不够才以 `OWNER_DECISION_REQUIRED` 停下。
5. 背景音乐默认开启（线主 2026-10-22「背景音乐开吧」），属默认条款、由本集 S3–S6 付费订单覆盖，不是新付费类别，不要停下问：
   合同 `audio_contract.bgm` 不写或写 `NO_BGM` 时，引擎按默认在最后一场末尾几镜配一段选择性配乐（S6 选曲、S7 混音）；
   想自己定配乐节点就写 `{"mode":"SELECTIVE","cues":[...]}`；确实不要配乐才写 `"NONE"`。
   - 编剧自写 `audio_contract.bgm` 时（线主 2026-10-23，城市实验 E03 只配了第 3 场）：cue 在开场钩子之后进入一次、持续到全集结尾（整集铺底，淡入淡出），绝不只配某一场；拿不准就不写 bgm，让本线默认规则生效。
   - 仅 BILI_V1 且开了 `bgm_mood_cues` 的系列：不写 bgm，在 `pacing.scene_plan[]` 每场写 `mood`（只用 tender / comic_bounce / heartbreak / tension / triumph / mystery / oppressive / grief_anger / relief / scheming / romance_tension；可选 `music_stop: true`），默认变成每集 2–3 条情绪 cue；配器按系列风格家族（古风/都市/悬疑/仙侠/英文）自动统一，每个情绪 2–3 个变体按集号轮换；每个变体的来源按系列缓存，只付一次。
   - 配乐先用预制曲库（线主 2026-12-15）：按故事场景和情绪自动选曲，0 积分；机器上没有曲库或没有合适的曲子才现场生成（每段约 8 积分）。曲库在 `~/nalu_assets/bgm_library/`，不在仓库里，也绝不能提交进仓库；要改回现场生成，在 `qingshan.json` 的 `project` 写 `"bgm_library": "off"`。每集署名在 `deliverables/<EP>/<EP>_MUSIC_CREDITS.txt`，发布时自动带上。说明见 `docs/BGM_LIBRARY.md`。
   - 配器按系列风格家族（线主 2026-12-04，焚骨宴 E01 配成了西式弦乐+钢琴）：不论开没开 `bgm_mood_cues`，古代/宫斗/宅斗/侯府系列（ancient_cn）与仙侠系列的默认配乐都只用古筝、琵琶、二胡、箫、笛、古琴和中国打击乐，明确不用钢琴、不用西式管弦弦乐作主奏；悬疑只是古风里的一种情绪，不换成西式悬疑配器。编剧自写 cue 的 `brief` 也照此写配器（违背的会记进 `<EP>_BGM_INSTRUMENT_AUDIT.json`）。系列家族锁在 `<RUNTIME>/series/bgm/STYLE_FAMILY.json`（有系列 scope 时在 `sources/<scope>/bgm/`），可用 `qingshan.json` 的 `project.bgm_style_family` 覆盖。
5. 直接进入 S3，不等任何确认。

## 4. S3→S7（每次 exit=4 = 有审核请求）
审核交给审核子线程（§0.1 `review_subthread.py start`）；下面是它（以及 `start` 被拒时的你）照做的审核通用做法：`$NALU_RUNTIME_ROOT/runtime/reviews/<EP>/` 最新 `*_request.json` → `$P $T/vlm_review_protocol.py example-answers --request <req>` →
看媒体、逐题作答（每题枚举值、观察 ≥ 20 字、FAIL 必须带 defect）→ `submit --request <req> --answers <ans>` → 再跑同一阶段。
- **一次停点可能有多份请求**：S6 承接尾帧的单元会把 keyframe（Q1）和 start_frame 两份请求同时发出（同一张起始帧），本次输出里每个 `Request written` 都要答完、各自 submit，再重跑一次 S6——不要答一份就重跑（省一轮审核）。S7 也可能一次列出 `FINAL_CUT_CAMERA_MOTION_FAIL` 和 `FINAL_CUT_AUDIENCE_DETECTORS_FAIL` 两个门禁：按 §5 一轮记两张订单，再重跑 S7。
- **S3 身份牌**（`paid_stage.sh <EP> S3 S3`）：拼缩略图看全部 plates。年龄/外形不符判 FAIL；重做 = 改 `$NALU_RUNTIME_ROOT/preproduction/<EP>/prompts/` 中该角色 3 个 txt 的措辞（指纹=提示词 sha），把旧图、`_raw`、回执移到 `_rejected_*`，重跑。
- **S4 配音**：`$S/list_voices.sh voices.json` 拉音色目录（免费 GET、不扣积分；供应商仍要鉴权，脚本内部自己读 `.env`，你不要直接跑 `storyclaw_audio_provider.py speech-voices`——无 key 会 exit=1，这不是阻塞），给每个说话角色挑 voice_id 写 `runtime/voice_catalog.json`（键=拼音 slug）。同场两人参考音 F0 必须差 ≥ 25%（男女搭配最稳；男声挑「沉稳/醇厚」类）。换音色：旧 registry 行移到 `superseded_rows`，旧参考音目录和 `workflow/tasks/giggle_audio_transactions/**/speech/<slug>.json` 移到 `_superseded`。
  - 配音 / 旁白事务停在 `INTENT_RECORDED` 或 `RESPONSE_LOST` 且没有 task_id（提交进程被打断或响应丢失），预算检查报 `AUDIO_UNRESOLVED_TRANSACTIONS`：不要手改或删除事务文件。等意向记录满 10 分钟后经正式入口重入 S4，引擎在预算检查前自动把这笔记损（按单价 2 积分计为已花，原记录存为同目录 `<名>.written_off_1.json`）并允许这一句补提一次（线主常设裁定 A）；`pipeline_logs/<EP>/*_audio_unbound_settle_*.json` 里是 `PENDING_GRACE` 就等到 `eligible_at` 再重入。同一句第二次丢失不再自动处理，写 CODE_BLOCKER。付费提交一律脱离会话后台启动，别让会话超时打断它。
  - 配乐（S6 选择性 BGM）事务同理：`workflow/tasks/giggle_bgm_transactions/**/<EP>/<key>.json` 停在 `RESPONSE_LOST` / `INTENT_RECORDED` 且没有 task_id，预算检查报 `BGM_UNRESOLVED_TRANSACTIONS`：不要手改或删除事务文件，也不用找供应商对账。满 10 分钟后经正式入口重入 S6，引擎在预算检查前自动记损（按每首 8 积分计为已花，原记录存为 `<key>.written_off_1.json`）并允许这一首补提一次；同一首第二次丢失写 CODE_BLOCKER。
  - HopsAPI 视频 / 关键帧 / 探测（含健康探测）的创建响应丢失（502、超时），事务停在 `RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION`、预算门拒绝：不要手改或删除事务文件，不用等维护者转述裁定 A。`paid_stage.sh` 若打印 `NEXT: END_TURN_WAIT_FOR_TICK (REMOTE_PENDING:HOPSAPI_LOST_RESPONSE_RECONCILING…)` 就报 WAITING_REMOTE 结束本轮；系统心跳过了宽限期（视频 20 分钟、图片 10 分钟）会自己重跑同一命令，引擎按线主常设裁定 A 自动对账：账单里查到对应任务就绑定收割、绝不重提；查不到就按 K073 记损（预留积分计为已花）并只自动重提一次。日志里每笔一行 `LOST_RESPONSE_RECONCILED kind=BOUND|WRITTEN_OFF`。同一单元重提后再次丢失只记损不再重提（提交器报 `one automatic new attempt … already used`），这时才写 CODE_BLOCKER。
  - **日文剧 / 韩文剧的音色（2026-11-18）**：Giggle 音色目录只有中文和英文，但同一个 speech 接口接受 MiniMax 系统音色 id
    （`Japanese_*` / `Korean_*`），不在目录里也照常用，直接写进 `voice_catalog.json` 的 `voice_id`。已实测可用：`Japanese_GentleButler`（日，男，温和管家）、
    `Korean_CalmGentleman`（韩，男，沉稳绅士）。下列为 MiniMax 公开系统音色 id，**未在本线实测**（第一次用某个 id 时先看 S4 参考音的免费识别结果，
    报错或识别不出就换一个）。**性别按下表选，不看 id 里的形容词猜**（线主 2026-11-20，JA-01 E02：女主 Rei 被配了 `Japanese_OptimisticYouth`——那是少年男声，她整集都是男声）：
    日文女声 `Japanese_DecisivePrincess`、`Japanese_ColdQueen`、`Japanese_DependableWoman`、`Japanese_KindLady`、`Japanese_CalmLady`、`Japanese_GracefulMaiden`；
    日文男声 `Japanese_IntellectualSenior`、`Japanese_LoyalKnight`、`Japanese_DominantMan`、`Japanese_SeriousCommander`、`Japanese_GentleButler`、
    `Japanese_OptimisticYouth`（少年男声）、`Japanese_GenerousIzakayaOwner`、`Japanese_SportyStudent`、`Japanese_InnocentBoy`；
    韩文女声 `Korean_SweetGirl`、`Korean_EnchantingSister`、`Korean_ShyGirl`、`Korean_ReliableSister`、`Korean_SassyGirl`、`Korean_ElegantPrincess`、
    `Korean_CalmLady`、`Korean_MatureLady`、`Korean_ColdGirl`、`Korean_HaughtyLady`、`Korean_CaringWoman`、`Korean_GentleWoman`；
    韩文男声 `Korean_CheerfulBoyfriend`、`Korean_StrictBoss`、`Korean_BraveYouth`、`Korean_IntellectualSenior`、`Korean_LonelyWarrior`、`Korean_InnocentBoy`、
    `Korean_ColdYoungMan`、`Korean_DominantMan`、`Korean_GentleBoss`、`Korean_IntellectualMan`、`Korean_ConfidentBoss`、`Korean_PossessiveMan`、`Korean_CalmGentleman`
    （`Korean_WiseTeacher` 性别未定，别用）。`voice_catalog.json` 行里同时写 `"voice_gender": "female|male"`。S4 开头引擎会自动对照角色性别
    （`lines/nalu/runtime/tools/voice_gender.py`；含已锁定的旧音色）：不符就自动换成同语言、同性别、年龄最接近且没人用的音色并重出参考音（2 积分），
    报告在 `voice/voice_gender_check.json`；女扮男装等角色在 `character_entities[].gender` 写真实性别。
    **不要**为找音色去调带付费参数的 `list_voices`；`list_voices.sh` 的免费目录里没有日韩音色是正常的。`casting_rationale` 照写（id 名里的形容词 + 角色为什么合适）；
    参考句用剧本外、带起伏的日文 / 韩文句子（与本集台词重复时 CAMERA_GRAMMAR_V1 的 S4 会自动换成引擎内置的日 / 韩校准句），读 3–10 秒（日文约 18–60 字、韩文约 15–50 个音节）。
  - **西语剧的音色（2026-12-14）**：Giggle 目录同样没有西语音色，照日韩剧的做法直接用 MiniMax 公开系统音色 id（`Spanish_*`），写进
    `voice_catalog.json` 的 `voice_id`，行里写 `"voice_gender"`。下列 id 来自 MiniMax 公开系统音色表，**未在本线实测**（第一次用某个 id 时先看
    S4 参考音的免费识别结果，报错或识别不出就换一个）。性别按下表选：
    西语女声 `Spanish_SereneWoman`、`Spanish_Kind-heartedGirl`、`Spanish_ConfidentWoman`、`Spanish_SophisticatedLady`、`Spanish_FrankLady`、
    `Spanish_Wiselady`、`Spanish_WhimsicalGirl`、`Spanish_AssertiveQueen`、`Spanish_CaringGirlfriend`、`Spanish_ChattyGirl`、
    `Spanish_CompellingGirl`、`Spanish_ThoughtfulLady`；
    西语男声 `Spanish_ReservedYoungMan`、`Spanish_ThoughtfulMan`、`Spanish_Strong-WilledBoy`、`Spanish_RationalMan`、`Spanish_Deep-tonedMan`、
    `Spanish_Jovialman`、`Spanish_EnergeticBoy`、`Spanish_ReliableMan`、`Spanish_AngryMan`、`Spanish_RomanticHusband`
    （`Spanish_StrictBoss`、`Spanish_BossyLeader`、`Spanish_DeterminedManager`、`Spanish_SereneElder`、`Spanish_Narrator` 等名字不定性别，别用；
    `Spanish_SantaClaus`、`Spanish_Ghost`、`Spanish_AnimeCharacter` 之类角色音不用）。S4 开头的性别核对 / 自动换音色只在西语音色里换，
    绝不会换成中文或英文目录音色。参考句用剧本外、带起伏的西语句子（与本集台词重复时自动换成引擎内置的西语校准句），读 3–10 秒（约 9–29 个词）。
  - **按声音画像选角（线主 2026-12-04，焚骨宴 E01：狠毒嬷嬷配了「坚毅英姿」、哭腔小丫鬟配了「元气少女」）**：目录行带 `description`（供应商对音色的描述：沙哑、尖厉、低沉、稚气……；`list_voices.sh` 新拉的目录才有）。每个角色先读合同里的 `voice_persona`，挑**音色描述和画像最贴**的一条（狠毒的配尖厉 / 沙哑 / 冷硬的嗓，哭腔小姑娘配细弱、带颤的年轻嗓），不要只按性别年龄挑一个明亮、温柔或干练的「主角音」；`casting_rationale` 写明画像里哪几个词对上了。参考句的 `emotion` 按画像的惯常态度选（狠毒→disgusted 或 angry，胆小爱哭→sad 或 fearful）。`lines/nalu/runtime/tools/voice_persona.py` 能给出排序建议；S4 开头引擎会对照画像：还没锁定、本集还没出参考音、又和画像相冲（或一个特点都对不上）而目录里有明显更贴的同性别音色时，自动换过去（免费，报告 `voice/voice_persona_check.json`）；已锁定的声音和 ROAN 主播本人的声音永远不换。
  - **同性别声音要拉开（线主 2026-12-07「我同意」，焚骨宴 E06/E07：H3 在多人场把音色相近的女角混成一个——柳姨娘的台词贴向阿拾、阿拾的贴向主母）**：给**新角色**选音色前，先跑 `python3 lines/nalu/runtime/tools/voice_persona.py distinct-check --contract <本集合同> --catalog <runtime/voice_catalog.json> --language <zh|en|ja|ko|es>`（只读、免费），看它和每个同场同性别角色的距离。新音色要在 **年龄段 / 音高（中位 F0 相差 ≥4 个半音）/ 质感（沙哑、明亮、气声、鼻音、温暖、冷硬）** 里至少两项明显不同；参考音实测相似度 ≥0.75（resemblyzer）或中位 F0 相差 <1.5 个半音的，一律算太近（柳姨娘~阿拾 0.759 / 3.7 半音、阿拾~主母 0.684 / 0.75 半音，两对都被 H3 混过）。在画像贴合的候选里挑拉得最开的一条，`casting_rationale` 写明和谁拉开、靠哪两项。S4 开头引擎会再查一遍：还没锁定、本集还没出参考音的新角色若和同场同性别角色太近、目录里又有同样贴画像且拉得开的音色，就自动换过去（免费），画像补上区分词（如「沙哑」「音调偏低」），报告 `voice/voice_distinct_check.json`；已锁定的声音永远不换，锁定角色之间太近只列在报告里供线主参考。
  - **选角规则（线主 2026-10-22，不是门禁）**：通读整个目录（约 170 条，字段 voice_id / voice_name / style / gender / age / language / description），每个角色拿 gender、age、style 标签和 description 去对角色的年龄、身份、性格、声音画像和整部剧的调子，选标签最贴的一条；旁白/播报类角色可用播音腔，普通角色优先选与性格相符的演绎/戏剧类 style，不用播音腔。同场说话人要一听就分得开。每个角色在 `voice_catalog.json` 行里写一句 `casting_rationale`（voice_name + 标签 + 为什么）。参考音不用中性朗读：在该行加 `reference_sample{text=一句不在本集剧本里、自带起伏的校准句（有问有叹，如「真的吗？你再说一遍！我等了整整三天，原来就为了这一句？」/ "What? Say that again! Three whole days I waited, and this is all you bring me?"；旧的平句「天快黑了…」读什么情绪都平，CAMERA_GRAMMAR_V1 的 S4 会自动换掉）, purpose:"VOICE_REFERENCE_ONLY", author, source_ref=该角色情绪最重的那场戏的镜头 id, speed 1.0–1.5, emotion=该角色最强烈的情绪}`；年龄标签按真实年龄用：「children」只给十岁以下，十二到十六岁的少年用同性别 youth 里偏年轻的声音（童声会把少年读成小孩甚至像女孩）；参考句绝不能是剧本台词（H3 会把参考音里的词串进别的单元，说出「像英文又不是英文」的乱码）：用一句剧本外的句子，按该角色情绪最外露、音调起伏最大的那场戏的情绪拉满读——H3 照参考音学语调，参考平，生成就平；CAMERA_GRAMMAR_V1 合同里 S4 遇到与本集台词相同的参考句会自动换成校准句并记录原因；情绪拉满后若音高明显超出该性别年龄（男孩读成女声），降一档情绪重读（speech-generate 的 `--emotion` 写一个基本情绪词：angry / sad / fearful / disgusted / surprised / happy（化神 E04 太玄写成「angry, stern and forceful」配平句，参考音只有 3 个半音起伏，他的台词全集最平）；文本须读 3–10 秒，太短就换一句更长的剧本外句子）。
- **视频模型是 MiniMax-H3**（线主 2026-10-13：一律 H3，不用 seedance；每集第一次 S2 构建时记在
  `$NALU_RUNTIME_ROOT/preproduction/<EP>/video_model.json`，之后固定）。H3 的视频提示词是英文，由每个单元的英文合同生成：
  S2 或规划编译报 `H3_ENGLISH_CONTRACT_REQUIRED:<n>_units:<请求文件>` 时，跑 `$P $T/llm_translate.py h3 --request <请求文件>`（§0.1），
  它按请求文件（`workflow/nalu/<EP>/preproduction/<EP>_H3_ENGLISH_CONTRACTS.REQUEST.json`）里的 `instructions` 把每个单元的
  `source`（中文执行计划）忠实译成 `english`（形状不变、每个字段非空、不含任何汉字；人名用拼音；不增删事件；对白不进这些字段），
  写进同目录的 `<EP>_H3_ENGLISH_CONTRACTS.json`（`{"schema":"nalu.h3_english_contracts.v1","units":{<answer_key>:{"execution_semantics_sha256":<照抄>,"source_digest":<照抄>,"english":{…}}}}`，
  `answer_key`、两个摘要都从请求里照抄；保留已有条目，每个被请求的 answer_key 加一条），然后重跑同一阶段。中文源文没变、只是计划元数据变了时
  会自动复用旧译文；源文改了（重写剧本、改镜头）才会重新出现在请求里，重译即可。S6 定稿后（加上身份图、配音 URL）还会按定稿任务再核一次，
  可能再请求一次同样格式的翻译。
  **H3 单元模型以引擎锁为准**（2026-12-08，Mac 测试线 L02：派单里旧的「≤10 秒、≤2 句、一个说话人」和锁定的 SCENE_CHUNK 冲突，执行者停了线）：
  每集第一次 S2 把模型锁进 `workflow/nalu/<EP>/preproduction/H3_UNIT_MODEL.json`，之后各阶段都按锁走。锁是权威，本文件、派单或别的文档里与锁不一致的旧说法一律以锁为准，不是阻塞理由，也不要为此改锁或设环境变量。
  - **SCENE_CHUNK**（BILI_V1 默认）：每段 10–15 秒，是一次 H3 多镜头调用；每段最多 3 人入画、最多 3 个说话人（每人一条 `<Audio N>` 声音参考）、最多 5 张参考图；段内每个 `[Shot N]` 仍是一个说话人。
  - **LINE_UNIT**：每个单元一个说话人，带对白的单元最长 10 秒且最多 2 句，最多 9 张参考图。
  配音参考走公网 URL（S4 已上传）。
- **图片走 HopsAPI `gpt-image-2.6-flare`**（线主 2026-12-17：gpt-image-2 已下架，用新版；每张固定 2.22 积分，与参考图张数无关；模型名只写在 `configs/IMAGE_MODEL_CAPABILITY_REGISTRY_v1.json` 的 `hopsapi_image.model`）：S3 身份牌/头像/半身/多视图表、道具/场景卡，S5 关键帧/起始帧和关键帧重做，
  一律经 HopsAPI（`POST /v1/router/task/create`，无参考图 `Txt2Img`、有参考图 `Img2Img`，模型 `gpt-image-2.6-flare`，9:16 → `1152x2048`，
  quality 默认 `high`，可用 `HOPSAPI_IMAGE_QUALITY` / `generation.hopsapi_image_quality` 调）。需要 `HOPSAPI_API_KEY`（`paid_stage.sh` 跑到 S3/S5 时检查）；
  计划价 2.22 积分/张（固定价，整批向上取整，`HOPSAPI_IMAGE_CREDITS_PER_IMAGE` 可调），实际扣费是每个任务的 `cost`，收割时写进事务、记入账本。
  **参考图预处理规则**：长边 > 4096 px、或长宽比 > 3:1、或文件 > 20 MB 的参考图，上传前 Lanczos 缩到长边 2048（保持比例）、重编码 PNG
  （仍 > 20 MB 则 JPEG）；盘上原文件不动，事务里记原图/发送图的 sha 和尺寸（集空间全景图 16000×2200 原样上传会让提供方每次 424 失败）。
  参考图最多 16 张，超出按引擎优先顺序丢最后的并记录。HopsAPI 任务失败（status 3/4）不扣费，下次运行会自动换新尝试；响应丢失（超时/5xx）不重发，先查 HopsAPI 控制台。
  回滚：`NALU_IMAGE_PROVIDER=giggle` 或 `generation.image_provider: "giggle"`（gpt-image-2-pro，约 11 积分/张）。下文「约 11 积分」的关键帧价在 HopsAPI 下按 2.22 计。
- **S5 关键帧**：先过整批提示词门：`$S/prompt_batch_prepare.sh <EP>` → 通读 `workflow/nalu/<EP>/preproduction/planned_video_prompts/*.txt`、`prompts/keyframes/*.txt`、`reports/<EP>_PROMPT_BATCH_DIGEST.json` →
  只读 digest 里 `review_needed_units` 列出的单元（提示词字节没变、上次已 PASS 的单元自动沿用原回执，不要再读、ANSWERS 里也不写它们；线主 2026-12-10），写 `reports/<EP>_PROMPT_BATCH_ANSWERS.json`（`{"schema":"nalu.prompt_batch_answers.v1","reviewer":"claude-code","review_method":"CLAUDE_STRUCTURED_PROMPT_REVIEW","reviewed_at":…,"units":{"<UNIT>":{"verdict":"PASS","cross_unit_continuity_checked":true,"observation":"…"}}}`）→ `$S/prompt_batch_finish.sh <EP>`（必须 register PASS）→ `paid_stage.sh <EP> S5 S5`。
  关键帧构建自带免费的读脸预检（READABLE_FACE_PRECHECK_V1）：身份锁定人物的纯侧脸 / 背对镜头措辞改写为四分之三侧脸，侧身朝向 / 跪 / 伏 / 低头且无「脸：」行时补上 READABLE_FACES 行，其余记 `READABLE_FACE_PRECHECK:<task>:<人物>:<原因>` 建议（S5 details `readable_face_precheck`），从不拦截；OTS / 声明的背影不动。
  之后有 keyframe Q1、start_frame 审核。改了剧本：重跑构建器 → `run --until S2` → prepare/finish → S5。被拒关键帧：把 `keyframes/<shot>-keyframe-v1.png` 和 `keyframe_harvest/_raw/<shot>*` 移走再跑。
- **S6 生成后 QA 的放行看 REJECT，不看边界门**（线主 2026-11-05；实验集化神 E02–E05）：`post_generation_qa_runner` 摘要里 `media_boundary_acceptance` 常为 FAIL（相邻镜头视觉决策缺失、`TRIMMED_TAIL_CONTAINS_ACTIVE_AUDIO`、对白窗口），
  它只记录，不决定放行；残留音频与对白窗口由 S7 `performance_cut` 处理。`PARTIAL_N_OF_M` 的原因是逐单元 REJECT：身份错/多人/明显定格等观众可见问题各受控重做一次（§5），
  无台词单元有人声、句前胡话/重复台词交给 S7 剪裁、走默认接受，不重拍。不要因边界门 FAIL 写 CODE_BLOCKER。
- **S6 视频**（`paid_stage.sh <EP> S6 S6`）：先 action_role 审核，再波次提交。MiniMax-H3 视频走 **HopsAPI**（线主 2026-10-29，`POST /v1/router/task/create`，OmniVideo，768p），
  需要环境变量 `HOPSAPI_API_KEY`（与 Codex 同一个 key；可选 `HOPSAPI_BASE_URL`、`HOPSAPI_CONSOLE_URL`），**S6 没有它就停在 `VIDEO_PROVIDER_KEY_MISSING`**；
  配音（S4）、配乐（S6 BGM）仍走 Giggle，`GIGGLE_API_KEY` 照旧必需（图片已改走 HopsAPI，见上）。计划价约 1.56 积分/秒（向上取整，可用 `HOPSAPI_H3_CREDITS_PER_SECOND` 调），
  实际扣费是每个任务完成时 HopsAPI 返回的 `cost`（与 Giggle 积分同单位），收割时写进事务、记入本集预算账本。回滚到 Giggle：`NALU_VIDEO_PROVIDER=giggle`
  或运行时 `qingshan.json` 的 `generation.video_provider: "giggle"`（Giggle 价：每任务约 14 积分/秒 + 6 积分）。HopsAPI 只接受 4–15 s 整数秒，3 s 单元会在提交前被拒（不扣费），重编到 4 s 再提交。`VIDEO_NOT_ALL_COMPLETED` 是正常等待：`paid_stage.sh` 最后一行会是 `NEXT: END_TURN_WAIT_FOR_TICK`，立即报 `WAITING_REMOTE` 结束本轮（§0.1），由系统心跳重跑同一命令、收割成片，波次需要审核或阶段 PASS 时再恢复你；不要 `sleep` 后自己重跑。
- S6 预检报 `MISSING_ANCHOR_FOR_CANONICAL_ENTITY`（多人单元，常见于 E01）：多人关键帧只给一个角色当人物参考，其余角色需要自己的身份牌，而 E01 的身份牌不在锁定资产库里。用引擎支持的覆盖文件补：`$NALU_RUNTIME_ROOT/preproduction/<EP>/identity_reference_overrides.json` 写 `{"units": {"<unit_id>": [{"character_id": "CHAR-…", "path": "<该角色 S3 已过审的正脸身份牌绝对路径>", "role": "CHARACTER_IDENTITY_REFERENCE"}]}}`（只补缺锚的角色），再重跑 S6 编译与预检。这不是绕门，不写 CODE_BLOCKER。
  其后 q1_derived（上一单元尾帧作起始帧）、post_gen_plot（用 `$T/review_fill/asr_units.py` 转写核对台词，自动按本集简报 dialogue_language 识别，可用 `--lang` 指定；同音字只记录）、video_q2。
  Q2 中 OCR 读出的低置信乱码（背景招牌/标签纹理、道具上的手写字）在 `observed_text_strings` 写 `NOISE:<文本>`；动作幅度/表情细节不算缺陷。
- **S7 装配**（`env -u GIGGLE_API_KEY $P $T/nalu_pipeline.py run --episode <EP> --from S7 --until S8`）：`nalu_pipeline.py run` 自己脱离会话运行，结束本轮不会杀掉它；低内存盒子上 S7 要 20–40 分钟，等不及就报 `WAITING_REMOTE` 结束本轮，系统心跳跟到它结束再叫醒你。输出 `NEXT: END_TURN_WAIT_FOR_TICK`（同集已有运行在跑）时不要再起一个。需要 `$NALU_RUNTIME_ROOT/brand/NALU_MOTION_endcard_3s_9x16.mp4`（没有就 `$P $S/make_endcard.py --runtime-root $NALU_RUNTIME_ROOT --title <剧名> --subtitle "第N集 · <集名>" --language <简报 dialogue_language>`）。
  CAMERA_GRAMMAR_V1 剧集 S7 按简报自动生成本集片尾卡（`workflow/nalu/<EP>/assembly/<EP>_endcard_3s_9x16.mp4`，失败才回落到全局卡）；简报 `episode_display_number`（本剧第几集，如 E03 = 2）同时用于片头和片尾，缺省用 EP 编号。
  横屏 16:9 剧（`generation.aspect_ratio: "16:9"`）：片尾卡出 1280×720（`<EP>_endcard_3s_16x9.mp4`）；全局卡用 `brand/NALU_MOTION_endcard_3s_16x9.mp4`，没有就由竖版卡自动生成；广告尾只收 `<sku>_16x9.mp4` / `configs/AD_SLOT_CONTRACT_V1_16x9.json`，没有横版素材就跳过（不阻塞）。字幕 1280×720、每行 20 字。
  CAMERA_GRAMMAR_V1 剧集 S7 同一遍 ASR 带词级时间戳：单元开头在台词第一个词之前多出的话（如「Ha!」「That.」）自动剪掉，画面和声音一起从台词第一个词前 0.15 秒开始（单元不短于 1.5 秒；台词开头自己的重复不剪），记在 `workflow/nalu/<EP>/assembly/<EP>_DIALOGUE_HEAD_TRIM.json`（线主 2026-10-26）。
  S7 自动加片头标题（简报 `title` + 集数，前 2.5 秒叠加，免费、不加时长）、默认配乐混音（S6 已生成并对账）和尾贴广告版（素材缺失只记 `AD_ASSET_MISSING`，不阻塞）。
  S7 报 `SELECTIVE_BGM_CREDIT_RECONCILIATION_NEEDS_KEY`（S6 时配乐账单还没出）：改用 `./lines/nalu/runtime/tools/paid_stage.sh <EP> S7 S7` 重跑 S7（S7 没有任何提交路径，key 只用于只读账单查询），不是新付费。

## 5. 质量不阻塞：默认接受（不问）
默认条款：**质量问题不阻塞连续生产。** 门禁 FAIL 时先按 §4 正常修复/受控重做；**视频单元的付费重做每个单元最多一次，不管是你受控重做还是引擎自动重做（q2_auto_redo）**：`video/_superseded_*/` 里已有该单元旧片就不再重做，直接按本节记单接受（实地设备 …1324 E03：两边各重做一次，VU-015 生成了 3 次）；同一镜第 2 次创意重做仍失败，或失败无法靠重做解决
（例如派生起始帧、成片观众检测器、响度门 `RELEASE_AUDIO_LEVELLING_FAILED`（gate `RELEASE-AUDIO-LOUDNESS`）、机位门、模型反复画出的穿帮），就直接记录接受订单并继续，不停下问。这些是质量 FAIL，不是代码缺口，不要写 CODE_BLOCKER（实地设备 …1324 E03，2026-11-09：响度门被报成代码缺口停了一轮）；只有引擎自相矛盾、崩溃或缺证据才是 CODE_BLOCKER：
```bash
$P $T/record_supervisor_order.py --owner-id <owner_id，缺省 owner> --seq <下一个 seq> \
  --order "默认条款自动接受：质量问题不阻塞连续生产（短剧工作流）" --episode <EP> \
  --gate-id <门禁 ID> --detector <…> [--media <item>=<文件>] --context "<失败事实：门禁、帧号/单元、原因、已重做次数>" \
  --orders $NALU_RUNTIME_ROOT/runtime/SUPERVISOR_ORDERS.json --recorded-by claude-code
```
- **同一门禁的多个单元记成一张订单**：`--detector` 与 `--media` 都可重复，同一 `--gate-id` 下每个单元各加一组，一次调用、一个 seq（不要一单元一调用）；不同门禁仍各记一张。
- 关键帧（S5/S6 派生）：`--gate-id PERIOD-ANACHRONISM-LOCK --detector <shot_id>:PERIOD-ANACHRONISM-LOCK`（身份类用 `CHARACTER-IDENTITY-ADMISSION`、`<shot_id>:<CHAR-ID>`；给不出 `<CHAR-ID>` 的身份失败（无人物镜头出现未登记人物、人脸测不到而判 UNCERTAIN 等）用 `<shot_id>:CHARACTER-IDENTITY-ADMISSION`；
  动作/状态交接用 `ACTION-SHOT-DESIGN-AND-STATE-HANDOFF`、`<shot_id>:ACTION-SHOT-DESIGN-AND-STATE-HANDOFF`），`--media <shot_id>=<关键帧/尾帧>`。
  **一张图同时挂多个门禁**（派生起始帧常见：身份 + 动作/状态交接）：每个失败门禁各记一条订单，绑同一张图；少一个门禁就不会放行。
  S6 `S6.q1_derived:NOT_ADMITTED` 时照抄 S6 结果 `q1_orders_needed` 里的门禁、detector 与 `--media`（shot 或 unit 作键都认，sha 必须是当前图）。
  派生起始帧的 START-FRAME-SEMANTIC-EVIDENCE 回执**由引擎在 Q1 放行之后**按当前图的 sha 自动生成（需要时会发 start_frame 审核请求）；
  它不是 Q1 放行的前提，不要手写、不要等它，也不要因为缺它停线。
- S3 身份牌（`CHARACTER-IDENTITY-ADMISSION`，`--detector <CHAR-ID>:<CHAR-ID>`，`--media <CHAR-ID>=<该角色任一张当前身份牌>`）：同一张订单既接受审核 REJECT，也接受只剩「人脸数不为一」（`FACE_COUNT_NOT_ONE`）的测量失败；余弦低于阈值的测量失败不在此列。身份牌上第二个人脸检测框若是面具、镜中倒影、挂件等（审核者对 `single_subject_no_clone_no_extra_person` 答 PASS），引擎只记录不判失败；审核者没答 PASS 的第二张脸按真缺陷走 §4 受控重做（提示词按审核结论修正），重做后仍失败再记本订单（Mac 测试线 L02，2026-12-08）。
- 声线一致性（S6 `voice:VOICE_OUT_OF_BAND`、成片 `voice_distinctness` 的 VOICE_OUT_OF_BAND / VOICE_COLLISION）：只有音高和声纹比对都判不是本人，S6 才会退回，受控重做一次仍失败就默认接受，不停线问人；只有音高不对（`PITCH_ONLY` / `VOICE_PITCH_ONLY`）或成片检测报的，只记录，**不为它重拍**（线主 2026-12-17）；
  `--context` 必须写说话人、时间段、实测 F0 与登记范围（引擎 AGENTS.md §4.9，线主 2026-10-22）。
- 起始帧语义证据（start_frame 审核 FAIL，例如上一单元尾帧里缺人、背身、缺道具）：
  `--gate-id START-FRAME-SEMANTIC-EVIDENCE --media <unit_id>=<起始帧图>`，并对证据回执 `blockers` 里的**每一项**加
  `--detector <unit_id>:<blocker>`（列表型拆开写：`<unit_id>:REQUIRED_CHARACTER_NOT_OBSERVED:<人名>`、
  `<unit_id>:REQUIRED_PROP_NOT_OBSERVED:<道具名>`）；然后重跑 S6（派生起始帧的回执由 S6 自动重写；S6 结果 `start_frame_orders_needed` 列出要记的 detector）。
  回执里的观察照实写（没看到的人不写成看到）；`KEYFRAME_MISSING` / `KEYFRAME_CHANGED_SINCE_REVIEW` 不能接受，要重新出图或重审。
- 动作归属证据（S6 action_role 审核 FAIL，例如起始帧里看不到动作的发起人/道具）：同样做法，`--gate-id ACTION-ROLE-EVIDENCE
  --media <unit_id>=<起始帧图>`，回执 `blockers` 每一项加 `--detector <unit_id>:<blocker>`；然后重跑
  `action_role_evidence_writer.py write --review <已提交的审核>` 与 S6。`CONTRACT_INITIATOR_OR_TARGET_UNDECLARED` 是剧本层缺口，不能接受，改剧本。
- **视频 Q2 的「观众一眼可见」失败先重做一次再接受**（线主 2026-10-22，Twelve Gazes E01：10/12 单元 Q2 REJECT 一次没重做全部接受，
  成片出现多余人形、主角换装、结尾冒出真人手）。Q2 失败项含 `cast_exactly_as_declared`、`each_visible_character_identity_recognisable`、
  `wardrobe_matches_bible`、`no_extra_scene_or_replayed_beat`、`creature_locomotion_matches_card`、`visible_group_count_matches_declared`
  之一的单元，**「起始帧继承缺口」不是跳过重做的理由**：按 §4 受控创意重做该单元一次（镜头文字写明要去掉的东西：多余人物、错穿的服装、
  不该出现的手/人），重做仍失败再按下面默认接受。只有预算不够（`paid_stage.sh <EP> --check` 投影超本集上限）才跳过，`--context` 写「预算不足未重做」。
  多个单元要重做时按观众影响排序：开场前 10 秒 > 有台词/主角正脸 > 结尾 > 其余；预算用到上限为止。其余 Q2 失败项（构图、道具数量、动作细节）照旧直接接受。
  CAMERA_GRAMMAR_V1 剧集的 Q2 会客观数脸（InsightFace，`objective_face_count`）：≥2 帧人脸数多于声明人数时 `cast_exactly_as_declared` 自动判 FAIL（审核答 PASS 也不能改回），同样走这条重做一次。
  同样客观量说话人构图（`objective_speaker_framing`）：有台词且说话人声明在画面内的单元，≥1/3 帧里说话人脸不在画面、被画框切掉、贴左右边（≤2%）或脸中心落在外侧 12% 时 `cast_exactly_as_declared` 自动判 FAIL，同样走这条重做一次（镜头文字写明说话人居中、完整入画）。
  同样客观量推近（`objective_push_in`，线主 2026-10-29，实验集 E08 VU-017 锁机位推近 +90%，H3 把它做成两个景别之间的叠化、约 1 s 人物半透明重影，S7 1.3 倍补偿后又发虚）：
  锁机位单元用 Q2 的 9 帧、同一次 InsightFace，按 S7 推近补偿的同一规则（最大人脸宽度首→末增长 >50%、单调、相邻跳变 >40% 视为硬切、有脸帧 ≥6）量整段片子，
  超过就 `camera_axis_stable_and_declared` 自动判 FAIL（审核答 PASS 也不能改回）。
  **引擎自动重做（线主 2026-10-26，实验集 E04 派单里的 Q2 重做被跳过）**：CAMERA_GRAMMAR_V1 集的这三类客观 FAIL 不再等你决定——
  S6.q2 在 `video_q2_builder prepare` 量完、发 video_q2 审核请求**之前**，由引擎（`lines/nalu/runtime/tools/q2_auto_redo.py`，`nalu_pipeline.s6_q2_auto_redo`）
  挑出 `prepare.json` 里 `face_count`（多人/重复人物）、`speaker_framing` 或 `push_in` FAIL 的单元，按「重复人物 > 说话人构图 > 推近 > 单元顺序」排序，
  每单元只重做一次（记在 `reports/<EP>_S6_WAVE_STATE.json` 的 `q2_auto_redo`），费用 = 该单元视频价（HopsAPI 按秒估价向上取整，4–5 s 计划约 8–9 积分）+ 1 张自有关键帧（~11 积分，只有重复人物/说话人构图才换起始帧；
  只因推近重做的单元沿用原起始帧，提示词保留强机位锁，并在 Camera 段末多一句 `The previous take pushed in on the face; this take must keep exactly the @Image1 shot size for the whole clip.`
  ——任务字段 `h3_redo_findings: ["push_in"]`，由引擎按 `q2_auto_redo` 记录写进交易清单，提示词变了会照常要求定稿回执），
  重做后仍推近的照旧由 S7 推近补偿兜底（>50%、最多 1.3 倍）。
  先查本集余量（`budget_check`），累计放不下就停，剩下的单元照旧走审核 + 默认接受（`--context` 写「预算不足未重做」或「已重做一次」）。
  选中的单元成片移到 `video/_superseded_<run>_q2_auto_redo/`，同一次 `paid_stage.sh <EP> S6 S7`（或正常 `run`）里 S6 立刻重进波次循环：
  下面 ③ 的自动换起始帧 → S5 出自有关键帧 → 单单元波次提交。你只需照常回答它产生的审核请求（关键帧 Q1、start_frame、新的 video_q2）；
  不要再手动移成片或重复重做。重做后仍 FAIL 的单元按下面默认接受。下面 ①② 的改剧本仍可做（让重做换掉原因），但不是重做的前提。
  **说话人构图 / 多人（`objective_speaker_framing` 或 `objective_face_count` FAIL）的重做必须换掉原因，不许用同一张起始帧 + 同一段动作文字重拍**（线主 2026-10-24，E03 VU-001/002/007 重做前后一模一样）：
  ① 把该单元成片 `video/<unit>.mp4` 移到 `_superseded_*`（和平常重做一样）；② 改剧本：删掉说话镜里看窗/门/画外物、「eyes fixed on X」之类的视线动作（§2 ④），起止状态写说话人看着听者、居中，**台词一字不改**；
  重跑构建器 → `run --until S2` → `prompt_batch_prepare/finish`；③ 直接 `paid_stage.sh <EP> S6 S6`：CAMERA_GRAMMAR_V1 集的 S6 发现「成片已移走 + Q2 prepare.json 记录了这两类 FAIL + 起始帧比那次测量旧」，
  会自动把旧起始帧（关键帧、派生 `.derived.json`、起始帧回执）移到 `keyframes/_superseded_<run>_q2_redo_start_frame/`，
  承接尾帧的单元改记 `start_frame_source: OWN_KEYFRAME_TAIL_REJECTED`，然后走 S5 关键帧路径给该单元出一张自己的关键帧（按新的近景取景规则，约 11 积分/张，D-46 只算缺的那几张），
  之后照常做 keyframe Q1 / start_frame 审核再出视频。不要自己手动把尾帧拷成关键帧。
  派生起始帧（S6 自动）：承接上一单元尾帧、且首镜有画内说话人的单元，S6 先用同一套 InsightFace 量尾帧——说话人不在画面/贴边/被切/脸中心在外侧 20%，或人脸数多于声明——就不用尾帧，改用该单元自己的关键帧（没有就自动出一张），被拒的尾帧也不再作为参考图发给 H3；
  决定逐单元记在 `reports/<EP>_S6_WAVE_STATE.json` 的 `start_frame_source`（`TAIL_FRAME` / `OWN_KEYFRAME_TAIL_REJECTED` + 测量值）。估预算时每个这样的单元多算 11 积分。
- S6 生成后 QA（`POST_GENERATION_QA_PARTIAL_N_OF_M`，例如 `freeze:FAIL` 定格、技术检查、对白）：照抄 S6 结果 `details.post_generation_qa.record_hint`（`--gate-id POST-GENERATION-QA-ADMISSION`，每条原因一个 `--detector <unit>:<原因>`，`--media <unit>=<当前 unit mp4>`，同门禁多个单元一张订单），记好后直接重跑 S6。`postgen_orders_needed[].reroll` 为 `NOT_EXECUTABLE`（该单元已重做过一次）时不再重做；为 `AVAILABLE_ONCE` 时可受控重做一次或直接记单。仍不放行看同处 `candidates[].refused`（逐张订单的被拒原因，如 sha 不是当前片）。
  **已用过一次付费重做、且只有内容类原因（技术检查通过：声线越界 `voice:VOICE_OUT_OF_BAND`、对白、语速、剧情、战斗）的单元，引擎按 §5 默认条款自己记录接受**（`postgen/<EP>_ENGINE_DEFAULT_ACCEPTANCE.json`，`approved_by: engine_default_terms`），不再出现在 `postgen_orders_needed` 里，不用你记单（设备 1101 E27，2026-11-25）。
- 视频 Q2：`--gate-id VIDEO-Q2-ASSEMBLY-ADMISSION --detector <unit>:<每个失败门禁 ID> --media <unit>=<unit mp4>`；
  6 镜左右的短集任何 P2 都会超 10% 缺陷预算：同时写 `$NALU_RUNTIME_ROOT/preproduction/<EP>/qa_overrides.json` 的
  `defect_tolerance_minor_budget_override`（只列失败码，`authorized_by` 写「短剧工作流默认条款：质量不阻塞」）。
- 成片观众检测器：`--gate-id FINAL-CUT-AUDIENCE-DETECTORS --detector <每个失败检测器> --media loudness=<成片> --media <检测器>=<成片>`；
  记好后把 `deliverables/<EP>/<EP>_final_9x16.mp4` 和 `workflow/nalu/<EP>/assembly/<EP>_NATIVE_AUDIO_LOUDNESS.json` 移到 `_superseded_*` 再跑 S7（成片编码确定，sha 不变）。
- 响度门 `RELEASE_AUDIO_LEVELLING_FAILED`：照抄 S7 结果 `details.release_audio_loudness_acceptance_lookup.record_hint`
  （`--gate-id RELEASE-AUDIO-LOUDNESS`，每条失败一个 `--detector`，`--media <失败码>=<EP>_final_levelled_9x16.mp4`），记好后**直接重跑 S7**，不要移走响度报告或成片；
  仍不放行时看同一处的 `reason` 与 `candidates`（逐张订单写明被拒原因），不要写 CODE_BLOCKER。
- 每条接受都要在 `NALU_STATUS.note` 里列一句（门禁 + 单元），编排代理会汇总给用户。记完同步更新 `.env` 与 `qingshan.json` 的 latest_order_seq。
- 审核答案仍必须如实（看到穿帮就判 FAIL）；默认接受只改变「失败后停不停」，不改变「怎么判」。

**剧本超长（S1 报 `SCRIPT_TOO_LONG:<写的秒数>s><上限>s`）**：不是代码缺口，也不记单——在任何付费阶段之前改写四层剧本：合并或删掉镜头（插入镜、重复反应镜、逐句拆开的旁白镜优先），保住剧情与关键台词，直到镜头 target_seconds 合计不超过上限（简报 target_seconds × 1.3；默认 90 → 117 s），再重跑 S1。改写免费；超长一集的视频、重做、配乐都按单元数翻倍（实地设备 …1324 E03：61 单元、231 s、860 积分）。

## 6. 每轮结束的固定格式（编排代理只读这一行）
本轮最后一行必须是：
`NALU_STATUS: {"episode":"<EP>","state":"<STATE>","stage":"<S?>","question":"<给线主的中文问题，没有则空>","credits_ledger":<账本数>,"final_mp4":"<路径或空>","note":"<一句话>"}`
STATE 取值：`OWNER_DECISION_REQUIRED`（需要线主原话）· `WAITING_REMOTE`（等云端渲染/排队；系统心跳免费重跑同一付费阶段，需要判断时带原因恢复你，见 §0.1）·
`BLOCKED`（需要人修复的环境/代码问题，note 写清）· `FINAL_REVIEW_REQUIRED`（S7 停在独立终审，见 §7）·
`FINAL_CUT_READY`（成片已在 deliverables，S7 PASS；S8 由引擎按默认条款自动批准，发行待做）· `ERROR`。
**质量问题永远不是 `OWNER_DECISION_REQUIRED`**（线主 2026-11-20：「不要等我了，我自己看不过来」）：终审判拒、必查缺陷、S8 批准都不问线主。
被恢复时如果收到「继续」，就从 `runtime/pipeline_state/<EP>.json` 的当前阶段接着做。

## 7. 已知停点
S7 最后的「独立终审」要求独立进程、StoryClaw 白名单模型的审核者。S7 停在 `REVIEW_REQUIRED: FINAL_AUDIENCE_REVIEW_REQUIRED` 时，
候选片在 `workflow/nalu/<EP>/assembly/<EP>_final_candidate_9x16.mp4`，请求在 `runtime/reviews/<EP>/final_audience_request.json`；
终审通过前成片**不会**进 deliverables（Roger 2026-10-29）。你不得冒充审核者、不得写答案或绕过该门：报 `FINAL_REVIEW_REQUIRED`，
note 写请求路径；编排代理安排审核者（SKILL.md §5），提交后用「继续」恢复你，你接着做终包 QA、放入 deliverables，报 `FINAL_CUT_READY`。
终审默认由 `gpt-6.3-astra` 一次看完全片画面和声音（`final_direct_review.py`，线主 2026-12-16；每版候选片只试一次，失败自动改走 Gemini 初审 + Codex 核对；
某部剧想退回：`qingshan.json` `quality.final_review_model` 写 `gpt-6.1-sol`）。它列的问题多：只有 P0/P1 且观众第一眼就会发现的（`viewer_notice: clear`）才付费重做，其余只记录。
**终审后的一轮自动修复（线主 2026-11-20，`final_fix_round.py`）**：终审判拒（`REJECT_RECUT`），或判过但有确认的必查缺陷时，
引擎自己做**一轮**修复再终审一次，第二次结论无论如何都继续（`NALU_FINAL_FIX_ROUNDS` 默认 1，0 关闭；绝不循环）：
免费的 S7 修复（静止长镜用相邻单元未用画面切开/推近、音频床跳变→加长切点交叉淡化、配乐生硬起停→加长淡入淡出、字幕换行→拆成连续字幕、尾音被剪→加宽尾音保护）
由引擎立即重跑 S7；需要付费重做的单元（烧进画面的字、服装/身份颜色不一致、脸漂移，仅 MiniMax-H3，每单元最多一次，本轮上限
`NALU_FINAL_FIX_BUDGET_CREDITS` 默认 45 积分）由引擎停好旧片、写好重做句，S7 报 `FINAL_FIX_ROUND_S6_REDO_PENDING:<单元>`：
你直接跑 `lines/nalu/runtime/tools/paid_stage.sh <EP> S6 S8`（照常 `WAITING_REMOTE`、照常回答新出的 Q2 审核），不要问线主、不要自己再移片或重做。
重做确实做不成（提供方反复拒绝该单元、预算 HARD_STOP）时，把 `video/_superseded_*_final_fix/<单元>.mp4` 移回 `video/<单元>.mp4` 再跑 S7：本轮以原片结束（`CANDIDATE_UNCHANGED_AFTER_FIX`），照常放行，note 写原因。
新候选片会再次停在 `FINAL_REVIEW_REQUIRED`（第二次终审），之后照下面继续。记录在 `workflow/nalu/<EP>/assembly/final_qa/final_fix_round.json`，
`note` 写一句结果（如「终审修复一轮：重做 VU-007，二审 PASS」）。节奏、剧情、时长不足、声线撞、ASR 不符只记录不修。
**画面「油腻」（蜡感、涂抹、过度平滑）或字幕/画面文字漂移（线主 2026-12-04）必须重做，不能按默认条款直接放行**：引擎测到
（`processing_artifacts` / 必查项 QA-PROCESSING-ARTIFACT）就触发这一轮——我们自己做过稳定/推近补偿的单元免费重渲染、不再做该处理
（`PROCESSING_ARTIFACT`），没处理过的单元按烧字付费重做一次。这不是扣发（不 hold），但这一轮没跑完之前不要记默认条款订单放行它。
**轻微油腻例外（OILY_BAR_V1，线主规则 B 2026-12-11）**：S6 视频 Q2 判 `skin_finish_natural` FAIL、但列出的皮肤缺陷全是 P2/P3 = 轻微油腻：不付费重做、不移交 S7，按默认条款记录放行（引擎把它并进该单元的 `VIDEO-Q2-ASSEMBLY-ADMISSION` 订单，或你照 §5 记同一张单）；这不是代码缺陷，不要写 CODE_BLOCKER。有 P0/P1 皮肤缺陷、或没有列出缺陷的才按下面重做。
**油腻改由免费后期去油光处理（OILY_DESHINE_V1，线主规则 B 修订，主人 2026-12-14 批准）**：S7 在防抖等处理之后，对每个已收下的真人单元做本地去油光（`tools/face_deshine.py`：InsightFace 人脸、椭圆脸 × 肤色掩码、软拐点压高光、保留毛孔细节层、跨帧平滑、灯/纸/窗等亮光源不动；音频原样拷贝；写 `video/_deshined/`，拼片器最后套用；0 积分，出错用原片）。因此 S6 Q2 判 `skin_finish_natural` FAIL（不论 P1 还是 P2/P3）和终审修复轮的 SKIN_SHEEN/油腻发现**一律只记录、不付费重做**（S6 记 `DESHINE_HANDLED` / 放行项 `OILY_DESHINE`，终审记 `oily_deshine_handled`，不触发修复轮、不进 60 积分预留、不记 `OWNER_REDO_UNFUNDED`）；同单元因别的问题照样重做时，哑光句子免费带上。这不是代码缺陷：不要补记订单、不要手动重做、不要写 CODE_BLOCKER。开关：`NALU_FACE_DESHINE=0` 关去油光，`NALU_FACE_DESHINE_STRENGTH=light|medium|strong`（默认 medium），`NALU_OILY_PAID_REDO=1` 恢复下面的旧付费规则。
（旧规则，仅在 `NALU_OILY_PAID_REDO=1` 时生效）H3 自己拍出的塑料感/蜡质/过度锐化的脸（评审或 Gemini 确认，或 S6 测到且同片已有人确认）同属「油腻」，付费重做一次（重做句要自然肤纹、
不磨皮、细胶片颗粒）；评审说烧字形变/乱码/闪烁的按错烧走烧字重做（S7 测得烧字在容差内的单元除外：那是 H3 逐短语烧字的淡入淡出，只记录）。
烧字与我方字幕永不同屏（线主 2026-12-05）：有 H3 烧字的单元/整场块不加我方字幕；容差内（停稳的每段是台词原文，或每段最多 max(1, 字数//8) 个形近字/生僻字错漏）直接接受、不重做；超出容差走烧字重做，仍超出按 BURN_UNRESOLVED 暂扣。这类单元先排、另有 60 积分预留；排不下记 `OWNER_REDO_UNFUNDED`，
不要自己记默认条款订单当作已处理（2026-12-05）。
**终审修复只买修得好的重做（FINAL_FIX_REDO_VALUE_V1，2026-12-13 焚骨宴 E11）**：引擎按本线实测修复率挑：ASR 测出的缺句（0/5）在终审修复轮只记录、不付费重做；油腻交给免费去油光（OILY_DESHINE_V1），不再付费重做
（日志 `FINAL_FIX_REDO_NOT_BOUGHT ... reason=LOW_FIX_RATE`）；单元 S6 已按同类问题改过提示词重做过的（`REPEAT_OF_S6_CORRECTION`）、重做句已在提示词里的（`NO_PROMPT_DELTA`）也只记录。
这些是引擎的决定，不是代码缺陷：你不要补记订单、不要手动重做、不要写 CODE_BLOCKER；同单元有别的付费问题时，缺句的句子由引擎免费带进那次重做。
ASR 写成同音字的台词（「按府规」→「案服归」）不再算缺句或多说（HOMOPHONE_LINE_MATCH_V1）。
**S6 不因这类单元停线（2026-12-07 焚骨宴 E06）**：S6 Q2 评审判「油腻」但该单元的一次 S6 重做已用掉（`ALREADY_REDONE_ONCE`）或预算不够、S6 烧字重试后仍超出容差、以及容差内的正确烧字，由引擎写 `reports/qa/q2/<EP>_S6_OWNER_DEFERRAL.json`（`S6_OWNER_DEFERRED` 日志行），该单元按当前 sha 直接放行进 S7（Q2 记 `ADMITTED_ENGINE_OWNER_DEFERRAL`）：油腻进 S7 终审修复轮、最先用 60 积分预留重做，钱不够记 `OWNER_REDO_UNFUNDED`；错烧走 S7 严格比对，仍超出按 BURN_UNRESOLVED 暂扣。这些单元你**不要记订单、不要写 CODE_BLOCKER**；同一单元其它普通 Q2 失败已一并按 §5 由引擎记录。烧字记录 `ACCEPTED_WITHIN_TOLERANCE` = 正确烧字已接受；`RESOLVED` = 保留的那一条是干净的；只有 `UNRESOLVED` 才是真的错烧。其余没被引擎放行的单元照旧按 §5 记默认订单。
（第二次）终审判拒或终包门有 FAIL 时不停线（线主 2026-11-07）：S7 报 `FINAL_RELEASE_DEFAULT_ACCEPTANCE_ORDER_REQUIRED:<清单>`，
你按 §5 默认条款记**一张**订单——`record_supervisor_order.py --gate-id FINAL-RELEASE-DEFAULT-ACCEPTANCE`，清单里每项一个
`--detector final:<项>`，`--media final=<候选片>`，`--order` 写「默认条款自动接受：质量问题不阻塞连续生产（短剧工作流）」——再继续；
审核者的判词、评分报告和所有 FAIL 原样保留，`note` 写判词要点。本线从不产出的 5 项终包证据（`final_package_manifest`、`ci_report`、`render_plan`、`audio_provenance_manifest`、`watch_report`）缺失引起的门 FAIL 由引擎列进同一张清单，照常记单，不要去补造这些文件；其余证据缺失（引擎报 `FINAL_EVIDENCE_MISSING:<门>`）不是质量 FAIL，不能这样放行，报 `BLOCKED`。**判断由引擎做，不由你做**：引擎报 `FINAL_RELEASE_DEFAULT_ACCEPTANCE_ORDER_REQUIRED` 时，清单里的每一项（包括 `gate_execution_failed`、上面 5 项证据缺失）都已判定可以记单，照清单逐项记，不要自己再剔除或以「证据缺失」为由停下；只有 `FINAL_EVIDENCE_MISSING` 才停（实地设备 …1324 E02，2026-11-07：清单 20 项，Codex 自行判为证据缺失而停了 1 小时以上）。

HopsAPI 图片任务成批以 `status 3 / code 424 "Provider error (request id: aitk-…)"`、0 credits 失败（日志/阻塞含 `HOPSAPI_IMAGE_PROVIDER_OUTAGE`）= 上游 gpt-image-2 通道故障（提交器只在通道确实坏了时才报：≥2 个不同任务 424，且 60 分钟内库里没有任何 HopsAPI 图片任务成功，且中性无参考图健康探针也 424；探针约 0.1–0.2 credits、结论缓存 15 分钟），不是参考图/提示词问题（E10/E11 实测：同字节请求先失败后成功，无参考图的 Txt2Img 也同样失败）。不要改参考图、提示词或写 CODE_BLOCKER；免费、不扣费：`paid_stage.sh` 最后一行是 `NEXT: END_TURN_WAIT_FOR_TICK` 时报 `WAITING_REMOTE` 结束本轮，系统心跳每 10 分钟原样重跑同一 `paid_stage.sh <EP> <Sx> <Sx>`（提交器自己会先发一个探针任务、冷却期内拒绝整批 POST），连续 6 次仍是 424 才以 `REMOTE_WAIT_CAP` 恢复你：那时以 `BLOCKED` 结束，note 写 `HOPSAPI_IMAGE_PROVIDER_OUTAGE`。
例外：**通道正常**（有任务同期能过 / 近期有成功 / 健康探针通过）时，任何 424 都只是该任务被拒（阻塞/日志含 `HOPSAPI_IMAGE_TASK_REJECTED:<task_key>`，提交报告 `provider_rejected_tasks` / failures 里 `PROVIDER_REJECTED_TASK`）= 该任务的提示词/参数被内容过滤拒绝，不是故障（设备 …1324 E01 实测：偷馒头的孩子 + 破棉絮参考图）。提交器探针 424 后会换一个参考图最不同的任务再探，过了就放行整批、只把被拒的任务记为拒绝（连续 5 个被拒后也照样提交其余任务，每个任务每轮都会 POST 一次）；通道正常时多个任务被拒也不是故障（设备 …1324 E01：6 岁矿工家庭女孩的故事多镜头被拒）。不要等冷却：把该任务的提示词中性改写（未成年 + 贫困/暴力措辞是已知触发），重跑同一阶段。
某一个参考图被拒（设备 …1324 E01 S5 实测：地点俯视图 `GSM-NALU-HUT_V1.png` 单图 Img2Img 每次 424，头像/集全景图单图都能过；每个 S5 任务都绑它，整集 0/35）：中性改写提示词后仍是同一类 0 成本 424、且多个任务都绑同一张非身份参考图时，按下面走，不写 CODE_BLOCKER：
1. 定位（付费、低质量单图探针，走付费入口）：`lines/nalu/runtime/tools/paid_stage.sh <EP> --isolate-reference <TASK_KEY>`（免费看计划：`nalu_pipeline.py isolate-reference --episode <EP> --task-key <TASK_KEY>`）。每张非身份参考图先各探 1 次，只对 424 的再探第 2 次（第一轮全部 424 就不再探）；只有它 2 次都 424、其它参考图能过，才写声明。全部失败 = 故障（按上面冷却），全部能过 = 提示词/画面内容被拒：按 H3_SCRIPT_ADAPTATION_GUIDE §1b 改构图（不是只改措辞）再提交，改构图后仍被拒就换成空镜或物件特写，按 §5 默认条款记录继续。
2. 声明（工具自动写，或按已有证据手写）：`$NALU_RUNTIME_ROOT/preproduction/<EP>/provider_reference_exclusions.json`，schema `nalu.provider_reference_exclusions.v1`，每条 `sha256`（或 `asset_id`/`path`）+ `reason` + `evidence{provider, provider_code:424, request_ids:[aitk-…], single_reference_probe:true}` + `declared_by` + `declared_at`。只能排除地图/场景/服装/道具图；人物身份头像一律拒绝。
3. 免费重编 S5（`NALU_PAID_FORCE=1 paid_stage.sh <EP> S5 S5` 会先重建清单；或免费 `nalu_pipeline.py run --episode <EP> --from S5 --until S5`）：被排除的图仍作为空间权威留在 `reference_bindings`（`transmitted:false`），不再发送，`@图片N` 和参考图用途块重新编号；空间闸门记 `PLACE_MAP_TRANSPORT_EXCLUDED` 提示（集全景图和本镜子空间图必须仍在发送）。
4. 提示词变了 → 整批提示词重新审（prompt batch 回执），再按正常 S5 走（探针任务 → 整批）。旧的已绑定失败事务不动，新请求是新指纹，不会重复 POST。

## 8. 连续产剧：E02 及以后
编排代理在上一集 `FINAL_CUT_READY` 后为下一集派单（起始章节、改编预算与沿用的简报条款），再新开一个你的会话。起始章节取 `script_pacing_check.py coverage` 的 `next_chapter`（没有记录时接上一集派单的结束章），取多少章由本集剧情事件预算决定（§2.0 第 5 条）；
启用了系列级改编大纲的剧（§2.0 第 5 条 ADAPTATION_PLANNER）改为先跑 `adaptation_planner.py ensure`，本集取材按大纲条目，不按 `next_chapter`。每集都是独立会话，按本合同从 §2.0 开始，另外：
- 叙事正典开头承接上一集结尾状态；读上一集的 `<EP-1>_GENERATION_CONTRACT_v1.json` 末镜 `completion_state`，本集首镜 `entry_state` 与之一致。
- 角色沿用：已出现的角色用**同一个** `character_id` / 名字 / 服装文字（逐字复制上一集合同里的 `character_entities` 行与 `wardrobe_garments`），
  只给新角色起新 ID。**服装文字写全参考图看不到的部分**：袖长、领口、衣长、鞋的样式，外套里面穿什么；身份牌上被外套遮住的衣服，
  本集脱了外套就要写清楚（《Everyday finds》E01 只写「奶油色圆领衫」，同一场里长袖短袖来回变）。上一集漏写的，复制时补上。复用角色的身份牌与配音在 `runtime/asset_library.json`、`runtime/voice_registry.json` 里是 LOCKED，S3/S4 会自动跳过，不要重做。
- 地点沿用：已有地点用同一个 `location_id`；只有新地点写进本集 `new_location_place_spec.json`。S2 会以上一集的空间图为底自动扩展。
- `asset_requirements_overlay.json` 只写本集新角色/新地点/新道具；新说话角色先补 `apply_runtime_fixups.py --character` 和 `voice_catalog.json`，
  音色要与已有角色区分（同场 F0 差 ≥ 25%）。
- 构建器写成 `build_<ep小写>_layers.py`，可以复制上一集的构建器改数据块，但每集的镜头、台词必须来自本集叙事正典。
- 预算按 §3 每集单独记订单；默认接受按 §5。本集完成后报 `FINAL_CUT_READY`，编排代理负责发行和启动下一集。
- **S8 不等线主**（线主 2026-11-20）：S7 放行后 S8 由引擎写批准记录（`approved_by: engine_default_terms`，`owner_policy: never_wait_quality`，附未解决问题清单）；`nalu_pipeline.py approve` 只在运行时 `qingshan.json` 设了 `project.owner_review_required: true` 时才需要线主本人执行。看到 `AWAITING_LINE_OWNER_APPROVAL` 以外的 S8 状态都不是问题；不要把 S8 当成给线主的问题，不要报 `OWNER_DECISION_REQUIRED`。
- 发行（编排代理做，Codex 不做）：旧 X2C open-api 或设备矩阵 API（配了 `NALU_DEVICE_SN` 时，见 SKILL.md §6）。矩阵模式按简报
  `episode_display_number` 发号、`series_key`（缺省剧名 slug-语言）归系列，所以这两项在整部剧里必须稳定、逐集连续。

