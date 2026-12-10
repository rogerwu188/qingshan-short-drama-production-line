"""Per-episode LLM spend: Codex threads + Gemini review calls next to the media ledger (owner 2026-12-02).

The fleet's ``credits_episode`` was production media only (H3 / image / TTS / BGM); about half of the shared HopsAPI
key's daily charge (Codex gpt-6.1-sol + Gemini reviews) was invisible per episode.
"""
from __future__ import annotations

import json
import pytest
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
for p in (RT_TOOLS, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import llm_spend  # noqa: E402


def _log(path: Path, thread: str, *usages: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "thread.started", "thread_id": thread}, {"type": "item.completed", "item": {}}]
    rows += [{"type": "turn.completed", "usage": u} for u in usages]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")


def _u(inp: int, cached: int, out: int) -> dict:
    return {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out, "reasoning_output_tokens": 1}


def test_codex_price_matches_the_usage_api_day():
    # last 24 h on the production key (2026-12-02): 211.56M input, 191.01M cached, 0.367M output -> 383.25 credits
    got = llm_spend.codex_credits(_u(211_558_625, 191_006_910, 367_049))
    assert abs(got - 383.25) / 383.25 < 0.02, got


def test_resumed_thread_counts_once_at_its_cumulative_total(tmp_path):
    ep = tmp_path / "claude_code" / "E07"
    # one main thread resumed three times: each log reports the THREAD total so far (E02 2026-10-14 shape)
    _log(ep / "run_20261201T000000Z.jsonl", "t-main", _u(10_000_000, 9_000_000, 20_000))
    _log(ep / "run_20261201T010000Z.jsonl", "t-main", _u(12_000_000, 11_000_000, 25_000))
    _log(ep / "run_20261201T020000Z.jsonl", "t-main")  # killed before turn.completed
    _log(ep / "script_reviewer" / "review_1.jsonl", "t-sr", _u(1_000_000, 800_000, 5_000))
    _log(ep / "final_reviewer" / "review_1.jsonl", "t-fr", _u(2_000_000, 1_500_000, 8_000))
    out = llm_spend.codex_spend("E07", tmp_path, home=tmp_path / "nohome")
    assert out["threads"] == 3
    assert out["tokens"]["input_tokens"] == 15_000_000
    expect = sum(llm_spend.codex_credits(u) for u in (_u(12_000_000, 11_000_000, 25_000),
                                                       _u(1_000_000, 800_000, 5_000), _u(2_000_000, 1_500_000, 8_000)))
    assert abs(out["credits"] - expect) < 0.01
    assert set(out["by_role"]) == {"main", "script_reviewer", "final_reviewer"}


def test_rollout_covers_a_run_killed_before_turn_completed(tmp_path):
    ep = tmp_path / "claude_code" / "E07"
    _log(ep / "run_a.jsonl", "abc-123", _u(10_000_000, 9_000_000, 20_000))
    home = tmp_path / "codex_home"
    roll = home / "sessions" / "2026" / "12" / "01" / "rollout-2026-12-01T00-00-00-abc-123.jsonl"
    roll.parent.mkdir(parents=True)
    roll.write_text(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": _u(14_000_000, 13_000_000, 30_000), "last_token_usage": _u(200_000, 0, 1)}}}) + "\n",
        encoding="utf-8")
    out = llm_spend.codex_spend("E07", tmp_path, home=home)
    assert out["tokens"]["input_tokens"] == 14_000_000


def test_gemini_calls_are_recorded_at_call_time_and_summed(tmp_path, monkeypatch):
    import gemini_video_review as gvr

    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(tmp_path))
    monkeypatch.delenv("NALU_LLM_SPEND", raising=False)
    monkeypatch.setattr(llm_spend, "_context", {})
    usage = {"promptTokenCount": 100_000, "candidatesTokenCount": 2_000, "thoughtsTokenCount": 3_000}
    monkeypatch.setenv("NALU_SPEND_EPISODE", "E07")
    gvr._account("https://hopsapi.com/v1/models/gemini-3.1-pro-preview:generateContent", 200,
                 json.dumps({"usageMetadata": usage}).encode())
    gvr._account("https://hopsapi.com/v1/models/gemini-3.1-pro-preview:generateContent", 429, b"{}")  # not billed
    llm_spend.set_episode("E08", "storyboard_review.v1")  # an explicit episode wins over the env
    gvr._account("https://hopsapi.com/v1/models/gemini-3.8-flash:generateContent", 200,
                 json.dumps({"usageMetadata": usage}).encode())
    e07 = llm_spend.review_spend("E07", tmp_path)
    assert e07["calls"] == 1
    assert abs(e07["credits"] - gvr.actual_credits("gemini-3.1-pro-preview", usage)) < 1e-3
    e08 = llm_spend.review_spend("E08", tmp_path)
    assert e08["by_tool"] == {"storyboard_review.v1": e08["credits"]} and e08["by_model"].get("gemini-3.8-flash")


def test_nothing_is_written_without_a_runtime_root_or_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_spend, "_context", {})
    assert not llm_spend.record_call(model="m", credits=1.0, episode="E01", environ={})
    env = {"NALU_RUNTIME_ROOT": str(tmp_path), "NALU_LLM_SPEND": "off"}
    assert not llm_spend.record_call(model="m", credits=1.0, episode="E01", environ=env)
    assert llm_spend.record_call(model="m", credits=1.0, episode="E01", environ={"NALU_RUNTIME_ROOT": str(tmp_path)})
    assert llm_spend.review_spend("E01", tmp_path)["credits"] == 1.0


def test_ledger_reports_llm_next_to_media_without_touching_the_cap(tmp_path, monkeypatch):
    import nalu_budget_ledger as nbl

    monkeypatch.setattr(nbl.llm_spend_report.__globals__["_np"], "RUNTIME_ROOT", tmp_path)
    _log(tmp_path / "claude_code" / "E07" / "run_a.jsonl", "t1", _u(10_000_000, 9_000_000, 20_000))
    llm_spend.record_call(model="gemini-3.1-pro-preview", credits=12.5, episode="E07",
                          environ={"NALU_RUNTIME_ROOT": str(tmp_path)})
    got = nbl.llm_spend_report("E07")
    assert got["llm_review_credits"] == 12.5
    assert got["llm_codex_credits"] == round(llm_spend.codex_credits(_u(10_000_000, 9_000_000, 20_000)), 2)
    assert got["llm_credits"] == round(got["llm_codex_credits"] + 12.5, 2)


def test_fleet_status_reports_all_in_total_and_keeps_credits_episode(tmp_path):
    import fleet_sync

    engine, runtime = tmp_path / "engine", tmp_path / "runtime"
    tools = engine / "lines" / "nalu" / "runtime" / "tools"
    tools.mkdir(parents=True)
    shutil.copy(RT_TOOLS / "llm_spend.py", tools / "llm_spend.py")
    _log(runtime / "claude_code" / "E07" / "run_a.jsonl", "t1", _u(10_000_000, 9_000_000, 20_000))
    llm_spend.record_call(model="gemini-3.1-pro-preview", credits=10.0, episode="E07",
                          environ={"NALU_RUNTIME_ROOT": str(runtime)})
    ledger = {"entries": [{"episode": "E06", "recorded_total_credits": 300.0, "all_in_total_credits": 420.0},
                          {"episode": "E07", "recorded_total_credits": 500.0}]}
    cp = SimpleNamespace(roots=lambda: (engine, runtime), current_episode=lambda: "E07",
                         status=lambda ep: {"codex": {}, "pipeline": {}, "status": "IDLE"},
                         read_json=lambda path: ledger if path.name == "ledger.json" else {})
    status, _b, _t = fleet_sync.build_status(cp, {"action": "IDLE"})
    codex = round(llm_spend.codex_credits(_u(10_000_000, 9_000_000, 20_000)), 2)
    assert status["credits_episode"] == 500.0                       # unchanged: production media
    assert status["credits_total"] == 800.0
    llm = status["credits_episode_llm"]
    assert {k: llm[k] for k in ("llm_codex_credits", "llm_review_credits", "llm_writer_credits")} == \
        {"llm_codex_credits": codex, "llm_review_credits": 10.0, "llm_writer_credits": 0.0}
    assert llm["codex_tokens"]["cached_input_tokens"] == 9_000_000
    assert status["credits_episode_total"] == round(500.0 + codex + 10.0, 2)
    assert status["credits_total_all_in"] == round(420.0 + 500.0 + codex + 10.0, 2)


def test_fleet_status_without_the_tool_falls_back_to_the_ledger(tmp_path):
    import fleet_sync

    engine, runtime = tmp_path / "engine", tmp_path / "runtime"
    engine.mkdir()
    runtime.mkdir()
    ledger = {"entries": [{"episode": "E07", "recorded_total_credits": 500.0}]}
    cp = SimpleNamespace(roots=lambda: (engine, runtime), current_episode=lambda: "E07",
                         status=lambda ep: {"codex": {}, "pipeline": {}, "status": "IDLE"},
                         read_json=lambda path: ledger if path.name == "ledger.json" else {})
    status, _b, _t = fleet_sync.build_status(cp, {"action": "IDLE"})
    assert status["credits_episode"] == 500.0
    assert status["credits_episode_total"] == 500.0
    assert status["credits_episode_llm"] is None


# ---------------------------------------------------------------- real HopsAPI charges (2026-12-10)
def _roll(path: Path, model: str, requests: list[dict]) -> None:
    """A Codex rollout: one turn_context, then a token_count per request (each repeated once, as Codex does)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "turn_context", "payload": {"model": model}}]
    total = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    for r in requests:
        total = {k: total[k] + r[k] for k in total}
        ev = {"timestamp": "2026-12-07T15:00:00Z", "type": "event_msg",
              "payload": {"type": "token_count", "info": {"total_token_usage": dict(total), "last_token_usage": r}}}
        rows += [ev, ev]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_sol_price_is_the_per_call_charge_of_the_usage_api():
    # 焚骨宴 E08 on 10.1.101.11: 735 Codex requests matched one by one against GET /v1/account/usage
    assert llm_spend.codex_credits(_u(63_824_548, 56_279_540, 234_575)) == pytest.approx(138.38, abs=0.01)
    # single records: 6.1-sol 0 cached, 6.2-sol identical price; luna from the A/B
    assert llm_spend.codex_credits(_u(142_465, 0, 14_820), "gpt-6.2-sol") == pytest.approx(2.59878, abs=1e-4)
    assert llm_spend.codex_credits(_u(1_000_000, 0, 1_000_000), "gpt-6-luna") == pytest.approx(3.6)
    assert set(llm_spend.CODEX_PRICES) >= {"gpt-6.1-sol", "gpt-6.2-sol", "gpt-6-luna", "gpt-6.1-terra"}


def test_a_request_over_272k_input_is_charged_the_long_context_tier():
    # E07 main thread 2026-12-07T14:54:20Z: 272 397 in / 250 605 cached / 209 out was charged 0.842544
    long_req = _u(272_397, 250_605, 209)
    assert llm_spend.requests_credits([long_req]) == pytest.approx(0.842544, abs=1e-4)
    # 270 949 in stays on the base tier
    short = _u(270_949, 250_000, 100)
    assert llm_spend.requests_credits([short]) == llm_spend.codex_credits(short)


def test_codex_spend_adds_the_long_context_extra_from_the_rollout(tmp_path):
    ep = tmp_path / "claude_code" / "E07"
    reqs = [_u(100_000, 90_000, 500), _u(272_397, 250_605, 209), _u(277_477, 159_616, 179)]
    total = {k: sum(r[k] for r in reqs) for k in ("input_tokens", "cached_input_tokens", "output_tokens")}
    _log(ep / "run_a.jsonl", "abc-123", total)
    home = tmp_path / "codex_home"
    roll = home / "sessions" / "2026" / "12" / "07" / "rollout-2026-12-07T14-00-00-abc-123.jsonl"
    _roll(roll, "gpt-6.1-sol", reqs)
    out = llm_spend.codex_spend("E07", tmp_path, home=home)
    # charged: 0.842544 + 3.036313 for the two long ones; the short one at base
    assert out["credits"] == pytest.approx(llm_spend.codex_credits(reqs[0]) + 0.842544 + 3.036313, abs=1e-3)
    assert out["long_context_requests"] == 2
    # incremental: the cache remembers the offset, a rebuild does not double count, appended requests are added
    again = llm_spend.codex_spend("E07", tmp_path, home=home)
    assert again["credits"] == pytest.approx(out["credits"], abs=1e-6)
    more = reqs + [_u(280_000, 270_000, 100)]
    with roll.open("a", encoding="utf-8") as fh:
        t = {k: sum(r[k] for r in more) for k in ("input_tokens", "cached_input_tokens", "output_tokens")}
        fh.write(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": t, "last_token_usage": more[-1]}}}) + "\n")
    third = llm_spend.codex_spend("E07", tmp_path, home=home)
    assert third["long_context_requests"] == 3
    assert third["credits"] == pytest.approx(out["credits"] + llm_spend.requests_credits([more[-1]]), abs=1e-3)


def test_thread_model_comes_from_the_rollout(tmp_path):
    ep = tmp_path / "claude_code" / "E07"
    u = _u(1_000_000, 900_000, 10_000)
    _log(ep / "review_subthreads" / "r.jsonl", "lun-1", u)
    _roll(tmp_path / "h" / "sessions" / "2026" / "12" / "07" / "rollout-x-lun-1.jsonl", "gpt-6-luna", [u])
    out = llm_spend.codex_spend("E07", tmp_path, home=tmp_path / "h")
    assert out["credits"] == pytest.approx(llm_spend.codex_credits(u, "gpt-6-luna"))
