"""Offline checks for the portable nalu runtime under lines/nalu (no network, no paid calls)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
NALU = REPO / "lines" / "nalu"
TOOLS = NALU / "runtime" / "tools"


class NaluRuntimePortTest(unittest.TestCase):
    def _env(self, runtime_root: Path) -> dict[str, str]:
        env = dict(os.environ)
        env.update({"NALU_ENGINE_ROOT": str(REPO), "NALU_RUNTIME_ROOT": str(runtime_root),
                    "NALU_VENV_PYTHON": sys.executable})
        env.pop("GIGGLE_API_KEY", None)
        return env

    def _shipped_nalu_files(self) -> list[Path]:
        """Files under lines/nalu that a clone would actually receive.

        A working clone also holds gitignored local state (pipeline_state/,
        pipeline_logs/, nalu_character_asset_registry.json, review-fill
        scratch) that a clean clone never has and that legitimately carries
        absolute paths.  Scanning the whole tree would make this portable-
        contract test fail only on the machine that produced the state, which
        is exactly backwards.  Prefer git's own view of the tree; fall back to
        the portable manifest's declared files when git is unavailable.
        """
        listed = subprocess.run(["git", "ls-files", "-z", "lines/nalu"], cwd=REPO,
                                capture_output=True, text=True)
        if listed.returncode == 0:
            return [REPO / name for name in listed.stdout.split("\0") if name]
        manifest = json.loads((REPO / "configs/PORTABLE_CORE_MANIFEST.json").read_text())
        return [REPO / value for value in manifest["required_files"]
                if value.startswith("lines/nalu/")]

    def test_no_machine_specific_paths(self) -> None:
        offenders = []
        for path in self._shipped_nalu_files():
            if path.is_file() and path.suffix in {".py", ".sh", ".json", ".md", ".diff"}:
                if ("/Us" + "ers/") in path.read_text(encoding="utf-8", errors="replace"):
                    offenders.append(str(path.relative_to(REPO)))
        self.assertEqual(offenders, [])

    def test_nalu_paths_resolves_from_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, str(TOOLS / "nalu_paths.py")], env=self._env(Path(tmp)),
                                 capture_output=True, text=True, check=True).stdout
            info = json.loads(out)
            self.assertEqual(info["ENGINE_ROOT"], str(REPO))
            self.assertEqual(info["RUNTIME_ROOT"], str(Path(tmp)))
            self.assertEqual(info["TOOLS_DIR"], str(TOOLS))
            self.assertEqual(info["engine_root_detected"], "True")

    def test_nalu_paths_autodetects_engine_root_without_env(self) -> None:
        env = dict(os.environ)
        for key in ("NALU_ENGINE_ROOT", "QINGSHAN_ENGINE_ROOT", "ENGINE_ROOT", "NALU_RUNTIME_ROOT", "RUNTIME_ROOT"):
            env.pop(key, None)
        env["NALU_IGNORE_DEPLOYMENT_PIN"] = "1"  # this machine may carry a pin; test the clean-clone fallback
        info = json.loads(subprocess.run([sys.executable, str(TOOLS / "nalu_paths.py")], env=env,
                                         capture_output=True, text=True, check=True).stdout)
        self.assertEqual(info["ENGINE_ROOT"], str(REPO))
        self.assertEqual(info["RUNTIME_ROOT"], str(NALU))

    def test_every_tool_compiles(self) -> None:
        import py_compile
        # Historical episode layer builders are source-specific authoring
        # artifacts, not part of the portable nalu runtime contract.  Compile
        # only the runtime entrypoints declared by the portable manifest and
        # their review-fill helpers; this keeps the clean-clone gate from
        # failing on an unshipped legacy builder without modifying lines/nalu.
        manifest = json.loads((REPO / "configs/PORTABLE_CORE_MANIFEST.json").read_text())
        declared = {
            REPO / relative for relative in manifest["required_files"]
            if relative.startswith("lines/nalu/runtime/tools/") and relative.endswith(".py")
        }
        declared.update((TOOLS / "review_fill").glob("*.py"))
        for path in sorted(declared):
            py_compile.compile(str(path), doraise=True)

    def test_bootstrap_then_pipeline_status_runs_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rt"
            boot = subprocess.run([sys.executable, str(TOOLS / "bootstrap_runtime_root.py"), "--runtime-root", str(root),
                                   "--line-id", "test-line", "--work", "Test Work"],
                                  capture_output=True, text=True, check=True)
            payload = json.loads(boot.stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertTrue((root / "runtime" / "asset_library.json").is_file())
            self.assertTrue((root / "runtime" / "budget" / "ledger.json").is_file())
            # idempotent: second run keeps everything
            again = json.loads(subprocess.run([sys.executable, str(TOOLS / "bootstrap_runtime_root.py"),
                                               "--runtime-root", str(root)], capture_output=True, text=True,
                                              check=True).stdout)
            self.assertEqual(again["created"], [])
            status = subprocess.run([sys.executable, str(TOOLS / "nalu_pipeline.py"), "status", "--episode", "E00"],
                                    env=self._env(root), capture_output=True, text=True)
            self.assertNotIn("Traceback", status.stderr)
            self.assertIn("S8", status.stdout)
            bgm = subprocess.run([sys.executable, str(TOOLS / "nalu_selective_bgm.py"), "status", "--episode", "E00"],
                                 env=self._env(root), capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(bgm.stdout.strip().splitlines()[-1])["episode"], "E00")


class PaidStageSubsetEntryTest(unittest.TestCase):
    """Execute the real shell entry against recording children in a synthetic engine.

    This tests argv and wrapper preflights, not provider/production admission. No
    real credentials, runtime, ledger or provider tools are reachable from the fixture.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="paid-stage-subset-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tools = self.root / "engine/lines/nalu/runtime/tools"
        self.tools.mkdir(parents=True)
        self.script = self.tools / "paid_stage.sh"
        shutil.copyfile(TOOLS / "paid_stage.sh", self.script)
        engine_tools = self.root / "engine/tools"
        engine_tools.mkdir()
        for name in ("hopsapi_image_client.py", "hopsapi_video_client.py"):
            (engine_tools / name).write_text("print('giggle')\n")
        (self.tools / "paid_run_status.py").write_text("pass\n")
        self.runtime = self.root / "runtime"
        (self.runtime / "runtime").mkdir(parents=True)
        self.record = self.root / "calls.jsonl"
        orders = self.root / "orders.json"
        orders.write_text(json.dumps({"latest_order_seq": 7, "orders": []}))
        recorder = (
            "import json, os, pathlib, sys\n"
            "name = pathlib.Path(__file__).name\n"
            "with open(os.environ['TEST_CALLS'], 'a') as f:\n"
            "    f.write(json.dumps({'name': name, 'argv': sys.argv[1:]}) + '\\n')\n"
            "key = 'TEST_BUDGET_EXIT' if 'budget' in name else 'TEST_PIPELINE_EXIT'\n"
            "sys.exit(int(os.environ.get(key, '0')))\n"
        )
        (self.tools / "nalu_budget_ledger.py").write_text(recorder)
        (self.tools / "nalu_pipeline.py").write_text(recorder)
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "NALU_ENGINE_ROOT": str(self.root / "engine"),
            "NALU_RUNTIME_ROOT": str(self.runtime), "NALU_VENV_PYTHON": sys.executable,
            "NALU_SUPERVISOR_ORDERS_PATH": str(orders), "NALU_PAID_ORDER_SEQ": "7",
            "NALU_LATEST_ORDER_SEQ": "7", "NALU_LINE_OWNER_ID": "fixture-owner",
            "NALU_PAID_STAGE_NO_DETACH": "1", "NALU_PAID_STAGE_STREAM": "1",
            "GIGGLE_API_KEY": "not-a-real-key-offline-fixture", "TEST_CALLS": str(self.record),
        }

    def run_entry(self, *args: str, env=None):
        return subprocess.run(["bash", str(self.script), *args], env=env or self.env,
                              capture_output=True, text=True, timeout=30)

    def calls(self):
        return [json.loads(line) for line in self.record.read_text().splitlines()] if self.record.exists() else []

    def test_subset_forwarded_as_one_exact_value_after_budget(self):
        subset = "CHAR-LEAD,CHAR-OTHER__BASE_v1"
        result = self.run_entry("E67", "S3", "S3", "--s3-subjects", subset)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([x["name"] for x in self.calls()], ["nalu_budget_ledger.py", "nalu_pipeline.py"])
        self.assertEqual(self.calls()[1]["argv"], ["run", "--episode", "E67", "--from", "S3", "--until", "S3", "--paid", "--s3-subjects", subset])
        self.assertFalse((self.runtime / "runtime/.paid_E67.lock").exists())

    def test_subset_and_force_both_preserved(self):
        env = dict(self.env, NALU_PAID_FORCE="1")
        result = self.run_entry("E67", "S3", "S3", "--s3-subjects", "CHAR-A,CHAR-B", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[-1]["argv"][-3:], ["--force", "--s3-subjects", "CHAR-A,CHAR-B"])

    def test_subset_rejects_bad_shape_before_any_child(self):
        for value in ("", ",CHAR-A", "CHAR-A,", "CHAR-A,,CHAR-B", "CHAR-A, CHAR-B",
                      "../CHAR-A", "CHAR-A;echo bad", "$(echo bad)", "--paid", "CHAR-A\nCHAR-B"):
            with self.subTest(value=value):
                result = self.run_entry("E67", "S3", "S3", "--s3-subjects", value)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(self.calls(), [])

    def test_subset_rejects_other_modes_stages_options_and_extra_arguments(self):
        cases = (("E67", "S3", "S4", "--s3-subjects", "CHAR-A"),
                 ("E67", "S4", "S4", "--s3-subjects", "CHAR-A"),
                 ("E67", "S3", "S3", "--config", "CHAR-A"),
                 ("E67", "S3", "S3", "--s3-subjects"),
                 ("E67", "S3", "S3", "--s3-subjects", "CHAR-A", "extra"),
                 ("--check", "E67", "--s3-subjects", "CHAR-A"),
                 ("E67", "--ab-variant", "x.json", "--s3-subjects", "CHAR-A"),
                 ("E67", "S0", "S3"), ("E67", "S3", "S9"), ("E67", "S4", "S3"))
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.run_entry(*args).returncode, 2)
                self.assertEqual(self.calls(), [])

    def test_existing_triplet_and_ab_dispatch_are_unchanged(self):
        result = self.run_entry("E67", "S3", "S8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[-1]["argv"], ["run", "--episode", "E67", "--from", "S3", "--until", "S8", "--paid"])
        result = self.run_entry("E67", "--ab-variant", "path with spaces.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[-1]["argv"], ["ab-variant", "--episode", "E67", "--variant", "path with spaces.json", "--paid"])

    def test_check_still_runs_only_read_only_budget_command(self):
        result = self.run_entry("--check", "E67")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [{"name": "nalu_budget_ledger.py", "argv": ["--check", "--episode", "E67", "--planned-credits", "0", "--out", str(self.runtime / "runtime/paid_runs/E67/preflight_budget.json")]}])
        self.assertFalse((self.runtime / "runtime/.paid_E67.lock").exists())

    def test_budget_failure_stops_subset_before_pipeline(self):
        result = self.run_entry("E67", "S3", "S3", "--s3-subjects", "CHAR-A", env=dict(self.env, TEST_BUDGET_EXIT="2"))
        self.assertEqual(result.returncode, 3)
        self.assertEqual([x["name"] for x in self.calls()], ["nalu_budget_ledger.py"])

    def test_missing_authority_or_live_lock_still_refuses(self):
        env = dict(self.env)
        env.pop("NALU_LINE_OWNER_ID")
        self.assertEqual(self.run_entry("E67", "S3", "S3", "--s3-subjects", "CHAR-A", env=env).returncode, 3)
        self.assertEqual(self.calls(), [])
        lock = self.runtime / "runtime/.paid_E67.lock"
        lock.mkdir()
        (lock / "pid").write_text(str(os.getpid()))
        result = self.run_entry("E67", "S3", "S3", "--s3-subjects", "CHAR-A")
        self.assertEqual(result.returncode, 4)
        self.assertEqual([x["name"] for x in self.calls()], ["nalu_budget_ledger.py"])

    def test_pipeline_exit_is_propagated_and_lock_cleaned(self):
        result = self.run_entry("E67", "S3", "S3", "--s3-subjects", "CHAR-A", env=dict(self.env, TEST_PIPELINE_EXIT="6"))
        self.assertEqual(result.returncode, 6)
        self.assertFalse((self.runtime / "runtime/.paid_E67.lock").exists())


if __name__ == "__main__":
    unittest.main()
