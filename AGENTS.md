# AGENTS.md — 一个新代理怎样用这条生产线把一部新作品跑起来

本文件来自一条**真实跑通过 E01–E03**的部署（nalu 线，《夜无疆》改编，2026-09-09 → 09-15），
只写实际执行过的方式。写「已支持」的都在本仓库或它的伴生运行时仓库里有代码；
做不到全自动的一律标 **MANUAL_REQUIRED**（必须人做）或 **INTEGRATION_PENDING**（缺代码承接）。
读完本文件 + README.md 应能：部署、接入素材、把一集推进到每一道付费门前，并知道在哪必须停下来问人。

## 0. 我是谁，我能做什么

- 你是**生产线编排代理**（orchestrator）：写四层剧本、跑 S1–S8、做机器审核、记账、写回执。
- 你**不是**授权来源。付费、发布、版权、肖像、身份判定的最终决定属于**线主（部署者）**。
  引擎不核验版权与肖像授权；你只记录线主的声明（`rights_basis`），不替他声明。
- 每一步可被追溯：每份 QA 记录写明审核者身份（人 / 哪个模型），禁止虚假 PASS。
  缺依赖标 `ADAPTER_REQUIRED`，没跑标 `NOT_RUN`，跑了失败标 `CAPABILITY_FAIL` / `BLOCKED`。
- 钱的规则：`qingshan.json` 的 `generation.paid_requests_enabled` 与命令行 `--paid` 是**两把锁**，
  都开才会 POST；每集上限由线主定（nalu 线 8000 积分）；同指纹任务从持久事务存档恢复、永不重发。

## 1. 部署形态（一台机器，两个仓库，三个根目录）

| 角色 | 目录（本文用变量） | 内容 | 来源 |
|---|---|---|---|
| 引擎 clone | `$ENGINE_ROOT` | 本仓库：分阶段编译器、门、提交/收割/事务、装配、QA 工具、写手 v2 | `git clone` 本仓库；nalu 线跑在分支 `nalu-line`（= main + 补丁 e08–e20，见 §6） |
| 运行时工作区 | `$RUNTIME_ROOT` | `qingshan.json`、`sources/<作品>/`、`preproduction/<EP>/`、`runtime/`（编排器、线专属工具、runbook、登记表、账本、审核、状态）、`deliverables/<EP>/` | `qingshan init --workspace $RUNTIME_ROOT` 后跑 `lines/nalu/runtime/tools/bootstrap_runtime_root.py`（模板与空登记表随本仓库提供；**不需要**任何第二个仓库） |
| 引擎侧工作树（gitignored） | `$ENGINE_ROOT/workflow/nalu/<EP>/{preproduction,identity,voice,video,assembly}`、`$ENGINE_ROOT/workflow/tasks/giggle_*_transactions/<EP>/`、`$ENGINE_ROOT/workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json` | 引擎工具的既有路径约定 | 自动生成 |
| 写手状态（gitignored） | `$ENGINE_ROOT/workflow/claude_writer_agent/{SUPERVISOR_ORDERS.json,PROGRESS.json,MEMORY.md,scripts/}` | 线主指令（带序号）、进度、四层剧本 | 代理维护 |

环境与凭据：
- `$ENGINE_ROOT/.env`：`GIGGLE_API_KEY`（只在付费步骤注入：`set -a; source .env; set +a`；离线构建器**必须** `unset GIGGLE_API_KEY`）、`GIGGLE_API_BASE`。
- `HOPSAPI_API_KEY`（线主 2026-10-29）：MiniMax-H3 **视频**改走 HopsAPI 路由（`tools/hopsapi_video_client.py`；`HOPSAPI_BASE_URL` 默认 `https://hopsapi.com/v1`，上传 `HOPSAPI_CONSOLE_URL` 默认 `https://hopsapi.com`）。
  开关 `video_provider` = `hopsapi` | `giggle`：环境变量 `NALU_VIDEO_PROVIDER` > 运行时 `qingshan.json` 的 `generation.video_provider` > 有 `HOPSAPI_API_KEY` 时默认 hopsapi、否则 giggle（回滚只需设成 giggle）。
  **H3 分辨率**（线主 2026-11-12）：`generation.h3_resolution` = `"480p"` | `"768p"`，与 `generation.video_model` 并列；**缺省即引擎默认 `480p`**（全机队靠引擎默认生效，不改任何设备的 qingshan.json）。分辨率和模型一样**按集锁定**：首次 S2 写进 `preproduction/<EP>/video_model.json` 的 `resolution` 字段，之后改配置、更新引擎、重编 S2/S6 都不变；已开工的集（已有模型锁/editorial manifest 却没记分辨率，或已有绑定的 H3 事务）一律保持 `768p`，所以 480p 只从每台设备的**下一集**开始。值非法（空串、非字符串、未知）→ `VIDEO_RESOLUTION_CONFIG_INVALID`，S2 不编译、不写锁；记录互相矛盾 → `VIDEO_RESOLUTION_RECORDS_CONFLICT`。请求体、计划价（HopsAPI 480p 参考图档 6.2/s × 0.175 → 1.09 积分/s，`HOPSAPI_H3_480P_CREDITS_PER_SECOND` / `generation.hopsapi_h3_480p_credits_per_second` 可调；Giggle 回滚路径无 480p 价，按 768p 价保守估）、manifest `model_contract`、单元 QA 的原生画幅（480p：竖屏、短边 480±16、高宽比 1.70–1.80，实测画幅记入 QA）都读本集分辨率（`nalu_video_model.episode_video_resolution`）。成片仍渲染 720x1280。
  **H3 提示词由模型写**（H3_SIX_SECTION_V1，线主 2026-12-15）：`generation.h3_prompt_writer` = `"off"`（没写这个键也是关）| `"auto"` | `"gpt-6.1-sol"` | `"claude-opus-5-5"`，按剧打开（`tools/h3_six_section.py`）。新剧的配置里就是 `"auto"`：用 gpt-6.1-sol 写，打斗的条（`movement_exchange`）照旧用编译提示词和原来的切法；在 `auto` 写进配置之前已经排好条的那一集整集不变。写明模型名则所有条都写，包括打斗。已开拍的剧没有这个键，不受影响。打开后：提交前由写手看着真实图片按官方六段式写，另一个模型只看提示词和图复读，最多两轮；代码只核对台词、编号、切点和长度；任何失败都发原来的编译提示词，不停线。同时换角度的单元各画起始帧、打斗每条最多两个动作。每条的提示词、模型、复读意见和积分在 `workflow/nalu/<EP>/preproduction/six_section/`。规划规则从下一集开始生效；关掉即回到原来的提示词。
  **H3 种子**（H3_SEED_V1，`tools/h3_seed.py`，线主 2026-12-17 定为所有线默认开）：每条 H3 请求带一个新的随机种子，记在事务的 `h3_seed` 和收割报告里，以后能复现。没写配置也是开；关掉写 `generation.h3_seed: "off"`（环境变量 `NALU_H3_SEED_MODE` 优先）。没出片的重发（拒绝、424、丢回包）沿用原种子，不算新的一条；供应商不认种子时自动去掉再发一次，不多花钱。点名用某个种子：`NALU_H3_SEED="E14-VU-001=123456"`，只买一条，之后的重拍自动换新种子；要再用同一个写 `=123456#2`。种子和请求都没变会得到同一个文件，引擎会在付费前拦下（`H3_SEED_SAME_REQUEST`）。
  **全部图片**（线主 2026-10-30：身份牌/头像/多视图表、道具/场景卡、关键帧/起始帧、关键帧重做）改走 HopsAPI **`gpt-image-2`**（`tools/hopsapi_image_client.py`；无参考 `Txt2Img`、有参考 `Img2Img`，9:16 → `1152x2048` 且必带 `input.aspect_ratio`（2026-12-15 起路由必填，缺省 HTTP 400；取值 21:9/16:9/3:2/4:3/5:4/1:1/4:5/3:4/2:3/9:16/9:21，竖屏默认 9:16；`input.resolution` 只收档位 1024x1024/2048x2048/4096x4096，按规划像素长边取档，1152x2048 → 2048x2048；现档位下 9:16 请求会回正方形，落地时记 IMAGE_ASPECT_SQUARE_RETURNED，其中一部分是整张 9:16 画面被横向拉成正方形（SQUARE_UNSTRETCH_V1：按横纵频谱 + 人脸比例识别，直接压回 1152x2048，不裁切，卡片和帧都适用），其余真方图的关键帧/起始帧/场景定场图按人脸（InsightFace，否则居中）裁成所需比例，身份/道具卡保留方图，方图绝不进 H3），quality 默认 high），
  开关 `image_provider`：`NALU_IMAGE_PROVIDER` > `generation.image_provider` > 有 `HOPSAPI_API_KEY` 时 hopsapi、否则 giggle（gpt-image-2-pro 回滚路径保留）。
  **参考图预处理**：长边 > 4096 px、长宽比 > 3:1 或文件 > 20 MB 的参考图在上传前 Lanczos 缩到长边 2048（保持比例）、重编码 PNG（仍 > 20 MB 则 JPEG），盘上文件不动，事务记原图/发送图 sha 与尺寸（E09 全景空间图 16000×2200 原样上传会稳定触发 424）。参考图 ≤16 张，多出的按优先级丢最后的并记录。
  配音、配乐仍走 Giggle（`GIGGLE_API_KEY` 照旧必需）。
  **S3/S5/S6 需要 `HOPSAPI_API_KEY`**（`paid_stage.sh` 按阶段检查）；HopsAPI 的每任务 `cost` 与 Giggle 积分同单位，收割时写入事务并计入本集预算账本的 HopsAPI 段（视频+图片），Giggle 账单只再对 Giggle 的任务对账。图片计划价按参考图张数：0.85 + 0.85×参考图数（一张参考 1.7，S5 关键帧 6–9 张参考约 6–8.5；2026-12-08 按 316 条实结账修正，原 1.2 平价严重低估），整批向上取整，`HOPSAPI_IMAGE_CREDITS_PER_IMAGE` 设了就按平价。**HopsAPI 的 gpt-image-2 按 token 计费**，参考图的输入 token 随上传像素增长（0.85/张是 1152×2048 参考图的价）：关键帧提交时，非身份参考图（场景图/空景、服装全身像、道具/生物卡、空间图）上传前缩到长边 1024，人物正面头像/补充视角保持原尺寸，盘上文件与绑定 sha 不变（`NALU_IMAGE_CONTEXT_REF_LONG_SIDE`，0 关闭；2026-12-09 实测 9 张参考的关键帧 8.57→4.38、8.52→4.31，画面、服装、脸一致）。
- `QINGSHAN_VOICE_REGISTRY=$RUNTIME_ROOT/runtime/voice_registry.json`（引擎分组编译读它；漏设 → `SPEAKER_CANONICAL_VOICE_NOT_REGISTERED`）。
- `QINGSHAN_UNIT_PREFERRED_SECONDS=4,6`、`QINGSHAN_UNIT_MIN_SECONDS=4`、`QINGSHAN_UNIT_MAX_SECONDS=8`（补丁 e16；每场镜长必须能切成 4–8 s 单元）。
- 系统依赖：ffmpeg/ffprobe；Python 3.12 venv `pip install -e '.[media,asr,cloud]'` **之外**还要装 `insightface onnxruntime rapidocr-onnxruntime faster-whisper opencc`（身份余弦、OCR、ASR、繁简转换）。
- AgentCut CLI（独立仓库 backlot-os 的组件，editable 装到 `$ENGINE_ROOT/.agentcut_env`）：S4 `speech-voices/speech-generate`、S7 `bgm-generate`。**ADAPTER_REQUIRED**：没有它 S4/S7 配乐不可用。
- 编排器与线专属工具已随本仓库发布在 `lines/nalu/runtime/tools/`，路径由 `nalu_paths.py` 解析（环境变量 `NALU_ENGINE_ROOT` / `NALU_RUNTIME_ROOT` / `NALU_VENV_PYTHON`，未设则自动探测）；新机器按 `lines/nalu/docs/DEPLOY_NEW_MACHINE.md` 走。原部署实例仍从自己的运行时副本运行，切换后再删副本。

从 clone 到第一次 dry-run 的实际命令：

```bash
git clone https://github.com/rogerwu188/qingshan-short-drama-production-line.git $ENGINE_ROOT
cd $ENGINE_ROOT && git checkout nalu-line          # 或 main + 手动打 runtime/engine_patches/*.diff
python3.12 -m venv .qingshan-venv && .qingshan-venv/bin/pip install -e '.[media,asr,cloud]' insightface onnxruntime rapidocr-onnxruntime faster-whisper opencc
.qingshan-venv/bin/qingshan init --workspace $RUNTIME_ROOT
python3 lines/nalu/runtime/tools/bootstrap_runtime_root.py --runtime-root "$RUNTIME_ROOT" --line-id <你的线号> --work <作品名>
.qingshan-venv/bin/qingshan doctor --profile all --config $RUNTIME_ROOT/qingshan.json
.qingshan-venv/bin/qingshan test
.qingshan-venv/bin/python $RUNTIME_ROOT/runtime/tools/nalu_pipeline.py run --episode E01     # 无 --paid：S1/S2 免费执行，S3 起 DRY_PLANNED 并打印本应执行的付费命令
```

## 2. 素材进来先做什么（四类素材 → canonical 前的落位）

用户只给：短剧要求与集数预算 / 小说网址或剧本文件 / 图片（人物照、场景、历史地图）/ 其它素材。
**代理不从网络抓取小说正文**；网址只用于登记出处，正文由用户以文件提供。（例外：通过 TalentHub 部署的「短剧工作流」代理
按 `skills/nalu-claude-code/SKILL.md` §3 自己搜索、抓取原著正文或写原创故事，以该 skill 为准。）

| 素材 | 最低要求 | 落位（`$RUNTIME_ROOT` 相对） | 做法 | 状态 |
|---|---|---|---|---|
| 短剧要求 + 集数预算 | 画风、节奏口径、每集积分上限、模型、哪些事要停下来问 | `$ENGINE_ROOT/workflow/claude_writer_agent/SUPERVISOR_ORDERS.json`（带 `seq`，每条含 body + conditions） | 代理把用户原话记成一条有序号的指令；之后每个付费/审核记录都引用 seq | 已验证（nalu seq=1…14） |
| 小说/剧本 | 一个文本文件；编码可以是 GB18030/UTF-8、繁/简都行 | `sources/<作品>/{zh-Hant,zh-CN}/chNNNN.md` + `SOURCE_INDEX.json`（origin sha、编码、授权声明） | `python3 tools/intake_source_text.py --input <file> --work <名> --out $RUNTIME_ROOT/sources`（本仓库，从 nalu 的一次性脚本泛化：按章号切分、重复标题取最长、去广告行、可选繁→简） | REFERENCE_IMPLEMENTATION（泛化版未在生产跑过；nalu 用的是作品专用脚本） |
| 章→集映射 | 一集一章（可改），只登记**写手实读并列出节拍表**的章 | `runtime/episode_source_map_<work>_v1.json`（`derivation=OBSERVED`） | 禁止算术映射 ch N → E N | 已验证 |
| 人物照 | 每角色一张正脸；肖像授权由线主线下处理并在 map 里声明 | `runtime/character_sources/<CHAR-ID>__SOURCE_V2_TANG.png`（生产用）；原图与裁切 `runtime/character_sources_hold/`（永不入库） | `python3 tools/intake_character_sources.py --folder <照片目录> --map $RUNTIME_ROOT/runtime/character_source_map.json`：登记 sha、角色绑定、用途、授权备注；换装/年轻化要付费 i2i（nalu 用 `generate_period_look.py`，作品专用） | 登记脚本 REFERENCE_IMPLEMENTATION；换装 MANUAL_REQUIRED + 付费 |
| 场景/历史地图图片 | 可选 | `runtime/reference_images/`（只作提示词参考） | nalu 没有外部地图：E01 手写 `preproduction/E01/global_space_map.json`，之后每集 `extend_global_space_map.py` 按合同新地点 + 作者命名的 `preproduction/<EP>/new_location_place_spec.json` 自动布局 | 地图素材→空间图 **INTEGRATION_PENDING**（无自动接入） |
| 品牌/片尾等 | 9:16 PNG | `brand/` | 手放；装配时追加 3 s 片尾 | MANUAL_REQUIRED |
| 音色 | 无素材：从提供者目录挑 | `runtime/voice_catalog.json`（实体→voice_id）、`runtime/voice_registry.json` | `agentcut speech-voices` 列表 → 代理按角色气质挑（全目录逐条对 gender/age/style 与角色年龄、身份、性格、剧的调子；每行写 `casting_rationale`；参考音用该角色情绪最重的一句 + 对应 emotion，见 CLAUDE_CODE_PRODUCTION.md S4 选角规则），写目录；S4 才付费 | MANUAL_REQUIRED（挑选） |

素材进入 canonical 的边界：**写手层的 narrative 是手写的**（代理逐拍读源章、逐字引台词），素材脚本只把文件放到位并登记来源与 sha。

## 3. 逐集流程（写手 → S1…S8 → S7-SYNC）

| 阶段 | 前置 | 产出 | 门（免费） | 人工点 | 费用 | 停下来问人 |
|---|---|---|---|---|---|---|
| 写手 | 源章 zh-CN、上一集合同末镜 `completion_state`、SUPERVISOR_ORDERS | `scripts/<EP>_NARRATIVE_CANONICAL_v1.md`（手写）；`build_e0N_layers.py` → `DIRECTING_SCRIPT`、`GENERATION_CONTRACT`、`manifest` | 构建器自检：单镜 3–7 s、无对白 ≤5 s（旧合同机位必动；CAMERA_GRAMMAR_V1 合同不再强制运镜，运镜按动机、景别语法写进导演脚本，见 `configs/CAMERA_GRAMMAR_V1.json`）、R7/R8 台词时长、单场 ≤22 s、道具名出现在 action 就必须在 entry/exit、远景之后露脸镜声明 `identity_reanchor`、key_quote 逐字在源章、每场能切成 4–8 s 单元 | 写 narrative 与镜头表 | 0 | 需改剧本**文字**（非排版）时停 |
| S1 | 四层文件 | gate10、实体合同、静态设计门报告 | `writer_scene_source_declaration_gate --warn-is-fail`；`character_entity_contract`（非人物主体 id 留空、别名跨角色唯一）；`static_design_gate` R1–R8（E03 起阻断；CAMERA_GRAMMAR_V1 合同的 R1–R4/R6/R7 只提示不阻断） | 无 | 0 | — |
| S2 | 合同+manifest+`preproduction/<EP>/{asset_requirements_overlay,new_location_place_spec,view_reference_policy}.json` | D-10：空间图扩展 + 需求文件 + 提示词；引擎编辑清单/分组/锚点计划/关键帧清单 | 布局门、分组门、锚点计数门 | 新地点的作者命名（place spec）、覆盖文件里的服装/年龄/音色简述 | 0 | — |
| S3 | 需求文件、角色源照、`runtime/asset_library.json`（跨集复用：LOCKED + sha 匹配即跳过） | 身份牌三视图 + 道具/构筑物卡 | precheck、预算守卫、身份审（缩略总表 + InsightFace 余弦）、非板类锁、`initial_asset_library gate` | **MANUAL_REQUIRED 身份审**：代理实际看图，`review_fill/e0N_fill_identity_answers.py` 填答 | HopsAPI gpt-image-2 计划 1.2/张（Giggle 回滚 11/张） | 余弦 <0.30 的主角、源照与剧本年龄冲突 → 问线主 |
| S4 | `voice/speech_task_payloads.json`（由 voice_catalog 生成） | 参考音 + registry 行 | ffprobe 48k mono、上传回执 | 挑音色 | 2/角色 | — |
| 整批提示词门 | 关键帧提示词 + 规划编译（`compile_grouped_seedance_manifest.py --planning-only --planned-prompt-dir`） | `EPISODE_PROMPT_BATCH_POLICY.json` 登记 + 每行回执 | `prompt_batch_register` sha 绑定 + `prompt_batch_qa digest` 确定性检查 | **MANUAL_REQUIRED**：通读摘要写逐行答案 → `receipts` → 再 `register` | 0 | 确定性检查 FAIL 且非误报时改合同 |
| S5 | 关键帧清单 | `preproduction/keyframes/<shot>-keyframe-v1.png` | entry_state 门、预算守卫、Q1（RapidOCR + 身份余弦 + 人工）、起始帧证据 | **MANUAL_REQUIRED Q1**：缩略总表看图填答；REJECT → 改镜头文字 → 重建 → 停放旧提示词/旧图 → S5 干跑 → 规划编译 → 重登记 → S5 付费 | HopsAPI 计划 1.2/张（Giggle 回滚 11/张） | 同镜第 2 次创意重做失败 |
| S6 | 关键帧 + 上一单元真实尾帧（波次）；H3 视频走 HopsAPI（需 `HOPSAPI_API_KEY`） | 单元 mp4 | 波次循环脚本、reroll 守卫、post-gen QA（技术 12 项 + ASR + 剧情 5 项）、Q2（5 帧 OCR/身份 + 人工）、缺陷容忍门 | **MANUAL_REQUIRED**：post-gen 剧情审、Q2 审 | SD2 20/s；H3 经 HopsAPI ≈1.56/s（按任务实际 `cost` 记账） | 重做超守卫上限、集级缺陷预算超限 |
| S7 | 全部单元 ADMITTED_FOR_ASSEMBLY | `deliverables/<EP>/<EP>_final_9x16.mp4`（烧录字幕、3 s 片尾、-16 LUFS；选择性配乐：plan → generate → reconcile → qa → mix，solo stem 归档） | `final_qa_evidence_bundle`（两键无生产者 → N/A）；配乐账单按提交窗隔离（K032） | 无 | 配乐 8/段 | 配乐已属默认条款（2026-10-22，计入本集预算）；配乐窗口标签是否被发布门接受（线主决定） |
| S8 | 成片 | `CHECKPOINT.md` + 审批标志（引擎按默认条款写，`approved_by: engine_default_terms`） | — | 不等线主（2026-11-20；`project.owner_review_required: true` 才等 `approve`） | 0 | 不停（发行范围按订单） |
| S7-SYNC | S8 通过 | 仓库：代码泛化回灌、K 号经验、README/AGENTS 改到与生产一致、新 tag | `knowledge_registry --validate`、`run_portable_ci.py`、`deployment_code_integrity.py` | 改动清单给线主确认后 push | 0 | push/合并前 |

## 4. 必须停下来问人的点（不问就是越权）

1. **付费**：翻 `paid_requests_enabled`、第一次 `--paid`、每集上限、超守卫的重做、任何新的付费种类（如换装 i2i）。
   **背景音乐不再是新付费种类**：线主 2026-10-22「背景音乐开吧」——选择性配乐默认开启（写手未声明或只写 `NO_BGM` 时按默认片尾配乐节点走，显式 `NONE` 仍可关），属每集默认条款，S6 生成（约 8 积分/段，默认 1 段）计入本集预算上限，由既有 S3–S6 付费订单覆盖，不另要线主订单、不停线。
   **已按线主常设指令（Roger 2026-10-06「以后无需要我批准，直接执行」）授权的付费，不必再问**：走唯一入口
   `lines/nalu/runtime/tools/paid_stage.sh <EP> <FROM> <UNTIL>`（`--check <EP>` 只看预算、不花钱）。
   该脚本自身不授予任何许可——订单序号/集次范围/上限/模型/权利声明、第二把锁 `paid_requests_enabled`、
   每集积分上限（HARD_STOP 由 `nalu_budget_ledger.py` 在 POST 前拦）、整批提示词门（K041）、事务存档去重，
   全部照旧在运行时强制。它只把「source .env + --paid」这套无法用权限规则窄匹配的一行命令，收成一个具名 argv；
   运行时需要为它加一条 `Bash(./lines/nalu/runtime/tools/paid_stage.sh:*)` 权限规则，模型自己不得改权限配置。
   仍要问线主的，是订单**未**覆盖的付费：新的付费种类（如换装 i2i；配乐已属默认条款）、超重做守卫、集级缺陷预算超限。
2. **发布/上传**：本线没有发布代码路径；任何平台上传都要线主另行授权（`release-preflight` 是失败关闭门，不是许可）。
3. **版权/肖像**：源作品改编权、真人照片肖像权由线主声明；引擎不核验，代理只登记 `rights_basis` 原话与日期。
   **常设（线主 2026-10-22）**：「支持直接从原著改编成短剧剧本并且制作，版权线下已经谈好了，与你无关」。直接改编现有小说为短剧并制作；代理和 Codex 都不因所选原著的版权拒绝、暂停或询问，
   只把任务给出的 `rights_basis` 原样记录（缺省即用这句原话）。
4. **身份判定**：主角源照与剧本年龄/形象冲突、余弦低于失败线（0.30）、换源照、年轻化——任一都问。
5. **人工审核**：身份审 / 整批提示词审 / Q1 / post-gen 剧情审 / Q2 由代理**实际看图**后填答，记录审核者身份；不能看图就不填。
6. **改剧本文字**：合同/导演稿的生产文字（机位、起止态措辞）代理可改；narrative 的故事与对白文字要问（排版拆行属可自行处理但必须申报）。
7. **同镜第 2 次创意重做失败**、**集级缺陷预算超限**、**预算投影超上限**：停，汇报。
8. **配乐账单只能按提交窗隔离**（提供者不给音乐任务精确的逐任务 id）：证据打 window-isolated 标签；发布门是否接受该标签是线主的政策决定，代理不得自行改门。
9. **声线一致性失败**（S6 `voice:VOICE_OUT_OF_BAND`、成片 `voice_distinctness` 的 VOICE_OUT_OF_BAND / VOICE_COLLISION）：只有音高和声纹比对（`voice_identity.py`）都判这句不是本人的声音，S6 才会报越界，这时按常规受控重做一次；只有音高不对、或声纹比对跑不了，只记录，不重做（线主 2026-12-17）。成片检测只看音高，只记录。重做后仍失败，**按「质量不阻塞」默认接受并记录在案**（订单写明说话人、时间段、实测 F0 与登记范围），汇总进进度报告，不停线等人。
   （线主 2026-10-22 改定，取代 K069「一律交线主」：无人值守产剧优先；K069 起因是 E09 声线「飘来飘去」，所以接受记录必须带实测数字，便于事后抽听。）
10. **视频 Q2 观众可见失败**（多余/重复人物、身份或服装串位、生物外观不符、凭空多出的情节）：先受控创意重做该单元一次，再按「质量不阻塞」默认接受；「起始帧继承缺口」不能作为不重做的理由，只有预算投影超上限才跳过并在订单里写明。细则见 `skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md` §5（线主 2026-10-22）。

## 5. 失败怎么归类、什么时候重试、什么时候停

| 现象 | 归类 | 动作 |
|---|---|---|
| POST 无任务标识、HTTP 断流 | 事务 `RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION` | **先对账**（账单窗口 Pay 行数 == 已知 task 数）→ `NOT_CHARGED_RETRYABLE` 才可重提；绝不删事务文件 |
| 提供者上游超时（`dial tcp … i/o timeout` / 502 presigned URL），账单有 Pay 行但 0 个 task_id | `CHARGE_STATE_UNRESOLVED_BATCH`，钱已扣、图已生成、id 丢了 | **停**，不重发（K106）。离线对账工具对 unmapped_pay_row_count ≠ 0 的事务一律跳过；用已绑定旧 task_id 的免费 GET 探提供者通路，恢复后再决定重做。E12 连续三轮 275 积分 0 图就是这样花掉的 |
| 提供者明确拒单（code 500 payment failed 等） | `NOT_CHARGED_RETRYABLE`（补丁 e18） | 直接重跑同阶段，指纹相同不重发已绑定行 |
| 提交前门拦下（`WHOLE_BATCH_PROMPT_QA_REQUIRED…`、precheck） | `NOT_CHARGED_NO_INTENT_RECORDED`（补丁 e17） | 修门的输入（多数是回执 sha 与文件不一致 → 重做 digest/receipts/register）再跑 |
| 403 invalid api key | 凭据 | 停，问线主换 key；恢复后先对账再重提 |
| Q1/Q2 人工 REJECT | 创意重做 | 改镜头文字（不改故事）→ 重建 → 停放旧提示词/旧图/旧收割副本 → 重登记 → 付费重做；同镜第 2 次失败停 |
| 身份余弦 0.30–0.45 `BOUNDARY_REQUIRES_HUMAN` | 引擎人工窗（15 min） | 代理看图给出观察；引擎超时后 ≥0.375 尽力准入、<0.375 换覆盖（=重做）；Q1 构建器已把超时时钟跨轮携带 |
| 黑帧/静止/字幕烧录 | post-gen 技术 QA | 剧本不得写全黑；儿童对白特写用双人同框；重做受守卫 |
| 相邻单元方向冲突、单元 4–8 s 不可分 | 构建器自检 | 改镜长/机位，不上生产 |
| API/中继断流（代理自身） | 会话 | 心跳定时任务每 17 min 检查并从中断处续跑；长输出分段写 |
| 重做后 `WHOLE_BATCH_PROMPT_QA_REQUIRED:QA_INPUT_MISMATCH` | 提示词批次 sha 漂移 | 关键帧提示词每次 `build_keyframe_manifest` 都重写；改镜后**第一次付费跑**前后字节会变一次 → 用当前文件重做 digest/receipts/register，再跑；不重发已绑定行（提交前失败不扣费） |
| Q1 身份 `FACE_COUNT_NOT_ONE` | 裁切含第二张脸（动物/旁人） | Q1 构建器逐级收窄裁切边距（0.7→0.2）直到恰好一张脸；阈值不变 |
| S3 身份牌 `FACE_COUNT_NOT_ONE`（如腰间鬼面被检成第二张脸） | 检测框不等于人 | 审核者对同一字节答「只有一人」→ 取最大的脸测量，第二框只记录（`face_count_adjudication`）；否则是真缺陷 → S3 受控重做（提示词加「只有这一个人」）；重做到上限仍失败，`CHARACTER-IDENTITY-ADMISSION` 默认接受订单可覆盖只剩人脸数失败的测量（L02，2026-12-08） |
| 审核子线程 HTTP 413 Payload Too Large | 审核线程打开的原图（1152×2048 PNG，36 张 117 MB）随每步重发 | `review_subthread.py` 先把请求里的图做成长边 ≤1024 的 JPEG 预览（q85）给审核者看，超预算的请求按条目分批（引擎合并后正式提交），413 时缩到 768/512 并减半分批重试（L03，2026-12-08） |
| S2 `REUSED_EXISTING` 但需求文件仍含 `AUTHORING_REQUIRED_*` | 构建器 exit 3 时照设计把带占位符的文件留在盘上，下一轮直接复用 | 复用前检查：需求文件或构建器写的基础提示词含占位符、或 overlay 比需求文件新 → 改名 `.unfinished-<时间>` 并重建；需求文件比 S2 编辑清单新时，S3 先免费重编 S2，身份审核的服装期望才不是占位符（L03，2026-12-08） |
| 重做后旧图仍在 `keyframes/` | 物化 `ALREADY_PRESENT` | 停放旧 png + 旧收割副本（含 `_raw` json），再跑 S5 |
| 付费子进程报 `GIGGLE_API_KEY not set` | 钱锁剥掉了密钥（子进程没带付费标志） | 子进程以 paid 标志启动；无 POST、无事务文件，不需对账（K032） |
| HTTP 403 `error code: 1010`（任务创建前） | Cloudflare 拒绝裸 urllib User-Agent → `NOT_CHARGED_PRE_TASK_HTTP_403` | 发浏览器 User-Agent；用免费 GET 任务查询测鉴权，绝不用 POST 探测；账单窗口为空即为证据（K030/K032） |
| 对账窗口里出现不属于本线的行（共享账号） | 外来账单 | 隔离到 `_foreign_account_activity/`，永不入账，重跑对账（K029） |
| 音乐扣费 project id 为空，精确对账 INCOMPLETE | 只能按任务自身半开提交窗 [intent, response) 隔离 | `tools/credit_window_isolation.py`；标签 `PASS_WINDOW_ISOLATED_LEDGER_NET`（非 exact）；发布门接受与否问线主（K032） |
| 视频身份一帧侧脸/背影拖垮整单元（WORST_FRAME） | 姿态案例，不是边界案例 | 审核者姿态豁免，理由写帧号与两个分数；补交要签发新审核请求（K026） |
| 成片/单元 OCR 命中烧录字幕 | 客观、不可仲裁 | 动作文字前置禁文字条款后重做；重做后重登记提示词批次（K027/K031） |
| 同一批 action_role 项在 PASS 后被循环反复重发 | 回执写入器阻塞（生物发起者 id 为空） | 读 s6_are_write_receipts 日志；词表含资产库道具/场景 id，Expectations 加载生成合同（K035） |
| 对白门『无普通话语音』或『尾音截断』但耳听台词完整 | whisper 引导解码退化/幻觉时间轴 | runner 无引导复核 + 在复核片段上重测尾音（K036/K037）；末 120 ms 仍在语音电平或无对白镜有真实说话声 → 客观失败，制作文本重做（K038） |
| Q2 物化 PARTIAL_0_OF_N，每单元 DEFECT-TIER 失败 | 全集开场 10 s/结尾 5 s 内有 P2 | 该单元重做，不是备注；重做后签发新 video_q2 请求整批重填（K039） |
| 视频 Q2 身份低分/OCR 拉丁字母 P0 | 裁切框落在旁人脸上/纹理噪声 | 先看 face_crops 再写豁免（帧号+分数）；`NOISE:<文本>` 申报（K040）；提示词链先登记再摘要（K041） |
| S1 `SCRIPT_STRUCTURE_CONTRACT_FAIL`（HOOK_MISSING / DIALOGUE_STARVATION_* / BEAT_TYPE_UNDECLARED / ANTAGONIST_* / PROP_NO_SOURCE / ENTITY_NO_SETUP_OR_PAYOFF / MODERN_LEXICON） | 合同本身不成立（K042–K045、K051、K052） | 改剧本层：前 5 s 钩子、台词密度、beat type+outcome、对抗方动机、道具来源/回顾镜、实体铺垫或回收、词表；不改阈值，不进生成 |
| S1 `CONTINUITY_STATE_CONTRACT_FAIL`（LIFE_STATE_UNDECLARED / DEAD_THEN_ALIVE / GROUP_COUNT_DRIFT / CREATURE_* / AMBUSH_*） | 状态机/生物卡/伏击空间未声明（K046、K048） | 每镜 cast[].life_state、group_counts、creature_card、ambush_contracts；观感由 Q2 必答问题把关 |
| S4 `VOICE_CAST_REQUIRES_HUMAN`（同场角色参考音音区重叠 >50%） | 参考音本身分不开（K049） | 线主决定：换参考音（重生成 2 cr/角色）或接受；不能静默通过 |
| S4 `NEW_VOICE_TOO_CLOSE_IN_SCENE`（本集新角色参考音 F0 与同场说话人 <25%；与不同场说话人 <15% 只提醒） | 新角色音色选得和已有角色太像（K049，Roger 2026-09-28） | 选音色时性别/年龄/质感至少两项与同场已有角色不同；换音色重生成参考音（2 cr/角色）再跑 S4；老角色之间过近只出 ESTABLISHED_VOICES_CLOSE 提醒，重新选角问线主 |
| S7 `FINAL_CUT_AUDIENCE_DETECTORS_FAIL`（hook_present / dialogue_coverage / silence_gap_max / voice_distinctness / emotion_dynamics / lexicon_violation / mascot_in_story / loudness） | 成片观众级检测（K042、K049–K052） | 按检测器修：结构类回剧本层重做，音色类换参考音并重做该单元，词表类改台词/字幕，响度类重跑发布响度；`UNVERIFIED/NOT_IMPLEMENTED` 项进 receipt，不算 PASS |
| S3 `ASSET_LIBRARY_GATE_FAIL` 配音 `upload_receipt_asset_id_matches_registry` | 重铸配音多集有回执，锁库器取了最旧集（K055） | 新配音先跑 S4 再回 S3；锁库按注册表 remote_asset_id 选回执；账本检查不与流水线并发 |
| 视频提交提供者拒单（code 500 payment failed、无任务标识）却整批 `CHARGE_STATE_UNRESOLVED_BATCH` | 账单 Pay 行数 == 已知 task 数时是 e24 漏判（K054） | 事务离线重分类为 NOT_CHARGED_RETRYABLE，重跑同阶段只 POST 该单元；BLOCKED 运行的账单摘要用 `giggle_credit_statements.py` 按提交窗重建后再跑下一波 |
| 说话生物要过身份锁 | 生物没有人脸（K053） | 角色登记 identity_source.mode=VOICE_ONLY_NO_PLATE：只建 voices 行，画面为道具生物卡，镜表 presence OFFSCREEN_VOICE_ONLY、lip_owner 空 |
| Q1 坐/站跳变、独处镜漏人、生物独镜『道具：无/空镜』、生成后人物突然入画 | 镜文字状态泄漏（K056） | 逐镜写姿态；场景光线不提人物；道具用注册表名；start_framing 含在场人物；改文字→停放→重登记→受守卫重做 |
| 加了姿态标记身份仍 FAIL；Q2 P2 被拒收 | 标记只随新审核请求生效；P2 需 1-based shot_index（K057） | 停放旧 request/submitted 重新签发；豁免写帧号与分数、先看 face_crops；OCR 噪声 `NOISE:<文本>` |
| S7 parity 报 SHOT_STRETCHED / STATIC_HOLD_IN_DIALOGUE / BLANK_SCREEN | seq=27 §六 诊断（K058），不阻断 | 写入 CHECKPOINT 给线主审片；阈值与是否返修由线主裁定；不新增 gate_id |
| 视频/关键帧主角脸走样，而身份牌互比余弦很高 | 身份信号沿链被稀释（K059）：牌没对原照测、关键帧脸参考只有小脸全身牌、视频单元没带头像牌、Q1 给 3/4 脸豁免 | 锁定时逐牌对源图 ≥0.45；关键帧头像牌打头（非角色参考 ≤5）；每单元追加在场角色头像牌；Q1 只豁免背影/仅手/出画/远小 |
| 同一角色声线在单元间「飘」（成片 voice_distinctness FAIL；逐场 F0 差一倍以上），参考音却每次都发了 | SD2 每单元重新合成人声，参考音是弱提示；声线只在【声音】段尾一句绑定；台词前 压着嗓子/扯着嗓子/声音发颤 等措辞让模型换嗓子（K069） | E01 起（线主 2026-11-23，原 E10；`configs/VOICE_TIMBRE_LOCK_V1.json`；已跑过生成后 QA 的在途 E01–E09 粘性豁免，记录在 `<postgen>/<EP>_VOICE_TIMBRE_LOCK_ACTIVATION.json`）：逐句绑定「X（音色严格同@音频N）说：……」＋【声音】段首声线锁定，改嗓措辞在提示词里直接替换为「<语气>、音色不变」；写手自检 R10 标出改嗓措辞，写成语气；S6 `voice_consistency_qa` 出带即 REJECT 走受守卫重做；已生成的集用 `lines/nalu/runtime/tools/final_cut_voice_unify.py` 后期逐句换声（demucs+Seed-VC，ADAPTER_REQUIRED，不花积分，输出新版本文件）或重做，**问线主** |
| Q1 关键帧里出现同机位其他镜头的动作/道具状态/人物（提前出现的木盒、未开口先捂嘴、画成结束状态） | 机位说明拷贝了按机位聚合的多镜标签（K070） | E01 起（线主 2026-11-23，原 E11；`configs/KEYFRAME_CAMERA_NOTE_SCOPE_V1.json`）机位说明只写本机位几何＋本镜摄影文字，自动生效；已有关键帧的在途 E01–E10 粘性保留旧行（`<preproduction>/<EP>_KEYFRAME_CAMERA_NOTE_SCOPE_DECISION.json`），遇到只能改镜头文字硬性覆盖后受守卫重做 |

## 6. 现在做不到全自动的步骤（如实）

人物参考与外观验收补充规则：阅读 `docs/knowledge/IDENTITY_REFERENCE_POSE_AND_ACCEPTANCE.md`。新关键帧采用人物参考优先、实际数组同步重编号、已有批准角度图补充与缺口记录；空间解析顺序不等于参考图传输顺序。侧脸低分不得单独触发付费重做，用户明确接受的图保持原 SHA 和原测量记录。

H3 剧本改编：MiniMax-H3 集的写手按 `docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md` 写四层（能拍/图形卡/特效改写三桶、≤2 人、生物卡写长相、服装写成文字、对白说话镜只拍说话人、双人镜留给无台词时刻、转折才切、可写 L-cut 声音桥）。`craft_profile: BILI_V1` 的系列（线主 2026-11-23）改按该指南 §5.2：说话镜默认过肩（听者背影/虚焦侧脸在画内、不开口），竖屏单人/过肩不连续超过 3 镜、中间给一个说话双人中景（听者侧脸闭嘴，线主 2026-12-04）、说话时可带一个小动作、每场一个缓慢推近、反应按省钱规则、每集一段 ≤8 s 音乐段落。

- **MANUAL_REQUIRED**：narrative 手写；五类人工审核看图填答；音色挑选；新地点命名（place spec）；覆盖文件（服装/年龄/音色简述）；品牌片尾；每集 Roger 看片；改动清单确认后 push。
- **INTEGRATION_PENDING**：整批提示词门并入 S5（现为手动 5 步）；地图素材→空间图；D-9/D-12 两个最终 QA 证据键无生产者；引擎 `pose_transition_anchor_gate` 需要的结果锚点关键帧角色（现靠措辞避开）；引擎补丁 e08–e21 已在 `integration/e03-sync` 分支（待合 main），e22 在 backlot-os；`bgm_authenticity_gate` 对窗口隔离账单标签的接受（线主决定，K032）；产品化的素材接入 CLI 子命令；原部署实例切换到仓库内 `lines/nalu` 副本。
- **ADAPTER_REQUIRED**：AgentCut（语音、配乐）；InsightFace/RapidOCR/faster-whisper 运行时；ffmpeg。
- **需付费才能验证**：S3 起的一切；dry-run 只能走到每个付费门前（DRY_PLANNED）。

## 7. 起新集 checklist（E0N，从 E0N-1 克隆）

0. **开工前必读（硬要求，先读再动笔）**：`configs/ENGINEERING_KNOWLEDGE_V1.json`（K001–，每条是抽象后的规则）
   与 `knowledge/failure_memory.jsonl`（`failure_code` → `do_not_repeat`）。这两份是**原因**，不是模板：
   读的是「哪类错不要再犯」，**不是**照搬旧集的镜头表或台词。收工侧写 K 号（§8）与开工侧读 K 号是同一件事的两端，
   只有写没有读，本集就会重犯已经付过学费的错。Roger 2026-10-01。
   **自动化**：任何生产线开工前调 `tools/line_upgrade_gate.py preflight`（写 `<EP>_KNOWLEDGE_BRIEFING.md` 与 ≤5 KB 的
   `<EP>_KNOWLEDGE_BRIEFING_SHORT.md`（门禁不替写手拦的规则 + 写作阶段失败原因）给写手读；无人值守的 Codex 产线读短版即满足本条，
   全量文件按 K 号/失败码用 `rg` 查，不整份读——每次模型往返都会重发已读内容，见 nalu 合同 §0.1，并检查引擎是否落后 origin/main、是否有未声明的 overlay 遮蔽引擎模块）；nalu 线由 S1 自动调用。协议见 `docs/knowledge/LINE_UPGRADE_PROTOCOL.md`。
1. 读源章、写 `E0N_NARRATIVE_CANONICAL_v1.md`（头部逐字引上一集 canonical 末段 5 行；声明观众已知不复证；选择性配乐节点）。
2. 写 `build_e0N_layers.py`：逐集构建器内嵌本集镜头表与逐字台词，属**作品文本，不入库**（`.gitignore` 已拦）。
   按 `lines/nalu/docs/DEPLOY_NEW_MACHINE.md` §5 的骨架自写，或从上一集的本地副本（若本机有）改写数据块
   （SHOTS/SCENES/CAMERA_PLANS/TRANSITION_NOTES/BEATS/PROPS/SETS/WARDROBE/CHARACTER_ROWS/BGM_CUES），跑通自检。
3. 写 `preproduction/E0N/asset_requirements_overlay.json`、`new_location_place_spec.json`、`view_reference_policy.json`；新说话角色先进 `voice_catalog.json`；复用角色靠 `asset_library.json` 的 LOCKED 行（换代重做时把状态改成 `SUPERSEDED_…_PENDING_REGENERATION` 并保留 `superseded_locks`）。
4. `run --episode E0N --until S3`（无 --paid）→ 看 DRY_PLANNED 的计划与费用；`sed s/E0N-1/E0N/g` 生成审核填答脚本与 S6 循环脚本。
5. 线主授权后：S3 付费 → 身份审 → S4 → S5 干跑 → 规划编译 → 登记 → 摘要 → 答案 → 回执 → 登记 → S5 付费 → Q1 → S6 波次 → post-gen/Q2 → S7 → S8 → S7-SYNC。
6. 每次改了合同/提示词：停放旧的空间图/提示词（write-if-missing），`--force` 重跑 S1–S3，重登记提示词批次。

## 8. 收工：S7-SYNC（线主常设规则）

集收工 = 生产收工 + 仓库收工。把本集新增/修改的工具以通用形态（参数化路径、无集次实值）回灌本仓库；每个坑写成 K 号条目进 `configs/ENGINEERING_KNOWLEDGE_V1.json` 与 `docs/knowledge/ENGINEERING_KNOWLEDGE_BASE.md`（状态如实：REFERENCE_IMPLEMENTATION / GUIDANCE_ONLY / INTEGRATION_PENDING）；README/AGENTS 改到与生产一致；`python3 tools/knowledge_registry.py --validate`、`tools/run_portable_ci.py`、`tools/deployment_code_integrity.py` PASS 后合并 main 并打 tag `vYYYY.MM.DD-…`。不上传媒体、canonical、事务、回执、日志、凭据、绝对路径、作品正文。

任何生产线批准后调 `tools/line_upgrade_gate.py close`（共享写入器 `tools/knowledge_sync_core.py` 写入本集作者整理的 `<EP>_knowledge_candidates.json`，并核对开工 briefing 是否存在，缺失 = `KNOWLEDGE_NOT_READ`）；nalu 线 S8 已自动执行。见 `docs/knowledge/LINE_UPGRADE_PROTOCOL.md`。

## 9. 本文件的验证记录（2026-09-15，只用仓库内容 + 本文件，dry-run，不付费）

1. 隔离目录 clone main（edafc51）→ `qingshan init --workspace <ws>` PASS → `qingshan doctor --profile core` PASS → `python3 tools/run_portable_ci.py` PASS（376 tests）→ `tools/deployment_code_integrity.py` PASS。
2. `tools/intake_source_text.py`、`tools/intake_character_sources.py` 在合成 fixture 上 dry-run/写入 PASS（未在真实作品上跑）。
3. **第一次卡住**：走到「S1」需要四层剧本文件 + 逐集编排器 `nalu_pipeline.py`；编排器与线专属工具现已随本仓库发布在 `lines/nalu/runtime/tools/`（路径参数化，`tools/tests/test_nalu_runtime_port.py` 离线验证 bootstrap + status 可跑）；剩下的卡点是剧本四层本身必须手写（MANUAL_REQUIRED），本文件如实标注。
4. 真实边界：S3 起必须凭据 + 付费；每集有 5 处人工看图审核；发布无代码路径。

## 10. 尾贴广告（每集默认植入，线主 2026-10-22；codex_docs/ROGER-20260925-AD-TAIL-INTEGRATION.md）

- **默认关闭（线主 2026-10-29）**：广告由 X2C 统一加贴并分发，产线只发纯成片。仓库策略 `configs/ads/AD_POLICY_DEFAULT.json` 为 `ask:false, default:NONE`；某台机器确需片尾广告时，才在运行时放 `ads/policy.json`（`default_by_language` 或 `default`）开启。
- **素材位置**：`INBOX:<sku>` 先找运行时 `ads/inbox/<sku>.mp4`，再找仓库 `assets/ads/<sku>.mp4`（线主后补 `giggle_tail5s.mp4` / `giggle_tail5s_en.mp4`）；都没有记 `AD_ASSET_MISSING:<sku>`，照常出无广告成片，绝不卡 S7。角标按语言：zh「广告」、en「Ad」（槽合同 `label.text_zh/text_en`）；口播上限 zh 按汉字数 `spoken_chars_max`，en 按词数 `spoken_words_max_en`=12。
- **发行用广告版**：`deliverables/<EP>/<EP>_final_9x16_AD.mp4` 存在（且不早于正片）时 `publish_x2creel.py` / `codex_production.py` 心跳发行上传广告版，否则上传正片；发行记录写 `published_variant`（AD|FINAL）和 `published_video`。
- 答案写入 `manifest.ad_slot` **仅一次**（该文件被 S2 等阶段指纹绑定，二次改写会使后续阶段的缓存失效）；S7 开始前若晚到答案会被采纳（记 state 不改 manifest），S7 已开始则记入下一集。
- **两种输入方式，同一个槽**：方式 A `ads/inbox/<sku>.mp4`（现成成片，允许已自带「广告」角标/CTA字幕）；方式 B `ads/briefs/<sku>.json`（url/idea/assets/brand_docs/cta，走 `tools/adforge_adapter.py` 调外部 AdForge，`ADFORGE_ROOT` 未配置即 `ADAPTER_REQUIRED`，本线照常出无广告成片）。两种都进 `tools/ad_tail_package.py`（唯一技术门：格式/时长/响度/角标/OCR/口播字数与CTA不念，全部 fail-closed），再进 `tools/ad_tail_insert.py` 拼进 `content | ad | endcard`，产物 `<EP>_final_9x16_AD.mp4` 与原片分开存放，绝不覆盖。
- **不走剧集创意门**：广告只过技术门，不算镜头分母、不占缺陷预算、不进 FS-1；六项诊断（AD_TAIL_FORMAT/DURATION/LOUDNESS/LABEL_PRESENT/SHA_BOUND/OCR_CLEAN）挂在既有 `FINAL-AUDIT-COMPLETENESS` 之下，任一不过就是本集没有广告版，正片版完全不受影响。
- **独立账本**：`ads/transactions/` 与集内制作积分账本分开；配乐/视频以外的这笔新付费类别（首次投放广告）已按 seq=... 记入私有 SUPERVISOR_ORDERS。
- Mode B 顺序硬规则（demo 踩过的坑）：先出旁白测真实时长，再按时长定镜长喂给视频生成；CTA 网址只上字幕不念；spoken_chars 按 CJK 字符数，不按原始字符串长度。
- MANUAL_REQUIRED：brief 撰写（idea/assets/brand_docs/cta）、AdForge `.env` 凭据（线主手填，代理不写密钥）。ADAPTER_REQUIRED：`~/adforge` 未部署或缺三处本地补丁（`.env` 读取、`project.json` 规格读取、`verify_media` 接受期望时长/比例）时 Mode B 不可用，Mode A 不受影响。

## 11. 导演策略层（Direction Policy，生效 E09 起；codex_docs/ROGER-20260925-NALU-LINE-OPTIMIZATION.md）

- **原则**：生成前保证优于生成后验收——凡付费 POST 之后才能检查的东西只记诊断、永不触发重做；凡要保证的东西必须在写手/S1/提示词层（零成本）保证。本层**不新增任何重做触发条件**。
- **规则编号**：本文档的 R1–R8/W1/W2 在代码/配置里叫 **DP1–DP8/W1/W2**——`static_design_gate.py` 已占用 R1–R8（另一套摄影/节奏规则），`nalu_writer_selfcheck_seq29.py` 已占用 R5A–R9B（第三套），避免混淆。
- **门**：`tools/direction_policy_gate.py`（S1，离线）读 `configs/DIRECTION_POLICY_V1.json`；缺配置文件 = 全部规则关闭，旧集行为不变；合同未声明 `direction_policy.enforced: true` 只报告不阻断（同 `nalu_writer_selfcheck_seq29.py` 的 `enforced` 惯例）。只实现真正新增的集级/聚合检查：**DP1** 景别分布（CU+MCU≥55%、WS+FS≤20%、每场至多 1 个 WS 且须为该场首镜、对白镜禁 WS/FS）；**DP2** 集级 <1s 镜头占比 ≥10%；**DP3** 连续无对白 ≤3s（超出须 `silence_reason`，每集 ≤2 处 ≤6s）+ 对白时长占比 ≥75%（按镜头表推导，不等成片）。
- **DP4（表演指令）/DP6（关键动作可见）已实现**（`nalu_writer_selfcheck_seq29.py` 规则 7b/7c、`build_e0N_layers.py` 的 SETUPS/RESULT_OF）；**DP7（压力源）已实现但未授权**（`nalu_writer_selfcheck_seq29.py` 规则 8，仅在合同声明 `rule8_authorized` 时才阻断——待线主授权压缩原著）；**DP8（身份参考序列）已实现**（`build_keyframe_manifest.py`，Roger 2026-09-18「身份链条修复①–④」）；**DP5（语速不进提示词的数字）2026-09-27 修正**：原先「已满足」的判断是错的——`tools/editorial_pacing_contract.delivery_clause`（被 SD2/H3 渲染器调用）把「对白演绎目标每秒N个汉字」写进了每个对白拍的模型提示词（E09 规划提示词里实测命中）。现在该句只写说话方式（清晰连贯、语速自然偏快、不拖长字音、不为填满时长放慢），`cps` 仍校验并只留在合同 `dialogue_delivery` 供生成后 ASR 核实；`direction_policy_gate.scan_for_literal_rate_figure()` 放宽为识别「每秒N个汉字 / 每秒N字 / N字每秒 / N字/秒 / N chars|words per second」，并对编译后的 SD2/H3 对白串做回归测试。
- **W2（脸要亮）**：`tools/sd2_provider_prompt_renderer.py` 已能接收并注入 `plan.lighting_motivation`（【光效】句式，跟摄影句式同一惯例）；把每镜新增的 `lighting`（动机光源）字段从 GENERATION_CONTRACT 一路接到分组编译产出的 `plan` 里——**INTEGRATION_PENDING**，本轮未接通，缺字段时该句式静默不出现，不影响任何现有集。
- **W1（切点声音交叠）**：`tools/audio_cut_overlap.py` 已建好并用真实 ffmpeg 集成测试验证（切点两侧对称音量下潜/回升，不改总时长、不动视频流）。**未接入** `nalu_pipeline.py` 的 S7 装配链——现有链（渲染→烧字幕→片尾→选择性配乐→响度）没有在真实成片上验证过插入点，本 session 没条件冒险验证，故 `DIRECTION_POLICY_V1.json` 里 `W1.enabled=false`；接通并在真实集上验证后再打开。
- **时长/积分账本**（§六）：`tools/stage_time_ledger.py`，append-only 写 `workflow/nalu/<EP>/TIME_LEDGER.jsonl`，挂在 `nalu_pipeline.py` 的 `run_episode()` 阶段循环里每个阶段终态已知的那一行（不另设定时器；`SKIPPED_ALREADY_PASS` 不记事件）；`breakdown`（compute/remote_wait/human_wait/idle）是粗略近似（`compute` 恒 0，无法测；`human_wait` 取该阶段状态是否 `REVIEW_REQUIRED` 或含人工审核子步骤；`remote_wait` 取该阶段是否跑过付费步骤；其余算 `idle`），如实标注不是精确拆分。`print_status()` 末尾打印累计秒数/积分与逐阶段表。



## 12. 无人值守运行（部署时授权一次，之后不再问人）

问题不是「代理不够聪明」，是**权限问答本没有另一方**：交互会话里每条不在允许表上的命令都会弹问，
部署机器上没有人应答，会话就永远停在那里。三层一起解决，缺一层都不成立。

### 12.1 三份文件

| 文件 | 入库 | 内容 | 谁写 |
|---|---|---|---|
| `.claude/settings.json` | **是**（相对路径） | 允许本线自己的入口（`paid_stage.sh`、`nalu_pipeline.py`、review_fill、只读 shell）；禁止推送、发布、破坏性 git、读 `.env`、编辑 `workflow/**` 与 `.claude/**` | `automation_profile.py write` |
| `.claude/settings.local.json` | 否 | 同一套规则 + **本机绝对路径**（运行时根进 `additionalDirectories`，私密订单文件按绝对路径禁改） | 同上（生成物） |
| `.claude/unattended_runner.md` | 否 | 无人会话的行为准则：循环、四类必须交线主的决定、停下来的姿势 | 同上 |

```bash
python3 lines/nalu/runtime/tools/automation_profile.py write \
  --repo-root "$NALU_ENGINE_ROOT" --runtime-root "$NALU_RUNTIME_ROOT" --line-owner "<线主>"
python3 lines/nalu/runtime/tools/automation_profile.py check --repo-root "$NALU_ENGINE_ROOT"
```

入库的那份**不含任何绝对路径**（`write` 会自检并拒绝写出），否则一台机器的目录布局会跟着克隆跑遍所有机器。

### 12.2 怎么跑

```bash
lines/nalu/runtime/tools/run_unattended.sh E11 --max-turns 200 --max-budget-usd 5
```

`--permission-mode dontAsk`：**不在允许表上的动作被拒绝，而不是弹问**——没人应答时「问」等于「永久挂起」。
脚本持锁（同集不重叠）、把 `stream-json` 落到 `runtime/reports/<EP>_unattended_*.jsonl`；
若线主待决文件存在则**直接不启动**（exit 5），交给 cron/launchd 每 20 分钟触发即可。

停下来不是等超时：代理把待决说明（要什么、为什么、估算多少、不做的后果）写到
`runtime/reports/<EP>_OWNER_DECISION_PENDING.md` 然后退出。线主只读这一个文件就能决定。

### 12.3 权限不是授权（这层故意做不到的事）

允许表只写命令名。**模型不能给自己发钱**——任何机器上都不能：

- 订单（seq、集次范围、付费阶段、模型、上限、`paid_requests_allowed`）在线主的**私有 inbox**，
  由 `materialize_paid_authorization.py`（D-11）核对签发者、原文、回执字节、逐集上限与权利声明，
  任一项不符是**拒绝**不是警告；
- 第二把锁 `generation.paid_requests_enabled` 在运行时根；
- 逐集积分硬上限在 `nalu_budget_ledger.py`；
- 整批提示词门 K041、事务指纹去重也都在仓库自己的代码里。

所以 `Edit(./workflow/**)` 与 `Edit(./.claude/**)` 被**禁止**：前者是订单与审核回执所在，
后者是权限面本身——两者都是模型给自己扩权的路径。改这两处需要线主动手或改仓库。

一次只能授权一次：`NALU_PAID_ORDER_SEQ` 等坐标来自部署时写入的私有 inbox 与进程环境
（keychain / 服务定义），**不从 `.env` 文件读**——`paid_stage.sh` 只是在该文件不存在时才回退去读它，
且任何时候都不打印其值。

### 12.4 仍然必须交线主（自动化不改变这些）

订单未覆盖的付费类别（换装 i2i、超出返工守卫的重拍、单集缺陷预算超支；BGM 自 2026-10-22 起属默认条款，不在此列）、
剧情与台词文本改动、超出付费订单范围的发布（NO_PLATFORM_PUBLICATION 订单仍只交付不发布）。
第一类与第三类由 §4 定义；代理撞上就写待决说明停下，不自行批准。
S8 看片**不再**停线（线主 2026-11-20：「不要等我了，我自己看不过来」）：终审判拒 / 确认缺陷先由引擎做一轮自动修复
（`final_fix_round.py`，免费 S7 重剪 + 每单元最多一次付费 S6 重做，本轮上限 `NALU_FINAL_FIX_BUDGET_CREDITS`=45），
再终审一次，无论结论都继续；S8 由引擎按默认条款写批准记录（`approved_by: engine_default_terms`，附未解决问题）。
例外（线主 2026-12-04）：画面「油腻」或字幕漂移是这一轮的**必做项**（`PROCESSING_ARTIFACT` 免费去处理重渲染 / 未处理单元付费重做一次），
不能未经这一轮就按默认条款放行，巡检也不得裁定跳过；它不是扣发（不 hold 整条线）。
烧字（线主 2026-12-05 焚骨宴 E03）：H3 烧的字幕和我方字幕位置相同，**永远不同时出现**——单元/整场块里只要有 H3 烧字，S7 就不画我方字幕；
H3 逐短语烧字、短语间零点几秒的淡入淡出是正确烧字，每段停稳的字是台词原文、或在容差内（每段最多 max(1, 字数//8) 个错/漏/多字，且须是形近字：
OCR 不确定、字在帧间时有时无、或是 #446 标出的生僻字；容差表 `subtitle_text_match.BURN_TOLERANCE`）就直接接受，不重做；
超出容差（如常用字「销」代「捎」）走线主的烧字重做（owner_redo WRONG_BURN，用 60 积分预留），重做后仍超出按 BURN_UNRESOLVED 暂扣发行。
烧字判定不被噪声带偏（线主 2026-12-06 焚骨宴 E05）：整帧一次性的低置信小字、中日韩集里的拉丁字母低分读数、字幕带里偏离中线的单个布景字，都不算烧字，不会让正确烧字变成「付费重试」；不做任何提示词侧的防烧字。
只有字幕带（画面高度 0.55–0.95）里像字幕的字才算烧字：带外的字（招牌、匾额、布景、道具上的字，哪怕是乱码）只记一笔，不付费重试、不进线主重做、不扣发（线主 2026-11-30 规则，2026-12-06 焚骨宴 E05 VU-004 落实）。
质量返工必须改提示词（线主 2026-12-06）：S3 身份卡、S5 关键帧 Q1、S6 Q2 / 台词 QA 的每次重做，先按审核结论逐条写修正（`tools/redo_prompt_revision.py`：失败项 + 审核原话 + 改正规则，删除与之矛盾的措辞，身份/服装类问题同时调整参考图），记录新旧提示词差异；修正后与上一版完全相同则记 `REDO_NO_PROMPT_CHANGE`，不提交，走原有的默认接受。重做次数上限和费用不变。
**油腻 = 免费后期去油光（规则 B 修订 OILY_DESHINE_V1，主人 2026-12-14 批准）**：S7 对每个真人单元做本地去油光（`tools/face_deshine.py`，InsightFace 人脸 + 亮光源保护，medium 档，音频原样，0 积分，出错用原片），S6 Q2 和终审修复轮的油腻发现不论轻重**只记录、不付费重做**，同单元别的原因重做时免费带上哑光句；`NALU_FACE_DESHINE=0` 关滤镜，`NALU_OILY_PAID_REDO=1` 恢复旧付费规则。
H3 自己拍出的塑料感/蜡质/过度锐化的脸同属「油腻」，评审看到的烧字形变/乱码按错烧处理（2026-12-05 焚骨宴 E03；S7 测得容差内的单元，评审说的形变/乱码是短语切换，只记录不重做）：这类单元
（`owner_redo`）先于其他重做排期，另有预留 `NALU_FINAL_FIX_OWNER_REDO_CREDITS`=60（本轮合计上限 45+60）；钱仍不够时记
`OWNER_REDO_UNFUNDED`（进 REDO_BACKLOG），同样不能按默认条款当作已处理。
终审修复只买修得好的重做（FINAL_FIX_REDO_VALUE_V1，2026-12-13 焚骨宴 E11：52 积分 5 个重做 4 个没修好）：本线 E03–E11 实测，
ASR 测出的缺句重做 0/5 修好，在终审修复轮**只记录、不付费重做**（未解决清单、状态 note「recorded, no re-roll」）；油腻（实测付费重做 1/21）改由 S7 免费去油光处理，见下条；单元 S6 已经按同一类问题改过提示词再重做过的（如 beat_missing 后又 PLAN_MISMATCH），
或重做句已经在提示词里的，也只记录。同一单元因别的问题照样重做时，缺句的句子免费跟着带上。`NALU_FINAL_FIX_LOW_YIELD_KINDS=none` 恢复旧做法。
ASR 把台词写成同音字（「按府规」→「案服归」）不算缺句（HOMOPHONE_LINE_MATCH_V1，S6 台词 QA 与 S7 终审测量同用）。
要恢复旧的等待，在运行时 `qingshan.json` 设 `project.owner_review_required: true`。
（音色一致性失败自 2026-10-22 起按 §4.9 重做后默认接受并记录，不再停线。）
