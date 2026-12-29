"""Stage freshness (owner 2026-12-04): completed stages that ran on older engine rules are found per stage;
free S2 is re-run by the pipeline, paid stages are only reported (fleet stale_stages + one STATUS.md line)."""

from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "tools", ROOT / "lines/nalu/runtime/tools", ROOT / "skills/nalu-claude-code/scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import stage_freshness as sf  # noqa: E402

PIPE_V1 = "\n".join([
    "import os", "# " + "-" * 70, "# small helpers", "# " + "-" * 70, "def helper(): return 1",
    "# " + "-" * 70, "# S1 — script ready", "# " + "-" * 70, "def stage_s1(): return 1",
    "# " + "-" * 70, "# S2 — preproduction (free)", "# " + "-" * 70, "def stage_s2(): return 2",
    "# " + "-" * 70, "# S3 — identity cards (paid)", "# " + "-" * 70, "def stage_s3(): return 3",
    "# " + "-" * 70, "# S8 — checkpoint", "# " + "-" * 70, "def stage_s8(): return 8",
    "# " + "-" * 70, "# stage dispatch table", "# " + "-" * 70, "STAGE_FUNCS = {}", ""])
PROD_V1 = "# prod\n## 1. ops\nops text\n## 2.0 编剧\nwriter rule A\n## 2. layers\nlayers\n"


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, **(env or {})}).stdout.strip()


class TableTest(unittest.TestCase):
    def test_every_dependency_exists_in_the_engine(self):
        tracked = git(ROOT, "ls-files").splitlines()
        for sid, deps in sf.STAGE_DEPENDENCIES.items():
            for dep in deps:
                pattern = dep["path"] if isinstance(dep, dict) else dep
                self.assertTrue(any(fnmatch.fnmatchcase(p, pattern) for p in tracked), f"{sid}: {pattern}")

    def test_s2_covers_the_runtime_modules_the_chunk_planner_loads(self):
        # .23 E01 (2026-12-29): an action_beats change regrouped the chunks but S2 was not stale, so S5 drew start
        # frames for the old grouping and S6 bound keyframes that were never drawn
        import re
        src = (ROOT / "tools" / "h3_scene_chunk.py").read_text(encoding="utf-8")
        loaded = set(re.findall(r'_runtime_module\("([a-z_]+)"\)', src))
        self.assertIn("action_beats", loaded)
        s2 = {d for d in sf.STAGE_DEPENDENCIES["S2"] if isinstance(d, str)}
        for name in sorted(loaded):
            self.assertIn(sf.RT + name + ".py", s2, name)

    def test_every_stage_has_a_row_and_a_kind(self):
        self.assertEqual(set(sf.STAGE_DEPENDENCIES), set(sf.STAGES))
        self.assertEqual(set(sf.PAID) & set(sf.AUTO_REFRESH), set())
        self.assertEqual(set(sf.PIPELINE_SECTIONS.values()) - set(sf.STAGES), set())

    def test_pipeline_sections(self):
        sections = sf.pipeline_sections(PIPE_V1)
        lines = PIPE_V1.splitlines()
        self.assertIsNone(sections[lines.index("def helper(): return 1")])
        self.assertEqual(sections[lines.index("def stage_s2(): return 2")], "S2")
        self.assertEqual(sections[lines.index("def stage_s8(): return 8")], "S8")
        self.assertIsNone(sections[lines.index("STAGE_FUNCS = {}")])

    def test_writer_section_extract(self):
        parts = (("section", "## 2.0", "## 2. "),)
        self.assertEqual(sf._extract(PROD_V1, parts), sf._extract(PROD_V1.replace("ops text", "ops 2"), parts))
        self.assertNotEqual(sf._extract(PROD_V1, parts), sf._extract(PROD_V1.replace("rule A", "rule B"), parts))


class Fixture:
    """An engine git checkout moved from commit A to commit B (reflog), and an episode whose stages ran on A."""

    def __init__(self, tmp: Path) -> None:
        self.engine, self.runtime = tmp / "engine", tmp / "runtime"
        e = self.engine
        for rel, text in {sf.PIPELINE: PIPE_V1, "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md": PROD_V1,
                          "lines/nalu/runtime/tools/screenplay_compile.py": "v1\n",
                          "lines/nalu/runtime/tools/bootstrap_identity_cards.py": "v1\n",
                          "lines/nalu/runtime/tools/build_voice_cast.py": "v1\n",
                          "lines/nalu/runtime/tools/opus_screenplay_writer.py": "v1\n"}.items():
            (e / rel).parent.mkdir(parents=True, exist_ok=True)
            (e / rel).write_text(text, encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(e)], check=True)
        git(e, "config", "user.email", "t@t")
        git(e, "config", "user.name", "t")
        git(e, "add", "-A")
        git(e, "commit", "-qm", "A")
        self.a = git(e, "rev-parse", "HEAD")
        git(e, "checkout", "-q", "-b", "next")
        self.ran_at = time.time() - 3600

    def move_to_b(self, changes: dict[str, str]) -> str:
        for rel, text in changes.items():
            (self.engine / rel).write_text(text, encoding="utf-8")
        git(self.engine, "commit", "-qam", "B")
        self.b = git(self.engine, "rev-parse", "HEAD")
        return self.b

    def state(self, rows: dict[str, dict]) -> None:
        stages = {sid: {"status": "NOT_RUN"} for sid in sf.STAGES}
        stages.update(rows)
        path = self.runtime / "runtime" / "pipeline_state" / "E01.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"stages": stages}), encoding="utf-8")


class EvaluateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.f = Fixture(Path(self._tmp.name))
        os.environ.pop("NALU_WORK_ROOT", None)

    def tearDown(self):
        self._tmp.cleanup()

    def rows(self, sha: str) -> dict:
        return {sid: {"status": "PASS", "engine_sha": sha, "planned_credits": 4} for sid in ("S2", "S3", "S4")}

    def test_paid_stage_reported_free_stage_refreshable(self):
        f = self.f
        f.state(self.rows(f.a))
        pipe_b = PIPE_V1.replace("def stage_s2(): return 2", "def stage_s2(): return 22")
        f.move_to_b({"lines/nalu/runtime/tools/bootstrap_identity_cards.py": "v2\n", sf.PIPELINE: pipe_b})
        report = sf.evaluate(f.engine, f.runtime, "E01")
        self.assertEqual([r["stage"] for r in report["stale_stages"]], ["S3"])
        s3 = report["stale_stages"][0]
        self.assertEqual((s3["ran_on"], s3["changed_files_count"], s3["kind"]), (f.a[:12], 1, "paid"))
        self.assertEqual(s3["est_redo_credits"], 4.0)
        self.assertEqual([r["stage"] for r in report["auto_refresh"]], ["S2"])
        self.assertEqual(report["auto_refresh"][0]["changed_files"], [f"{sf.PIPELINE}#S2"])
        self.assertIn("S4", report["fresh"])

    def test_s2_left_to_the_s6_rebuild_once_keyframes_exist(self):
        f = self.f
        f.state(self.rows(f.a))
        f.move_to_b({"lines/nalu/runtime/tools/screenplay_compile.py": "v2\n"})
        kf = f.engine / "workflow/nalu/E01/preproduction/keyframes"
        kf.mkdir(parents=True)
        (kf / "U01.png").write_bytes(b"png")
        self.assertEqual(sf.evaluate(f.engine, f.runtime, "E01")["auto_refresh"], [])

    def test_shared_pipeline_code_and_non_writer_docs_are_not_attributed(self):
        f = self.f
        f.state({**self.rows(f.a), "S1": {"status": "PASS"}})
        os.utime(f.engine / "lines/nalu/runtime/tools/opus_screenplay_writer.py")
        f.move_to_b({sf.PIPELINE: PIPE_V1.replace("return 1\n# -", "return 11\n# -", 1),
                     "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md": PROD_V1.replace("ops text", "ops 2")})
        report = sf.evaluate(f.engine, f.runtime, "E01")
        self.assertEqual((report["stale_stages"], report["auto_refresh"]), ([], []))

    def test_writer_rule_prompt_change_is_s1_stale_dated_by_the_writer(self):
        f = self.f
        writer = f.runtime / "claude_code/E01/opus_writer/state.json"
        writer.parent.mkdir(parents=True)
        writer.write_text("{}", encoding="utf-8")
        f.state({"S1": {"status": "PASS", "engine_sha": "will-be-b"}})  # pipeline S1 re-ran later: not the writing
        time.sleep(1.1)
        b = f.move_to_b({"skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md": PROD_V1.replace("rule A", "rule B")})
        f.state({"S1": {"status": "PASS", "engine_sha": b}})
        report = sf.evaluate(f.engine, f.runtime, "E01")
        self.assertEqual([(r["stage"], r["ran_on"]) for r in report["stale_stages"]], [("S1", f.a[:12])])

    def test_unknown_engine_is_never_guessed(self):
        f = self.f
        f.state({"S3": {"status": "PASS", "engine_sha": "0" * 40}})
        report = sf.evaluate(f.engine, f.runtime, "E01")
        self.assertEqual((report["unknown"], report["stale_stages"]), (["S3"], []))

    def test_rows_without_engine_sha_are_dated_by_the_reflog(self):
        f = self.f
        when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time()))
        time.sleep(1.1)
        f.move_to_b({"lines/nalu/runtime/tools/build_voice_cast.py": "v2\n"})
        git(f.engine, "checkout", "-q", f.b)  # the box setup is a checkout: a reflog entry at its time
        f.state({"S4": {"status": "PASS", "finished_at": when}})
        report = sf.evaluate(f.engine, f.runtime, "E01")
        self.assertEqual([(r["stage"], r["ran_on"]) for r in report["stale_stages"]], [("S4", f.a[:12])])

    def test_status_line_once_per_stage_and_engine(self):
        f = self.f
        f.state(self.rows(f.a))
        f.move_to_b({"lines/nalu/runtime/tools/bootstrap_identity_cards.py": "v2\n"})
        report = sf.evaluate(f.engine, f.runtime, "E01")
        self.assertEqual(sf.note_stale(f.runtime, report), 1)
        self.assertEqual(sf.note_stale(f.runtime, report), 0)
        text = (f.runtime / "series/STATUS.md").read_text(encoding="utf-8")
        self.assertIn(f"E01 S3 STALE ran_on {f.a[:7]} engine {f.b[:7]}", text)
        self.assertIn("maintainer decides", text)


class PipelineRefreshPlanTest(unittest.TestCase):
    def setUp(self):
        import nalu_pipeline as npl
        self.npl = npl
        self.said: list[str] = []
        self.ctx = SimpleNamespace(dry=False, force=False, episode="E01", say=self.said.append)

    def plan(self, report: dict, selected: list[str]):
        with mock.patch.object(sf, "engine_head", return_value="b" * 40), \
                mock.patch.object(sf, "evaluate", return_value=report), \
                mock.patch.object(sf, "note_stale", return_value=0):
            return self.npl.freshness_refresh_plan(self.ctx, list(self.npl.STAGE_IDS), selected)

    def test_stale_s2_reruns_free_s1_s2_before_the_next_stage(self):
        stale = {"stage": "S2", "ran_on": "a" * 12, "changed_files_count": 1, "changed_files": ["x.py"]}
        selected, plan = self.plan({"auto_refresh": [stale], "stale_stages": []}, ["S5"])
        self.assertEqual(selected, ["S1", "S2", "S5"])
        self.assertEqual(plan["force"], ("S1", "S2"))
        self.assertEqual(plan["head"], "b" * 40)

    def test_paid_stale_stages_are_never_rerun(self):
        stale = {"stage": "S3", "ran_on": "a" * 12, "changed_files_count": 1, "est_redo_credits": 40}
        selected, plan = self.plan({"auto_refresh": [], "stale_stages": [stale]}, ["S5"])
        self.assertEqual((selected, plan["force"]), (["S5"], ()))

    def test_dry_run_plans_nothing(self):
        self.ctx.dry = True
        stale = {"stage": "S2", "ran_on": "a" * 12, "changed_files_count": 1, "changed_files": ["x.py"]}
        selected, plan = self.plan({"auto_refresh": [stale], "stale_stages": []}, ["S5"])
        self.assertEqual((selected, plan["force"]), (["S5"], ()))


class FleetStatusTest(unittest.TestCase):
    def test_build_status_carries_stale_stages(self):
        import fleet_sync
        with tempfile.TemporaryDirectory() as tmp:
            f = Fixture(Path(tmp))
            f.state({"S3": {"status": "PASS", "engine_sha": f.a, "planned_credits": 40}})
            f.move_to_b({"lines/nalu/runtime/tools/bootstrap_identity_cards.py": "v2\n"})
            st = {"codex": {"nalu_status": {"state": "RUNNING"}}, "pipeline": {"S3": {"status": "PASS"}},
                  "status": "RUNNING"}
            cp = SimpleNamespace(roots=lambda: (f.engine, f.runtime), current_episode=lambda: "E01",
                                 read_json=lambda path: {}, status=lambda ep: st)
            with mock.patch.object(fleet_sync, "episode_llm", return_value=None), \
                    mock.patch.object(fleet_sync, "hopsapi_credits", return_value=None):
                status, _blocker, _tail = fleet_sync.build_status(cp, {"action": "IDLE"})
        self.assertEqual(status["stale_stages"], [{"stage": "S3", "ran_on": f.a[:12], "changed_files_count": 1,
                                                   "est_redo_credits": 40.0, "kind": "paid"}])
        self.assertEqual(status["stale_refresh_pending"], [])


class ResourceOnlyAndSpendTest(unittest.TestCase):
    """2026-12-04: the low-memory PR #421 flagged E01 S5 STALE "est redo 4646.0 cr" -- a false alarm twice over."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.f = Fixture(Path(self._tmp.name))
        os.environ.pop("NALU_WORK_ROOT", None)
        self.f.state({sid: {"status": "PASS", "engine_sha": self.f.a, "planned_credits": 0}
                      for sid in ("S2", "S3", "S4")})

    def tearDown(self):
        self._tmp.cleanup()

    def commit(self, changes: dict, message: str) -> str:
        for rel, text in changes.items():
            (self.f.engine / rel).write_text(text, encoding="utf-8")
        git(self.f.engine, "commit", "-qam", message)
        return git(self.f.engine, "rev-parse", "HEAD")

    def stale(self) -> list:
        return [r["stage"] for r in sf.evaluate(self.f.engine, self.f.runtime, "E01")["stale_stages"]]

    def test_trailer_marks_a_commit_resource_only(self):
        self.commit({"lines/nalu/runtime/tools/bootstrap_identity_cards.py": "v2 workers=1\n"},
                    "Lower workers\n\nStage-Freshness: resource-only\nCo-Authored-By: x <x@y>")
        self.assertEqual(self.stale(), [])

    def test_pipeline_section_of_a_resource_only_commit_is_skipped_a_semantic_one_counts(self):
        pipe = PIPE_V1.replace("def stage_s3(): return 3", "def stage_s3(): return 3  # lock")
        self.commit({sf.PIPELINE: pipe}, "lock\n\nStage-Freshness: resource-only")
        self.assertEqual(self.stale(), [])
        self.commit({"lines/nalu/runtime/tools/build_voice_cast.py": "v2\n"}, "voice rule")
        self.assertEqual(self.stale(), ["S4"])  # S3 still fresh: only the resource-only commit touched it
        self.commit({sf.PIPELINE: pipe.replace("return 3  # lock", "return 33  # lock")}, "semantic S3")
        self.assertEqual(self.stale(), ["S3", "S4"])

    def test_a_file_also_changed_by_a_normal_commit_still_counts(self):
        rel = "lines/nalu/runtime/tools/bootstrap_identity_cards.py"
        self.commit({rel: "v2\n"}, "threads\n\nStage-Freshness: resource-only")
        self.commit({rel: "v3\n"}, "new rule")
        self.assertEqual(self.stale(), ["S3"])

    def test_listed_commit_without_trailer_is_resource_only(self):
        sha = self.commit({"lines/nalu/runtime/tools/bootstrap_identity_cards.py": "v2\n"}, "Low-memory mode")
        self.assertEqual(self.stale(), ["S3"])
        with mock.patch.dict(sf.RESOURCE_ONLY_COMMITS, {sha: "test"}):
            self.assertEqual(self.stale(), [])

    def test_421_and_424_are_listed(self):
        self.assertTrue(any(v.startswith("#421") for v in sf.RESOURCE_ONLY_COMMITS.values()))
        self.assertTrue(any(v.startswith("#424") for v in sf.RESOURCE_ONLY_COMMITS.values()))
        self.assertTrue(all(len(k) == 40 for k in sf.RESOURCE_ONLY_COMMITS))

    def test_estimate_is_actual_spend_not_summed_dry_plans(self):
        e = self.f.engine
        ledger = e / "workflow/nalu/E01/TIME_LEDGER.jsonl"
        ledger.parent.mkdir(parents=True)
        events = [{"stage": "S5", "status": "DRY_PLANNED", "credits": 330}] * 14 + [
            {"stage": "S5", "status": "BLOCKED", "credits": 5}, {"stage": "S5", "status": "PASS", "credits": 0},
            {"stage": "S4", "status": "PASS", "credits": 12}]
        ledger.write_text("\n".join(json.dumps(ev) for ev in events))
        self.assertEqual(sf.est_redo_credits(e, self.f.runtime, "E01", "S5", {}), 5.0)
        self.assertEqual(sf.est_redo_credits(e, self.f.runtime, "E01", "S4", {}), 12.0)
        store = e / "workflow/tasks/giggle_submit_transactions/E01"
        (store / "_superseded_x").mkdir(parents=True)
        for name, key, cost in (("a", "E01-S02-01-KEYFRAME-V1", 1.5), ("_superseded_x/b", "E01-S02-01-KEYFRAME-V1", 1.5),
                                ("c", "CHAR-A__FRONT", 4.0)):
            (store / f"{name}.json").write_text(json.dumps({"task_key": key, "provider_cost_credits": cost}))
        self.assertEqual(sf.est_redo_credits(e, self.f.runtime, "E01", "S5", {}), 3.0)
        self.assertEqual(sf.est_redo_credits(e, self.f.runtime, "E01", "S3", {}), 4.0)
        vstore = e / "workflow/tasks/giggle_video_submit_transactions/E01"
        vstore.mkdir(parents=True)
        (vstore / "E01-VU-001__x.json").write_text(json.dumps({"task_key": "E01-VU-001", "provider_cost_credits": 21.7}))
        self.assertEqual(sf.est_redo_credits(e, self.f.runtime, "E01", "S6", {}), 21.7)


if __name__ == "__main__":
    unittest.main()
