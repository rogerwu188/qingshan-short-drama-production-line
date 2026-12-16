"""Series-level adaptation planner (owner 2026-12-03): rolling ~10-episode plan, whole-novel synopsis, Opus with a
Codex-model fallback, ``llm_planner`` billing, the writer's plan-driven chapters, deviation replans -- and a ROAN
customer script that always stays script-faithful (nalu-roan 2026-12-03)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
if str(RT_TOOLS) not in sys.path:
    sys.path.insert(0, str(RT_TOOLS))

import adaptation_planner as ap  # noqa: E402
import llm_spend  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import script_pacing_check as spc  # noqa: E402

CHAPTERS = 14


@pytest.fixture()
def env(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    scripts = tmp_path / "scripts"
    scripts.mkdir(parents=True)
    work = runtime / "sources" / "fengu"
    (work / "zh-CN").mkdir(parents=True)
    (work / "SOURCE_INDEX.json").write_text(json.dumps({"canonical_reading_script": "zh-CN", "work": "焚骨宴",
                                                        "author": "许汐瑶"}), encoding="utf-8")
    for n in range(1, CHAPTERS + 1):
        (work / "zh-CN" / f"ch{n:04d}.md").write_text(f"第{n}章 标题{n}\n" + f"阿拾在第{n}章里做了一件事。" * 200,
                                                      encoding="utf-8")
    (runtime / "qingshan.json").write_text(json.dumps({"project": {"craft_profile": "BILI_V1",
                                                                   "writer_format": "SCREENPLAY_V1"}}), encoding="utf-8")
    (runtime / "briefs").mkdir()
    (scripts / "SERIES_CARD.yaml").write_text("premise: 洗衣婢女阿拾在深宅里逆袭\n", encoding="utf-8")
    monkeypatch.setenv("NALU_ENGINE_ROOT", str(ROOT))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(scripts))
    monkeypatch.setenv("HOPSAPI_API_KEY", "sk-test-secret-key")
    for name in ("NALU_ADAPTATION_PLANNER", "NALU_WRITER_MODEL", "NALU_LLM_SPEND"):
        monkeypatch.delenv(name, raising=False)
    return {"runtime": runtime, "scripts": scripts, "work": work}


def _entry(n: int, chapters: list[int], compressed: list[int] | None = None) -> dict:
    return {"episode": f"E{n:02d}", "title": f"第{n}集", "core_conflict": f"阿拾第{n}次以小博大",
            "protagonist_goal": "活下去", "main_event": "当众翻盘", "secondary_event": "",
            "reversals": ["对手亮出底牌", "阿拾反手亮出物证"],
            "payoff_beats": [{"at_s": 3, "type": "CONFRONTATION", "beat": "掌嘴"},
                             {"at_s": 28, "type": "REVERSAL", "beat": "翻盘"},
                             {"at_s": 55, "type": "SECRET_REVEALED", "beat": "账册"},
                             {"at_s": 82, "type": "HUMILIATION_PAYBACK", "beat": "打脸"}],
            "opening_hook": {"at_3s": "杖子落下", "at_10s": "阿拾挡住", "pays_off_previous": ""},
            "cliffhanger": {"image": "门外火光", "open_question": "谁放的火？"}, "next_opening": "火光里有人",
            "patterns": ["MOCKERY_REVERSAL", "EVIDENCE_REVEAL", "bogus"],
            "source": {"chapters": chapters, "events_used": ["杖毙"], "compressed_chapters": compressed or []},
            "inventions": ["账册对质"], "canon_changes": ["管事婆子记恨阿拾"]}


def _plan_json(first: int = 1, n: int = 10) -> str:
    eps = []
    ch = 1
    for i in range(n):
        eps.append(_entry(first + i, [ch, ch + 1] if ch + 1 <= CHAPTERS else [min(ch, CHAPTERS)],
                          [ch + 2] if i == 0 else []))
        ch += 3 if i == 0 else 1
    return json.dumps({"arc": "阿拾从洗衣婢到入局", "pulled_forward": ["第 12 章的身份揭穿提前到 E05"], "skipped": [],
                       "foreshadowing": [{"plant": "E02", "payoff": "E07", "what": "佛珠"}],
                       "assumptions": ["三公子未死"], "episodes": eps}, ensure_ascii=False)


def _opus(text: str, stop: str = "end_turn") -> dict:
    return {"content": [{"type": "text", "text": text}], "stop_reason": stop,
            "usage": {"input_tokens": 20, "cache_creation_input_tokens": 60000,
                      "cache_creation": {"ephemeral_5m_input_tokens": 60000, "ephemeral_1h_input_tokens": 0},
                      "cache_read_input_tokens": 0, "output_tokens": 12000}}


class OpusRecorder:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.bodies: list[dict] = []

    def __call__(self, url, body, key, timeout):
        self.bodies.append(json.loads(json.dumps(body)))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class ChatRecorder:
    """Fake chat completions: synopsis batches get a summary per chapter; the plan fallback gets ``plan``."""

    def __init__(self, plan: str | None = None):
        self.plan = plan
        self.models: list[str] = []

    def __call__(self, url, body, headers, timeout):
        data = json.loads(body.decode("utf-8"))
        self.models.append(data["model"])
        user = data["messages"][1]["content"]
        if "改编大纲" in data["messages"][0]["content"] or "showrunner" in data["messages"][0]["content"]:
            text = self.plan or "{}"
        else:
            import re
            nums = re.findall(r"=== 第 (\d+) 章", user)
            text = json.dumps({"chapters": {n: f"第{n}章：阿拾被罚，暗中记下管事婆子的把柄，留下悬念。" for n in nums}},
                              ensure_ascii=False)
        payload = {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 30000,
                                                                          "completion_tokens": 3000}}
        return 200, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _build(env, opus, chat, ep="E01"):
    return ap.build_plan(ep, engine=ROOT, runtime=env["runtime"], reason="NO_PLAN", post=chat,
                         sleep=lambda s: None, opus_post=opus)


# ------------------------------------------------------------------------------------------------ gating / ROAN
def test_default_on_for_bili_screenplay_and_switchable(env, monkeypatch):
    rt = env["runtime"]
    assert ap.planner_enabled(rt, "E01") == (True, "ON_DEFAULT")
    cfg = json.loads((rt / "qingshan.json").read_text())
    cfg["project"]["adaptation_planner"] = False
    (rt / "qingshan.json").write_text(json.dumps(cfg))
    assert ap.planner_enabled(rt, "E01")[0] is False
    monkeypatch.setenv("NALU_ADAPTATION_PLANNER", "on")
    assert ap.planner_enabled(rt, "E01")[0] is True
    monkeypatch.setenv("NALU_ADAPTATION_PLANNER", "off")
    assert ap.planner_enabled(rt, "E01")[0] is False


def test_legacy_series_or_no_chapters_is_off(env):
    rt = env["runtime"]
    (rt / "qingshan.json").write_text(json.dumps({"project": {"craft_profile": "LEGACY"}}))
    assert ap.planner_enabled(rt, "E01")[0] is False
    (rt / "qingshan.json").write_text(json.dumps({"project": {"adaptation_planner": True}}))
    for f in (env["work"] / "zh-CN").glob("*.md"):
        f.unlink()
    assert ap.planner_enabled(rt, "E01") == (False, "NO_SOURCE_CHAPTERS")


def test_roan_job_record_forces_planner_off_and_script_faithful(env, monkeypatch):
    """nalu-roan 2026-12-03: a runtime with a ROAN job record stays script-faithful whatever the config says."""
    rt = env["runtime"]
    cfg = json.loads((rt / "qingshan.json").read_text())
    cfg["project"]["adaptation_planner"] = True
    (rt / "qingshan.json").write_text(json.dumps(cfg))
    monkeypatch.setenv("NALU_ADAPTATION_PLANNER", "on")
    assert ap.fidelity_mode(rt) == ap.CANON
    (rt / "series").mkdir(exist_ok=True)
    (rt / "series" / "ROAN_JOB.json").write_text(json.dumps({"schema": "x", "status": "DELIVERED"}))
    assert ap.planner_enabled(rt, "E01") == (False, "ROAN_JOB_SCRIPT_FAITHFUL")
    assert ap.fidelity_mode(rt) == ap.SCRIPT_FAITHFUL
    assert ap.canon_texts(rt, env["scripts"]) == []
    assert ap.ensure("E01", wait_s=0)["exit"] == ap.EXIT_OFF
    # a plan left on disk from before is never handed to the writer on a ROAN runtime
    ap._write_json(ap.plan_path(rt), {"schema": ap.SCHEMA, "episodes": [_entry(1, [3, 4])]})
    assert ap.writer_chapters(rt, "E01") == [] and ap.writer_section(rt, "E01") == ""
    # the Opus writer gets the script-faithful addendum (no "invent" licence)
    post = OpusRecorder(RuntimeError("stop after the request is built"))
    try:
        w.do_write("E01", [1], engine=ROOT, runtime=rt, post=post, sleep=lambda s: None)
    except RuntimeError:
        pass
    system = post.bodies[0]["system"][0]["text"]
    assert "客户提供的剧本" in system and "也可以发明原著没有的对峙、打脸" not in system
    assert "本集改编大纲" not in post.bodies[0]["messages"][0]["content"][0]["text"]


def test_roan_keeps_source_checks_as_gates_in_s1():
    import bili_adaptation_check as bili
    c = {"craft_profile": "BILI_V1", "pacing": {"scene_plan": [{"scene_id": "E01-S01", "source_detail_ids": []}]},
         "shots": []}
    faithful = bili.check(c, "zh", ["E01-S01"], ["剧本原文"], fidelity="SCRIPT_FAITHFUL")
    canon = bili.check(c, "zh", ["E01-S01"], ["剧本原文"])
    assert "SOURCE_DETAIL_MISSING:E01-S01" in faithful["failures"]
    assert "SOURCE_DETAIL_MISSING:E01-S01" not in canon["failures"]
    assert "SOURCE_DETAIL_MISSING_ADVISORY:E01-S01" in canon["warnings"]


def test_scene_source_gate_advisory_flag(tmp_path):
    gate = ROOT / "agent_factory/claude_writer_v2/gates/writer_scene_source_declaration_gate.py"
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"episode": "E01", "structure": [{"scene_id": "E01-S01"}],
                                    "beat_disposition": [{"landed": "E01-S09"}]}), encoding="utf-8")
    strict = subprocess.run([sys.executable, str(gate), str(manifest), "--warn-is-fail"], capture_output=True)
    advisory = subprocess.run([sys.executable, str(gate), str(manifest), "--warn-is-fail", "--advisory"],
                              capture_output=True)
    assert strict.returncode != 0 and advisory.returncode == 0


# ------------------------------------------------------------------------------------------------ build
def test_build_plan_synopsis_window_entries_and_cost(env):
    rt = env["runtime"]
    chat = ChatRecorder()
    opus = OpusRecorder(_opus(_plan_json()))
    out = _build(env, opus, chat)
    assert out["status"] == "OK" and out["model"] == "claude-opus-5-5"
    # synopsis: every chapter, on gpt-6-luna, cached beside SOURCE_INDEX.json
    syn = json.loads((env["work"] / "SYNOPSIS.json").read_text())
    assert len(syn["chapters"]) == CHAPTERS and set(chat.models) == {"gpt-6-luna"}
    # the Opus request: material turn cached, ack, a short "now output" turn; low effort, no tool/path talk
    body = opus.bodies[0]
    assert body["model"] == "claude-opus-5-5" and body["output_config"] == {"effort": "low"}
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    material = body["messages"][0]["content"][0]["text"]
    assert body["messages"][0]["content"][0]["cache_control"]["type"] == "ephemeral"
    assert "全书梗概" in material and "第 1 章" in material and "SERIES_CARD" in material
    assert "研报模式工具箱" in body["system"][0]["text"] and "IDENTITY_GAP" in body["system"][0]["text"]
    assert "python" not in material and ".py" not in material
    # the plan files
    plan = ap.load_plan(rt)
    assert len(plan["episodes"]) == 10 and plan["window"]["start"] == 1
    assert plan["episodes"][0]["patterns"] == ["MOCKERY_REVERSAL", "EVIDENCE_REVEAL"]  # unknown pattern dropped
    md = ap.plan_md_path(rt).read_text()
    assert "E01《第1集》" in md and "核心冲突" in md
    # billed as llm_planner (synopsis + plan), separate from the writer
    spend = llm_spend.episode_llm_spend("E01", rt, use_rollouts=False)
    assert spend["llm_planner_credits"] == pytest.approx(out["credits"], abs=0.01)
    assert spend["llm_writer_credits"] == 0
    assert out["credits"] < 40
    # a second build does not re-summarise unchanged chapters
    chat2 = ChatRecorder()
    _build(env, OpusRecorder(_opus(_plan_json())), chat2)
    assert chat2.models == []


def test_writer_gets_the_plan_entry_and_its_chapters(env):
    rt = env["runtime"]
    _build(env, OpusRecorder(_opus(_plan_json())), ChatRecorder())
    assert ap.writer_chapters(rt, "E02") == [4, 5]
    assert w.default_chapters(rt, "", "E02") == [4, 5]
    user, info = w.user_prompt(ROOT, rt, "E02", [4, 5])
    assert "本集改编大纲" in user and "阿拾第2次以小博大" in user and "谁放的火" in user
    assert "## 本集改编大纲（核心冲突、反转、结尾钩子必须打到）" in user and "从第 4 章开始改编" not in user
    assert info["adaptation_plan"] is True
    # no plan entry -> the old next_chapter path
    assert w.default_chapters(rt, "", "E40") in ([1, 2], [2, 3])


def test_opus_failure_falls_back_to_the_codex_model(env):
    import urllib.error
    import io
    err = urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b"bad request"))
    chat = ChatRecorder(plan=_plan_json())
    out = _build(env, OpusRecorder(err), chat)
    assert out["status"] == "OK" and out["model"] == "gpt-6.1-sol"
    assert "gpt-6.1-sol" in chat.models


def test_unusable_answers_everywhere_fail_loudly(env):
    chat = ChatRecorder(plan="不是 JSON")
    out = _build(env, OpusRecorder(_opus("[1]"), _opus("还是不行")), chat)
    assert out["status"] == "FAILED" and out["exit"] == ap.EXIT_FAILED
    assert not ap.plan_path(env["runtime"]).exists()
    assert "改编大纲失败" in (env["runtime"] / "series" / "STATUS.md").read_text()


# ------------------------------------------------------------------------------------------------ rolling / position
def test_rebuild_triggers(env):
    rt = env["runtime"]
    assert ap.needs_rebuild(rt, "E01") == "NO_PLAN"
    _build(env, OpusRecorder(_opus(_plan_json())), ChatRecorder())
    assert ap.needs_rebuild(rt, "E01") == ""
    assert ap.needs_rebuild(rt, "E08") == ""
    assert ap.needs_rebuild(rt, "E09").startswith("PLAN_RUNNING_OUT")
    assert ap.needs_rebuild(rt, "E11") == "EPISODE_NOT_PLANNED"
    ap.flag_deviation(rt, "E03", "阿七提前死了")
    assert ap.needs_rebuild(rt, "E03") == ""             # the deviating episode itself keeps its entry
    assert ap.needs_rebuild(rt, "E04") == "DEVIATION:E03"
    assert ap.deviation_from_outline("title: x\nplan_deviation: 阿七提前死了\n") == "阿七提前死了"
    assert ap.deviation_from_outline("plan_deviation: none\n") == ""


def test_replan_mid_series_starts_after_consumed_chapters_and_keeps_history(env):
    rt = env["runtime"]
    _build(env, OpusRecorder(_opus(_plan_json())), ChatRecorder())
    # E01 produced on chapters 1-2 (3 compressed by the plan); E02 on 4-5
    (rt / "series" / "SOURCE_COVERAGE.json").write_text(json.dumps({"episodes": {
        "E01": {"source_chapters": [1, 2]}, "E02": {"source_chapters": [4, 5]}}}))
    win = ap.source_window(rt, "E03", ap.load_plan(rt))
    assert win["start"] == 6
    out = _build(env, OpusRecorder(_opus(_plan_json(first=3))), ChatRecorder(), ep="E03")
    plan = ap.load_plan(rt)
    assert out["status"] == "OK" and plan["built_for_episode"] == "E03"
    eps = [e["episode"] for e in plan["episodes"]]
    assert eps[:2] == ["E01", "E02"] and eps[2] == "E03" and len(eps) == 12
    assert list((ap.planner_dir(rt) / "history").glob("ADAPTATION_PLAN.*.json"))
    cov = spc.coverage(rt)
    assert cov["plan"]["active"] and cov["plan"]["built_for"] == "E03"


def test_mid_series_adoption_uses_current_canon(env):
    rt, scripts = env["runtime"], env["scripts"]
    (scripts / "E05_OUTLINE.md").write_text("```yaml\ntitle: 暗棋\nend_hook:\n  open_question: 谁在门外\n```\n")
    (scripts / "E05_CAST_PROPS.yaml").write_text("cast:\n  - id: CHAR-ASHI\n    name: 阿拾\n")
    (rt / "series").mkdir(exist_ok=True)
    (rt / "series" / "SOURCE_COVERAGE.json").write_text(json.dumps({"episodes": {
        f"E{i:02d}": {"source_chapters": [i]} for i in range(1, 6)}}))
    bible = ap.series_bible(ROOT, rt, "E06")
    assert "CHAR-ASHI" in bible and "谁在门外" in bible and "[1, 2, 3, 4, 5]" in bible
    assert ap.source_window(rt, "E06")["start"] == 6


def test_window_is_sized_by_the_credit_budget():
    big = ap.window_budget_chars("x" * 1000, 28000, 40.0, "5m")
    small = ap.window_budget_chars("x" * 1000, 28000, 20.0, "5m")
    assert big > 80000 > small > 0
