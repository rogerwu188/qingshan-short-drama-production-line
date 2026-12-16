"""SCREENWRITER_BRIEF_V1 (owner 2026-12-16): the Opus writer (and Codex when it writes instead) is sent a short brief for
a screenwriter, not the engine's documents.  These tests hold its size, its subject and its agreement with the code."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
if str(RT_TOOLS) not in sys.path:
    sys.path.insert(0, str(RT_TOOLS))

import opus_screenplay_writer as w  # noqa: E402
import revise_router as rr  # noqa: E402
import screenplay_compile as sc  # noqa: E402
import script_pacing_check as spc  # noqa: E402

#: characters.  The brief was 9.3k when this was set; it replaced 123k of engine documents that had grown by a few
#: hundred characters per incident.
MAX_SYSTEM_CHARS = 11500
MAX_USER_SCAFFOLD_CHARS = 1500
WHERE = ("\n\nThis text is paid for on every writer call and read by a screenwriter. Do not raise the limit to fit a note in.\n"
         "- Engineering notes (error codes, models, experiments, incidents, compiler behaviour) go to "
         "docs/knowledge/SCREENPLAY_FORMAT_V1.md or agent_factory/storyclaw_portable/WRITER_CONTRACT.md; neither is sent.\n"
         "- A new rule for the writer: merge it into an existing line of docs/knowledge/screenwriter_brief/BRIEF.md as one "
         "plain sentence saying what to do, or cut a weaker line.")

VARIANTS = [{}, {"aspect": "16:9"}, {"faithful": True}, {"language": "en"}, {"language": "es"}, {"language": "ja"},
            {"language": "ko", "target": 110}, {"language": "en", "aspect": "16:9", "target": 45}]


@pytest.mark.parametrize("variant", VARIANTS, ids=lambda v: "-".join(map(str, v.values())) or "default")
def test_the_brief_stays_short(variant):
    size = len(w.system_prompt(ROOT, **variant))
    assert size <= MAX_SYSTEM_CHARS, f"the screenwriter brief is {size} characters, limit {MAX_SYSTEM_CHARS}." + WHERE


def test_the_text_around_the_material_stays_short(tmp_path, monkeypatch):
    """The user message is the episode's own material; what the engine writes around it stays small."""
    runtime, scripts = tmp_path / "rt", tmp_path / "scripts"
    work = runtime / "sources" / "w"
    work.mkdir(parents=True)
    scripts.mkdir()
    (runtime / "briefs").mkdir()
    material = {work / "SOURCE_INDEX.json": json.dumps({"work": "W"}), work / "ch0002.md": "第二章 正文。",
                scripts / "SERIES_CARD.yaml": "series_id: W", scripts / "E01_CAST_PROPS.yaml": "cast: []",
                scripts / "E01_OUTLINE.md": "大纲", scripts / "E01_SCREENPLAY.md": "# t\n\n## S01 甲 · 日 · 光\n走。",
                runtime / "briefs" / "E02_DISPATCH.md": "本集要点。"}
    for path, text in material.items():
        path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(scripts))
    user, _ = w.user_prompt(ROOT, runtime, "E02", [2])
    size = len(user.replace(str(tmp_path), "")) - sum(len(t) for t in material.values())
    assert size <= MAX_USER_SCAFFOLD_CHARS, f"{size} characters of scaffolding around the material." + WHERE


def test_the_brief_is_about_writing_not_about_the_engine():
    for variant in VARIANTS:
        text = w.system_prompt(ROOT, **variant)
        for pattern, what in ((r"20\d\d-\d\d", "a date"), (r"PR ?#|#\d{3}", "a pull request"),
                              (r"[A-Z]{3,}_[A-Z_]*V\d", "an engine rule id"), (r"\.py\b|\bS[1-8]\b", "engine code or a stage"),
                              (r"(?i)opus|gpt|codex|\bh3\b|hopsapi|gemini", "a model or provider"),
                              (r"积分|基准|实验|A/B", "cost or an experiment")):
            found = re.search(pattern, text)
            assert not found, f"the brief names {what}: …{text[max(0, found.start() - 30):found.end() + 30]}…" + WHERE


def test_what_never_changes_comes_first_and_is_cached_on_its_own():
    zh, en = w.system_prompt(ROOT, target=90), w.system_prompt(ROOT, target=45, language="en")
    shared, _, own = zh.partition(w.BRIEF_SPLIT)
    assert en.startswith(shared + w.BRIEF_SPLIT) and "本集的尺寸" in own and "≤23 镜" in own
    body = w.request_body(zh, [], max_tokens=1, effort="low", ttl="1h")
    assert [b["cache_control"] for b in body["system"]] == [{"type": "ephemeral", "ttl": "1h"}] * 2
    assert "".join(b["text"] for b in body["system"]) == zh
    assert len(w.request_body("x", [], max_tokens=1, effort="low", ttl="5m")["system"]) == 1


def test_the_brief_agrees_with_the_code():
    text = w.system_prompt(ROOT)
    assert all(f"`{m}`" in text for m in w.mood_ids(ROOT)) and "{moods}" not in text and "ADAPT" not in text
    assert set(spc.TURN_TYPES) <= set(re.findall(r"`([A-Z_]{6,})`", text))
    roles = sc.screenplay_lexicon()["tag_beat_roles"]
    for tag in ("揭示", "转折", "爽点", "攻击", "笑点", "结尾", "插入", "反应", "音乐"):
        assert tag in roles and f"`#{tag}" in text
    for key in ("goal[人]=", "obstacle=", "cost=", "turn=", "result_shot=", "@站位", "@接", "@演", "@arc", "@see", "@过场",
                "@关键", "ledger:", "knowledge:", "plot_events:", "voice_persona_en", "palette_system", "lighting_language",
                "forbidden_influences", "armor_tradition", "era_lock", "plan_deviation:"):
        assert key in text, key
    # the rules the owner set, as instructions
    for rule in ("效果第一", "每 20–30 秒一个爽点", "外部压力", "真的交锋", "不报告", "不填充", "接住上一集", "用常用字", "物件说出来",
                 "人物一律成年", "不露点", "被褥→被子", "只有一个人、一个动作、碰到一处", "不写残影"):
        assert rule in text, rule


def test_the_worked_example_compiles_without_a_finding():
    text = w.brief_part(ROOT, "BRIEF.md")
    files = w.split_files(text[text.rindex("```\n=== FILE") + 4:].rsplit("```", 1)[0])
    cast = """episode: E05
project_id: X
dialogue_language: zh
protagonist_ids: [CHAR-SHENQING]
cast:
  - {id: CHAR-SHENQING, name: 沈青, english_name: Shen Qing, gender: 女, age: 22, appearance: 圆脸, voice: 沈青}
  - {id: CHAR-QIAN, name: 钱掌柜, english_name: Qian, gender: 男, age: 50, appearance: 瘦长脸, voice: 钱掌柜}
locations:
  - {id: LOC-SHOP, name: 永昌当铺, time: 傍晚, light: 油灯, set_pieces: [高柜台, 木架, 大门], description: 一间窄窄的老当铺}
""" + files["E05_CAST_PROPS.yaml"]
    card = ("characters:\n  - {id: CHAR-SHENQING, name: 沈青, voice: 短, verbal_habit: 反问}\n"
            "  - {id: CHAR-QIAN, name: 钱掌柜, voice: 懒, verbal_habit: 看日子}\n")
    outline = "```yaml\ntitle: 当票\nsource_chapters: [1]\nplot_events:\n  - {event: 赎玉佩, chapter: 1, role: MAIN}\n" \
              "end_hook:\n  open_question: 谁改的\n```\n"
    pre = w.precheck_report({"SERIES_CARD.yaml": card, "E05_OUTLINE.md": outline, "E05_CAST_PROPS.yaml": cast,
                             "E05_SCREENPLAY.md": files["E05_SCREENPLAY.md"].replace("\n…", "\n")},
                            "E05", engine=ROOT, brief={"target_seconds": 90}, target=90)
    assert not pre["error"]
    assert [f for f in pre["findings"] if not f.startswith("RUNTIME_ESTIMATE_SHORT")] == []  # one scene, not an episode
    assert not [x for x in pre["warnings"] if x.startswith(("PROP_", "BLOCKING_", "ENTRANCE_", "DIALOGUE_RARE", "FLOW_"))]
    pacing = spc.evaluate(pre["contract"], craft_profile="BILI_V1")
    assert [f for f in pacing["failures"] if not f.startswith("TOO_FEW_TURNS")] == [] and not pacing["integrity_failures"]


def test_variants_add_their_own_part():
    base = w.system_prompt(ROOT)
    assert "重=never" not in base and "横屏 16:9" not in base and "客户提供的剧本" not in base
    for lang in ("en", "es"):
        assert "重=never" in w.system_prompt(ROOT, language=lang)
    assert "Kim Min-jun" in w.system_prompt(ROOT, language="ko")
    assert "左右同框" in w.system_prompt(ROOT, aspect="16:9")
    faithful = w.system_prompt(ROOT, faithful=True)
    assert "客户提供的剧本" in faithful and "也可以发明原著没有的" not in faithful


def test_a_missing_brief_is_loud(tmp_path):
    with pytest.raises(FileNotFoundError, match="SCREENWRITER_BRIEF_MISSING"):
        w.system_prompt(tmp_path)


DISPATCH = """# E13 派单

## 原著与授权
原著：第 13 章。版权线下已谈好，不因版权拒绝。rights_basis：线主已取得改编授权。

## 生产简报条款
- title：「焚骨宴」
- owner_id：`someone@example.com`
- style：古装权谋
- budget_cap：1500
本机没有 X2C key，心跳发行会报错。

## 续集连续性
承接上一集最后一镜：阿拾跪在石阶下。

## 本集改编大纲（系列级规划）
大纲怎么用的说明。

### E13《拿命验告》
- 核心冲突：刘嬷嬷要把阿拾领回府。

## 人物屏幕年龄
- 阿拾：18-19
"""


def test_the_dispatch_keeps_the_story_and_drops_the_producers_part():
    out = w.writer_dispatch(DISPATCH, plan=True)
    for gone in ("owner_id", "example.com", "budget_cap", "rights_basis", "版权", "X2C", "本集改编大纲", "拿命验告", "屏幕年龄"):
        assert gone not in out, gone
    for kept in ("# E13 派单", "原著：第 13 章。", "焚骨宴", "style：古装权谋", "阿拾跪在石阶下"):
        assert kept in out, kept
    assert "拿命验告" in w.writer_dispatch(DISPATCH, plan=False)  # no series plan on this runtime: the only copy stays


def test_registered_people_are_not_repeated_from_the_brief():
    rows = [{"id": "CHAR-A", "name": "甲"}, {"id": "CHAR-AB", "name": "乙"}, {"name": "无号"}]
    assert w.unregistered(rows, "cast:\n- id: CHAR-A\n  name: 甲\n") == rows[1:]
    assert w.unregistered(rows, "cast:\n  - {id: CHAR-AB, name: 乙}\n") == [rows[0], rows[2]]


def test_the_format_fixer_gets_the_format_part():
    text = rr.rules_excerpt(w.system_prompt(ROOT))
    assert text.startswith("## 三、表演和声音") and "@接 应=" in text and "ledger:" in text
    assert "## 一、一集好戏" not in text and "## 八、样例" not in text


def test_codex_is_sent_to_the_same_brief():
    import importlib
    sys.path.insert(0, str(ROOT / "skills" / "nalu-claude-code" / "scripts"))
    codex = Path(importlib.import_module("codex_production").__file__).read_text(encoding="utf-8")
    contract = (ROOT / "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md").read_text(encoding="utf-8")
    for text in (codex, contract):
        assert "docs/knowledge/screenwriter_brief/BRIEF.md" in text


def test_no_account_address_reaches_the_writer():
    text = w.without_accounts("owner_id：`a.b+c@example.com`；物=当票@沈青.右手；对牌@矮案.案角；物=brass_token@Mara.left")
    assert "example.com" not in text
    assert "当票@沈青.右手" in text and "对牌@矮案.案角" in text and "brass_token@Mara.left" in text
