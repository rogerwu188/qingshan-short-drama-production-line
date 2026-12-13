"""焚骨宴 E10 story-strength fixes (2026-12-12, 写手模型AB_Opus4.6/结论.md Part 1):

* BEATS_FIT_TARGET_V1 / PLAN_RETIME_V1 -- plan beats fit the episode target (<= 4, the last before the cut ends);
  an existing plan built for 110 s is re-timed for free;
* SHORT_CUT_ADD_TURNS_V1 -- a short cut asks for exchanges, never "pad short lines to 12-16 characters";
* TAG_ONLY_TURN_V1 -- turn tags a revision attaches to unchanged lines are removed (they are not turns);
* WRITER_FINDINGS_ADVISORY_V1 -- signature business / thin action lines / visual beats never start a revise round.
The screenplay lines are the real E10 lines of the self-check draft and S1 round 1."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for p in (RT_TOOLS, ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import adaptation_planner as ap  # noqa: E402
import craft_ledger as cl  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import revise_router as rr  # noqa: E402

# ------------------------------------------------------------------------------------------------ planner
E11_110S = {"episode": "E11", "core_conflict": "主母借私抄内账除掉阿拾", "cliffhanger": {"image": "门缝伸进一只手"},
            "payoff_beats": [{"at_s": 3, "type": "CONFRONTATION", "beat": "秋雁揭开柜门封条"},
                             {"at_s": 28, "type": "REVERSAL", "beat": "主母只命刘嬷嬷收走半块对牌"},
                             {"at_s": 53, "type": "SECRET_REVEALED", "beat": "铺开已经填好名字的暴病处置纸"},
                             {"at_s": 78, "type": "THREAT_ESCALATION", "beat": "销账纸滑进待洗衣篮底"},
                             {"at_s": 105, "type": "THREAT_ESCALATION", "beat": "门缝里一只手伸向她"}]}


def _copy(x):
    return json.loads(json.dumps(x))


def test_fit_beats_at_90s_keeps_four_inside_the_cut():
    e = _copy(E11_110S)
    notes = ap.fit_beats(e, 90)
    times = [b["at_s"] for b in e["payoff_beats"]]
    assert len(times) == 4 and times[0] == 3 and times[-1] <= 85 and times == sorted(times)
    assert max(b - a for a, b in zip(times, times[1:])) <= 30
    # the repeated type in the middle goes first; the hook beat (last) stays
    assert e["payoff_beats"][-1]["beat"] == "门缝里一只手伸向她"
    assert e["beats_cut_for_runtime"][0]["beat"] == "销账纸滑进待洗衣篮底"
    assert e["timed_for_seconds"] == 90 and any(n.startswith("BEATS_RETIMED:E11") for n in notes)
    assert "为片长并掉的节拍" in ap.entry_markdown(e) and "线索去向照留" in ap.entry_markdown(e)


def test_fit_beats_leaves_a_fitting_entry_alone():
    e = {"episode": "E12", "payoff_beats": [{"at_s": 3, "type": "REVERSAL"}, {"at_s": 30, "type": "DISCOVERY"},
                                            {"at_s": 80, "type": "POWER_SHIFT"}]}
    assert ap.fit_beats(e, 90) == [] and [b["at_s"] for b in e["payoff_beats"]] == [3, 30, 80]
    assert ap.last_beat_limit(110) == 100 and ap.last_beat_limit(90) == 82


def test_retime_plan_rewrites_only_unwritten_episodes(tmp_path, monkeypatch):
    rt = tmp_path / "rt"
    (rt / "series").mkdir(parents=True)
    e10 = _copy(E11_110S)
    e10["episode"] = "E10"
    plan = {"schema": ap.SCHEMA, "built_at": "2026-12-07T14:15:29Z", "episodes": [e10, _copy(E11_110S)]}
    (rt / "series" / "ADAPTATION_PLAN.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(ap, "screenplay_written", lambda ep: ep == "E10")
    monkeypatch.setattr(ap, "_status_note", lambda *a, **k: None)
    out = ap.retime_plan(rt, "E10", 90.0)
    assert out["status"] == "RETIMED" and list(out["episodes"]) == ["E11"]
    saved = ap.load_plan(rt)
    entries = ap.plan_entries(saved)
    assert [b["at_s"] for b in entries["E10"]["payoff_beats"]][-1] == 105  # written: history, untouched
    assert [b["at_s"] for b in entries["E11"]["payoff_beats"]] == out["episodes"]["E11"]
    assert saved["retimed"]["seconds"] == 90.0
    assert list((rt / "series" / "adaptation_planner" / "history").glob("*.pre_retime.json"))
    assert "~82s" in (rt / "series" / "ADAPTATION_PLAN.md").read_text(encoding="utf-8")
    assert ap.retime_plan(rt, "E10", 90.0)["status"] == "FITS"  # idempotent, free


def test_planner_prompt_caps_beats_and_asks_for_outside_pressure():
    text = ap.planner_system(10, "E11", 90)
    assert "最多 4 个" in text and "第 82 秒前" in text and "外部压力" in text
    assert "两个人关起门谈条件" in text


# ------------------------------------------------------------------------------------------------ length fix
def test_length_reconcile_asks_for_exchanges_not_filler(monkeypatch):
    monkeypatch.setattr(w, "_short_lines", lambda *a, **k: (["「沈彻：残签。」（1 秒）"], 2.5, 21))
    rep = {"shots": 24, "seconds": 96.0, "runtime_estimate": {"target_seconds": 90,
                                                              "warning": "RUNTIME_ESTIMATE_SHORT:68.5s<85.5s"}}
    out = "\n".join(w.length_reconcile(ROOT, "E10", rep, {"cut_estimate_seconds": 68.5},
                                       ["RUNTIME_ESTIMATE_SHORT:68.5s<85.5s(target 90s)"], 90) or [])
    assert "补时长靠交锋" in out and "禁止填充字" in out and "顶嘴" in out
    assert "写满到 12–16 字" not in out and "12–16" not in out


# ------------------------------------------------------------------------------------------------ tag-only turns
OLD = """## S01 矮墙院 · 入夜
沈彻（站在桌对侧，手不收回，对阿拾）：残签。别的，一个字都不用你说。
阿拾（不避他的眼，对沈彻）：老爷今夜核的不是账，是这张纸。
沈彻（朝秋雁抬了一下下巴，对阿拾）：这院子的门往后归她开。你只管抄账。

## S03 矮墙屋内小间 · 入夜后三刻
秋雁（走近柜子，从茶托夹层抽出那张纸，对阿拾）：这纸上的墨比今晚的旧。您说，是谁抄的？
阿拾（对秋雁）：茶具放下就行。柜子里没您的东西。
"""


def test_tags_on_unchanged_lines_are_removed():
    new = OLD.replace("你只管抄账。", "你只管抄账。 #爽点:POWER_SHIFT").replace(
        "这纸上的墨", "这废纸上的墨").replace("是谁抄的？", "是谁抄的？ #揭示:DISCOVERY")
    text, removed = w.strip_tag_only_turns(OLD, new)
    assert len(removed) == 2 and "#爽点" not in text and "#揭示" not in text
    assert "这废纸上的墨" in text  # the words the round changed stay


def test_tags_on_new_lines_and_new_exchanges_stay():
    new = OLD.replace("阿拾（对秋雁）：茶具放下就行。柜子里没您的东西。",
                      "阿拾（对秋雁）：柜是主母的。你要看，我陪你开。 #爽点:POWER_SHIFT")
    # an added push-back makes the unchanged line after it a real answer
    new = new.replace("沈彻（朝秋雁抬了一下下巴，对阿拾）：这院子的门往后归她开。你只管抄账。",
                      "阿拾（对沈彻）：纸交出去，我换什么？\n"
                      "沈彻（朝秋雁抬了一下下巴，对阿拾）：这院子的门往后归她开。你只管抄账。 #转折:REVERSAL")
    text, removed = w.strip_tag_only_turns(OLD, new)
    assert removed == [] and text == new


def test_plain_attack_tag_and_first_draft_are_untouched():
    new = OLD.replace("一个字都不用你说。", "一个字都不用你说。 #攻击")
    assert w.strip_tag_only_turns(OLD, new) == (new, [])
    assert w.strip_tag_only_turns("", new) == (new, [])


# ------------------------------------------------------------------------------------------------ advisory findings
def test_business_and_visual_findings_never_route_a_round():
    for row in ("SCRIPT_PACING_REVISE:SIGNATURE_BUSINESS_UNUSED:CHAR-ASHI", "ACTION_LINES_THIN:E10-S01:2/7",
                "SCRIPT_PACING_REVISE:VISUAL_BEATS_TOO_FEW:2<4"):
        assert rr.classify_row(row) == "neutral", row
    assert "SIGNATURE_BUSINESS_UNUSED" in cl.ADVISORY_CODES and "SIGNATURE_BUSINESS_UNUSED" not in cl.GRADUATED_CODES
    assert rr.classify_row("SCRIPT_PACING_REVISE:TOO_FEW_TURNS:1<4") == "opus"  # the real check stays
