"""Adults-only casting and the minor-safety check (owner standing content rules; 焚骨宴 E06 2026-12-06: the series
planner put 「抬通房」 on 阿拾, registered 15-17; the writer refused and flagged a deviation).

Every character is 18+ on screen: a teen row is aged up to 18-19 (CAST_PROPS + SERIES_CARD, look / voice words too),
a child (<= 14) stays a child but never in a romance / sexual / concubine / marriage plotline.  The planner and the
Opus writer carry the rule; a plan entry or a screenplay line that pairs a child with such a beat is flagged -- the
writer reworks it (plan) or gets it through the bounded S1 revise loop (screenplay).  No new BLOCK gate."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (RT_TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import adaptation_planner as ap  # noqa: E402
import age_safety as age  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402

CAST_PROPS = """episode: E06
cast:
- id: CHAR-ASHI
  name: 阿拾
  short_names:
  - 阿拾
  english_name: Ashi
  gender: 女
  age: 15-17
  appearance: 窄长脸、下颌尖，个子瘦小
  voice_persona: 低而细的少女嗓，沙，气多声少
  voice_persona_en: a low, thin teenage girl's voice, husky
- id: CHAR-CHUNXING
  name: 春杏
  short_names:
  - 春杏
  - 小丫鬟
  age: 12-13
  voice_persona: 细弱稚气的小女孩嗓，胆小
- id: CHAR-HOUYE
  name: 沈彻
  short_names: [侯爷, 老爷]
  age: 45-52
props:
- id: PROP-DUIPAI
  name: 对牌
  description: 半块乌木对牌
"""

SERIES_CARD = """series_id: NALU-FENGUYAN
characters:
  - id: CHAR-ASHI
    name: 阿拾
    want: 活过今天
    voice_persona: 低而细的少女嗓，沙
  - id: CHAR-CHUNXING
    name: 春杏
    voice_persona: 细弱稚气的小女孩嗓
"""


def _cast():
    return age.merged_cast(CAST_PROPS, SERIES_CARD)


def test_ages_parse_and_classify():
    assert age.parse_age("15-17") == (15, 17)
    assert age.parse_age("十五六岁") == (15, 16)
    assert age.parse_age("二十出头") == (20, 23)
    assert age.parse_age("") is None and age.classify("") == age.UNKNOWN
    assert age.classify("15-17") == age.AGED_UP and age.aged_up_text("15-17") == "18-19"
    assert age.aged_up_text("16-22") == "18-22"
    assert age.classify("12-13") == age.CHILD and age.aged_up_text("12-13") == "12-13"
    assert age.classify("18-19") == age.ADULT and age.classify("45-52") == age.ADULT


def test_cast_rows_read_names_and_ages_not_props():
    rows = {r["id"]: r for r in _cast()}
    assert set(rows) == {"CHAR-ASHI", "CHAR-CHUNXING", "CHAR-HOUYE"}
    assert rows["CHAR-ASHI"]["status"] == age.AGED_UP and rows["CHAR-ASHI"]["on_screen"] == "18-19"
    assert "小丫鬟" in rows["CHAR-CHUNXING"]["names"] and rows["CHAR-CHUNXING"]["status"] == age.CHILD
    assert rows["CHAR-HOUYE"]["names"] == ["沈彻", "侯爷", "老爷"]


def test_teen_rows_are_aged_up_children_kept(tmp_path):
    new, changes = age.enforce_text(CAST_PROPS)
    assert "  age: 18-19\n" in new and "age: 15-17" not in new
    assert "低而细的年轻女子嗓" in new and "少女" not in new.split("CHAR-CHUNXING")[0]
    assert "young woman's voice" in new and "teenage" not in new
    assert "age: 12-13" in new and "细弱稚气的小女孩嗓" in new  # the child stays a child
    assert [c["id"] for c in changes] == ["CHAR-ASHI"]
    cp, card = tmp_path / "E07_CAST_PROPS.yaml", tmp_path / "SERIES_CARD.yaml"
    cp.write_text(CAST_PROPS, encoding="utf-8")
    card.write_text(SERIES_CARD, encoding="utf-8")
    done = age.enforce_files(cp, card)
    card_text = card.read_text(encoding="utf-8")
    assert "    name: 阿拾\n    age: 18-19\n" in card_text and "年轻女子嗓" in card_text
    assert "细弱稚气的小女孩嗓" in card_text and card_text.count("age:") == 1
    assert {c["file"] for c in done} == {"E07_CAST_PROPS.yaml", "SERIES_CARD.yaml"}
    assert age.enforce_files(cp, card) == []  # idempotent


def test_plan_flags_child_romance_not_aged_up_adults_or_generic_aliases():
    cast = _cast()
    e06 = {"episode": "E06", "core_conflict": "柳姨娘要当众把阿拾打成勾引老爷的贱婢",
           "main_event": "侯爷一声「住手」当场抬她做通房",
           "secondary_event": "抬了通房当夜，她把赏的东西分给院里几个小丫鬟，换各处的消息。"}
    assert age.plan_entry_flags(e06, cast) == []  # 阿拾 is 18-19 on screen; 小丫鬟 is a role word
    teen_view = [dict(r, status=age.CHILD) if r["status"] == age.AGED_UP else r for r in cast]
    assert age.plan_entry_flags(e06, teen_view)  # under the old ages the same entry is flagged
    bad = {"episode": "E07", "main_event": "主母要把春杏许配给老爷冲喜",
           "payoff_beats": [{"at_s": 40, "type": "ROMANTIC_SPIKE", "beat": "春杏红着脸低头"}]}
    flags = age.plan_entry_flags(bad, cast)
    assert "春杏(12-13):许配" in flags and "春杏(12-13):ROMANTIC_SPIKE" in flags
    assert age.plan_entry_flags({"main_event": "十五岁的丫鬟被许配出去"}, cast) == ["十五岁:许配"]
    assert age.plan_entry_flags({"main_event": "春杏把药账塞给阿拾"}, cast) == []


def test_screenplay_flags_lines_not_bystanders():
    cast = _cast()
    bystander = ("## S01 院中\n@see 关系=柳姨娘站在阶上 | 春杏=缩在廊柱后\n"
                 "柳姨娘（尖声）：好个狐媚子！勾引老爷的贱婢！\n")
    assert age.screenplay_flags(bystander, cast) == []
    bad = "## S02 耳房\n老爷把春杏拉到身边，要收房。\n春杏（发抖）：老爷……\n"
    assert age.screenplay_flags(bad, cast) == ["S02:春杏(12-13):收房"]


def test_planner_prompt_material_and_writer_carry_the_rule(tmp_path, monkeypatch):
    system = ap.planner_system(10, "E07")
    assert "人物一律成年" in system and "cast_ages" in system and "ROMANTIC_SPIKE 只给成年人物" in system
    engine = Path(w.__file__).resolve().parents[4]
    assert "人物一律成年" in w.system_prompt(engine) and "人物一律成年" in w.system_prompt(engine, faithful=True)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "E06_CAST_PROPS.yaml").write_text(CAST_PROPS, encoding="utf-8")
    (scripts / "SERIES_CARD.yaml").write_text(SERIES_CARD, encoding="utf-8")
    section = age.ages_section(age.series_cast(scripts, 7))
    assert "阿拾（CHAR-ASHI）：原登记 15-17 → 屏幕上 18-19 岁" in section
    assert "春杏（CHAR-CHUNXING）：12-13 岁，孩子" in section
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(scripts))
    bible = ap.series_bible(tmp_path, tmp_path / "runtime", "E07", {})
    assert "人物屏幕年龄" in bible and "18-19" in bible


def test_normalise_ages_up_declared_cast_and_flags_entries(tmp_path, monkeypatch):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "E06_CAST_PROPS.yaml").write_text(CAST_PROPS, encoding="utf-8")
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(scripts))
    monkeypatch.setenv("NALU_ENGINE_ROOT", str(ROOT))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(tmp_path / "runtime"))
    data = {"cast_ages": [{"who": "小莲", "on_screen_age": "16", "source_age": "16"},
                          {"who": "阿宝", "on_screen_age": "8", "source_age": "8"}],
            "episodes": [{"episode": "E07", "core_conflict": "阿拾被抬做通房", "cliffhanger": {"image": "x"},
                          "payoff_beats": []},
                         {"episode": "E08", "core_conflict": "管事要把阿宝定亲换钱", "cliffhanger": {"image": "y"},
                          "payoff_beats": []}]}
    data, notes = ap.normalise_plan(data, "E07", 2)
    assert data["cast_ages"][0]["on_screen_age"] == "18-19" and data["cast_ages"][1]["on_screen_age"] == "8"
    assert "safety_flags" not in data["episodes"][0]
    assert data["episodes"][1]["safety_flags"] == ["阿宝(8):定亲"]
    assert any(n.startswith("MINOR_SAFETY:E08") for n in notes)
    md = ap.entry_markdown(data["episodes"][1])
    assert "内容规则" in md and "plan_deviation" in md


def _write_plan(runtime: Path, entries: list[dict], **extra) -> None:
    (runtime / "series").mkdir(parents=True, exist_ok=True)
    plan = {"schema": ap.SCHEMA, "built_at": "2026-12-06T21:40:07Z", "built_ts": time.time() - 100,
            "built_for_episode": "E06", "episodes": entries, **extra}
    (runtime / "series" / "ADAPTATION_PLAN.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")


def test_replan_triggers(tmp_path, monkeypatch):
    runtime, scripts = tmp_path / "runtime", tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "E06_CAST_PROPS.yaml").write_text(CAST_PROPS, encoding="utf-8")
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(scripts))
    monkeypatch.setenv("NALU_ENGINE_ROOT", str(ROOT))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    entries = [{"episode": f"E{n:02d}", "core_conflict": "c", "cliffhanger": {"image": "i"}} for n in range(6, 16)]
    # 焚骨宴: the writer flagged E06 after the plan was built -> E07 replans with the new rules
    _write_plan(runtime, entries)
    ap.flag_deviation(runtime, "E06", "优先改编约束覆盖大纲的「抬通房」", source="opus_writer")
    assert ap.needs_rebuild(runtime, "E07") == "DEVIATION:E06"
    # an old plan (before the rule) with a child in a romance beat still to shoot replans
    (runtime / "series" / "adaptation_planner" / "DEVIATIONS.jsonl").unlink()
    entries[3]["main_event"] = "主母把春杏许配给老爷冲喜"
    _write_plan(runtime, entries)
    assert ap.needs_rebuild(runtime, "E07") == "MINOR_SAFETY:E09"
    assert ap.needs_rebuild(runtime, "E10") == ""  # that beat is already shot
    # a plan built under the rule never loops (its flags go to the writer instead)
    _write_plan(runtime, entries, age_safety=age.VERSION)
    assert ap.needs_rebuild(runtime, "E07") == ""


def test_s1_ages_up_and_routes_the_flag_twice_then_records(tmp_path, monkeypatch):
    import nalu_pipeline as npl
    scripts = tmp_path / "scripts"
    logs = tmp_path / "logs"
    scripts.mkdir()
    logs.mkdir()
    (scripts / "E07_CAST_PROPS.yaml").write_text(CAST_PROPS, encoding="utf-8")
    (scripts / "SERIES_CARD.yaml").write_text(SERIES_CARD, encoding="utf-8")
    (scripts / "E07_SCREENPLAY.md").write_text("## S01 耳房\n老爷把春杏拉到身边，要收房。\n", encoding="utf-8")
    monkeypatch.setattr(npl, "RUNTIME", tmp_path / "runtime")
    ctx = SimpleNamespace(episode="E07")
    p = SimpleNamespace(contract=scripts / "E07_GENERATION_CONTRACT_v1.json", logs=logs,
                        narrative=scripts / "E07_NARRATIVE_CANONICAL_v1.md")
    assert npl.s1_cast_age_floor(ctx, p, in_flight=True)["status"] == "SKIPPED_PAID_STAGE_RAN"
    assert "age: 15-17" in (scripts / "E07_CAST_PROPS.yaml").read_text(encoding="utf-8")
    row = npl.s1_cast_age_floor(ctx, p)
    assert row["status"] == "CHANGED" and "age: 18-19" in (scripts / "E07_CAST_PROPS.yaml").read_text(encoding="utf-8")
    assert "CAST_AGED_UP" in (tmp_path / "runtime" / "series" / "STATUS.md").read_text(encoding="utf-8")
    row, codes = npl.s1_minor_safety(ctx, p, {"a": "1"})
    assert row["status"] == "FLAGGED" and codes[0].startswith("MINOR_SAFETY_REVISE:S01:春杏(12-13):收房")
    assert codes[0].startswith(npl.S1_INTEGRITY_PREFIXES)
    assert npl.s1_integrity_round(p, {"a": "1"}, codes)["decision"] == "REVISE"
    assert npl.s1_minor_safety(ctx, p, {"a": "1"})[1] == codes  # same bytes: same round
    _, second = npl.s1_minor_safety(ctx, p, {"a": "2"})
    assert second and npl.s1_integrity_round(p, {"a": "2"}, second)["decision"] == "REVISE"
    row, third = npl.s1_minor_safety(ctx, p, {"a": "3"})
    assert third == [] and row["routed_to_writer"] is False  # recorded only: no new BLOCK gate
    _, in_flight = npl.s1_minor_safety(ctx, p, {"a": "4"}, in_flight=True)
    assert in_flight == []
    (scripts / "E07_SCREENPLAY.md").write_text("## S01 耳房\n春杏把药账塞给阿拾。\n", encoding="utf-8")
    assert npl.s1_minor_safety(ctx, p, {"a": "5"}) == ({"status": "PASS", "flags": [], "children": ["春杏"]}, [])
