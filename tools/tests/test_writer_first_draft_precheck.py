"""EPISODE_90S_V1 + FIRST_DRAFT_PRECHECK_V1 (owner 2026-12-11).

* the default episode is 90 s; every writer cap, the S1 checks and the planner derive from the episode target;
  ROAN orders, series overrides and explicit non-default lengths still win; an inherited 110 s becomes 90 s;
* the S1 hard checks run on the Opus draft as soon as the write returns (free) and what fails goes back as ONE
  targeted fix in the same cached session -- never an S1 round, never a Codex fallback."""
from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
FX = ROOT / "tools" / "tests" / "fixtures" / "screenplay_e25"
for p in (RT_TOOLS, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import adaptation_planner as ap  # noqa: E402
import episode_length as el  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402

sys.path.insert(0, str(ROOT / "tools" / "tests"))
from test_opus_screenplay_writer import EP, Recorder, _files_text, _response, env  # noqa: E402,F401

_USAGE = {"input_tokens": 2000, "cache_read_input_tokens": 40000, "output_tokens": 6000}


# ------------------------------------------------------------------------------------------------ EPISODE_90S_V1
def test_episode_length_precedence(tmp_path):
    assert el.DEFAULT_TARGET_SECONDS == 90.0
    assert el.next_episode_target(tmp_path, 110) == (90.0, "DEFAULT_90S")      # the old default is not an order
    assert el.next_episode_target(tmp_path, None) == (90.0, "DEFAULT_90S")
    assert el.next_episode_target(tmp_path, 60) == (60.0, "EXPLICIT_ORDER")    # a 60 s order stays
    (tmp_path / "qingshan.json").write_text(json.dumps({"project": {"target_seconds": 100}}), encoding="utf-8")
    assert el.next_episode_target(tmp_path, 60) == (100.0, "SERIES_OVERRIDE")
    assert el.default_target(tmp_path) == 100.0
    (tmp_path / "series").mkdir()
    (tmp_path / "series" / "ROAN_JOB.json").write_text("{}", encoding="utf-8")
    assert el.next_episode_target(tmp_path, 60) == (60.0, "ROAN_ORDER")          # the ROAN order always wins
    assert el.scenes_range(110) == (4, 5) and el.scenes_range(90) == (3, 4) and el.scenes_range(60) == (2, 3)
    assert el.fast_pacing(90) and not el.fast_pacing(110)


def test_engine_defaults_are_90_seconds():
    import nalu_pipeline as npl
    import screenplay_compile as sc
    assert npl.SCRIPT_DEFAULT_TARGET_SECONDS == sc.RUNTIME_DEFAULT_TARGET_SECONDS == el.DEFAULT_TARGET_SECONDS
    est = sc.cut_runtime_estimate([], target=None)
    assert est["target_seconds"] == 90.0


def test_planner_slices_for_the_episode_target():
    fast = ap.planner_system(3, "E10", 90)
    assert "一集约 90 秒" in fast and "at_s 在 0–82 之间" in fast and "最多 4 个" in fast and "第 5–8 秒" in fast and "取材相应减少" in fast
    slow = ap.planner_system(3, "E10", 110)
    assert "一集约 110 秒" in slow and "at_s 在 0–100 之间" in slow and "取材相应减少" not in slow
    plan = {"episodes": [{"episode": "E10", "payoff_beats": [{"at_s": 5, "type": "REVERSAL"},
                                                             {"at_s": 25, "type": "REVERSAL"},
                                                             {"at_s": 60, "type": "REVERSAL"}]}]}
    # the last gap runs to the END of the episode: 30 s of a 90 s episode is fine, 50 s of a 110 s one is not
    _, notes = ap.normalise_plan(json.loads(json.dumps(plan)), "E10", 1, 90)
    assert not [n for n in notes if n.startswith("PAYOFF_GAP")]
    _, notes110 = ap.normalise_plan(json.loads(json.dumps(plan)), "E10", 1, 110)
    assert any(n.startswith("PAYOFF_GAP:E10:50") for n in notes110)


def test_next_episode_dispatch_gets_the_engine_target(tmp_path):
    import codex_production as cp
    (tmp_path / "briefs").mkdir()
    assert cp.next_episode_target(tmp_path, "E09", {"target_seconds": 110})[0] == 90.0
    assert cp.next_episode_target(tmp_path, "E09", {"target_seconds": 45})[0] == 45.0
    text = cp.NEXT_EPISODE_BRIEF.format(display=10, target="90", target_note="n", prev="p", ep="E09", nxt="E10",
                                        brief="b", done="d", status="s", skill="k", coverage_cmd="c")
    assert "`target_seconds` 必须写 **90**" in text and "单集时长\n   （`target_seconds`）" not in text


# ------------------------------------------------------------------------------------------------ the pre-check
def _texts() -> dict[str, str]:
    return {"SERIES_CARD.yaml": (FX / "SERIES_CARD.yaml").read_text(encoding="utf-8"),
            f"{EP}_OUTLINE.md": (FX / "E25_OUTLINE.md").read_text(encoding="utf-8"),
            f"{EP}_SCREENPLAY.md": (FX / "E25_SCREENPLAY.md").read_text(encoding="utf-8"),
            f"{EP}_CAST_PROPS.yaml": (FX / "E25_CAST_PROPS.yaml").read_text(encoding="utf-8")}


def test_precheck_report_runs_the_s1_hard_checks_offline():
    pre = w.precheck_report(_texts(), EP, engine=ROOT, target=30)
    assert not pre["error"]
    assert "SIZE_OVER_CAP" in pre["findings"]                               # 15 shots / 62 s against a 30 s cap
    assert any(f.startswith("SCRIPT_CRAFT_REVISE:CONTINUITY") for f in pre["findings"])
    text = w.precheck_feedback_text(pre, EP, ROOT)
    assert text.startswith("引擎自检") and "S1 阻塞项：" in text and "≤8 镜" in text and "SCENES_PATCH" in text
    assert w.feedback_demands(text)                                           # the revision path reads it as demands
    broken = w.precheck_report({**_texts(), f"{EP}_SCREENPLAY.md": "## S01 \n"}, EP, engine=ROOT, target=90)
    assert broken["findings"] and broken["findings"][0].startswith("SCRIPT_INTEGRITY_FAIL:COMPILE")


def _on(monkeypatch):
    monkeypatch.setenv("NALU_WRITER_PRECHECK", "on")


def test_a_failing_draft_gets_one_targeted_fix_in_the_same_session(env, monkeypatch):
    _on(monkeypatch)
    patch = (f"=== FILE: {EP}_SCREENPLAY.md ===\nSCENES_PATCH\n"
             + (FX / "E25_SCREENPLAY.md").read_text(encoding="utf-8")[
                 (FX / "E25_SCREENPLAY.md").read_text(encoding="utf-8").index("## S01"):].replace(
                 '白桃停下令牌，"嗒"地磕在宝座扶手上。', "白桃把战神令拍在扶手上。") + "=== END ===\n")
    post = Recorder(_response(_files_text()), _response(patch, usage=_USAGE))
    out = w.do_write(EP, [226, 227], engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and len(post.bodies) == 2
    assert out["precheck"]["status"] == "FIXED" and out["precheck"]["findings"]
    fix = post.bodies[1]["messages"]
    req = json.loads((env["runtime"] / "claude_code" / EP / "opus_writer" / "request.json").read_text())
    assert fix[0]["content"][0]["text"] == req["user"]                       # the cached prefix of the write
    assert str(fix[2]["content"]).startswith("引擎自检")
    state = w.load_state(env["runtime"], EP)
    assert state["precheck"]["status"] == "OK" and w.revisions_used(state) == 0   # not an S1 round
    assert state["credits_total"] == round(state["write"]["credits"] + state["precheck"]["credits"], 4)
    assert "白桃把战神令拍在扶手上" in (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8")
    assert "fallback" not in state


def test_a_clean_draft_costs_nothing_more(env, monkeypatch):
    _on(monkeypatch)
    monkeypatch.setattr(w, "precheck_report", lambda *a, **k: {"findings": [], "blockers": [], "error": ""})
    post = Recorder(_response(_files_text()))
    out = w.do_write(EP, [226, 227], engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and len(post.bodies) == 1 and out["precheck"]["status"] == "PASS"


def test_a_failed_fix_keeps_the_draft_and_never_falls_back(env, monkeypatch):
    _on(monkeypatch)
    err = urllib.error.HTTPError("u", 500, "boom", {}, None)
    post = Recorder(_response(_files_text()), err, err, err)
    out = w.do_write(EP, [226, 227], engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and out["exit"] == w.EXIT_OK
    assert out["precheck"]["status"] == "SKIPPED"
    state = w.load_state(env["runtime"], EP)
    assert state["write"]["status"] == "OK" and "fallback" not in state
    assert (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8") == \
        (FX / "E25_SCREENPLAY.md").read_text(encoding="utf-8")


def test_the_first_write_prompt_states_the_hard_constraints():
    s = w.system_prompt(ROOT, target=90)
    for rule in ("镜里只有说话的和听的两个人", "`入`、`出` 只提这一镜里的人", "先用 `{道具 …}` 声明", "谁从哪里走进来、走到哪里",
                 "不写停住、定住", "就不要用这几个词", "没有戏的人不写进来", "≤23 镜"):
        assert rule in s, rule
