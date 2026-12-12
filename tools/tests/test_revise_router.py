"""REVISE_ROUTER_V1 (owner 2026-12-11, 「可以，接进去引擎吧」; 写手改稿方式AB 焚骨宴 E08-E10).

* routing by finding class on the real E08-E10 S1 / precheck feedback (GPT / OPUS / GPT+OPUS, coupled length+size
  and taste-only GPT parts stay with Opus);
* the dialogue lock on real gpt-6.1-sol answers (an unnamed line rewritten, a #转折 line deleted for size);
* gpt_round on the real E10 round 1 with the recorded GPT answers: splice + free local S1 check + one repair, the
  best version kept (hard 1 -> 0);
* do_revise wiring: off by default, a GPT-only round never calls Opus and bills gpt-6.1-sol, a rejected GPT patch
  falls back to the Opus targeted path (with the shot map), a cold cache uses the small context."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for p in (RT_TOOLS, ROOT / "skills" / "nalu-claude-code" / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import opus_screenplay_writer as w  # noqa: E402
import revise_router as rr  # noqa: E402

sys.path.insert(0, str(ROOT / "tools" / "tests"))
from test_opus_screenplay_writer import EP, Recorder, _files_text, _response, _scene_patch, env  # noqa: E402,F401
from test_opus_screenplay_writer import _pipeline_state  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "revise_router_fgy"


def _fb(name: str) -> str:
    return (FX / "feedback" / name).read_text(encoding="utf-8")


def _route(name: str) -> dict:
    return rr.plan(w.feedback_demands(_fb(name)))


# ------------------------------------------------------------------------------------------------ switch
def test_router_is_off_by_default_and_switchable_per_series(tmp_path, monkeypatch):
    monkeypatch.delenv(rr.ENV, raising=False)
    assert rr.enabled(tmp_path) is False
    (tmp_path / "qingshan.json").write_text(json.dumps({"project": {"revise_router": "on"}}), encoding="utf-8")
    assert rr.enabled(tmp_path) is True
    monkeypatch.setenv(rr.ENV, "off")
    assert rr.enabled(tmp_path) is False                                   # env wins
    (tmp_path / "qingshan.json").write_text(json.dumps({"project": {}}), encoding="utf-8")
    monkeypatch.setenv(rr.ENV, "on")
    assert rr.enabled(tmp_path) is True


# ------------------------------------------------------------------------------------------------ routing
def test_real_rounds_route_by_finding_class():
    # E09 r1: size over the cap only (+ the EN twin row) -> GPT deletes whole shots
    assert _route("E09_revise_feedback.txt")["route"] == "GPT"
    # E08 r2: antagonist groups undeclared + entry state + size (GPT) and report lines (Opus) -> split
    r = _route("E08_revise2_feedback.txt")
    assert r["route"] == "GPT+OPUS"
    assert [rr.finding_code(x) for x in r["opus"]] == ["REPORT_LINES_OVER"]
    # E10 precheck: continuity (GPT) + runtime short / length reconcile (Opus) -> split
    assert _route("E10_precheck_feedback.txt")["route"] == "GPT+OPUS"
    # E10 r1: continuity + reaction / touch / ledger (GPT), turn gap + line too long (Opus) -> split
    assert _route("E10_revise_feedback.txt")["route"] == "GPT+OPUS"
    # E08 r1: runtime short meets size over cap -> one coupled instruction, all Opus
    r = _route("E08_revise_feedback.txt")
    assert r["route"] == "OPUS" and "coupled" in r["why"]
    # E09 r3 / E10 r4: the GPT part is taste only -> Opus in one pass
    assert _route("E09_revise3_feedback.txt")["route"] == "OPUS"
    assert _route("E10_revise4_feedback.txt")["route"] == "OPUS"


def test_finding_codes_unwrap_and_unknown_codes_go_to_opus():
    assert rr.classify_row("SCRIPT_PACING_REVISE:REACTION_BEAT_UNCOVERED:E10-S01-06（fix: …）") == "gpt"
    assert rr.classify_row("SCRIPT_INTEGRITY_REVISE:round=2/4") == "neutral"
    assert rr.classify_row("SCRIPT_STRUCTURE_CONTRACT_FAIL:ANTAGONIST_GROUPS_UNDECLARED") == "gpt"
    assert rr.classify_row("SCRIPT_STRUCTURE_CONTRACT_FAIL:ENDING_NOT_OPEN") == "opus"
    assert rr.classify_row("现在：31 镜 / 名义 124.5 秒。镜数 31 超 3 镜：删节拍") == "gpt"
    assert rr.classify_row("台词门：{\"status\": \"FAIL\"}") == "opus"
    assert rr.classify_row("SOMETHING_NEW:1") == "opus"
    assert rr.plan([])["route"] == "OPUS"


def test_filter_feedback_takes_out_the_other_legs_rows():
    fb = _fb("E10_precheck_feedback.txt")
    r = _route("E10_precheck_feedback.txt")
    gpt_part = rr.filter_feedback(fb, r["opus"], note=rr.MIXED_GPT_NOTE)
    assert "RUNTIME_ESTIMATE_SHORT" not in gpt_part and "写满到 12–16 字" not in gpt_part    # the 时长 block went
    assert "PROP_NAMED_NOT_STAGED" in gpt_part and rr.MIXED_GPT_NOTE in gpt_part
    assert gpt_part.index(rr.MIXED_GPT_NOTE) < gpt_part.index("改稿边界")
    opus_part = rr.filter_feedback(fb, r["gpt"], note=rr.MIXED_OPUS_NOTE)
    assert "PROP_NAMED_NOT_STAGED" not in opus_part and "时长：统一改法" in opus_part


# ------------------------------------------------------------------------------------------------ dialogue lock
def _round(rid: str) -> tuple[dict, str]:
    ep = rid[:3]
    texts = {n.format(ep=ep): (FX / rid / n.format(ep=ep)).read_text(encoding="utf-8") for n in w.FILES}
    return texts, (FX / rid / "revise_feedback.txt").read_text(encoding="utf-8")


def _contract(texts: dict, ep: str) -> dict:
    brief = json.loads((FX / "runtime" / "briefs" / f"{ep}_PRODUCTION_BRIEF.json").read_text(encoding="utf-8"))
    return w.precheck_report(texts, ep, engine=ROOT, runtime=FX / "runtime", brief=brief, target=90)["contract"]


def test_lock_catches_an_unnamed_line_rewritten_by_gpt_on_e10_round_1():
    texts, fb = _round("E10r1")
    after, deliv, errs = rr.apply_answer(w, "E10", texts, (FX / "E10r1" / "gpt_patch.txt").read_text(encoding="utf-8"))
    assert deliv == "SCENES_PATCH" and not errs
    contract = _contract(texts, "E10")
    viol = rr.lock_violations(texts["E10_SCREENPLAY.md"], after["E10_SCREENPLAY.md"], contract, fb, size_cap=False)
    # the recorded answer shortened the LINE_TOO_LONG line and dropped two more lines nobody asked about
    assert sorted(v.split(":")[1] for v in viol) == ["E10-S01-04", "E10-S01-05", "E10-S02-08"]
    assert all(v.startswith("LINE_CHANGED") for v in viol) and any("这账是谁记的" in v for v in viol)
    # the same changes are allowed once the findings name those shots
    assert rr.lock_violations(texts["E10_SCREENPLAY.md"], after["E10_SCREENPLAY.md"], contract,
                              fb + "\n- X:E10-S01-04,E10-S01-05,E10-S02-08", size_cap=False) == []


def test_lock_never_lets_a_key_beat_line_go_even_for_the_size_cap_on_e09_round_1():
    texts, fb = _round("E09r1")
    after, _, errs = rr.apply_answer(w, "E09", texts, (FX / "E09r1" / "gpt_patch.txt").read_text(encoding="utf-8"))
    assert not errs
    viol = rr.lock_violations(texts["E09_SCREENPLAY.md"], after["E09_SCREENPLAY.md"], _contract(texts, "E09"), fb,
                              size_cap=True)
    assert viol and all(v.startswith("KEY_LINE_CHANGED") for v in viol) and "#转折" in viol[0]


def test_lock_lets_whole_unnamed_lines_go_only_for_the_size_cap():
    old = "## S01 院 · 夜 · 灯\n甲（对乙）：第一句话在这里。\n乙（对甲）：第二句话也在这里。 #爽点:X\n"
    cut = "## S01 院 · 夜 · 灯\n乙（对甲）：第二句话也在这里。 #爽点:X\n"
    assert rr.lock_violations(old, cut, None, "", size_cap=True) == []
    assert rr.lock_violations(old, cut, None, "", size_cap=False)
    rewritten = "## S01 院 · 夜 · 灯\n甲（对乙）：第一句话改在这里。\n乙（对甲）：第二句话也在这里。 #爽点:X\n"
    assert rr.lock_violations(old, rewritten, None, "", size_cap=True)       # a rewrite is not a deletion
    untagged = "## S01 院 · 夜 · 灯\n甲（对乙）：第一句话在这里。\n乙（对甲）：第二句话也在这里。\n"
    assert rr.lock_violations(old, untagged, None, "", size_cap=False)[0].startswith("KEY_TAG_DROPPED")


def test_choose_keeps_the_best_and_never_a_worse_script():
    o = {"hard": ["A", "B"], "taste": []}
    assert rr.choose(o, [("patch", {"hard": ["A"], "taste": []}), ("repair", {"hard": [], "taste": []})])[0] == "repair"
    assert rr.choose(o, [("patch", {"hard": ["A"], "taste": []}), ("repair", {"hard": ["A", "C"], "taste": []})])[0] == "patch"
    assert rr.choose(o, [("patch", {"hard": ["A", "C"], "taste": []})])[0] is None          # not reduced
    assert rr.choose(o, [("patch", {"hard": ["A", "B", "C"], "taste": []})])[1].startswith("WORSE")
    assert rr.choose({"hard": [], "taste": ["x"]}, [("patch", {"hard": [], "taste": []})])[0] == "patch"


# ------------------------------------------------------------------------------------------------ gpt_round, real E10 r1
def _chat(text: str, out_tokens: int = 9000) -> tuple[int, bytes]:
    return 200, json.dumps({"id": "x", "choices": [{"message": {"content": text}}],
                            "usage": {"prompt_tokens": 26000, "completion_tokens": out_tokens,
                                      "prompt_tokens_details": {"cached_tokens": 0},
                                      "completion_tokens_details": {"reasoning_tokens": 300}}}).encode()


class ChatRecorder:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.bodies: list[dict] = []

    def __call__(self, url, body, headers, timeout):
        self.bodies.append(json.loads(body))
        item = self.answers.pop(0)
        return item if isinstance(item, tuple) else _chat(item)


@pytest.fixture()
def fgy_runtime(tmp_path, monkeypatch):
    rt = tmp_path / "runtime"
    shutil.copytree(FX / "runtime", rt)
    monkeypatch.setenv("NALU_LLM_SPEND", "off")
    return rt


def test_gpt_round_on_the_real_e10_round_keeps_the_repaired_version(fgy_runtime, tmp_path, monkeypatch):
    texts, fb = _round("E10r1")
    # the recorded answers rewrote the LINE_TOO_LONG line (Opus' part in a routed round): lock off for this replay
    monkeypatch.setattr(rr, "lock_violations", lambda *a, **k: [])
    # the recorded answers predate AUTHORED_ONE_END_V1 (2026-12-12): the round itself already carries the 出/收
    # contradictions that later blocked E10 at S5 -- the new check finds them on this very draft ...
    import screenplay_compile as sc  # noqa: PLC0415
    first = rr.local_check(w, texts, "E10", engine=ROOT, runtime=fgy_runtime)
    assert any("AUTHORED_SELF_CONTRADICTION@" in h for h in first["hard"])
    # ... and the replay keeps the recorded answers' own scope (they were never asked for it)
    monkeypatch.setattr(sc, "reconcile_authored", lambda perf, _out, **_k: (dict(perf), []))
    post = ChatRecorder((FX / "E10r1" / "gpt_patch.txt").read_text(encoding="utf-8"),
                        (FX / "E10r1" / "gpt_repair.txt").read_text(encoding="utf-8"))
    out = rr.gpt_round(w, "E10", engine=ROOT, runtime=fgy_runtime, texts=texts, feedback=fb,
                       system="## Screenplay grammar\nx\n## Compilation\n- **Props.** y\n## S1\n", key="k",
                       spent=60.0, hard_cap=125.0, out_dir=tmp_path, stem="revise", post=post,
                       base_url="https://example.invalid/v1")
    assert out["status"] == "ACCEPTED" and out["choice"] == "repair"
    assert len(out["checks"]["original"]["hard"]) == 1 and out["checks"]["repair"]["hard"] == []
    assert [b["model"] for b in post.bodies] == ["gpt-6.1-sol", "gpt-6.1-sol"]
    assert post.bodies[0]["reasoning_effort"] == "medium"
    user = post.bodies[0]["messages"][1]["content"]
    assert "引擎编译后的镜头表" in user and "E10-S01-06 剧本第34行" in user and "入画人物=" in user
    assert "source:" not in user.split("## 本集登记")[1].split("## 本集大纲")[0]
    assert "引擎复查" in post.bodies[1]["messages"][1]["content"]
    assert out["credits"] == pytest.approx(2 * (26000 * 12 + 9000 * 60) / 1e6, abs=1e-3)
    assert out["files"]["E10_SCREENPLAY.md"] != texts["E10_SCREENPLAY.md"]


def test_gpt_round_falls_back_on_a_lock_violation_after_one_reask(fgy_runtime, tmp_path):
    texts, fb = _round("E10r1")
    patch = (FX / "E10r1" / "gpt_patch.txt").read_text(encoding="utf-8")
    post = ChatRecorder(patch, patch)                    # the re-ask returns the same rewrite
    out = rr.gpt_round(w, "E10", engine=ROOT, runtime=fgy_runtime, texts=texts, feedback=fb, system="", key="k",
                       spent=0.0, hard_cap=125.0, out_dir=tmp_path, stem="revise", post=post,
                       base_url="https://example.invalid/v1")
    assert out["status"] == "FALLBACK" and out["reason"].startswith("DIALOGUE_LOCK:LINE_CHANGED")
    assert len(post.bodies) == 2 and "台词锁校验没过" in post.bodies[1]["messages"][-1]["content"]
    assert out["files"] == texts


def test_gpt_round_falls_back_on_malformed_or_http_errors(fgy_runtime, tmp_path):
    texts, fb = _round("E10r1")
    for answer, code in (("我改好了。", "GPT_MALFORMED"), ((500, b"boom"), "GPT_HTTP")):
        post = ChatRecorder(*([answer] * 3 if isinstance(answer, tuple) else [answer]))
        out = rr.gpt_round(w, "E10", engine=ROOT, runtime=fgy_runtime, texts=texts, feedback=fb, system="", key="k",
                           spent=0.0, hard_cap=125.0, out_dir=tmp_path, stem="revise", post=post,
                           base_url="https://example.invalid/v1")
        assert out["status"] == "FALLBACK" and out["reason"].startswith(code), out["reason"]


def test_gpt_round_respects_the_hard_cap(fgy_runtime, tmp_path):
    texts, fb = _round("E10r1")
    post = ChatRecorder()
    out = rr.gpt_round(w, "E10", engine=ROOT, runtime=fgy_runtime, texts=texts, feedback=fb, system="", key="k",
                       spent=124.0, hard_cap=125.0, out_dir=tmp_path, stem="revise", post=post,
                       base_url="https://example.invalid/v1")
    assert out["status"] == "FALLBACK" and out["reason"].startswith("WRITER_BUDGET") and not post.bodies


# ------------------------------------------------------------------------------------------------ do_revise wiring
def _router_round(env, monkeypatch, *, s1_codes):
    w.do_write(EP, [226, 227], engine=ROOT, runtime=env["runtime"], post=Recorder(_response(_files_text())),
               sleep=lambda s: None)
    path = env["runtime"] / "runtime" / "pipeline_state" / f"{EP}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"stages": {"S1": {"blockers": ["SCRIPT_INTEGRITY_REVISE:round=1/4", *s1_codes]}}}),
                    encoding="utf-8")
    ledger = env["runtime"] / "runtime" / "pipeline_logs" / EP / "S1_INTEGRITY_ROUNDS.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({"schema": "nalu.s1_integrity_rounds.v1", "max_rounds": 4,
                                  "rounds": [{"layers_sha256": "a", "codes": s1_codes}]}), encoding="utf-8")
    monkeypatch.setenv(rr.ENV, "on")
    return ledger


def test_router_off_leaves_the_opus_round_as_it_was(env, monkeypatch):
    monkeypatch.delenv(rr.ENV, raising=False)
    w.do_write(EP, [226, 227], engine=ROOT, runtime=env["runtime"], post=Recorder(_response(_files_text())),
               sleep=lambda s: None)
    _pipeline_state(env["runtime"])
    post = Recorder(_response(_scene_patch("白桃把战神令拍在扶手上。")))
    gpt = ChatRecorder()
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None, gpt_post=gpt)
    assert out["status"] == "OK" and len(post.bodies) == 1 and not gpt.bodies and "route" not in out
    assert "镜头表" not in post.bodies[0]["messages"][2]["content"]


def test_a_gpt_only_round_never_calls_opus_and_bills_gpt(env, monkeypatch):
    ledger = _router_round(env, monkeypatch, s1_codes=["SCRIPT_CRAFT_REVISE:CONTINUITY:PROP_NAMED_NOT_STAGED"])
    checks = iter([{"hard": ["SCRIPT_CRAFT_REVISE:CONTINUITY:PROP_NAMED_NOT_STAGED"], "taste": [], "shots": 8,
                    "seconds": 30, "contract": None, "warnings": []},
                   {"hard": [], "taste": [], "shots": 8, "seconds": 30, "contract": None, "warnings": []}])
    monkeypatch.setattr(rr, "local_check", lambda *a, **k: next(checks))
    monkeypatch.setenv("NALU_LLM_SPEND", "on")
    post = Recorder()
    gpt = ChatRecorder(_scene_patch("白桃把战神令拍在扶手上。"))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None, gpt_post=gpt)
    assert out["status"] == "OK" and not post.bodies and len(gpt.bodies) == 1
    assert out["route"]["route"] == "GPT" and out["screenplay_delivery"] == "GPT_PATCH"
    assert out["credits"] == pytest.approx((26000 * 12 + 9000 * 60) / 1e6, abs=1e-3)
    assert "白桃把战神令拍在扶手上" in (env["scripts"] / f"{EP}_SCREENPLAY.md").read_text(encoding="utf-8")
    assert (env["scripts"] / f"{EP}_SCREENPLAY.md.pre_opus_revise").exists()
    state = w.load_state(env["runtime"], EP)
    assert w.revisions_used(state) == 1                       # a GPT round is a normal writer round
    assert state["revise"]["cache_untouched"] is True
    spend = (env["runtime"] / "runtime" / "budget").rglob(f"{EP}.jsonl")
    rows = [json.loads(x) for f in spend for x in f.read_text().splitlines() if x.strip()]
    assert any(r["model"] == "gpt-6.1-sol" and r["category"] == "llm_writer" for r in rows)
    routes = json.loads(ledger.read_text())["rounds"][-1]["writer_routes"]
    assert routes[-1]["route"] == "GPT" and routes[-1]["gpt"] == "ACCEPTED"
    status = (env["runtime"] / "series" / "STATUS.md").read_text(encoding="utf-8")
    assert "写手改稿分流 GPT" in status


def test_a_rejected_gpt_patch_falls_back_to_the_opus_targeted_patch_with_the_shot_map(env, monkeypatch):
    _router_round(env, monkeypatch, s1_codes=["SCRIPT_CRAFT_REVISE:CONTINUITY:PROP_NAMED_NOT_STAGED"])
    post = Recorder(_response(_scene_patch("白桃把战神令拍在扶手上。"),
                              usage={"input_tokens": 20000, "cache_read_input_tokens": 49000, "output_tokens": 15000}))
    gpt = ChatRecorder("没有文件。")
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None, gpt_post=gpt)
    assert out["status"] == "OK" and len(post.bodies) == 1 and len(gpt.bodies) == 1
    assert out["gpt"]["status"] == "FALLBACK"
    msg = post.bodies[0]["messages"][2]["content"]
    assert "镜头表" in msg and "PROP_NAMED_NOT_STAGED" in msg
    gpt_cr = (26000 * 12 + 9000 * 60) / 1e6
    assert out["credits"] == pytest.approx(gpt_cr + (20000 * 100 + 49000 * 10 + 15000 * 500) / 1e6, abs=0.01)


def test_a_cold_cache_uses_the_small_context(env, monkeypatch):
    _router_round(env, monkeypatch, s1_codes=["REPORT_LINES_OVER:52%"])
    state = w.load_state(env["runtime"], EP)
    state["write"]["finished_at"] = "2026-01-01T00:00:00Z"
    w.save_state(env["runtime"], EP, state)
    post = Recorder(_response(_scene_patch("白桃把战神令拍在扶手上。")))
    out = w.do_revise(EP, engine=ROOT, runtime=env["runtime"], post=post, sleep=lambda s: None, gpt_post=ChatRecorder())
    assert out["status"] == "OK" and out["route"]["route"] == "OPUS" and out["small_context"] is True
    body = post.bodies[0]
    req = json.loads((env["runtime"] / "claude_code" / EP / "opus_writer" / "request.json").read_text())
    assert len(body["messages"]) == 1 and req["user"] not in body["messages"][0]["content"]
    assert body["system"][0]["text"] == rr.OPUS_SMALL_SYSTEM and "## 当前剧本" in body["messages"][0]["content"]
    assert rr.cache_cold(w.load_state(env["runtime"], EP), "1h") is True   # the small-context round did not warm it


def test_cache_cold_reads_the_last_opus_call():
    state = {"write": {"status": "OK", "finished_at": "2026-12-11T10:00:00Z"},
             "revisions": [{"status": "OK", "finished_at": "2026-12-11T11:00:00Z", "cache_untouched": True}]}
    t = rr._ts("2026-12-11T10:30:00Z")
    assert rr.cache_cold(state, "1h", now=t) is False
    assert rr.cache_cold(state, "1h", now=t + 3600) is True
    assert rr.cache_cold({}, "1h") is False
