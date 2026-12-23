"""A customer's script is directed, not filmed line by line (Everyday finds E01, 2026-12-16): new runtimes get the directed
profile, the writer's brief keeps the customer's words and asks for staging, and what the plan will look like reaches the
writer once."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT / "lines/nalu/runtime/tools", ROOT / "skills/nalu-claude-code/scripts", ROOT / "tools"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import h3_scene_chunk as hc  # noqa: E402
import nalu_pipeline as np  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import roan_job as rj  # noqa: E402
import staging_review as sr  # noqa: E402

# by path: tools/craft_profile.py is a re-export of the same name, and setup_host.sh runs this file itself
_spec = importlib.util.spec_from_file_location("craft_profile_runtime", ROOT / "lines/nalu/runtime/tools/craft_profile.py")
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)

SCRIPT = """# The Extra Place
Cast: two sisters.

### Episode 01 · The extra place
**00–30 | KITCHEN.** Ann sets a plate.
**ANN:** You said you might be late.  
**the lead:** I was early. I walked around the block first.  
**ANN:** I saw you the second time.

### Episode 02 · Room to open it
**ANN:** I found it last spring.
"""


def shot(n, who, line="", others=(), action="", scale="MEDIUM_CLOSE_UP", motion="LOCKED"):
    ids = {"Ann": "CHAR-ANN", "the lead": "CHAR-LEAD"}
    return {"shot_id": f"E01-S01-{n:02d}", "scene_id": "E01-S01", "target_seconds": 4, "prompt_spec": {
        "cast": [{"character": c, "character_id": ids[c], "face_visibility": "FRONT_FACE_VISIBLE"} for c in (who, *others)],
        "dialogue": f"{who}：{line}" if line else "", "action": {"primary_action": action},
        "camera_plan": {"shot_scale": scale, "motion_family": motion},
        "role_semantic_disambiguation": {"dialogue_speaker_id": ids[who] if line else ""}}}


def contract(*shots):
    return {"shots": list(shots), "character_entities": [
        {"character_id": "CHAR-ANN", "canonical_name": "Ann"},
        {"character_id": "CHAR-LEAD", "canonical_name": "the lead", "aliases": ["The lead"]}]}


WORDS = [("Ann", "You said you might be late."), ("the lead", "I was early. I walked around the block first."),
         ("Ann", "I saw you the second time.")]


# ------------------------------------------------------------------------------------------------ where a runtime is set up
def test_a_new_runtime_is_directed_and_an_old_one_is_left_alone():
    """Every setup path (setup_host.sh, roan_job.py, the documented manual copy, the CLI) copies this one file."""
    config = json.loads((ROOT / "configs/pipeline.example.json").read_text(encoding="utf-8"))
    assert cp.resolve(None, None, config) == cp.BILI_V1
    assert config["project"]["writer_format"] == cp.SCREENPLAY_V1
    for path in ("skills/nalu-claude-code/scripts/setup_host.sh", "skills/nalu-claude-code/scripts/roan_job.py",
                 "qingshan_engine/cli.py"):
        assert "pipeline.example.json" in (ROOT / path).read_text(encoding="utf-8"), path
    assert cp.resolve(None, None, {"project": {"title": "a running series"}}) == cp.LEGACY


def test_a_waiting_runtime_is_brought_along_and_a_begun_series_is_not(tmp_path):
    """Eight standby machines had been set up before the template changed; an update never rewrote their config."""
    config = tmp_path / "qingshan.json"
    bare = {"project": {"title": "My Short Drama"}, "deployment": {"mode": "fleet"}}
    config.write_text(json.dumps(bare))
    (tmp_path / "series").mkdir()
    assert cp.ensure_new(tmp_path)["status"] == "OK" and cp.is_bili_v1(tmp_path)
    assert cp.writer_format(tmp_path) == cp.SCREENPLAY_V1
    assert json.loads(config.read_text())["deployment"] == {"mode": "fleet"}
    assert cp.ensure_new(tmp_path)["status"] == "DECLARED"
    config.write_text(json.dumps({"project": {"craft_profile": "LEGACY"}}))
    assert cp.ensure_new(tmp_path)["settings"]["craft_profile"] == "LEGACY"  # only gets the H3 prompt writer
    assert cp.ensure_new(tmp_path) == {"status": "DECLARED", "craft_profile": "LEGACY"}
    config.write_text(json.dumps(bare))
    (tmp_path / "series" / "CURRENT_EPISODE").write_text("E01")
    assert cp.ensure_new(tmp_path)["status"] == "SERIES_STARTED" and json.loads(config.read_text()) == bare
    assert "craft_profile.py --runtime \"$RUNTIME\" ensure-new" in (
        ROOT / "skills/nalu-claude-code/scripts/setup_host.sh").read_text(encoding="utf-8")


def test_episode_headings_with_markdown_marks_split_the_script():
    found = [m.group(1) for line in SCRIPT.splitlines() for m in [re.match(rj.EPISODE_HEADING, line)] if m]
    assert found == ["01", "02"]
    assert re.match(rj.EPISODE_HEADING, "第三集 回家").group(1) == "三"
    assert not re.match(rj.EPISODE_HEADING, "30 episodes, 90 seconds each")


def test_the_order_asks_for_the_words_as_written():
    assert "一字不改" in rj.DISPATCH and "CUSTOMER_SCRIPT.md" in rj.DISPATCH and "意思不变" not in rj.DISPATCH


# ------------------------------------------------------------------------------------------------ what the writer is told
def test_the_customer_brief_never_asks_for_other_words_or_more_lines():
    text = w.system_prompt(ROOT, faithful=True, target=90, language="en")
    assert "一字不改" in text and "都由你导" in text and "`听=`" in text
    for own in ("相同就改写", "加一次交锋", "第三个人闯进来", "要写满", "写成两句", "至少 4 个", "两个无声镜不连着放", "删整句"):
        assert own not in text, own
    assert "OWN" not in text and "ADAPT" not in text and "{" + "moods}" not in text
    assert "相同就改写" in w.system_prompt(ROOT, target=90, language="en")  # our own series keep theirs


@pytest.fixture
def order(tmp_path, monkeypatch):
    rt = tmp_path / "rt"
    work = rt / "sources" / "w"
    (work / "as_delivered").mkdir(parents=True)
    (work / "delivered").mkdir()
    (rt / "series").mkdir()
    (rt / "briefs").mkdir()
    (work / "SOURCE_INDEX.json").write_text(json.dumps({"work": "w", "canonical_reading_script": "as_delivered"}))
    (work / "as_delivered" / "ch0001.md").write_text(SCRIPT, encoding="utf-8")
    (work / "delivered" / "script.txt").write_text(SCRIPT, encoding="utf-8")
    (rt / "series" / "ROAN_JOB.json").write_text(json.dumps({"job_id": "j", "status": "ACTIVE"}))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(rt))
    monkeypatch.setenv("NALU_WRITER_SCRIPTS_DIR", str(tmp_path / "scripts"))
    return rt


def test_episode_two_of_an_unsplit_script_still_reaches_the_writer(order):
    assert w.customer_chapters(order, "E02") == [1]
    user, info = w.user_prompt(ROOT, order, "E02", w.customer_chapters(order, "E02"))
    assert info["chapters"] == [1] and "第 2 集" in user and "I found it last spring." in user and "Cast: two sisters." in user


def test_a_long_script_keeps_its_notes_and_the_episode(order, monkeypatch):
    monkeypatch.setattr(w, "CUSTOMER_SCRIPT_CHARS", 60)
    monkeypatch.setattr(w, "CUSTOMER_FRONT_CHARS", 40)
    (order / "sources/w/as_delivered/ch0001.md").write_text(SCRIPT[SCRIPT.index("### Episode 01"):][:260], encoding="utf-8")
    user, _ = w.user_prompt(ROOT, order, "E01", [1])
    assert "# The Extra Place" in user and "I saw you the second time." in user


# ------------------------------------------------------------------------------------------------ the plan, before it is paid for
def test_people_taking_turns_at_the_lens_is_told_and_a_played_scene_is_not():
    lines = [shot(i + 1, *WORDS[i % 3][:1], WORDS[i % 3][1]) for i in range(6)]
    found = sr.staging(contract(*lines, shot(7, "Ann", action="Ann presses her lips together.", others=("the lead",))))
    assert found["status"] == "FOUND" and len(found["spoken_alone"]) == 6 and len(found["one_person_run"]) == 6
    played = [shot(i + 1, "Ann", "You said you might be late.", others=("the lead",)) for i in range(6)]
    assert sr.staging(contract(*played))["findings"] == []


def test_a_silent_shot_needs_something_to_happen():
    faces = [shot(1, "Ann", action="Ann lifts one brow and tightens her lips."),
             shot(2, "Ann", action="The breath leaves her and her mouth tightens."),
             shot(3, "Ann", action="Ann pulls the kitchen door open with her left hand.")]
    assert sr.staging(contract(*faces))["face_only"] == ["E01-S01-01", "E01-S01-02"]


def test_the_findings_an_episode_one_only_reports_are_passed_on():
    report = {"status": "REPORT_ONLY_FAIL", "failures": ["E01-S01-12:R5_SAME_AXIS_SCALE_RUN"]}
    quiet = contract(shot(1, "Ann", others=("the lead",), action="Ann sets the plate down."))
    assert "E01-S01-12" in sr.staging(quiet, report)["findings"][0]
    assert sr.staging(quiet, {**report, "status": "BLOCK"})["findings"] == []  # already an S1 blocker of its own


def test_the_customers_words_are_compared_one_for_one():
    good = contract(*(shot(i, who, line) for i, (who, line) in enumerate(WORDS, 1)))
    assert sr.customer_lines(good, SCRIPT) == {"status": "PASS", "script_lines": 3, "spoken": 3, "differences": []}
    split = contract(shot(1, *WORDS[0]), shot(2, "the lead", "I was early."),
                     shot(3, "the lead", "I walked around the block first."), shot(4, *WORDS[2]))
    assert sr.customer_lines(split, SCRIPT)["status"] == "PASS"
    changed = contract(shot(1, *WORDS[0]), shot(2, "the lead", "I was early, so I walked around."), shot(3, *WORDS[2]))
    assert len(sr.customer_lines(changed, SCRIPT)["differences"]) == 2
    moved = contract(shot(1, *WORDS[1]), shot(2, *WORDS[0]), shot(3, *WORDS[2]))
    assert sr.customer_lines(moved, SCRIPT)["status"] == "DIFFERENT"
    assert sr.customer_lines(good, "第一集\n安：你说你会迟到。")["status"] == "NOT_COMPARED"


def test_each_finding_reaches_the_writer_once_and_never_after_money_was_spent(order, tmp_path, monkeypatch):
    monkeypatch.setattr(np, "RUNTIME", order)
    monkeypatch.setattr(np, "s1_integrity_fleet_note", lambda *a, **k: None)
    path = tmp_path / "c.json"
    lines = [shot(i + 1, *WORDS[i % 3][:1], WORDS[i % 3][1] + "?" * (i > 2)) for i in range(6)]
    path.write_text(json.dumps({**contract(*lines), "adaptation_plan": {"source_chapters": [1]}}), encoding="utf-8")
    p = SimpleNamespace(contract=path, logs=tmp_path / "logs")
    p.logs.mkdir()
    ctx = SimpleNamespace(episode="E01")
    row, sent = np.s1_staging_feedback(ctx, p, {"a": "1"}, {})
    assert [s.split(":")[1] for s in sent] == ["STAGING_STILL", "CUSTOMER_LINES"], row
    assert all(s.startswith(np.S1_INTEGRITY_PREFIXES) for s in sent)  # the bounded loop: admitted, never a stop
    np.s1_integrity_round(p, {"a": "1"}, sent)
    assert np.s1_staging_feedback(ctx, p, {"a": "2"}, {})[1] == []
    assert np.s1_staging_feedback(ctx, p, {"a": "1"}, {}, in_flight=True)[1] == []


def test_a_customers_actions_fill_the_ordered_time_but_never_past_the_work_they_describe():
    long = "Len lifts the stack of four plates down from the cupboard with both hands and carries it past Jo to the table."
    many = [shot(i, "Ann", action=long, others=("the lead",)) for i in range(1, 6)]
    c = contract(*many, shot(6, *WORDS[1], others=("the lead",)))
    length = lambda s: hc.natural_shot_seconds(s, "en")  # noqa: E731
    row = sr.fit_timing(c, 30, length)
    assert 25 <= row["after_seconds"] <= 30
    once = json.dumps(c)
    assert sr.fit_timing(c, 30, length) == row and json.dumps(c) == once
    assert sr.fit_timing(c, 300, length)["after_seconds"] < 45  # a short script stays short and is reported, not stretched
    assert max(length(s) for s in c["shots"]) <= sr.SILENT_SECONDS_MAX


def test_a_shot_without_the_customer_fields_keeps_its_length():
    assert hc.natural_shot_seconds(shot(1, "Ann", action="Ann sets the plate down."), "en") == hc.SILENT_SHOT_SECONDS


def test_a_customers_quiet_opening_is_not_sent_back(order, monkeypatch):
    monkeypatch.setattr(np, "RUNTIME", order)
    assert np.s1_customer_opening_only({"failures": ["HOOK_SHOT_NOT_SHOCK"]})
    assert not np.s1_customer_opening_only({"failures": ["HOOK_SHOT_NOT_SHOCK", "PROP_SOURCE_MISSING"]})
    assert not np.s1_customer_opening_only({"failures": []})
    (order / "series" / "ROAN_JOB.json").unlink()
    assert not np.s1_customer_opening_only({"failures": ["HOOK_SHOT_NOT_SHOCK"]})


# ------------------------------------------------------------------------------------------------ shots per clip
def test_shots_per_clip_is_a_setting_and_off_by_default(tmp_path):
    shots = [shot(i, "Ann", "You said you might be late.") for i in range(1, 7)]
    assert max(len(part) for part in hc.plan_chain(shots, [4.0] * 6)) == 3
    assert [len(part) for part in hc.plan_chain(shots, [4.0] * 6, max_shots=2)] == [2, 2, 2]
    assert hc.max_shots_per_unit({}) is None
    (tmp_path / "qingshan.json").write_text(json.dumps({"generation": {"h3_max_shots_per_unit": 2}}))
    assert hc.max_shots_per_unit({"NALU_RUNTIME_ROOT": str(tmp_path)}) == 2


def test_a_recompile_after_s4_gets_the_customer_timing_back_until_keyframes_were_bought(tmp_path, monkeypatch):
    # CUSTOMER_TIMING_AFTER_RECOMPILE_V1 (ROAN order E01, 2026-12-23): a translation fix recompiled the contract after
    # S4; the fitted action seconds were gone and S1 skipped the fit as "paid stage ran" (8 units / 85 s -> 6 / 71 s)
    long = "Len lifts the stack of four plates down from the cupboard with both hands and carries it past Jo to the table."
    path = tmp_path / "c.json"
    path.write_text(json.dumps(contract(*[shot(i, "Ann", action=long, others=("the lead",)) for i in range(1, 6)])),
                    encoding="utf-8")
    state = tmp_path / "state.json"
    p = SimpleNamespace(contract=path, logs=tmp_path, state=state)
    ctx = SimpleNamespace(episode="E01")
    monkeypatch.setattr(np, "ctx_craft_profile", lambda c: "BILI_V1")
    monkeypatch.setattr(np, "s1_script_faithful", lambda: True)
    monkeypatch.setattr(np, "s1_unit_model", lambda c, k: "SCENE_CHUNK")
    monkeypatch.setattr(np, "RUNTIME", tmp_path)
    stages = {"S3": {"status": "PASS"}, "S4": {"status": "PASS"}, "S5": {"status": "DRY_PLANNED"}}
    state.write_text(json.dumps({"stages": stages}), encoding="utf-8")
    assert np.s1_pacing_in_flight(p) and not np.s1_shot_paid(p)
    assert np.s1_customer_timing(ctx, p)["status"] == "PASS"
    fitted = json.loads(path.read_text(encoding="utf-8"))
    assert any((s["prompt_spec"].get("action_seconds") or 0) > 0 for s in fitted["shots"])
    stages["S5"] = {"status": "PASS"}  # keyframes were bought on the plan: it is never re-planned
    state.write_text(json.dumps({"stages": stages}), encoding="utf-8")
    assert np.s1_shot_paid(p) and np.s1_customer_timing(ctx, p) is None
