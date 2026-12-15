"""Opus screenplay writer (owner 2026-12-02): the SCREENPLAY_V1 screenplay layer on claude-opus-5-5 via HopsAPI,
Codex for everything else, a loud fallback to Codex, the writer's credits in the episode ledger, and the
parenthetical-action reading that stops the false ACTION_LINES_THIN / NO_TOUCH warnings (0899 E24 A/B)."""
from __future__ import annotations

import io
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

import llm_spend  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import screenplay_checks  # noqa: E402

EP = "E25"
CHAPTER = "第二百二十六章\n白桃翘着二郎腿坐在宝座上。妖皇拱了拱手，说要去天宫当面称臣。\n"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    scripts = tmp_path / "scripts"
    scripts.mkdir(parents=True)
    work = runtime / "sources" / "zaonie"
    (work / "zh-CN").mkdir(parents=True)
    (work / "SOURCE_INDEX.json").write_text(json.dumps({"canonical_reading_script": "zh-CN", "work": "造孽啊",
                                                        "author": "东南雀"}), encoding="utf-8")
    (work / "zh-CN" / "ch0226.md").write_text(CHAPTER, encoding="utf-8")
    (work / "zh-CN" / "ch0227.md").write_text("第二百二十七章\n天宫。\n", encoding="utf-8")
    (runtime / "qingshan.json").write_text(json.dumps({"project": {"craft_profile": "BILI_V1",
                                                                   "writer_format": "SCREENPLAY_V1"}}), encoding="utf-8")
    (runtime / "briefs").mkdir()
    (runtime / "briefs" / f"{EP}_DISPATCH.md").write_text("派单：E25 从第 226 章开始，目标 110 秒。\n", encoding="utf-8")
    (runtime / "briefs" / "E24_PRODUCTION_BRIEF.json").write_text(json.dumps(
        {"title": "造孽啊", "target_seconds": 110, "dialogue_language": "zh", "secret": "x"}), encoding="utf-8")
    (scripts / "SERIES_CARD.yaml").write_text((FX / "SERIES_CARD.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    (scripts / "E24_CAST_PROPS.yaml").write_text("cast:\n  - id: CHAR-BAITAODIJI\n    name: 白桃帝姬\n", encoding="utf-8")
    (scripts / "E24_SCREENPLAY.md").write_text("# E24\n\n## S01 殿 · 日 · 光\n甲走进来。\n\n## S02 殿外 · 夜 · 灯\n"
                                               "白桃把战神令收回腰间。\n", encoding="utf-8")
    monkeypatch.setenv("NALU_ENGINE_ROOT", str(ROOT))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(scripts))
    monkeypatch.setenv("HOPSAPI_API_KEY", "sk-test-secret-key")
    monkeypatch.delenv("NALU_WRITER_MODEL", raising=False)
    monkeypatch.delenv("NALU_LLM_SPEND", raising=False)
    # FIRST_DRAFT_PRECHECK_V1 has its own tests (test_writer_first_draft_precheck.py); the write tests here count calls
    monkeypatch.setenv("NALU_WRITER_PRECHECK", "off")
    return {"runtime": runtime, "scripts": scripts, "chapter": work / "zh-CN" / "ch0226.md"}


def _response(text: str, *, stop: str = "end_turn", usage: dict | None = None) -> dict:
    return {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}], "stop_reason": stop,
            "usage": usage or {"input_tokens": 9000, "cache_creation_input_tokens": 40000,
                               "cache_creation": {"ephemeral_1h_input_tokens": 40000, "ephemeral_5m_input_tokens": 0},
                               "cache_read_input_tokens": 0, "output_tokens": 30000}}


def _files_text() -> str:
    parts = []
    for name, src in (("SERIES_CARD.yaml", "SERIES_CARD.yaml"), (f"{EP}_OUTLINE.md", "E25_OUTLINE.md"),
                      (f"{EP}_SCREENPLAY.md", "E25_SCREENPLAY.md"), (f"{EP}_CAST_PROPS.yaml", "E25_CAST_PROPS.yaml")):
        parts.append(f"=== FILE: {name} ===\n{(FX / src).read_text(encoding='utf-8')}")
    return "\n".join(parts) + "\n=== END ===\n"


def _scene_patch(new_line: str) -> str:
    """A real scene patch: the fixture's S01, one action line rewritten."""
    old = (FX / "E25_SCREENPLAY.md").read_text(encoding="utf-8")
    s01 = old[old.index("## S01"):].replace('白桃停下令牌，"嗒"地磕在宝座扶手上。', new_line)
    return f"=== FILE: {EP}_SCREENPLAY.md ===\nSCENES_PATCH\n{s01}=== END ===\n"


class Recorder:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.bodies: list[dict] = []
        self.keys: list[str] = []

    def __call__(self, url, body, key, timeout):
        self.bodies.append(json.loads(json.dumps(body)))
        self.keys.append(key)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _write(env, post):
    return w.do_write(EP, [226, 227], engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)


# ------------------------------------------------------------------------------------------------ prompt assembly
def test_system_prompt_carries_the_engine_guidance_and_the_opus_rules():
    s = w.system_prompt(ROOT)
    for marker in ("## 2.0", "BILI_V1", "Adapt for viewers", "# Screenplay format (SCREENPLAY_V1)",
                   "## 0.", "### 5.2", "--- E25_SCREENPLAY.md ---", "动作单独成行", "密度按 90 秒成片写", "快节奏", "scheming"):
        assert marker in s, marker
    assert "@站位" in s and "@接" in s and "@过场" in s
    assert w.system_prompt(ROOT) == s  # deterministic: the cached prefix of the revision is byte-identical


def test_user_prompt_has_dispatch_canon_previous_state_and_source(env):
    user, info = w.user_prompt(ROOT, env["runtime"], EP, [226, 227])
    assert "派单：E25 从第 226 章开始" in user
    assert "战神令" in user or "SERIES_CARD" in user
    assert "CHAR-BAITAODIJI" in user                  # registered cast of E24
    assert "白桃把战神令收回腰间" in user               # the previous episode's last scene
    assert "## S01 殿" not in user                      # only the LAST scene, not a replay of the episode
    assert "翘着二郎腿" in user and str(env["chapter"]) in user
    assert "secret" not in user                         # only the whitelisted brief keys
    assert f"=== FILE: {EP}_SCREENPLAY.md ===" in user and "=== END ===" in user
    assert info["chapters"] == [226, 227] and info["work"] == "造孽啊"


# ------------------------------------------------------------------------------------------------ success + cost
def test_write_success_writes_the_files_binds_the_source_and_bills_llm_writer(env):
    post = Recorder(_response(_files_text()))
    out = _write(env, post)
    assert out["status"] == "OK" and out["exit"] == w.EXIT_OK
    body = post.bodies[0]
    assert body["model"] == "claude-opus-5-5"
    assert body["thinking"] == {"type": "adaptive"} and body["output_config"] == {"effort": "low"}
    assert "budget_tokens" not in json.dumps(body)
    assert body["max_tokens"] == 40000
    assert body["system"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert body["messages"][0]["content"][0]["cache_control"]["ttl"] == "1h"
    cast = (env["scripts"] / f"{EP}_CAST_PROPS.yaml").read_text(encoding="utf-8")
    assert f"path: {env['chapter']}" in cast and cast.count("\nsource:") == 1
    assert (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8").startswith("# E25")
    spend = llm_spend.episode_llm_spend(EP, env["runtime"], use_rollouts=False)
    assert spend["llm_writer_credits"] == pytest.approx(out["credits"], abs=0.01)
    assert spend["llm_review_credits"] == 0
    status = (env["runtime"] / "series" / "STATUS.md").read_text(encoding="utf-8")
    assert "claude-opus-5-5 写稿完成" in status
    # never twice: a second write returns the recorded result without a call
    again = _write(env, Recorder())
    assert again["status"] == "OK"


def test_credits_match_the_ab_bill():
    # Opus r1 of the 0899 E24 A/B: 10,101 input, 40,198 5-min cache write, 41,459 output -> 26.76 credits
    usage = {"input_tokens": 10101, "cache_creation_input_tokens": 40198,
             "cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 40198},
             "cache_read_input_tokens": 0, "output_tokens": 41459}
    assert w.credits(usage) == pytest.approx(26.76, abs=0.01)


def test_cost_cap_falls_back_before_any_call(env, monkeypatch):
    monkeypatch.setenv("NALU_WRITER_CREDIT_CAP", "5")
    post = Recorder()
    out = _write(env, post)
    assert out["status"] == "FALLBACK" and out["reason"].startswith("WRITER_BUDGET")
    assert post.bodies == []


def test_worst_case_of_write_plus_revise_fits_the_default_cap():
    sys_tokens = w.estimate_tokens(w.system_prompt(ROOT)) + 8000
    write = w.worst_case_credits(sys_tokens, 0, w.DEFAULTS["write_max_tokens"], "1h")
    revise = w.worst_case_credits(25000, sys_tokens, w.DEFAULTS["revise_max_tokens"], "1h")
    assert write + revise <= w.DEFAULTS["credit_cap"], (write, revise)
    # the A/B write bill (26.76) + two typical revisions (~15 each: a full rewrite) still leave a worst-case third
    assert 26.76 + 2 * 15 + revise <= w.DEFAULTS["credit_cap"], revise
    assert w.DEFAULTS["max_revisions"] == 3 and w.DEFAULTS["effort"] == "low"


# ------------------------------------------------------------------------------------------------ fallback
def test_http_errors_after_retries_fall_back_loudly_without_leaking_the_key(env):
    err = lambda: urllib.error.HTTPError("u", 503, "busy", {}, io.BytesIO(b"sk-test-secret-key overloaded"))  # noqa: E731
    post = Recorder(err(), err(), err())
    out = _write(env, post)
    assert out["status"] == "FALLBACK" and out["exit"] == w.EXIT_FALLBACK and "HTTP_503" in out["reason"]
    assert len(post.bodies) == 3
    state = json.loads((env["runtime"] / "claude_code" / EP / "opus_writer" / "state.json").read_text())
    assert state["fallback"]["step"] == "write"
    blob = json.dumps(state) + (env["runtime"] / "series" / "STATUS.md").read_text(encoding="utf-8")
    assert "sk-test-secret-key" not in blob
    assert "写手 FALLBACK→Codex" in blob
    assert not (env["scripts"] / f"{EP}_SCREENPLAY.md").exists()


def test_a_bad_request_is_not_retried(env):
    post = Recorder(urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b"invalid")))
    assert _write(env, post)["status"] == "FALLBACK"
    assert len(post.bodies) == 1


@pytest.mark.parametrize("text,stop,code", [
    ("=== FILE: E25_OUTLINE.md ===\n# only an outline\n=== END ===\n", "end_turn", "MALFORMED"),
    (None, "max_tokens", "STOP_REASON:max_tokens"),
    ("", "end_turn", "NO_TEXT_BLOCK"),
])
def test_malformed_or_truncated_output_falls_back_after_one_retry(env, text, stop, code):
    post = Recorder(_response(text if text is not None else _files_text(), stop=stop),
                    _response(text if text is not None else _files_text(), stop=stop))
    out = _write(env, post)
    assert out["status"] == "FALLBACK" and code in out["reason"] and "blocks=" in out["reason"]
    assert len(post.bodies) == 2
    assert not (env["scripts"] / f"{EP}_SCREENPLAY.md").exists()
    # both calls were paid: they are on the episode's ledger
    assert llm_spend.episode_llm_spend(EP, env["runtime"], use_rollouts=False)["llm_writer_credits"] > 0
    state = json.loads((w.writer_dir(env["runtime"], EP) / "state.json").read_text(encoding="utf-8"))
    assert [a["attempt"] for a in state["write"]["attempts"]] == [1, 2]


def test_an_unusable_answer_is_retried_once_on_the_cached_prefix(env):
    thinking_only = {"content": [{"type": "thinking", "thinking": "..."}], "stop_reason": "end_turn",
                     "usage": {"input_tokens": 9000, "cache_creation_input_tokens": 40000, "output_tokens": 900}}
    post = Recorder(thinking_only, _response(_files_text()))
    out = _write(env, post)
    assert out["status"] == "OK" and len(post.bodies) == 2
    first, second = post.bodies
    assert second["system"] == first["system"]
    assert second["messages"][0] == first["messages"][0]  # the cached prefix, unchanged
    assert [m["role"] for m in second["messages"]] == ["user", "assistant", "user"]
    assert "=== FILE:" in second["messages"][2]["content"][0]["text"]
    assert (env["scripts"] / f"{EP}_SCREENPLAY.md").is_file()
    state = json.loads((w.writer_dir(env["runtime"], EP) / "state.json").read_text(encoding="utf-8"))
    assert state["write"]["attempts"][0]["reason"] == "NO_TEXT_BLOCK"


def test_a_bare_chapter_number_answer_is_shown_back_on_the_retry(env):
    """0899 E26 (2026-12-03): a long think, then only "[26]" as the answer -- twice."""
    post = Recorder(_response("[26]"), _response(_files_text()))
    out = _write(env, post)
    assert out["status"] == "OK"
    retry = post.bodies[1]["messages"]
    assert retry[1] == {"role": "assistant", "content": [{"type": "text", "text": "[26]"}]}
    assert "「[26]」" in retry[2]["content"][0]["text"]


def test_the_first_write_asks_for_the_files_in_a_short_follow_up_turn(env):
    """0899 E26: material + delivery in one turn -> "[26]" (3/3 device, 1/1 offline); the follow-up turn delivers."""
    post = Recorder(_response(_files_text()))
    assert _write(env, post)["status"] == "OK"
    msgs = post.bodies[0]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    user, _ = w.user_prompt(ROOT, env["runtime"], EP, [226, 227])
    assert msgs[0]["content"][0]["text"] == user and "cache_control" in msgs[0]["content"][0]  # cached, unchanged
    assert msgs[1]["content"][0]["text"] == w.WRITE_ACK
    assert "=== FILE: SERIES_CARD.yaml ===" in msgs[2]["content"][0]["text"]


def test_the_delivery_section_says_the_files_are_the_answer(env):
    user, _ = w.user_prompt(ROOT, env["runtime"], EP, [226, 227])
    tail = user.split("# 交付要求", 1)[1]
    assert "你没有任何工具" in tail and "回复第一行就是 `=== FILE: SERIES_CARD.yaml ===`" in tail
    assert tail.rstrip().endswith("=== END ===")


E26_DISPATCH = (
    "# E26 派单\n- 原著目录：`/home/storyclaw/nalu_runtime/sources/焚骨宴/`。\n"
    "- 沿用 E25_CAST_PROPS.yaml 的人物 ID。\n"
    "- 规则：agent_factory/storyclaw_portable/WRITER_CONTRACT.md；docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md；"
    "本集短知识简报runtime/reports/E26_KNOWLEDGE_BRIEFING_SHORT.md；本次合同的CONTINUITY_V1、@演、ledger与knowledge要求。\n")
E26_GUIDANCE = (
    "## 本集导演经验（集体知识库）\n写派单、叙事正典、剧本之前先读完本节，并打开本集 S1 知识简报 "
    "`/home/storyclaw/nalu_runtime/runtime/reports/E26_KNOWLEDGE_BRIEFING_SHORT.md`（要避免的失败原因）。\n"
    "- S-02：每15–25秒安排一个看得见的翻转。\n")


def test_sanitise_drops_codex_only_instructions_and_keeps_the_material():
    d = w.sanitise_for_writer(E26_DISPATCH)
    assert "KNOWLEDGE_BRIEFING" not in d and "WRITER_CONTRACT" not in d and "runtime/reports" not in d
    assert "- 规则：编剧规范（已附在系统提示里）；本次合同的CONTINUITY_V1" in d  # rule docs -> one label, rest verbatim
    assert "/home/storyclaw/nalu_runtime/sources/焚骨宴/" in d                    # a plain fact stays
    assert "沿用 `E25_CAST_PROPS.yaml` 的人物 ID" in d                            # a file named as data: bare name
    g = w.sanitise_for_writer(E26_GUIDANCE)
    assert "打开" not in g and "KNOWLEDGE_BRIEFING" not in g and "S-02：每15–25秒" in g
    import craft_ledger
    note = w.sanitise_for_writer(craft_ledger.codex_note_zh(None, "E26"))
    assert "python3" not in note and "craft_ledger.py" not in note and "signature_business" in note
    assert w.sanitise_for_writer("运行 `bash tools/x.sh` 看结果。") == ""


def test_the_writer_message_has_no_task_it_cannot_do_and_ends_with_the_format(env):
    (env["runtime"] / "briefs" / f"{EP}_DISPATCH.md").write_text(E26_DISPATCH, encoding="utf-8")
    g = env["runtime"] / "claude_code" / EP / "knowledge_guidance.section.md"
    g.parent.mkdir(parents=True)
    g.write_text(E26_GUIDANCE, encoding="utf-8")
    user, _ = w.user_prompt(ROOT, env["runtime"], EP, [226, 227])
    body, tail = user.split("# 交付要求", 1)
    for bad in ("打开本集", "KNOWLEDGE_BRIEFING", "python3", "craft_ledger.py", "需要几章取几章"):
        assert bad not in body, bad
    assert "S-02：每15–25秒" in body and "source_chapters" in body
    assert not any(ln.strip() in ("[226]", "[226, 227]") for ln in user.splitlines())  # nothing to echo back
    assert "source_chapters" in tail and tail.rstrip().endswith("=== END ===")


def test_a_max_tokens_stop_retries_with_a_larger_cap(env):
    post = Recorder(_response(_files_text()[:500], stop="max_tokens"), _response(_files_text()))
    out = _write(env, post)
    assert out["status"] == "OK"
    assert post.bodies[1]["max_tokens"] == int(post.bodies[0]["max_tokens"] * 1.5)


def test_a_refusal_is_not_retried(env):
    post = Recorder(_response("", stop="refusal"))
    out = _write(env, post)
    assert out["status"] == "FALLBACK" and "STOP_REASON:refusal" in out["reason"] and len(post.bodies) == 1


def test_split_files_tolerates_header_drift():
    text = ("前言\n**=== FILE: E26_OUTLINE.md ===**\na\n=============== FILE：workflow/x/E26_SCREENPLAY.md "
            "===============\n```markdown\nb\n```\n### === FILE: `E26_CAST_PROPS.yaml` ===\nc\n**=== END ===**\ntail\n")
    assert w.split_files(text) == {"E26_OUTLINE.md": "a\n", "E26_SCREENPLAY.md": "b\n", "E26_CAST_PROPS.yaml": "c\n"}
    assert w.split_files(_files_text()).keys() == {"SERIES_CARD.yaml", f"{EP}_OUTLINE.md", f"{EP}_SCREENPLAY.md",
                                                   f"{EP}_CAST_PROPS.yaml"}


def test_writer_model_switch(env, monkeypatch):
    assert w.writer_model(env["runtime"], EP) == "claude-opus-5-5"
    cfg = env["runtime"] / "qingshan.json"
    cfg.write_text(json.dumps({"project": {"craft_profile": "BILI_V1", "writer_format": "SCREENPLAY_V1",
                                           "writer_model": "codex"}}), encoding="utf-8")
    assert w.writer_model(env["runtime"], EP) == "codex"
    post = Recorder()
    assert _write(env, post)["reason"] == "WRITER_MODEL_CODEX" and post.bodies == []
    cfg.write_text(json.dumps({"project": {"craft_profile": "LEGACY"}}), encoding="utf-8")
    assert w.writer_model(env["runtime"], EP) == "codex"   # not a SCREENPLAY_V1 series
    monkeypatch.setenv("NALU_WRITER_MODEL", "claude-opus-5-5")
    assert w.writer_model(env["runtime"], EP) == "claude-opus-5-5"


# ------------------------------------------------------------------------------------------------ revision
def _pipeline_state(runtime: Path) -> None:
    path = runtime / "runtime" / "pipeline_state" / f"{EP}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"stages": {"S1": {"blockers": ["SCRIPT_INTEGRITY_REVISE:round=1/4",
                                                               "SCRIPT_TOO_LONG:146.5s>143.0s"],
                                                  "details": {"script_pacing": {
                                                      "failures": ["TURN_GAP_TOO_LONG:39.0s@29-68"],
                                                      "fixes": {"TURN_GAP_TOO_LONG": "add a reversal"}}}}}}),
                    encoding="utf-8")


def test_revision_reuses_the_cached_prefix_splices_scenes_and_runs_once(env):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    patch = _scene_patch("白桃把战神令拍在扶手上。")
    post = Recorder(_response(patch, usage={"input_tokens": 20000, "cache_read_input_tokens": 49000,
                                            "output_tokens": 15000}))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK"
    body = post.bodies[0]
    req = json.loads((env["runtime"] / "claude_code" / EP / "opus_writer" / "request.json").read_text())
    assert body["system"][0]["text"] == req["system"]
    assert body["messages"][0]["content"][0]["text"] == req["user"]      # identical prefix -> cache read
    assert body["messages"][1]["role"] == "assistant" and body["messages"][2]["role"] == "user"
    assert "SCRIPT_TOO_LONG" in body["messages"][2]["content"] and "add a reversal" in body["messages"][2]["content"]
    assert body["max_tokens"] == 32000 and body["output_config"] == {"effort": "low"}
    sp = (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8")
    assert "白桃把战神令拍在扶手上" in sp and sp.startswith("# E25")
    assert out["credits"] == pytest.approx((20000 * 100 + 49000 * 10 + 15000 * 500) / 1e6, abs=0.01)
    assert out["round"] == 1
    assert out["screenplay_delivery"] == "SCENES_PATCH" and out["patched_scenes"] == ["S01"]
    assert "只输出你改动过的场" in body["messages"][2]["content"] and "SCENES_PATCH" in body["messages"][2]["content"]


def test_a_patch_that_does_not_splice_is_asked_again_in_full(env):
    """Cost review item 3 (2026-12-03): the patch must splice cleanly (same compiler as S1, no new error); otherwise
    one more call on the same cached prefix asks for the whole screenplay."""
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    broken = ("=== FILE: E25_SCREENPLAY.md ===\nSCENES_PATCH\n## S01 妖皇宫正殿 · 日 · 殿门逆光\n"
              "白桃把战神令拍在扶手上。\n=== END ===\n")            # no @card: SCENE_CARD_FIELD_MISSING
    full = ("=== FILE: E25_SCREENPLAY.md ===\n" + (FX / "E25_SCREENPLAY.md").read_text(encoding="utf-8")
            .replace('白桃停下令牌，"嗒"地磕在宝座扶手上。', "白桃把战神令整个拍进扶手里。") + "=== END ===\n")
    usage = {"input_tokens": 20000, "cache_read_input_tokens": 49000, "output_tokens": 15000}
    post = Recorder(_response(broken, usage=usage), _response(full, usage=usage))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and out["screenplay_delivery"] == "FULL_AFTER_SPLICE_FAILED", out
    assert any("SCENE_CARD_FIELD_MISSING" in e for e in out["splice_errors"])
    assert len(post.bodies) == 2
    retry = post.bodies[1]
    assert retry["messages"][0]["content"][0]["text"] == post.bodies[0]["messages"][0]["content"][0]["text"]
    assert "完整剧本" in retry["messages"][2]["content"] and "只输出你改动过的场" not in retry["messages"][2]["content"]
    assert out["credits"] == pytest.approx(2 * (20000 * 100 + 49000 * 10 + 15000 * 500) / 1e6, abs=0.01)
    sp = (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8")
    assert "整个拍进扶手里" in sp and "@card" in sp


def test_splice_checks_scene_numbers_and_new_errors():
    old = (FX / "E25_SCREENPLAY.md").read_text(encoding="utf-8")
    s01 = old[old.index("## S01"):]
    merged, ids, errors = w.splice_screenplay(old, "SCENES_PATCH\n" + s01.replace("## S01", "## S03"), ep=EP)
    assert errors == ["PATCH_SCENE_NUMBER:S03"] and merged == old
    assert w.splice_screenplay(old, "SCENES_PATCH\n" + s01 + "\n" + s01, ep=EP)[2] == ["PATCH_SCENE_TWICE:S01"]
    assert w.splice_screenplay(old, "SCENES_PATCH\n", ep=EP)[2] == ["PATCH_NO_SCENES"]
    merged, ids, errors = w.splice_screenplay(old, "SCENES_PATCH\n" + s01.replace("## S01", "## S02"), ep=EP)
    assert errors == [] and ids == ["S02"] and merged.count("## S0") == 2      # a new scene appended in order
    assert w.is_scene_patch(old, "SCENES_PATCH\n" + s01) and not w.is_scene_patch(old, old)


def test_every_s1_round_is_revised_by_opus_up_to_the_cap(env):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    usage = {"input_tokens": 20000, "cache_read_input_tokens": 49000, "output_tokens": 15000}
    for n in (1, 2, 3):
        patch = _scene_patch(f"白桃第{n}次把战神令拍在扶手上。")
        post = Recorder(_response(patch, usage=usage))
        out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
        assert out["status"] == "OK" and out["round"] == n, out
        body = post.bodies[0]
        req = json.loads((env["runtime"] / "claude_code" / EP / "opus_writer" / "request.json").read_text())
        assert body["messages"][0]["content"][0]["text"] == req["user"]     # the cached prefix every round
        assert body["output_config"] == {"effort": "low"}
        prev = body["messages"][1]["content"]                                 # the script as it stands now
        assert (f"白桃第{n - 1}次" in prev) if n > 1 else ("=== FILE: E25_SCREENPLAY.md ===" in prev)
        # EPISODE_90S_V1: the fixture's previous brief only carried the old 110 s default -> the 90 s caps
        assert "≤23 镜" in body["messages"][2]["content"] and "≤102.3 秒" in body["messages"][2]["content"]
    state = w.load_state(env["runtime"], EP)
    assert w.revisions_used(state) == 3 and len(state["revisions"]) == 2
    assert state["credits_total"] == pytest.approx(state["write"]["credits"] + 3 * out["credits"], abs=0.01)
    # EXTRA_ROUNDS_UNDER_HARD_CAP_V1 (焚骨宴 E09): rounds 4-5 stay Opus while one more fits under the hard cap
    for n in (4, 5):
        post = Recorder(_response(_scene_patch(f"白桃第{n}次把战神令拍在扶手上。"), usage=usage))
        out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
        assert out["status"] == "OK" and out["round"] == n, out
    post = Recorder()
    capped = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert capped["exit"] == w.EXIT_FALLBACK and capped["reason"] == "OPUS_REVISION_CAP" and post.bodies == []


def test_extra_round_only_while_it_fits_under_the_hard_cap():
    state = {"revisions": [{"status": "OK"}, {"status": "OK"}], "revise": {"status": "OK"}, "credits_total": 77.8}
    assert not w.revision_cap_reached(state)                       # E09: 3 rounds, 77.8 cr -> round 4 is Opus
    assert w.revision_cap_reached({**state, "credits_total": 112.0})   # no room for a ~15 cr round under 125


def test_a_reported_round_opens_the_next_one_in_run_step(env, monkeypatch):
    state = {"schema": w.SCHEMA, "episode": EP, "write": {"status": "OK", "credits": 20.0},
             "revise": {"status": "OK", "credits": 10.0, "_reported": True}}
    w.save_state(env["runtime"], EP, state)
    spawned = []
    monkeypatch.setattr(w, "_alive", lambda pid: True)
    out = w.run_step("revise", EP, None, 0, spawn=lambda argv: spawned.append(argv) or 4242)
    assert out["exit"] == w.EXIT_RUNNING and len(spawned) == 1   # not OPUS_REVISION_ALREADY_USED any more
    state = w.load_state(env["runtime"], EP)
    assert state["revisions"][0]["credits"] == 10.0 and state["credits_total"] == 30.0
    monkeypatch.setenv("NALU_WRITER_MAX_REVISIONS", "1")
    monkeypatch.setenv("NALU_WRITER_MAX_REVISIONS_HARD", "1")
    state["revise"] = {"status": "OK", "credits": 5.0, "_reported": True}
    state["revisions"] = []
    w.save_state(env["runtime"], EP, state)
    out = w.run_step("revise", EP, None, 0, spawn=lambda argv: spawned.append(argv) or 4243)
    assert out["reason"] == "OPUS_REVISION_CAP" and len(spawned) == 1


def test_density_targets_and_feedback_numbers():
    assert w.density_targets(110) == {"target_seconds": 110.0, "nominal_seconds_max": 125.0, "shots_max": 28,
                                      "shots_typical": 22, "dialogue_lines_max": 24, "silent_shots_max": 4,
                                      "scenes_min": 4, "scenes_max": 5, "fast_pacing": False}
    # EPISODE_90S_V1 (owner 2026-12-11): the default episode is 90 s; every cap scales from the target
    assert w.density_targets(None) == w.density_targets(90) == {
        "target_seconds": 90.0, "nominal_seconds_max": 102.3, "shots_max": 23, "shots_typical": 18,
        "dialogue_lines_max": 20, "silent_shots_max": 3, "scenes_min": 3, "scenes_max": 4, "fast_pacing": True}
    lines = w.density_feedback({"shots": 33, "seconds": 137.5, "runtime_estimate": {"target_seconds": 110}}, 110)
    text = "\n".join(lines)
    assert "成片 110 秒" in text and "≤125 秒" in text and "≤28 镜" in text
    assert "镜数 33 超 5 镜" in text and "名义时长 137.5 秒超 12.5 秒" in text
    assert "≤28 镜" in w.addendum(target=110) and "≤125 秒" in w.addendum(target=110)
    assert "快节奏" not in w.addendum(target=110)
    fast = w.addendum(target=90)
    assert "≤23 镜" in fast and "≤102.3 秒" in fast and "台词 ≤20 句" in fast and "3–4 场" in fast
    assert "第 5–8 秒" in fast and "结尾钩子" in fast and "{density}" not in fast


def test_revision_without_an_opus_draft_is_codex_s(env):
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=Recorder(), sleep=lambda s: None)
    assert out["status"] == "FALLBACK" and out["reason"] == "NO_OPUS_DRAFT"


def test_run_step_reattaches_instead_of_paying_twice(env, monkeypatch):
    spawned = []
    monkeypatch.setattr(w, "_alive", lambda pid: True)
    out = w.run_step("write", EP, [226], 0, spawn=lambda argv: spawned.append(argv) or 4242)
    assert out["exit"] == w.EXIT_RUNNING and len(spawned) == 1
    assert w.worker_running(env["runtime"], EP)
    out = w.run_step("write", EP, [226], 0, spawn=lambda argv: spawned.append(argv) or 4243)
    assert len(spawned) == 1   # the running worker is re-attached, not started again


# ------------------------------------------------------------------------------------------------ parenthetical actions
def _contract(paren: str, actions: int = 0) -> dict:
    lines = [{"kind": "action", "text": "甲坐着。", "subject": "CHAR-A", "named": ["CHAR-A"]}] * actions
    lines += [{"kind": "dialogue", "speaker": "CHAR-A", "listener": "CHAR-B", "text": f"第{i}句", "paren": paren}
              for i in range(6)]
    return {"screenplay_v1": {"scenes": [{"scene_id": "E25-S01", "present": ["CHAR-A", "CHAR-B"], "lines": lines}]}}


def test_actions_in_the_parenthetical_count_as_action_and_contact():
    taste, _, metrics = screenplay_checks.detail_checks(_contract("把烟丝纸包塞进他手里，指头在他手背上按了一下，对乙"))
    assert not [t for t in taste if t.startswith(("ACTION_LINES_THIN", "NO_TOUCH"))], taste
    assert metrics["paren_actions_per_scene"]["E25-S01"] == 6


def test_delivery_only_parentheticals_still_warn():
    taste, advisory, _ = screenplay_checks.detail_checks(_contract("对乙，声音压低，语速慢"))
    assert any(t.startswith("ACTION_LINES_THIN:E25-S01:0/6") for t in advisory), advisory  # advisory since 2026-12-12
    assert "NO_TOUCH_IN_TWO_PERSON_SCENE:E25-S01" in taste
    assert not screenplay_checks.paren_action("对周小吏")
    assert screenplay_checks.paren_action("从台阶下来两级，把阿福的手一根指头一根指头掰下来，对阿福")


# ------------------------------------------------------------------------------------------------ Codex integration
def test_codex_start_prompt_and_revise_message_route_the_writer(env, monkeypatch):
    import codex_production as cp
    monkeypatch.setattr(cp, "roots", lambda: (ROOT, env["runtime"]))
    section = cp.writer_section(EP)
    assert "opus_screenplay_writer.py write --episode E25" in section and "退出码 10" in section
    assert "opus_screenplay_writer.py revise --episode E25" in cp.revise_message(cp.INTEGRITY_REVISE_MESSAGE, EP)
    (env["runtime"] / "qingshan.json").write_text(json.dumps({"project": {"craft_profile": "BILI_V1",
                                                                          "writer_format": "SCREENPLAY_V1",
                                                                          "writer_model": "codex"}}))
    assert cp.writer_section(EP) == ""
    assert "opus_screenplay_writer" not in cp.revise_message(cp.INTEGRITY_REVISE_MESSAGE, EP)


# ------------------------------------------------------------------ E05 2026-12-06 cost review: revisions voided
_USAGE = {"input_tokens": 20000, "cache_read_input_tokens": 49000, "output_tokens": 1500}


def test_the_revision_cap_is_sized_to_the_script_plus_thinking():
    small = w.revise_max_tokens("短" * 100)
    assert small == w.DEFAULTS["revise_max_tokens"]                     # the floor
    script = "剧" * 20000                                                # ~23k tokens of current files
    cap = w.revise_max_tokens(script)
    need = (w.estimate_tokens(script) + w.DEFAULTS["revise_thinking_tokens"]) * 1.25
    assert cap >= need and cap % 1000 == 0 and cap > 32000
    assert w.revise_max_tokens("剧" * 200000) == w.DEFAULTS["max_tokens_ceiling"]


def test_a_cut_off_revision_with_file_text_is_continued_not_discarded(env):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    patch = _scene_patch("白桃把战神令拍在扶手上。")
    cut = len(patch) // 2
    post = Recorder(_response(patch[:cut], stop="max_tokens", usage=_USAGE),
                    _response(patch[cut:], usage=_USAGE))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and out["screenplay_delivery"] == "SCENES_PATCH", out
    assert len(post.bodies) == 2
    second = post.bodies[1]["messages"]
    assert second[0]["content"][0]["text"] == post.bodies[0]["messages"][0]["content"][0]["text"]  # cached prefix
    assert second[3]["role"] == "assistant" and second[3]["content"] == patch[:cut].rstrip()
    assert "继续" in second[4]["content"]
    assert out["max_tokens_recovery"] == [{"mode": "CONTINUE", "chars_before": cut,
                                           "max_tokens": post.bodies[0]["max_tokens"], "recovered": True}]
    assert "白桃把战神令拍在扶手上" in (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8")


def test_a_revision_cut_off_in_thinking_is_asked_again_with_a_larger_cap(env):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    patch = _scene_patch("白桃把战神令拍在扶手上。")
    post = Recorder(_response("", stop="max_tokens", usage=_USAGE), _response(patch, usage=_USAGE))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK", out
    assert post.bodies[1]["max_tokens"] == min(2 * post.bodies[0]["max_tokens"], w.DEFAULTS["max_tokens_ceiling"])
    assert "思考里只做简短规划" in post.bodies[1]["messages"][2]["content"]
    assert out["max_tokens_recovery"][0]["mode"] == "RETRY_LARGER_CAP"


def test_a_second_cut_off_falls_back(env):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    post = Recorder(_response("", stop="max_tokens", usage=_USAGE), _response("", stop="max_tokens", usage=_USAGE))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["exit"] == w.EXIT_FALLBACK and out["reason"] == "STOP_REASON:max_tokens" and len(post.bodies) == 2


def test_feedback_demands_reads_the_s1_findings(env):
    _pipeline_state(env["runtime"])
    fb = w.s1_feedback(ROOT, env["runtime"], EP)
    demands = w.feedback_demands(fb)
    assert "SCRIPT_TOO_LONG:146.5s>143.0s" in demands
    assert any(d.startswith("TURN_GAP_TOO_LONG") for d in demands)
    assert not any("SCENES_PATCH" in d for d in demands)
    assert w.feedback_demands("交付：只输出改动\n- 其余三个文件：没改就不输出") == []


def test_an_unchanged_screenplay_is_reasked_once_naming_what_must_change(env):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    outline_only = f"=== FILE: {EP}_OUTLINE.md ===\n" + (FX / "E25_OUTLINE.md").read_text(encoding="utf-8") + \
        "=== END ===\n"
    patch = _scene_patch("白桃把战神令拍在扶手上。")
    post = Recorder(_response(outline_only, usage=_USAGE), _response(patch, usage=_USAGE))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and out["screenplay_delivery"] == "SCENES_PATCH", out
    reask = post.bodies[1]["messages"]
    assert reask[3]["role"] == "assistant" and reask[4]["role"] == "user"
    assert "SCRIPT_TOO_LONG" in reask[4]["content"] and "你必须修改剧本" in reask[4]["content"]
    assert out["unchanged_reask"]["result"] == "CHANGED"
    state = w.load_state(env["runtime"], EP)
    assert w.revisions_used(state) == 1


def test_a_still_unchanged_screenplay_does_not_use_up_a_revision(env):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    outline_only = f"=== FILE: {EP}_OUTLINE.md ===\n" + (FX / "E25_OUTLINE.md").read_text(encoding="utf-8") + \
        "=== END ===\n"
    post = Recorder(_response(outline_only, usage=_USAGE), _response(outline_only, usage=_USAGE))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and out["screenplay_delivery"] == "UNCHANGED"
    assert out["unchanged_reask"]["result"] == "STILL_UNCHANGED" and out["counts_as_round"] is False
    assert w.revisions_used(w.load_state(env["runtime"], EP)) == 0


def test_a_short_dispatch_sizes_the_writer_before_the_episode_brief_exists(env):
    """Mac line L02 2026-12-08: a 45 s duel piece was sized at the previous episode's 110 s because the episode's own
    production brief is written only after the writer runs; the dispatch's target_seconds now wins over it."""
    runtime = env["runtime"]
    (runtime / "briefs" / f"{EP}_DISPATCH.md").write_text("派单：E25 剑战特辑。\n- target_seconds: 45\n", encoding="utf-8")
    assert w.episode_target_seconds(runtime, EP) == 45.0
    user, _ = w.user_prompt(ROOT, runtime, EP, [226, 227])
    assert "target_seconds: 45（成片约 45 秒，不超过 50 秒）" in user
    assert "1 分 50 秒" not in user and "合计 ≤11 镜" in user
    assert w._brief_target(runtime, EP) == 45.0
    # the episode's own brief still wins; without either, the previous brief's next-episode target (EPISODE_90S_V1:
    # the old 110 s default becomes 90 s, an explicit other length stays); nothing at all -> 90
    (runtime / "briefs" / f"{EP}_PRODUCTION_BRIEF.json").write_text(json.dumps({"target_seconds": 60}), encoding="utf-8")
    assert w.episode_target_seconds(runtime, EP) == 60.0
    (runtime / "briefs" / f"{EP}_PRODUCTION_BRIEF.json").unlink()
    (runtime / "briefs" / f"{EP}_DISPATCH.md").write_text("派单：目标 45 秒。\n", encoding="utf-8")
    assert w.episode_target_seconds(runtime, EP) == 90.0  # E24 brief carried the old 110 s default
    (runtime / "briefs" / "E24_PRODUCTION_BRIEF.json").write_text(json.dumps({"target_seconds": 75}), encoding="utf-8")
    assert w.episode_target_seconds(runtime, EP) == 75.0  # an explicit non-default length stays
    (runtime / "qingshan.json").write_text(json.dumps({"project": {"target_seconds": 100}}), encoding="utf-8")
    assert w.episode_target_seconds(runtime, EP) == 100.0  # the series override
    roan = "- target_seconds：**60**（ROAN 按每集 60 秒计费）\n"
    (runtime / "briefs" / f"{EP}_DISPATCH.md").write_text(roan, encoding="utf-8")
    assert w.episode_target_seconds(runtime, EP) == 60.0


def test_the_dispatch_length_line_and_fight_beats_count_half():
    assert w.length_clause(110) == ("- target_seconds: 110（成片约 1 分 50 秒，不超过 1 分 55 秒）；一集 4–5 场；"
                                    "剧本名义时长 ≤125 秒、合计 ≤28 镜、台词 ≤24 句（硬上限；写手附加要求第 2 条的数字"
                                    "就是按本集时长算的）。")
    assert w.length_clause(90).startswith("- target_seconds: 90（成片约 1 分 30 秒，不超过 1 分 35 秒）；一集 3–4 场；"
                                          "剧本名义时长 ≤102.3 秒、合计 ≤23 镜、台词 ≤20 句")
    rep = {"shots": 14, "seconds": 48, "runtime_estimate": {"target_seconds": 45}, "action_share": {"beats": 8}}
    lines = w.density_feedback(rep, 45)
    assert "现在：10 镜" in lines[-1] and "超" not in lines[-1]


# ------------------------------------------------------------------------------------------------ 焚骨宴 E08 cost round
def test_a_headerless_scene_patch_is_taken_as_the_screenplay_not_reasked(env):
    """HEADERLESS_PATCH_V1 (焚骨宴 E08 2026-12-10): the answer opened with SCENES_PATCH and the scenes but no
    ``=== FILE: E08_SCREENPLAY.md ===`` line; the engine read "screenplay unchanged" and paid 11.91 cr to re-ask."""
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    patch = _scene_patch("白桃把战神令拍在扶手上。").replace(f"=== FILE: {EP}_SCREENPLAY.md ===\n", "")
    cast = f"=== FILE: {EP}_CAST_PROPS.yaml ===\n" + (FX / "E25_CAST_PROPS.yaml").read_text(encoding="utf-8")
    post = Recorder(_response(patch.replace("=== END ===\n", "") + cast + "=== END ===\n", usage=_USAGE))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and out["screenplay_delivery"] == "SCENES_PATCH", out
    assert len(post.bodies) == 1 and out["header_salvaged"] is True and "unchanged_reask" not in out
    assert "白桃把战神令拍在扶手上" in (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8")
    files = {}
    assert not w.salvage_headerless_screenplay("我先说明一下思路。\n=== FILE: X ===\na\n=== END ===", files, EP)
    assert files == {}


def test_the_delivery_rule_names_the_screenplay_header_line():
    text = "\n".join(w.delivery_rules("E08"))
    assert "=== FILE: E08_SCREENPLAY.md ===`（这一行不能省）" in text and "改场号" in text


_OLD3 = "# T\n\n## S01 正院廊下 · 日 · 光\n甲：一。\n\n## S02 炭盆处 · 日 · 烟\n乙：二。\n\n## S03 主母房 · 午后 · 暗\n丙：三。\n\n" \
        "## S04 矮墙院 · 申时末 · 斜阳\n丁：四。\n"


def test_a_renumbered_patch_never_keeps_a_stale_scene():
    """RENUMBERED_PATCH_V1 (焚骨宴 E08 round 2): S01 merged into S02, the rest renumbered down by one, still sent as
    SCENES_PATCH -- the splice kept the old S04 and 矮墙院 played twice."""
    patch = "SCENES_PATCH\n## S01 炭盆处 · 日 · 烟\n甲：一二。\n\n## S02 主母房 · 午后 · 暗\n丙：三。\n\n## S03 矮墙院 · 申时末 · 斜阳\n丁：四。\n"
    assert w.renumbered_patch(_OLD3, patch) == "FULL"
    merged, ids, errors = w.splice_screenplay(_OLD3, patch, ep="E08")
    assert errors == [] and merged.startswith("# T") and merged.count("## S0") == 3 and merged.count("矮墙院") == 1
    partial = "SCENES_PATCH\n## S01 炭盆处 · 日 · 烟\n甲：一二。\n"          # shifted but not through the end
    assert w.renumbered_patch(_OLD3, partial) == "RENUMBERED"
    assert w.splice_screenplay(_OLD3, partial, ep="E08")[2] == ["PATCH_SCENES_RENUMBERED"]
    ordinary = "SCENES_PATCH\n## S02 炭盆处 · 日 · 烟\n乙：二二。\n"
    assert w.renumbered_patch(_OLD3, ordinary) is None and w.splice_screenplay(_OLD3, ordinary, ep="E08")[2] == []
    moved = "SCENES_PATCH\n## S03 炭盆处 · 日 · 烟\n丙：三。\n"   # a scene moved into an EARLIER scene's place
    assert w.renumbered_patch(_OLD3, moved) is None


def test_a_full_screenplay_with_fewer_scenes_is_not_a_patch():
    full = "# T\n\n## S01 炭盆处 · 日 · 烟\n甲：一二。\n\n## S02 主母房 · 午后 · 暗\n丙：三。\n"
    assert not w.is_scene_patch(_OLD3, full)
    assert w.is_scene_patch(_OLD3, "## S01 炭盆处 · 日 · 烟\n甲：一二。\n")
    assert w.is_scene_patch(_OLD3, "SCENES_PATCH\n# T\n## S01 x\n")


def test_an_empty_reply_is_asked_again_with_the_short_thinking_reminder(env):
    """EMPTY_REPLY_V1: a turn that ends with thinking only is not paid for twice with the identical request."""
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    post = Recorder(_response("", usage=_USAGE), _response(_scene_patch("白桃把战神令拍在扶手上。"), usage=_USAGE))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and len(post.bodies) == 2, out
    assert post.bodies[1]["max_tokens"] == post.bodies[0]["max_tokens"]
    assert w.REVISE_THINK_SHORT in post.bodies[1]["messages"][-1]["content"]
    assert w.REVISE_THINK_SHORT not in post.bodies[0]["messages"][-1]["content"]
    assert out["max_tokens_recovery"][0]["mode"] == "RETRY_EMPTY_REPLY"


def _length_state(env, *, shots: int, seconds: float, est: float) -> None:
    runtime, scripts = env["runtime"], env["scripts"]
    path = runtime / "runtime" / "pipeline_state" / f"{EP}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    warn = f"RUNTIME_ESTIMATE_SHORT:{est:g}s<104.5s(target 110s)"
    path.write_text(json.dumps({"stages": {"S1": {
        "blockers": ["SCRIPT_INTEGRITY_REVISE:round=1/4", warn + ": deepen the scenes -- more back-and-forth exchanges"],
        "details": {"script_length": {"status": "PASS", "cut_estimate_seconds": est}}}}}), encoding="utf-8")
    (scripts / f"{EP}_SCREENPLAY_COMPILE.json").write_text(json.dumps({
        "shots": shots, "scenes": 4, "seconds": seconds, "runtime_estimate": {
            "target_seconds": 110, "estimated_cut_seconds": est - 4, "warning": warn.replace(f"{est:g}s", f"{est - 4:g}s"),
            "fix": "deepen the scenes you have -- more back-and-forth exchanges"}}), encoding="utf-8")
    lines = ["阿拾：留着，我退。", "沈彻：收起来。", "柳姨娘：府里的规矩我管，你一个洗衣婢，也配拦正院的匣子？"]
    (scripts / f"{EP}_GENERATION_CONTRACT_v1.json").write_text(json.dumps({"dialogue_language": "zh", "shots": [
        {"shot_id": f"{EP}-S01-0{i}", "prompt_spec": {"dialogue": t}} for i, t in enumerate(lines, 1)]},
        ensure_ascii=False), encoding="utf-8")


def test_short_cut_and_full_caps_get_one_coherent_length_instruction(env):
    """LENGTH_RECONCILE_V1 (焚骨宴 E08 2026-12-10): "deepen, more exchanges" (cut 90 s < 104.5 s) and "cut beats"
    (32 > 28 shots, 127 > 125 s) in one request; the writer rewrote everything and brought in new hard fails."""
    _length_state(env, shots=32, seconds=127.0, est=90.0)
    fb = w.s1_feedback(ROOT, env["runtime"], EP)
    assert "时长：统一改法" in fb and "不能加镜" in fb and "补时长靠交锋" in fb and "禁止填充字" in fb
    assert "12–16 字" not in fb  # SHORT_CUT_ADD_TURNS_V1: never "pad short lines" again
    assert "back-and-forth" not in fb and "删整句台词" not in fb
    assert "（改法见下方「时长：统一改法」）" in fb
    assert "「阿拾：留着，我退。」" in fb and "府里的规矩我管" not in fb.split("最短的台词")[1].split("\n")[0]
    assert "S1 按本线出片方式估算成片 90 s" in fb and "还差约 9 秒" in fb  # RUNTIME_BAND_V1: floor 0.90 x 110
    assert any(d.startswith("时长：统一改法") for d in w.feedback_demands(fb))
    assert "改稿边界" in fb and "逐字保留" in fb and f"{EP}_CAST_PROPS.yaml 的 cast" in fb


def test_a_short_cut_with_room_under_the_caps_keeps_the_deepen_fix(env):
    _length_state(env, shots=22, seconds=92.0, est=90.0)
    fb = w.s1_feedback(ROOT, env["runtime"], EP)
    assert "时长：统一改法" not in fb and "back-and-forth" in fb


def test_last_revision_over_the_soft_cap_stays_with_opus_under_the_hard_cap():
    """LAST_REVISE_OVER_SOFT_CAP_V1 (焚骨宴 E08): 92.32 spent + 29.76 worst > 90 sent round 3 to Codex (27.8 cr on a
    fresh full-contract thread); under the hard cap the targeted Opus patch runs instead."""
    assert w.revise_hard_cap(90.0, 92.32, 29.76) == w.DEFAULTS["credit_hard_cap"]
    assert w.revise_hard_cap(90.0, 110.0, 29.76) is None          # past the hard cap: Codex as before
    assert w.DEFAULTS["credit_hard_cap"] > w.DEFAULTS["credit_cap"]


def test_an_over_soft_cap_revision_is_made_and_noted(env, monkeypatch):
    _write(env, Recorder(_response(_files_text())))
    _pipeline_state(env["runtime"])
    state = w.load_state(env["runtime"], EP)
    state["write"]["credits"] = 88.0          # credits_total is the sum of the rows
    w.save_state(env["runtime"], EP, state)
    usage = {"input_tokens": 20000, "cache_read_input_tokens": 49000, "output_tokens": 15000}
    post = Recorder(_response(_scene_patch("白桃把战神令拍在扶手上。"), usage=usage))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None)
    assert out["status"] == "OK" and len(post.bodies) == 1, out
    state = w.load_state(env["runtime"], EP)
    row = state.get("revise") or (state.get("revisions") or [{}])[-1]
    assert row.get("over_soft_cap", {}).get("hard_cap") == w.DEFAULTS["credit_hard_cap"]
    assert "软上限" in (env["runtime"] / "series" / "STATUS.md").read_text(encoding="utf-8")
    monkeypatch.setenv("NALU_WRITER_CREDIT_HARD_CAP", "90")
    state.pop("revise", None)
    state.pop("revisions", None)
    w.save_state(env["runtime"], EP, state)
    capped = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=Recorder(), sleep=lambda s: None)
    assert capped["exit"] == w.EXIT_FALLBACK and capped["reason"].startswith("WRITER_BUDGET"), capped
