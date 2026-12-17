"""A new series starts with model-written H3 prompts (generation.h3_prompt_writer "auto"), fight clips excepted; one that
is running keeps what it has.  No network and no key."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "skills" / "nalu-claude-code" / "scripts", ROOT / "tools",
           ROOT, Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import roan_job as rj  # noqa: E402
import test_h3_six_section as base  # noqa: E402
import test_long_take_fight as fights  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402
from tools import h3_six_section as six  # noqa: E402

# by path: tools/craft_profile.py is a re-export of the same name without ensure_new
_spec = importlib.util.spec_from_file_location("craft_profile_runtime", ROOT / "lines/nalu/runtime/tools/craft_profile.py")
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)


def written_by(config: dict, tmp_path: Path) -> tuple[str, str]:
    path = tmp_path / "read.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return six._setting({"QINGSHAN_CONFIG": str(path)}), six.writer({"QINGSHAN_CONFIG": str(path)})


# ------------------------------------------------------------------------------------------------ every path that creates one
def test_every_place_that_writes_a_new_config_sets_it():
    found = []
    for folder in ("configs", "lines", "qingshan_engine", "skills", "tools"):
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix not in {".py", ".sh", ".json"} or "tests" in path.parts or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if '"schema": "qingshan.pipeline.config.v1"' in text:
                found.append(path.relative_to(ROOT).as_posix())
                assert '"h3_prompt_writer": "auto"' in text, found[-1]
                assert '"craft_profile": "BILI_V1"' in text, found[-1]  # else the series has no director (2026-12-17)
    assert len(found) >= 3, found  # the template every other path copies, and the two StoryClaw setups


def test_a_roan_order_starts_with_it(tmp_path, monkeypatch):
    runtime = tmp_path / "rt"
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    rj.fresh_runtime(ROOT, runtime, None, {"job_id": "j", "title": "T", "language": "en", "budget_cap_credits": 450},
                     {**os.environ, "NALU_ENGINE_ROOT": str(ROOT)})
    config = json.loads((runtime / "qingshan.json").read_text(encoding="utf-8"))
    assert config["generation"]["video_model"] == "MiniMax-H3"
    assert written_by(config, tmp_path) == (six.AUTO, six.SOL)


def test_a_waiting_machine_gets_it_and_a_running_series_or_a_choice_does_not_change(tmp_path):
    path = tmp_path / "qingshan.json"
    waiting = {"project": {"craft_profile": "BILI_V1", "writer_format": "SCREENPLAY_V1"},
               "generation": {"video_model": "MiniMax-H3"}}
    path.write_text(json.dumps(waiting))
    cp.ensure_new(tmp_path)
    got = json.loads(path.read_text())
    assert got["generation"] == {"video_model": "MiniMax-H3", "h3_prompt_writer": "auto"}
    assert got["project"] == waiting["project"]
    for choice in ("off", "gpt-6.1-sol"):
        mine = {**waiting, "generation": {"h3_prompt_writer": choice}}
        path.write_text(json.dumps(mine))
        assert cp.ensure_new(tmp_path)["status"] == "DECLARED" and json.loads(path.read_text()) == mine
    (tmp_path / "briefs").mkdir()
    (tmp_path / "briefs" / "E01_DISPATCH.md").write_text("x")
    for running in (waiting, {"project": {}, "generation": {}}):
        path.write_text(json.dumps(running))
        cp.ensure_new(tmp_path)
        assert json.loads(path.read_text()) == running
        assert written_by(running, tmp_path) == ("", "")


# ------------------------------------------------------------------------------------------------ fights
@pytest.fixture
def line(tmp_path, monkeypatch):
    for key, value in {six.ENV: "auto", "NALU_RUNTIME_ROOT": str(tmp_path / "rt"), "QINGSHAN_CONFIG": "",
                       "NALU_WORK_ROOT": str(tmp_path / "work"), "NALU_LLM_SPEND": "off"}.items():
        monkeypatch.setenv(key, value)
    return tmp_path


def plans(tag: str, value: str, monkeypatch) -> list[dict]:
    monkeypatch.setenv(six.ENV, value)
    return fights.rows(tag)


@pytest.mark.parametrize("tag", ["L02_E04", "L02_E06", "L01_E02", "L03_E03"])
def test_fight_clips_are_planned_as_without_the_writer(tag, line, monkeypatch):
    def moves(rows):
        return [(r["shot_ids"], r["seconds"], r["request_seconds"], r.get(hc.LONG_TAKE_FIELD)) for r in rows
                if r.get(hc.EXCHANGE_FIELD)]
    auto = plans(tag, "auto", monkeypatch)
    assert hc.six_section_fight_seconds(fights.shots_of(tag)) == {}
    off = plans(tag, "off", monkeypatch)
    assert moves(auto) == moves(off) != []
    # turned into an explicit choice in the middle of the episode: the plan stays
    assert moves(plans(tag, six.SOL, monkeypatch)) == moves(off)


def task(**extra) -> dict:
    return {"episode": "E10", "task_key": "E10-VU-001", "reference_images": [], "ordered_prompt_specs": [
        {"cast": [], "action": {"primary_action": extra.pop("action", "她端起茶杯")}}], **extra}


def asked(unit: dict) -> bool:
    calls = []

    def model(*_a, **_k):
        calls.append(1)
        raise RuntimeError("HTTP_503")
    assert six.prepare(unit, base.COMPILED, llm=model) is None  # a writer that fails: the compiled prompt goes
    return bool(calls)


def test_a_fight_clip_keeps_the_compiled_prompt_and_the_others_are_written(line, monkeypatch):
    assert asked(task())
    assert not asked(task(task_key="E10-VU-002", scene_chunk={"movement_exchange": True}))
    assert not asked(task(task_key="E10-VU-003", action="他拔剑劈向黑衣人"))  # a LINE_UNIT episode carries no mark
    assert asked(task(task_key="E10-VU-004", scene_chunk={"chunk_index": 1}, action="他拔剑劈向黑衣人"))
    monkeypatch.setenv(six.ENV, six.SOL)  # an explicit choice wins
    assert asked(task(task_key="E10-VU-002", scene_chunk={"movement_exchange": True}))


def test_an_episode_under_way_stays_as_it_was_to_its_end(line):
    plan = line / "work" / "E10" / "preproduction" / "E10_VIDEO_UNIT_GROUPING_PLAN_V1.json"
    plan.parent.mkdir(parents=True)
    plan.write_text("{}")
    assert not asked(task())
    assert six.episode_writer("E10") == "" and six.episode_writer("E11") == six.SOL
