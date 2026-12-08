#!/usr/bin/env python3
"""ROAN scriptless orders (SELL-DRAMA-2, ROAN A3 notice 2026-12-05T02:05Z, Stone approved 2026-12-06): an original
series written from the seller's step-3 choice, used as the series' "source" by the planner and the Opus writer.

A ROAN order may arrive WITHOUT a script.  It then carries ``payload.drama_plan``::

    {mode: "hot" | "product" | "custom", template_id, custom_text (<= 300 chars), product_ids (<= 5, first = hero),
     allocation: "auto_v1"}

* ``hot``      one of 16 popular genres (``configs/ROAN_DRAMA_TEMPLATES_V1.json`` ``hot``);
* ``product``  one of 7 live-commerce templates (``product``); the products are IN the plot, not only in the ads;
* ``custom``   the seller's own ``custom_text`` (a template is optional flavour).

The product names and images come from the order's ad block (``ad.segments_by_episode.E<NN>.sku_by_placement`` /
``.sku``; under ``auto_v1`` every placement of an episode carries the same product): the contiguous episode range of
each product is read from there, so the story and the ads always show the same product.  ``allocate`` is the
auto_v1 rule (30/n each, remainder to the earlier products, at least 6 episodes each; products beyond what fits are
dropped and reported) and is only used to check ROAN's ranges and for orders without per-episode skus.

What :func:`generate` does (the first ``adaptation_planner.py ensure`` of a scriptless ROAN job runs it; one Opus
call, ~10-20 credits, capped at ``credit_cap``):

1. one ``claude-opus-5-5`` call (cached material turn) writes the series bible -- title in the order's language,
   logline, world, cast (the ROAN host plays the lead; everyone 18+, age_safety) -- and one planner entry per
   episode (core conflict, reversals, timed payoff beats, 3 s / 10 s hook, cliffhanger, next opening), each with
   its ``product_beat`` (mode=product: how the range's product is used / discussed / shown in close-up / solves the
   problem or drives the reveal) and its ``live_cta`` (the story-motivated last beat that sends viewers to the live
   room; the end card itself is drawn by roan_ad);
2. the bible goes to ``sources/<work>/SERIES_BIBLE.{json,md}``; each episode entry becomes source chapter N
   (``as_delivered/chNNNN.md``) with ``SOURCE_INDEX.json`` and a ready ``SYNOPSIS.json`` (no summary calls);
3. ``series/ADAPTATION_PLAN.json`` is written with every episode (``series_complete``), so the planner does not
   replan until a deviation is flagged; a replan reads the bible (:func:`planner_section`);
4. the job record gets ``display_title`` (the bible's title when the order sent none, or an en order sent a CJK
   title) and the cast mapping.

:func:`writer_section` gives the Opus writer the bible, this episode's product (registered prop ``PROP-ROAN-P<k>``
with ``video_reference_card: true``; its image is the prop's reference card) and the live-room beat.

A ROAN order WITH a script stays script-faithful (the #454 guard): this module only adds its products as props.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

SCHEMA = "nalu.roan_series_bible.v1"
TEMPLATES_FILE = HERE.parent / "configs" / "ROAN_DRAMA_TEMPLATES_V1.json"
MODES = ("hot", "product", "custom")
MAX_CUSTOM_TEXT = 300
MAX_PRODUCTS = 5
MIN_EPISODES_PER_PRODUCT = 6
DEFAULT_EPISODES = 30
ALLOCATIONS = ("auto_v1",)
PROP_ID = "PROP-ROAN-P{k}"
JOB_FILE = "ROAN_JOB.json"
BIBLE_JSON, BIBLE_MD = "SERIES_BIBLE.json", "SERIES_BIBLE.md"
READING = "as_delivered"
TOOL = "roan_series_source.bible"
DEFAULTS: dict[str, Any] = {"max_tokens": 56000, "credit_cap": 45.0, "effort": "low", "ttl": "5m"}
ID_RE = re.compile(r"[A-Za-z0-9_\-:.]{1,80}")
CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]+")


class PlanError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ small helpers
def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def ep_id(n: int) -> str:
    return f"E{n:02d}"


def templates() -> dict[str, dict[str, Any]]:
    data = _read_json(TEMPLATES_FILE)
    return {"hot": data.get("hot") or {}, "product": data.get("product") or {}}


def template(template_id: str | None) -> tuple[str, dict[str, Any]]:
    """(kind, definition) of a template id; ('', {}) when unknown / none."""
    for kind, rows in templates().items():
        if template_id and template_id in rows:
            return kind, rows[template_id]
    return "", {}


# ------------------------------------------------------------------------------------------------ validation
def validate_drama_plan(raw: Any, *, has_script: bool) -> dict[str, Any]:
    """The order's ``drama_plan`` normalised; raises :class:`PlanError` with a clear job-start failure code."""
    if not isinstance(raw, dict):
        raise PlanError("DRAMA_PLAN_NOT_AN_OBJECT")
    mode = str(raw.get("mode") or "").strip().lower()
    if mode not in MODES:
        raise PlanError(f"DRAMA_PLAN_BAD_MODE:{mode[:20] or '-'}")
    tid = raw.get("template_id")
    tid = str(tid).strip() if tid not in (None, "") else ""
    kind, _ = template(tid)
    if tid and not kind:
        raise PlanError(f"DRAMA_PLAN_UNKNOWN_TEMPLATE:{tid[:40]}")
    if mode in ("hot", "product") and not tid:
        raise PlanError(f"DRAMA_PLAN_TEMPLATE_REQUIRED_FOR_{mode.upper()}")
    if mode in ("hot", "product") and kind != mode:
        raise PlanError(f"DRAMA_PLAN_TEMPLATE_NOT_A_{mode.upper()}_TEMPLATE:{tid[:40]}")
    text = raw.get("custom_text")
    text = CTRL_RE.sub(" ", str(text)).strip() if text not in (None, "") else ""
    if len(text) > MAX_CUSTOM_TEXT:
        raise PlanError(f"DRAMA_PLAN_CUSTOM_TEXT_TOO_LONG:{len(text)}>{MAX_CUSTOM_TEXT}")
    ids = raw.get("product_ids")
    if ids in (None, ""):
        ids = []
    if not isinstance(ids, list):
        raise PlanError("DRAMA_PLAN_PRODUCT_IDS_NOT_A_LIST")
    if len(ids) > MAX_PRODUCTS:
        raise PlanError(f"DRAMA_PLAN_TOO_MANY_PRODUCTS:{len(ids)}>{MAX_PRODUCTS}")
    clean: list[str] = []
    for pid in ids:
        if not ID_RE.fullmatch(str(pid or "")):
            raise PlanError("DRAMA_PLAN_BAD_PRODUCT_ID")
        if str(pid) not in clean:
            clean.append(str(pid))
    if mode == "product" and not clean:
        raise PlanError("DRAMA_PLAN_PRODUCTS_REQUIRED_FOR_PRODUCT")
    alloc = raw.get("allocation")
    alloc = str(alloc).strip() if alloc not in (None, "") else ""
    if alloc and alloc not in ALLOCATIONS:
        raise PlanError(f"DRAMA_PLAN_BAD_ALLOCATION:{alloc[:20]}")
    if not has_script and mode == "custom" and not text:
        raise PlanError("DRAMA_PLAN_CUSTOM_NEEDS_SCRIPT_OR_CUSTOM_TEXT")
    return {"mode": mode, "template_id": tid or None, "custom_text": text or None, "product_ids": clean,
            "allocation": alloc or "auto_v1"}


def allocate(n_products: int, episodes: int, minimum: int = MIN_EPISODES_PER_PRODUCT) -> tuple[list[tuple[int, int]],
                                                                                              int]:
    """auto_v1: contiguous ranges in checked order, episodes/n each, the remainder to the earlier products, at least
    ``minimum`` episodes each.  Returns ([(first, last)] per used product, products dropped)."""
    if n_products <= 0 or episodes <= 0:
        return [], max(0, n_products)
    used = min(n_products, max(1, episodes // minimum))
    base, extra = divmod(episodes, used)
    out, first = [], 1
    for i in range(used):
        size = base + (1 if i < extra else 0)
        out.append((first, first + size - 1))
        first += size
    return out, n_products - used


# ------------------------------------------------------------------------------------------------ products
def _sku_key(sku: dict[str, Any]) -> str:
    for k in ("id", "product_id", "sku_id"):
        if ID_RE.fullmatch(str(sku.get(k) or "")):
            return "id:" + str(sku[k])
    img = sku.get("image") if isinstance(sku.get("image"), dict) else {}
    return "name:" + str(sku.get("name") or "").strip() + "|" + str(img.get("sha256") or sku.get("image_sha256") or "")


def episode_sku(ad: Any, ep: str) -> dict[str, Any] | None:
    """The product of one episode in the order's ad block: sku_by_placement mid, then end, then sku."""
    segs = ad.get("segments_by_episode") if isinstance(ad, dict) else None
    seg = segs.get(ep) if isinstance(segs, dict) else None
    if not isinstance(seg, dict):
        return None
    sbp = seg.get("sku_by_placement") if isinstance(seg.get("sku_by_placement"), dict) else {}
    for cand in (sbp.get("mid"), sbp.get("end"), seg.get("sku")):
        if isinstance(cand, dict) and str(cand.get("name") or "").strip():
            return cand
    return None


def products_from_ad(ad: Any, product_ids: list[str], episodes: int) -> tuple[list[dict[str, Any]], list[str]]:
    """The order's products with their episode ranges, read from the per-episode skus.  Returns (products, warnings);
    products: [{index, id, name, image, first, last, episodes, prop_id}] in story order (hero = index 1)."""
    seen: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    warnings: list[str] = []
    for n in range(1, episodes + 1):
        sku = episode_sku(ad, ep_id(n))
        if sku is None:
            continue
        key = _sku_key(sku)
        if key not in seen:
            img = sku.get("image") if isinstance(sku.get("image"), dict) else None
            if img is None and sku.get("image_url"):
                img = {"url": sku.get("image_url"), "sha256": sku.get("image_sha256"), "ext": sku.get("image_ext")}
            seen[key] = {"id": str(sku.get("id") or sku.get("product_id") or sku.get("sku_id") or ""),
                         "name": CTRL_RE.sub(" ", str(sku["name"])).strip()[:80], "image": img, "episodes": []}
            order.append(key)
        seen[key]["episodes"].append(n)
    products = []
    for i, key in enumerate(order, 1):
        p = seen[key]
        eps = p["episodes"]
        if eps != list(range(eps[0], eps[-1] + 1)):
            warnings.append(f"PRODUCT_RANGE_NOT_CONTIGUOUS:{p['name']}")
        if not p["id"] and i <= len(product_ids):
            p["id"] = product_ids[i - 1]  # ROAN sends the products in checked order, the hero first
        products.append({"index": i, "id": p["id"], "name": p["name"], "image": p["image"], "first": eps[0],
                         "last": eps[-1], "episodes": eps, "prop_id": PROP_ID.format(k=i)})
    if products and product_ids and products[0]["id"] and products[0]["id"] != product_ids[0]:
        warnings.append(f"HERO_NOT_FIRST:{products[0]['id']}!={product_ids[0]}")
    want, dropped = allocate(len(product_ids) or len(products), episodes)
    got = [(p["first"], p["last"]) for p in products]
    if products and got != want[:len(got)]:
        warnings.append(f"RANGES_DIFFER_FROM_AUTO_V1:{got}!={want}")
    missing = [pid for pid in product_ids if pid not in {p["id"] for p in products}]
    if missing:
        warnings.append(f"PRODUCTS_NOT_IN_EPISODE_SKUS:{missing}")
    return products, warnings


def product_for(job: dict[str, Any], ep: str) -> dict[str, Any] | None:
    m = re.fullmatch(r"E(\d+)", str(ep or "").upper())
    n = int(m.group(1)) if m else 0
    for p in job.get("products") or []:
        if isinstance(p, dict) and int(p.get("first") or 0) <= n <= int(p.get("last") or 0):
            return p
    return None


# ------------------------------------------------------------------------------------------------ job record
def load_job(runtime: Path | str | None) -> dict[str, Any]:
    if runtime is None:
        return {}
    return _read_json(Path(runtime) / "series" / JOB_FILE)


def generated(runtime: Path | str | None) -> bool:
    """A scriptless ROAN job on this runtime (the series is written from the drama_plan).  Never raises."""
    try:
        job = load_job(runtime)
        return bool(job.get("generated") and isinstance(job.get("drama_plan"), dict))
    except Exception:  # noqa: BLE001
        return False


def work_dir(runtime: Path, job: dict[str, Any]) -> Path:
    import adaptation_planner as ap  # noqa: PLC0415
    found, _, _ = ap.source_work(runtime)
    if found is not None:
        return found
    slug = str(job.get("source_work") or "").strip()
    return Path(runtime) / "sources" / (slug or "roan_series")


# ------------------------------------------------------------------------------------------------ the prompt
BIBLE_SYSTEM = """你是 NALU 竖屏真人短剧的总编剧（showrunner）。这次没有原著、也没有客户剧本：客户（直播间主播）在 ROAN 平台下单时只选了题材/模板{custom}。你要从零原创一整部 {n} 集的爽剧（每集约 {seconds} 秒），写出**系列圣经**和**全部 {n} 集的分集大纲**，下游编剧逐集按你的大纲写剧本。

写作规则（研报节奏，优先级最高）：
1. **爽点每 20–30 秒一个**：受辱→回击、秘密曝光、权力翻转、当面打脸、交易翻盘、威胁升级、感情张力骤升。没有交代型、念台词的集。
2. 每集只有 1 个核心冲突（MAIN 事件）+ 最多 1 个次事件；1–2 个反转发生在这个冲突内部。
3. 开场：第 3 秒前就是冲突本身，第 10 秒内落下第一个清楚的冲突或反差；E02 起开场接住上一集最后一个画面，5 秒内兑现上一集的钩子。
4. 每集结尾停在悬念上（不解决、不抒情），写清下一集开头怎样兑现。全剧有清楚的主线、阶段性高潮（约第 10、20 集）和大结局（第 {n} 集收束主线）。
5. 人物克制：全剧 4–7 个主要人物，每集 2–4 个说话角色；人物名、身份、关系前后一致。人物名和剧名用订单语言（{lang_rule}）。
6. {age_rule}
7. 内容尺度：能在 X / YouTube / TikTok 发；可以有亲吻和亲密，不露点、不写性行为、不写血腥细节。
8. 场景可拍：多数戏放在少数几个反复使用的地点（家、店、公司、街口……），不写大场面、群戏、特效。
9. **每集最后一拍引导观众进直播间**（live_cta）：结尾钩子落下后，主角（主播本人演）一句有剧情动机的话或一个动作把观众引向直播间——现代题材可以直接在戏里提「今晚直播」「来直播间」；古装等非现代题材用不破坏世界观的说法（如「想知道后来？来找我」），配合看向镜头的一眼。不念房号、不念网址（片尾卡会显示）。一句话，≤20 字。
{product_rules}
研报模式工具箱（每集标出用了哪些）：IDENTITY_GAP 身份信息差 / CONDITIONAL_DEAL 有条件的交易 / FORCED_ALLIANCE 被迫结盟 / MOCKERY_REVERSAL 嘲讽→反转 / EVIDENCE_REVEAL 物证揭穿 / POWER_ESCALATION 权力差升级。
节拍类型（payoff_beats.type 只用这些）：HUMILIATION_PAYBACK / IDENTITY_REVEAL / POWER_SHIFT / SECRET_REVEALED / THREAT_ESCALATION / CONFRONTATION / ROMANTIC_SPIKE / REVERSAL / DISCOVERY（模式名如 EVIDENCE_REVEAL、MOCKERY_REVERSAL 只写进 patterns，不当节拍类型）。

输出：只输出一个 JSON 对象（不要代码围栏、不要解释），字段要短而具体（每个字符串一两句）；字符串里引用台词或名称一律用「」，**不要用英文双引号**（会让 JSON 失效）。结构如下：
{{
 "title": "剧名（订单语言，≤12 个汉字或 ≤6 个英文单词）",
 "logline": "一句话卖点",
 "premise": "故事前提（3–4 句）：主角是谁、处境、想要什么、最大的对手和赌注",
 "world": "时代、城市/地点、主要反复使用的场景（3–5 个）",
 "tone": "基调",
 "look": {{"era_lock": "CONTEMPORARY|EAST_ASIAN_PERIOD|AUTHORED_WORLD", "palette": "底色；点色；肤色（一句）", "lighting": "日景/夜景/室内的光从哪里来（一句）", "texture": "画面质感（一句）", "avoid": ["本剧绝不能出现的时代/文化/画风漂移（4–6 条）"]}},
 "arc": "全剧走向（4–6 句）：开局、第一阶段高潮、中段翻转、终局",
 "cast": [{{"name": "人物名", "role": "protagonist|love_interest|antagonist|ally|family|other", "plays": "male_lead|female_lead|male_second|female_second|supporting|", "age": "屏幕年龄数字（如 26）", "sex": "male|female", "identity": "身份与秘密", "want": "想要什么", "relation": "与主角的关系", "look": "外形一句", "voice": "声音画像一句"}}],
 "host_character": "主播本人演的人物名（主角）",
 "products": [{{"index": 1, "name": "商品名", "role_in_story": "这个商品在本区段剧情里的作用（一句）"}}],
 "foreshadowing": [{{"plant": "E0x", "payoff": "E0y", "what": "埋什么、怎么收"}}],
 "episodes": [
  {{
   "episode": "E01",
   "title": "集名（≤10 字）",
   "core_conflict": "谁要什么、谁挡着、赌注是什么",
   "protagonist_goal": "主角本集看得见的目标",
   "main_event": "MAIN 事件",
   "secondary_event": "次事件（没有就空字符串）",
   "reversals": ["反转 1", "反转 2（可选）"],
   "payoff_beats": [{{"at_s": 3, "type": "CONFRONTATION", "beat": "看得见的动作或道具"}}],
   "opening_hook": {{"at_3s": "第 3 秒前的冲突画面", "at_10s": "第 10 秒内的第一个冲突/反差", "pays_off_previous": "怎样接住上一集最后一个画面（E01 空字符串）"}},
   "cliffhanger": {{"image": "最后一个画面", "open_question": "观众带走的问题"}},
   "next_opening": "下一集开头如何兑现钩子",
   "patterns": ["MOCKERY_REVERSAL"],
   "product_beat": "{product_beat_hint}",
   "live_cta": "结尾引导进直播间的那一句/那一拍",
   "canon_changes": ["本集之后正典的变化"]
  }}
 ],
 "cast_ages": [{{"who": "人物名", "on_screen_age": "数字", "source_age": ""}}]
}}
要求：episodes 恰好 {n} 条，集号 E01–{last} 连续；每集 payoff_beats 3–4 个、at_s 在 0–{seconds} 之间、相邻间隔 ≤30 秒；cast 里每个人都是成年人（孩子例外见上）。"""

PRODUCT_RULES = """10. **带货商品写进剧情，不只是广告位**（mode=product）：商品按集数区段出现（见材料里的「商品区段」）。在每个区段里，那个商品**每一集都要真的出现在故事里**：被使用、被讨论、有一个看得清的道具特写，并且**解决一个问题或推动一次揭示/反转**（product_beat 写清这一集它怎么出场、在哪一拍起作用）。主推商品（第 1 个）同时是全剧的主线商品：它的区段之外也可以偶尔出现（主角的随身物），但不抢当前区段商品的戏。商品要自然——它服务剧情，不念广告词、不报价格、不说「买它」；商品名在戏里最多提一两次。商品外观以商品图为准（下游会用商品图做道具参考卡）。
"""

FAITHFUL_PRODUCT_NOTE = ("- 本剧是客户自己的剧本（忠实执行）：商品只作为道具出现在剧本里本来就合适的场景（被使用、被看到），"
                         "不为商品新增情节、台词或人物。")


def _cast_brief(job: dict[str, Any]) -> list[str]:
    rows = job.get("cast_files") or job.get("cast") or []
    if job.get("cast_mode") != "provided" or not rows:
        return ["- 用户没有提供主演照片：按剧设计人物（主角就是直播间主播在戏里的化身）。"]
    out = ["- 用户提供了主演照片，照片的人演这些位置（人物名、性别、年龄段要和这些位置对得上）："]
    for c in rows:
        bits = [str(c.get("role"))]
        if c.get("is_host"):
            bits.append("直播间主播本人 → 演主角")
        if c.get("name"):
            bits.append(f"指定人物名「{c['name']}」")
        if c.get("relation"):
            bits.append(f"与主角关系：{c['relation']}")
        out.append(f"  - 第 {c.get('order')} 位：" + "，".join(bits))
    return out


def bible_prompts(job: dict[str, Any]) -> tuple[str, str]:
    import age_safety  # noqa: PLC0415 -- same directory (#454 adults-only casting)
    plan = job.get("drama_plan") or {}
    n = int(job.get("episodes") or DEFAULT_EPISODES)
    seconds = int(job.get("seconds_per_episode") or 90)
    lang = str(job.get("language") or "zh")
    kind, tpl = template(plan.get("template_id"))
    products = [p for p in job.get("products") or [] if isinstance(p, dict)]
    product_mode = plan.get("mode") == "product" and bool(products)
    system = BIBLE_SYSTEM.format(
        n=n, seconds=seconds, last=ep_id(n), age_rule=age_safety.RULE_ZH,
        custom="，并写了一段自己的想法" if plan.get("custom_text") else "",
        lang_rule="中文订单用中文名" if lang == "zh" else "英文订单：剧名和人物名用英文（美国观众的自然名字），台词由下游写成英文",
        product_rules=PRODUCT_RULES if product_mode else "",
        product_beat_hint=("本集商品怎么出场、在哪一拍解决问题或推动揭示" if product_mode else "空字符串"))
    title = str(job.get("title") or "").strip()
    if title == job.get("job_id"):
        title = ""
    out = [f"# 原创短剧订单材料（ROAN 订单 {job.get('job_id')}）", "",
           f"- 剧集语言：{lang}；总集数：{n}；每集约 {seconds} 秒；画面 "
           + ("横屏 16:9" if (job.get("video") or {}).get("orientation") == "landscape" else "竖屏 9:16"),
           f"- 剧名：{'「' + title + '」（客户给的，沿用；英文订单给了中文名时另起英文剧名）' if title else '客户没给剧名，你来起'}"]
    if tpl:
        out += ["", f"## 题材/模板：{tpl.get('name_zh')}（{plan.get('template_id')}，{'带货模板' if kind == 'product' else '热门题材'}）",
                f"- 背景：{tpl.get('setting', '')}", f"- 类型惯例：{tpl.get('conventions', '')}",
                f"- 基调：{tpl.get('tone', '')}", "- 常见节拍：" + "；".join(tpl.get("typical_beats") or [])]
        if tpl.get("product_role"):
            out.append(f"- 商品在剧情里的作用：{tpl['product_role']}")
    if lang.startswith("en"):  # 2026-12-07: the intern's English short-drama report (light reference only)
        try:
            import adaptation_planner as _ap  # noqa: PLC0415 -- same directory
            out += ["", _ap.EN_MARKET_NOTE]
        except Exception:  # noqa: BLE001
            pass
    if plan.get("custom_text"):
        out += ["", "## 客户自己的想法（必须体现，作为本剧的核心设定）", str(plan["custom_text"])]
    out += ["", "## 选角"] + _cast_brief(job)
    if products:
        out += ["", "## 商品区段（ROAN 已按勾选顺序分好，剧情必须和这个区段一致）"]
        for p in products:
            out.append(f"- 商品 {p['index']}{'（主推，全剧主线商品）' if p['index'] == 1 else ''}：「{p['name']}」，"
                       f"第 {p['first']}–{p['last']} 集")
        if not product_mode:
            out.append("- 这些商品是直播间在卖的东西：可以作为人物的日常用品自然出现，不强求每集。")
    out += ["", "现在输出 JSON。"]
    return system, "\n".join(out) + "\n"


# ------------------------------------------------------------------------------------------------ validation
def validate_bible(data: dict[str, Any] | None, n: int, product_mode: bool) -> list[str]:
    if not isinstance(data, dict):
        return ["NOT_JSON"]
    errors = []
    if not str(data.get("title") or "").strip():
        errors.append("NO_TITLE")
    if not isinstance(data.get("cast"), list) or not data["cast"]:
        errors.append("NO_CAST")
    eps = [e for e in data.get("episodes") or [] if isinstance(e, dict)]
    if len(eps) < n:
        errors.append(f"EPISODES:{len(eps)}<{n}")
    for i, e in enumerate(eps[:n], 1):
        if str(e.get("episode") or "").upper() != ep_id(i):
            errors.append(f"EPISODE_ID:{e.get('episode')}!={ep_id(i)}")
            break
        for k in ("core_conflict", "cliffhanger"):
            if not e.get(k):
                errors.append(f"MISSING:{ep_id(i)}:{k}")
        if product_mode and not str(e.get("product_beat") or "").strip():
            errors.append(f"MISSING:{ep_id(i)}:product_beat")
    return errors[:12]


# ------------------------------------------------------------------------------------------------ rendering
def chapter_text(e: dict[str, Any], product: dict[str, Any] | None) -> str:
    import adaptation_planner as ap  # noqa: PLC0415
    n = int(re.sub(r"\D", "", str(e.get("episode") or "0")) or 0)
    body = ap.entry_markdown({**e, "source": {"chapters": [n]}})
    body = "\n".join(ln for ln in body.splitlines() if not ln.startswith("- 原著素材"))
    lines = [f"第{n}章 {e.get('title', '')}", "", body.replace(f"### {e.get('episode')}", "###", 1)]
    if product and str(e.get("product_beat") or "").strip():
        lines.append(f"- 本集商品：「{product['name']}」（道具 {product['prop_id']}）：{e.get('product_beat', '')}")
    if e.get("live_cta"):
        lines.append(f"- 结尾引导进直播间：{e['live_cta']}")
    return "\n".join(lines).strip() + "\n"


def bible_markdown(b: dict[str, Any], job: dict[str, Any]) -> str:
    L = [f"# 系列圣经《{b.get('title', '')}》（ROAN 无剧本订单，系统原创）", "",
         f"- 一句话：{b.get('logline', '')}", f"- 前提：{b.get('premise', '')}", f"- 世界：{b.get('world', '')}",
         f"- 基调：{b.get('tone', '')}", f"- 全剧走向：{b.get('arc', '')}"]
    look = b.get("look") if isinstance(b.get("look"), dict) else {}
    if look:  # the writer turns it into SERIES_CARD visual_culture_contract (palette / lighting / forbidden)
        avoid = "；".join(str(a) for a in look.get("avoid") or [] if str(a).strip())
        L.append(f"- 视觉（写进 SERIES_CARD visual_culture_contract）：era_lock {look.get('era_lock', '')}；"
                 f"色彩 {look.get('palette', '')}；光线 {look.get('lighting', '')}；质感 {look.get('texture', '')}"
                 + (f"；禁止 {avoid}" if avoid else ""))
    L += ["", "## 人物（全部成年）"]
    for c in b.get("cast") or []:
        if isinstance(c, dict):
            L.append(f"- {c.get('name')}（{c.get('role', '')}{'，' + str(c.get('plays')) if c.get('plays') else ''}，"
                     f"{c.get('age', '')} 岁，{c.get('sex', '')}）：{c.get('identity', '')}；想要 {c.get('want', '')}；"
                     f"{c.get('relation', '')}；外形 {c.get('look', '')}；声音 {c.get('voice', '')}")
    if b.get("host_character"):
        L.append(f"- 主播本人演：{b['host_character']}")
    prods = job.get("products") or []
    if prods:
        roles = {int(p.get("index") or 0): p.get("role_in_story") for p in b.get("products") or [] if isinstance(p, dict)}
        L += ["", "## 商品区段（剧情与广告位同一商品）"]
        for p in prods:
            L.append(f"- 第 {p['first']}–{p['last']} 集：「{p['name']}」（道具 {p['prop_id']}"
                     f"{'，主推' if p['index'] == 1 else ''}）{('：' + roles[p['index']]) if roles.get(p['index']) else ''}")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------ generate
def _call_opus(system: str, user: str, key: str, *, max_tokens: int, cap: float, post: Callable | None,
               sleep: Callable[[float], None], dump_dir: Path | None = None) -> tuple[dict[str, Any] | None, list[dict[str, Any]], float, str]:
    import adaptation_planner as ap  # noqa: PLC0415
    import opus_screenplay_writer as ow  # noqa: PLC0415
    ttl, effort = str(DEFAULTS["ttl"]), str(DEFAULTS["effort"])
    messages = [ow.cached_user(user, ttl), {"role": "assistant", "content": [{"type": "text", "text": ap.PLAN_ACK}]},
                {"role": "user", "content": [{"type": "text", "text": ap.PLAN_GO}]}]
    attempts: list[dict[str, Any]] = []
    spent, text = 0.0, ""
    for attempt in (1, 2):
        worst = ow.worst_case_credits(ow.estimate_tokens(system + user) if attempt == 1 else 300,
                                      0 if attempt == 1 else ow.estimate_tokens(system + user), max_tokens, ttl)
        if spent + worst > cap:
            attempts.append({"attempt": attempt, "reason": f"BUDGET:{spent:.1f}+{worst}>{cap}"})
            break
        body = ow.request_body(system, messages, max_tokens=max_tokens, effort=effort, ttl=ttl)
        try:
            resp = ow.call(body, key, post=post or ow.http_post, sleep=sleep)
        except ow.WriterCallError as exc:
            attempts.append({"attempt": attempt, "reason": f"HTTP:{str(exc)[:200]}"})
            break
        usage = resp.get("usage") or {}
        cost = ow.credits(usage, ttl)
        spent += cost
        text = ow.response_text(resp)
        if dump_dir is not None:  # every attempt kept (an unparseable answer is the evidence for the next fix)
            (Path(dump_dir) / f"bible_response_{attempt}.txt").write_text(text or "", encoding="utf-8")
        parsed = ap.parse_json_object(text)
        ok = resp.get("stop_reason") == "end_turn" and isinstance(parsed, dict)
        attempts.append({"attempt": attempt, "credits": round(cost, 4), "stop_reason": resp.get("stop_reason"),
                         "usage": {k: v for k, v in usage.items() if isinstance(v, (int, float))}, "parsed": ok})
        if ok:
            return parsed, attempts, spent, text
        messages = [ow.cached_user(user, ttl), {"role": "assistant", "content": [{"type": "text", "text":
                    (text or "").strip()[:120] or "（空）"}]},
                    {"role": "user", "content": [{"type": "text", "text": "上一条回复不可用。" + ap.PLAN_GO}]}]
    return None, attempts, spent, text


def generate(engine: Path, runtime: Path, ep: str = "E01", *, post: Callable | None = None,
             opus_post: Callable | None = None, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Series bible + every episode's outline -> source chapters + SYNOPSIS + the full ADAPTATION_PLAN."""
    import adaptation_planner as ap  # noqa: PLC0415
    engine, runtime = Path(engine), Path(runtime)
    job = load_job(runtime)
    if not generated(runtime):
        return {"status": "FAILED", "reason": "NOT_A_SCRIPTLESS_ROAN_JOB", "exit": ap.EXIT_FAILED}
    key = ap.api_key(engine, runtime)
    if not key:
        return {"status": "FAILED", "reason": "HOPSAPI_API_KEY_MISSING", "exit": ap.EXIT_FAILED}
    n = int(job.get("episodes") or DEFAULT_EPISODES)
    product_mode = (job.get("drama_plan") or {}).get("mode") == "product" and bool(job.get("products"))
    system, user = bible_prompts(job)
    d = ap.planner_dir(runtime)
    d.mkdir(parents=True, exist_ok=True)
    (d / "bible_request_system.txt").write_text(system, encoding="utf-8")
    (d / "bible_request_user.txt").write_text(user, encoding="utf-8")
    data, attempts, credits, text = _call_opus(system, user, key, max_tokens=int(DEFAULTS["max_tokens"]),
                                               cap=float(DEFAULTS["credit_cap"]), post=opus_post, sleep=sleep,
                                               dump_dir=d)
    (d / "bible_response.txt").write_text(text or "", encoding="utf-8")
    model = ap.PLANNER_MODEL
    if credits:
        ap.record_spend(runtime, ep, model, credits, {}, TOOL)
    errors = validate_bible(data, n, product_mode) if data is not None else ["OPUS_UNUSABLE"]
    if errors:  # the Codex model once (cheap; no thinking budget to manage)
        ftext, row = ap.chat(ap.FALLBACK_MODEL, system, user + "\n\n" + ap.PLAN_GO, key, max_tokens=32000,
                             post=post or ap.http_post, sleep=sleep)
        c = float(row.get("credits") or 0)
        credits += c
        if c:
            ap.record_spend(runtime, ep, ap.FALLBACK_MODEL, c, {k: row[k] for k in ("prompt_tokens",
                            "completion_tokens") if k in row}, TOOL + "_fallback")
        fdata = ap.parse_json_object(ftext or "")
        ferrors = validate_bible(fdata, n, product_mode)
        attempts.append({"model": ap.FALLBACK_MODEL, "credits": round(c, 4), "errors": ferrors[:6],
                         "opus_errors": errors[:6]})
        if not ferrors:
            data, model, errors = fdata, ap.FALLBACK_MODEL, []
    state = {"credits": round(credits, 4), "attempts": attempts, "finished_at": _now()}
    if errors or data is None:
        _write_json(d / "bible_build.json", {**state, "status": "FAILED", "errors": errors})
        _note(runtime, f"ROAN 无剧本订单：系列圣经生成失败（{'；'.join(errors[:3])}，{credits:.1f} 积分）")
        return {"status": "FAILED", "reason": "BIBLE_UNUSABLE:" + ";".join(errors[:3]), "exit": ap.EXIT_FAILED,
                **state}
    out = install(engine, runtime, job, data, model=model, credits=credits)
    _write_json(d / "bible_build.json", {**state, "status": "OK", "model": model, **out})
    _note(runtime, f"ROAN 无剧本订单：系列圣经《{out['title']}》+ {n} 集大纲已生成（{model}，{credits:.1f} 积分）")
    return {"status": "OK", "exit": ap.EXIT_OK, "model": model, "episodes": n, **state, **out}


def install(engine: Path, runtime: Path, job: dict[str, Any], bible: dict[str, Any], *, model: str,
            credits: float) -> dict[str, Any]:
    import adaptation_planner as ap  # noqa: PLC0415
    import age_safety  # noqa: PLC0415
    n = int(job.get("episodes") or DEFAULT_EPISODES)
    work = work_dir(runtime, job)
    folder = work / READING
    folder.mkdir(parents=True, exist_ok=True)
    eps = [e for e in bible.get("episodes") or [] if isinstance(e, dict)][:n]
    for c in bible.get("cast") or []:  # adults only (#454): an under-18 age is aged up in the canon itself
        if isinstance(c, dict) and age_safety.classify(c.get("age")) == age_safety.AGED_UP:
            c["age"] = age_safety.aged_up_text(c.get("age"))
    for i, e in enumerate(eps, 1):  # chapter N = episode N (before normalise: no NO_SOURCE_CHAPTERS advisories)
        e["episode"] = ep_id(i)
        e["source"] = {"chapters": [i], "events_used": [], "compressed_chapters": []}
    plan_data, notes = ap.normalise_plan({**bible, "episodes": eps}, "E01", n)
    syn: dict[str, Any] = {}
    total = 0
    for i, e in enumerate(plan_data["episodes"], 1):
        text = chapter_text(e, product_for(job, ep_id(i)))
        (folder / f"ch{i:04d}.md").write_text(text, encoding="utf-8")
        total += len(text)
        cl = e.get("cliffhanger") if isinstance(e.get("cliffhanger"), dict) else {}
        summary = f"{e.get('core_conflict', '')}；{e.get('main_event', '')}；结尾：{cl.get('open_question', '')}"
        syn[str(i)] = {"title": str(e.get("title") or "")[:40], "summary": summary[:400], "sha": ap._sha(text),
                       "chars": len(text)}
    bible_view = {k: bible.get(k) for k in ("title", "logline", "premise", "world", "tone", "look", "arc", "cast",
                                            "host_character", "products", "foreshadowing", "cast_ages")}
    _write_json(work / BIBLE_JSON, {"schema": SCHEMA, "job_id": job.get("job_id"), "built_at": _now(),
                                    "model": model, "credits": round(credits, 2),
                                    "drama_plan": job.get("drama_plan"), "products": job.get("products") or [],
                                    **bible_view})
    (work / BIBLE_MD).write_text(bible_markdown(bible, job), encoding="utf-8")
    _write_json(work / "SOURCE_INDEX.json", {
        "status": "OK", "work": str(bible.get("title") or job.get("title") or ""), "title": bible.get("title"),
        "author": f"NALU original for ROAN order {job.get('job_id')}", "origin": "roan_series_source.generate",
        "authorization": "ROAN 平台订单：系统按用户选择的模板与描述原创的剧本",
        "language": job.get("language"), "chapters_found": n, "chapter_range": [1, n],
        "missing_chapter_numbers": [], "canonical_reading_script": READING, "generated": True})
    _write_json(work / "SYNOPSIS.json", {"schema": ap.SYNOPSIS_SCHEMA, "work": work.name, "updated_at": _now(),
                                         "model": model, "chapter_count": n, "chapters": syn})
    plan = {"schema": ap.SCHEMA, "work": work.name, "author": "", "built_at": _now(), "built_ts": time.time(),
            "built_for_episode": "E01", "reason": "ROAN_GENERATED_SERIES", "model": model,
            "credits": round(credits, 2), "age_safety": age_safety.VERSION, "series_complete": True,
            "series_episodes": n, "window": {"start": 1, "end": n, "chars": total, "chapters": list(range(1, n + 1))},
            **{k: bible.get(k) for k in ("arc", "foreshadowing", "cast_ages") if bible.get(k) is not None},
            "consumed_chapters": list(range(1, n + 1)), "advisories": notes, "episodes": plan_data["episodes"]}
    _write_json(ap.plan_path(runtime), plan)
    ap.plan_md_path(runtime).write_text(ap.plan_markdown(plan), encoding="utf-8")
    # the job record: the on-screen title (the bible's when the order sent none / a CJK title on an en order)
    title = str(bible.get("title") or "").strip()[:80]
    rec = load_job(runtime)
    order_title = str(rec.get("title") or "").strip()
    cjk = re.search(r"[㐀-鿿]", order_title or "")
    if title and (not order_title or order_title == rec.get("job_id") or (rec.get("language") == "en" and cjk)):
        rec["display_title"] = title
    rec["series_bible"] = {"path": str(work / BIBLE_MD), "title": title, "host_character": bible.get("host_character"),
                           "built_at": _now(), "credits": round(credits, 2), "model": model}
    _write_json(Path(runtime) / "series" / JOB_FILE, rec)
    try:
        cfg = _read_json(Path(runtime) / "qingshan.json")
        if cfg and rec.get("display_title"):
            cfg.setdefault("project", {})["title"] = rec["display_title"]
            _write_json(Path(runtime) / "qingshan.json", cfg)
    except OSError:
        pass
    return {"title": title, "display_title": rec.get("display_title") or order_title, "work": str(work),
            "advisories": notes[:10]}


def _note(runtime: Path, line: str) -> None:
    try:
        import opus_screenplay_writer as ow  # noqa: PLC0415
        ow.status_note(runtime, line)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------------------------------------ writer / planner
def _bible_md(runtime: Path, job: dict[str, Any]) -> str:
    try:
        return (work_dir(runtime, job) / BIBLE_MD).read_text(encoding="utf-8")
    except OSError:
        return ""


def product_block(job: dict[str, Any], ep: str, *, faithful: bool = False) -> str:
    p = product_for(job, ep)
    if not p:
        return ""
    img = " ".join(str(x) for x in [p.get("image_file") or ""] if x)
    L = [f"## 本集带货商品：「{p['name']}」（第 {p['first']}–{p['last']} 集的商品{'，主推' if p['index'] == 1 else ''}）",
         f"- 在 CAST_PROPS 的 props 里登记这个商品：`id: {p['prop_id']}`，`name` 写商品名「{p['name']}」，"
         f"`video_reference_card: true`，`note` 用一句英文写它的外观（形状、颜色、材质、大小）——商品图是它的道具参考卡"
         + (f"（{Path(img).name}）" if img else "") + "，画面里的商品必须和商品图一致。"]
    if faithful:
        L.append(FAITHFUL_PRODUCT_NOTE)
    elif (job.get("drama_plan") or {}).get("mode") != "product":
        L.append("- 这是直播间在卖的东西：合适的话作为人物的日常用品自然出现（使用或看到），不强求、不为它加戏。")
    else:
        L += ["- 商品**真的进剧情**：本集至少一个镜头有人使用或拿着它（动作行用 `{道具 …}` 写出），至少一句台词自然提到它，"
              "至少一个看得清的道具特写，并且它**解决一个问题或推动一次揭示/反转**（照大纲的 product_beat）。",
              "- 不念广告词、不报价格、不说「买它」；商品名在台词里最多一两次；包装上的字和 logo 照商品图原样（这是唯一可以带字的道具）。"]
    return "\n".join(L)


def cta_block(entry: dict[str, Any] | None) -> str:
    cta = str((entry or {}).get("live_cta") or "").strip()
    return ("## 结尾引导进直播间（ROAN 订单，每集都要）\n"
            "- 结尾钩子落下后的最后一拍：主角（主播本人演）一句有剧情动机的话或一个动作，把观众引向直播间"
            + (f"（大纲：「{cta}」）" if cta else "")
            + "；不念房号、不念网址（片尾卡会显示），不破坏世界观；台词 ≤20 字，后面不再加戏。")


def writer_section(runtime: Path, ep: str) -> str:
    """The Opus writer's ROAN section: series bible + this episode's product + the live-room beat (scriptless job);
    for a script-faithful ROAN job only the product as a prop.  '' when there is nothing to add.  Never raises."""
    try:
        job = load_job(runtime)
        if not job:
            return ""
        if not generated(runtime):
            block = product_block(job, ep, faithful=True)
            return block + "\n" if block else ""
        import adaptation_planner as ap  # noqa: PLC0415
        entry = ap.plan_entries(ap.load_plan(Path(runtime))).get(str(ep).upper()) or {}
        parts = ["## 系列圣经（ROAN 无剧本订单：本剧是系统原创，没有原著；人物、关系、商品区段以此为准）",
                 _bible_md(runtime, job).strip()[:9000]]
        block = product_block(job, ep)
        if block:
            parts.append(block)
        parts.append(cta_block(entry))
        return "\n\n".join(p for p in parts if p) + "\n"
    except Exception:  # noqa: BLE001
        return ""


def planner_section(runtime: Path) -> str:
    """The bible for a replan of a scriptless ROAN series ('' otherwise).  Never raises."""
    try:
        if not generated(runtime):
            return ""
        job = load_job(runtime)
        return ("## 零、系列圣经（ROAN 无剧本订单的原创剧：下面的「原著章节」就是原先的分集大纲，第 N 章 = 第 N 集；"
                "重做大纲时保持商品区段与每集结尾引导进直播间）\n" + _bible_md(runtime, job).strip()[:9000] + "\n")
    except Exception:  # noqa: BLE001
        return ""


def dispatch_products(job: dict[str, Any], runtime: Path, *, faithful: bool) -> str:
    """The products table for the E01 dispatch (copied into every later dispatch)."""
    prods = [p for p in job.get("products") or [] if isinstance(p, dict)]
    if not prods:
        return ""
    cs = "$NALU_RUNTIME_ROOT/runtime/character_sources"
    L = ["## 带货商品（ROAN 订单，按集数区段；广告位与剧情同一商品）"]
    for p in prods:
        img = p.get("image_file") or ""
        ext = Path(img).suffix or ".jpg"
        L.append(f"- 第 {p['first']}–{p['last']} 集：「{p['name']}」{'（主推）' if p['index'] == 1 else ''}，道具 id `{p['prop_id']}`，"
                 + (f"商品图 `{img}`" if img else "没有商品图（按商品名设计外观）"))
        if img:
            L.append(f"  - 本区段每集跑 S3 之前：把商品图**复制**为 `{cs}/{p['prop_id']}{ext}`（文件名就是道具 id），"
                     "它就是这个道具的参考卡（不另外文生图）；本集 CAST_PROPS 里这个道具写 `video_reference_card: true`。")
    L.append("- 商品包装上的字和 logo 照商品图原样，这是「道具素面」规则的唯一例外。"
             + (" 本剧是客户剧本：商品只作为道具出现在剧本里合适的场景，不加戏。" if faithful else
                " 本集商品真的进剧情：使用、提到、特写，并解决一个问题或推动一次揭示（见改编大纲的「本集商品」）。"
                if (job.get("drama_plan") or {}).get("mode") == "product" else
                " 商品作为人物的日常用品自然出现即可，不强求每集。"))
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------ standalone demo
def demo(out_dir: Path, order: dict[str, Any], *, product_images: list[Path] | None = None, write_ep: str = "",
         engine: Path | None = None, opus_post: Callable | None = None, post: Callable | None = None,
         sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """A scratch runtime (NOT a ROAN job on the line): the order validated like ``roan_job_start``, local product
    images as the prop cards, the series bible + outline generated, optionally ``write_ep``'s screenplay through the
    Opus writer.  Everything stays under ``out_dir``; the line's runtime is never touched."""
    import os  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    engine = Path(engine or HERE.parents[3])
    out_dir = Path(out_dir).resolve()
    runtime, scripts = out_dir / "runtime", out_dir / "scripts"
    for d in (runtime / "series", runtime / "briefs", scripts):
        d.mkdir(parents=True, exist_ok=True)
    os.environ.update(NALU_ENGINE_ROOT=str(engine), NALU_RUNTIME_ROOT=str(runtime),
                      NALU_WRITER_SCRIPTS_DIR=str(scripts))
    sys.path.insert(0, str(engine / "skills" / "nalu-claude-code" / "scripts"))
    import roan_job as rj  # noqa: PLC0415
    import adaptation_planner as ap  # noqa: PLC0415
    job = rj.validate(order)
    job["cast_files"] = []
    for p, img in zip(job.get("products") or [], product_images or []):
        dst = runtime / "sources" / rj.slug(job["title"]) / "products" / f"{p['prop_id']}{Path(img).suffix}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(img, dst)
        p["image_file"] = str(dst)
    _write_json(runtime / "qingshan.json", {"project": {"title": job["title"], "language": job["language"],
                                                        "craft_profile": "BILI_V1", "writer_format": "SCREENPLAY_V1"}})
    rec = {"schema": rj.SCHEMA, **{k: v for k, v in job.items() if k not in ("script", "cast")},
           "script_sha256": (job.get("script") or {}).get("sha256"), "source_work": rj.slug(job["title"]),
           "status": "DEMO", "display_title": "" if job["title"] == job["job_id"] else job["title"]}
    _write_json(runtime / "series" / JOB_FILE, rec)
    (runtime / "briefs" / "E01_DISPATCH.md").write_text(rj.dispatch_text(job, runtime, "E01"), encoding="utf-8")
    t0 = time.time()
    out: dict[str, Any] = {"bible": ap.build_plan("E01", engine=engine, runtime=runtime, opus_post=opus_post,
                                                  post=post or ap.http_post, sleep=sleep)}
    out["bible"].pop("attempts", None)
    out["bible_seconds"] = round(time.time() - t0, 1)
    if write_ep and out["bible"].get("status") == "OK":
        import opus_screenplay_writer as ow  # noqa: PLC0415
        if write_ep != "E01":
            (runtime / "briefs" / f"{write_ep}_DISPATCH.md").write_text(rj.dispatch_text(job, runtime, write_ep),
                                                                        encoding="utf-8")
        t0 = time.time()
        res = ow.do_write(write_ep, None, engine=engine, runtime=runtime, post=opus_post or ow.http_post, sleep=sleep)
        out["writer"] = {k: res.get(k) for k in ("status", "exit", "credits", "reason", "files", "chapters")}
        out["writer_seconds"] = round(time.time() - t0, 1)
    out["credits_total"] = round(float(out["bible"].get("credits") or 0)
                                 + float((out.get("writer") or {}).get("credits") or 0), 2)
    _write_json(out_dir / "DEMO_RESULT.json", out)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415
    ap_ = argparse.ArgumentParser(description="SELL-DRAMA-2 standalone demo (scratch dir, never the line runtime)")
    sub = ap_.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo")
    d.add_argument("--out", required=True)
    d.add_argument("--order", required=True, help="a roan_job_start payload (JSON file)")
    d.add_argument("--product-image", action="append", default=[])
    d.add_argument("--write", default="", help="also write this episode's screenplay (e.g. E01)")
    a = ap_.parse_args(argv)
    order = json.loads(Path(a.order).read_text(encoding="utf-8"))
    res = demo(Path(a.out), order, product_images=[Path(p) for p in a.product_image], write_ep=a.write.upper())
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if (res.get("bible") or {}).get("status") == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
