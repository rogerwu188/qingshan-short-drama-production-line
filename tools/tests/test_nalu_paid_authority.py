"""Paid production authority must come from a current private, source-receipted order."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
sys.path.insert(0, str(TOOLS))
SPEC = importlib.util.spec_from_file_location(
    "materialize_paid_authorization", TOOLS / "materialize_paid_authorization.py")
mod = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = mod
SPEC.loader.exec_module(mod)
import nalu_pipeline as pipeline  # noqa: E402


def _write_fixture(root: Path, *, episode_scope=None, paid=True, owner="owner-1",
                   status="active", latest=1, seq=1):
    private = root / "private"; private.mkdir()
    verbatim = "Authorize paid production for E01 under the declared cap and rights basis."
    receipt = {
        "schema": mod.RECEIPT_SCHEMA, "status": "CONFIRMED", "issued_by": owner,
        "order_seq": seq, "order_id": "ORDER-1", "verbatim": verbatim,
        "recorded_at_utc": "2026-09-20T00:00:00Z",
    }
    receipt_path = private / "order-1-source-receipt.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    receipt_sha = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    order = {
        "seq": seq, "id": "ORDER-1", "issued_by": owner, "status": status,
        "order": verbatim,
        "source_receipt": {"path": str(receipt_path), "sha256": receipt_sha},
        "decision": {
            "kind": mod.PAID_DECISION_KIND,
            "paid_requests_allowed": paid,
            "paid_stages": ["S3", "S4", "S5", "S6"],
            "episode_scope": episode_scope or ["E01"],
            "budget_cap_credits_per_episode": 8000,
            "video_model": mod.SD2,
            "rights_basis": "Line owner declares adaptation and likeness rights handled offline.",
            "rights_declared_by": owner,
            "rights_scope": "E01 production assets",
            "publication_allowed": False,
        },
        "conditions": [
            {"id": "VIDEO_MODEL_SD2_ONLY", "text": "Use seedance-2.0-pro only."},
            {"id": "BUDGET_CAP_PER_EPISODE", "text": "Hard cap 8000 credits."},
            {"id": "PAID_REQUESTS_EXPLICITLY_AUTHORIZED", "text": "Paid requests allowed."},
            {"id": "RIGHTS_BASIS_DECLARED", "text": "Rights basis declared by line owner."},
        ],
    }
    orders_path = private / "SUPERVISOR_ORDERS.json"
    payload = {"_schema": mod.ORDERS_SCHEMA, "latest_order_seq": latest, "orders": [order]}
    orders_path.write_text(json.dumps(payload), encoding="utf-8")
    return orders_path, receipt_path, payload


class PaidOrderTests(unittest.TestCase):
    def read(self, root: Path, orders: Path, **kwargs):
        return mod.read_order(
            orders, kwargs.pop("seq", 1), kwargs.pop("episode", "E01"),
            kwargs.pop("cap", 8000), expected_owner=kwargs.pop("owner", "owner-1"),
            expected_latest_seq=kwargs.pop("latest", 1), engine_root=root / "engine",
            paid_stage=kwargs.pop("stage", "S3"), require_private=True, **kwargs)

    def test_valid_order_is_exactly_scoped_and_source_receipted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "engine").mkdir()
            orders, _, _ = _write_fixture(root)
            got = self.read(root, orders)
            self.assertEqual(got["episode_scope"], ["E01"])
            self.assertEqual(got["issued_by"], "owner-1")
            self.assertTrue(got["paid_requests_allowed"])
            self.assertEqual(got["authorized_stage"], "S3")
            self.assertEqual(got["source_receipt"]["status"], "CONFIRMED")

    def test_minimal_agent_created_order_without_receipt_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "engine").mkdir()
            orders, _, payload = _write_fixture(root)
            payload["orders"][0].pop("source_receipt")
            orders.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(mod.Refused, "SOURCE_RECEIPT_BINDING_MISSING"):
                self.read(root, orders)

    def test_stale_latest_duplicate_and_public_engine_path_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); engine = root / "engine"; engine.mkdir()
            orders, _, payload = _write_fixture(root)
            with self.assertRaisesRegex(mod.Refused, "LATEST_SEQ_MISMATCH"):
                self.read(root, orders, latest=2)
            payload["orders"].append(dict(payload["orders"][0]))
            orders.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(mod.Refused, "SEQ_DUPLICATE"):
                self.read(root, orders)
            public_orders = engine / "SUPERVISOR_ORDERS.json"
            public_orders.write_text(json.dumps({"_schema": mod.ORDERS_SCHEMA,
                                                  "latest_order_seq": 0, "orders": []}))
            with self.assertRaisesRegex(mod.Refused, "MUST_BE_OUTSIDE_PUBLIC_ENGINE_ROOT"):
                self.read(root, public_orders)

    def test_wrong_episode_or_no_explicit_paid_permission_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "engine").mkdir()
            orders, _, _ = _write_fixture(root, episode_scope=["E02"])
            with self.assertRaisesRegex(mod.Refused, "EPISODE_OUT_OF_ORDER_SCOPE"):
                self.read(root, orders)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "engine").mkdir()
            orders, _, _ = _write_fixture(root, paid=False)
            with self.assertRaisesRegex(mod.Refused, "DOES_NOT_EXPLICITLY_AUTHORIZE"):
                self.read(root, orders)

    def test_paid_stage_must_be_explicitly_listed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "engine").mkdir()
            orders, _, payload = _write_fixture(root)
            payload["orders"][0]["decision"]["paid_stages"] = ["S3", "S5", "S6"]
            orders.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(mod.Refused, "DOES_NOT_AUTHORIZE_PAID_STAGE:S4"):
                self.read(root, orders, stage="S4")

    def test_receipt_byte_change_and_issuer_mismatch_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "engine").mkdir()
            orders, receipt, _ = _write_fixture(root)
            receipt.write_text(receipt.read_text() + "\n", encoding="utf-8")
            with self.assertRaisesRegex(mod.Refused, "RECEIPT_SHA256_MISMATCH"):
                self.read(root, orders)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "engine").mkdir()
            orders, _, _ = _write_fixture(root)
            with self.assertRaisesRegex(mod.Refused, "ORDER_ISSUER_MISMATCH"):
                self.read(root, orders, owner="someone-else")

    def test_runtime_receipts_do_not_claim_the_historical_seq3_authority(self):
        pipeline = (TOOLS / "nalu_pipeline.py").read_text(encoding="utf-8")
        prompt_register = (TOOLS / "prompt_batch_register.py").read_text(encoding="utf-8")
        budget = (TOOLS / "nalu_budget_ledger.py").read_text(encoding="utf-8")
        self.assertNotIn('"authorization": "SUPERVISOR_ORDERS seq=3', prompt_register)
        self.assertNotIn('"authority": "SUPERVISOR_ORDERS.json seq=3', budget)
        self.assertNotIn("ROGER-20260909-NALU-E01-E10-PRODUCTION-AUTHORIZED", pipeline)
        self.assertNotIn("PAID_ORDER_SEQ = 3", pipeline)

    def test_paid_dispatcher_blocks_stage_not_named_by_order_before_budget_or_post(self):
        ctx = object.__new__(pipeline.Ctx)
        ctx.paid_order = {"id": "ORDER-1", "seq": 1, "orders_file_sha256": "a" * 64,
                          "paid_stages": ["S3", "S5", "S6"]}
        ctx.authority_blockers = []
        ctx.paid_enabled = True
        ctx.planned_commands = []
        messages = []
        ctx.say = messages.append
        ctx.budget_check = lambda *args, **kwargs: self.fail("budget must not run before authority")
        status, step = pipeline.Ctx.paid_step(
            ctx, ["provider", "post"], name="s4_voice", sid="S4", planned_credits=2)
        self.assertEqual(status, pipeline.BLOCKED)
        self.assertEqual(step["blocker"], "PAID_AUTHORITY_NOT_VALID_FOR_STAGE")
        self.assertIn("ORDER_DOES_NOT_AUTHORIZE_PAID_STAGE:S4", step["failures"])


class CoreConfirmedAssetPlanTests(unittest.TestCase):
    """Real existing validators + core paid dispatcher, no provider/network."""

    def setUp(self):
        from tools.tests.test_storyclaw_nalu_runtime import StoryClawRuntimeTests
        from tools import storyclaw_nalu_runtime
        self.asset_runtime = storyclaw_nalu_runtime
        self.fixture = StoryClawRuntimeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        td, self.engine, self.runtime = self.fixture._root()
        self.addCleanup(td.cleanup)
        self.plan = self.fixture._record_valid_plan(self.runtime)
        self.confirmation, self.receipt = self.fixture._confirm_valid_plan(self.runtime, self.plan)
        state = json.loads((self.runtime / "runtime/pipeline_state/E01.json").read_text())
        self.layers = {key: Path(value) for key, value in state["layers"]["paths"].items()}
        # Deliberately try to downgrade a persisted CURRENT_PORTABLE project.
        env = patch.dict(os.environ, {"NALU_POLICY_PROFILE": "LEGACY_EPISODE_COMPAT",
                                    "NALU_SERIES_SCOPE_ID": "NALU-YEWUJIANG"})
        env.start(); self.addCleanup(env.stop)
        for name, value in (("RUNTIME", self.runtime), ("CONFIG_PATH", self.runtime / "qingshan.json")):
            p = patch.object(pipeline, name, value)
            p.start(); self.addCleanup(p.stop)
        self.ctx = object.__new__(pipeline.Ctx)
        self.ctx.episode = "E01"
        self.ctx.config = json.loads((self.runtime / "qingshan.json").read_text())
        self.ctx.p = SimpleNamespace(scope={"scope_id": "NALU-YEWUJIANG"}, layers=lambda: self.layers)
        self.ctx.args = SimpleNamespace(s3_subjects="CHAR-LEAD")
        self.ctx.paid_enabled = True
        self.ctx.dry = False
        self.ctx.paid_order = {"id": "fixture-order", "seq": 1, "orders_file_sha256": "a" * 64,
                               "paid_stages": ["S3", "S4", "S5", "S6"]}
        self.ctx.authority_blockers = []
        self.ctx.planned_commands = []
        self.ctx.say = lambda *args: None
        self.calls = []
        self.ctx.budget_check = lambda *args, **kwargs: {"exit_code": 0, "budget_verdict": {}}
        self.ctx.run = self._record_paid_child

    def _record_paid_child(self, argv, **kwargs):
        self.calls.append({"argv": argv, **kwargs})
        return {"exit_code": 0}

    def dispatch(self):
        return pipeline.Ctx.paid_step(self.ctx, ["offline-submitter-sentinel"],
                                      name="s3_submit", sid="S3", planned_credits=11)

    def assert_blocked_without_child(self, expected):
        status, detail = self.dispatch()
        self.assertEqual(status, pipeline.BLOCKED, detail)
        self.assertIn(expected, " ".join(detail.get("failures", [])))
        self.assertEqual(self.calls, [])

    def test_confirmed_current_plan_reaches_existing_paid_dispatcher(self):
        status, detail = self.dispatch()
        self.assertEqual(status, pipeline.PASS, detail)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0]["paid"])

    def test_missing_confirmation_cannot_be_bypassed_by_legacy_environment(self):
        self.confirmation.unlink()
        self.assert_blocked_without_child("user_confirmation_missing")

    def test_modified_plan_blocks_before_submitter(self):
        plan = json.loads(self.plan.read_text())
        plan["script_summary"] += " changed after approval"
        self.plan.write_text(json.dumps(plan))
        self.assert_blocked_without_child("asset_plan_sha256_mismatch")

    def test_modified_confirmation_receipt_blocks_before_submitter(self):
        self.receipt.write_text(self.receipt.read_text() + "\n")
        self.assert_blocked_without_child("RECEIPT_SHA256_MISMATCH")

    def test_modified_current_script_blocks_before_submitter(self):
        self.layers["directing_script"].write_text("changed directions")
        self.assert_blocked_without_child("SCRIPT_EVIDENCE")

    def test_subset_cannot_add_unconfirmed_subject_or_unknown_view(self):
        for subset in ("CHAR-LEAD,CHAR-UNCONFIRMED", "CHAR-LEAD__FRONT", "CHAR-LEAD,,PROP-A"):
            with self.subTest(subset=subset):
                self.ctx.args.s3_subjects = subset
                self.assert_blocked_without_child("S3_SUBJECTS_")

    def _write_card_requirements(self, rows):
        path = self.runtime / "preproduction/E01/asset_requirements.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"assets": {"characters": rows}}))
        self.ctx.p.asset_requirements = path
        return path

    def test_confirmed_character_declared_canonical_views_reach_same_paid_dispatcher(self):
        self._write_card_requirements([{
            "asset_id": "CHAR-LEAD", "specification": {"card_deliverables": [
                "FULL_BODY_STANDING", "FRONT_NEUTRAL_HEADSHOT", "THREE_QUARTER_BUST"]},
        }])
        self.ctx.args.s3_subjects = "CHAR-LEAD__FRONT_NEUTRAL_HEADSHOT,CHAR-LEAD__THREE_QUARTER_BUST"
        budget = []
        self.ctx.budget_check = lambda *args, **kwargs: (
            budget.append((args, kwargs)) or {"exit_code": 0, "budget_verdict": {}})
        status, detail = self.dispatch()
        self.assertEqual(status, pipeline.PASS, detail)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0]["paid"])
        self.assertEqual(len(budget), 1)  # the existing budget gate is not bypassed

    def test_auxiliary_view_requires_exact_approved_character_and_declared_standard_view(self):
        self._write_card_requirements([
            {"asset_id": "CHAR-LEAD", "specification": {"card_deliverables": [
                "FRONT_NEUTRAL_HEADSHOT", "INVENTED_VIEW"]}},
            {"asset_id": "CHAR-OTHER", "specification": {"card_deliverables": [
                "FRONT_NEUTRAL_HEADSHOT"]}},
            {"asset_id": "PROP-A", "specification": {"card_deliverables": [
                "FRONT_NEUTRAL_HEADSHOT"]}},
        ])
        for subset in (
            "CHAR-LEAD__THREE_QUARTER_BUST",  # canonical, but not declared for this character
            "CHAR-LEAD__INVENTED_VIEW",       # declared, but not a canonical bootstrap view
            "CHAR-LEAD__FULL_BODY_STANDING",  # base task keeps its exact entity id
            "CHAR-LEAD-OTHER__FRONT_NEUTRAL_HEADSHOT",
            "CHAR-OTHER__FRONT_NEUTRAL_HEADSHOT",  # AR is not authorization
            "PROP-A__FRONT_NEUTRAL_HEADSHOT",     # confirmed prop is not a character
            "CHAR-LEAD__FRONT_NEUTRAL_HEADSHOT__EXTRA",
        ):
            with self.subTest(subset=subset):
                self.ctx.args.s3_subjects = subset
                self.assert_blocked_without_child("S3_SUBJECTS_OUTSIDE_CONFIRMED_PLAN")

    def test_auxiliary_view_missing_or_malformed_requirements_stays_blocked(self):
        self.ctx.args.s3_subjects = "CHAR-LEAD__FRONT_NEUTRAL_HEADSHOT"
        self.assert_blocked_without_child("S3_SUBJECTS_OUTSIDE_CONFIRMED_PLAN")
        self._write_card_requirements([{
            "asset_id": "CHAR-LEAD", "specification": {
                "card_deliverables": "FRONT_NEUTRAL_HEADSHOT"},
        }])
        self.assert_blocked_without_child("S3_SUBJECTS_OUTSIDE_CONFIRMED_PLAN")

    def test_core_layer_override_and_foreign_scope_cannot_borrow_confirmation(self):
        original = self.layers["directing_script"]
        other = original.with_name("other-directing.md")
        other.write_bytes(original.read_bytes())
        self.layers["directing_script"] = other
        self.assert_blocked_without_child("ASSET_PLAN_LAYER_DIFFERS_FROM_CORE")
        self.layers["directing_script"] = original
        self.ctx.p.scope["scope_id"] = "FOREIGN"
        self.assert_blocked_without_child("SCOPE_DIFFERS_FROM_CORE")

    def _declare_sheets_and_reconfirm_fixture(self, **fields):
        path = self.layers["generation_contract"]
        contract = json.loads(path.read_text())
        contract.update({"camera_grammar_policy": "CAMERA_GRAMMAR_V1", **fields})
        path.write_text(json.dumps(contract))
        receipt = self.runtime / "runtime/pipeline_logs/E01/S2_PREPRODUCTION_RECEIPT.json"
        evidence = json.loads(receipt.read_text())
        evidence["generation_contract_sha256"] = self.asset_runtime.sha256(path)
        receipt.write_text(json.dumps(evidence))
        self.asset_runtime.record_asset_plan(self.runtime, "E01", self.plan)
        self.confirmation, self.receipt = self.fixture._confirm_valid_plan(self.runtime, self.plan)

    def test_declared_approved_character_sheet_reaches_paid_dispatcher(self):
        self._declare_sheets_and_reconfirm_fixture()
        self.ctx.args.s3_subjects = "CHAR-LEAD__MULTIVIEW_REFERENCE_SHEET"
        status, detail = self.dispatch()
        self.assertEqual(status, pipeline.PASS, detail)
        self.assertEqual(len(self.calls), 1)

    def test_sheet_unknown_character_state_suffix_or_prop_stays_blocked(self):
        self._declare_sheets_and_reconfirm_fixture()
        for subset in ("CHAR-OTHER__MULTIVIEW_REFERENCE_SHEET",
                       "CHAR-LEAD__MULTIVIEW_REFERENCE_SHEET__UNKNOWN",
                       "CHAR-LEAD__MULTIVIEW_REFERENCE_SHEET_EXTRA",
                       "PROP-A__MULTIVIEW_REFERENCE_SHEET"):
            with self.subTest(subset=subset):
                self.ctx.args.s3_subjects = subset
                self.assert_blocked_without_child("S3_SUBJECTS_OUTSIDE_CONFIRMED_PLAN")

    def test_sheet_opt_out_stays_blocked(self):
        self._declare_sheets_and_reconfirm_fixture(character_reference_sheet="NONE")
        self.ctx.args.s3_subjects = "CHAR-LEAD__MULTIVIEW_REFERENCE_SHEET"
        self.assert_blocked_without_child("S3_SUBJECTS_OUTSIDE_CONFIRMED_PLAN")

    def test_declared_sheet_state_is_exact_not_arbitrary_suffix(self):
        self._declare_sheets_and_reconfirm_fixture(character_entities=[{
            "character_id": "CHAR-LEAD", "state_variants": {"one arm": "left arm missing"}}])
        self.ctx.args.s3_subjects = "CHAR-LEAD__MULTIVIEW_REFERENCE_SHEET__ONE_ARM"
        status, detail = self.dispatch()
        self.assertEqual(status, pipeline.PASS, detail)
        self.assertEqual(len(self.calls), 1)

    def test_persisted_episode_scope_cannot_be_downgraded_by_environment(self):
        self.ctx.config = {}
        (self.runtime / "qingshan.json").write_text("{}")
        scopes_path = self.runtime / "runtime/series_scopes.json"
        scopes = json.loads(scopes_path.read_text()) if scopes_path.is_file() else {}
        scopes.setdefault("episodes", {})["E01"] = "NEW-SERIES"
        scopes_path.write_text(json.dumps(scopes))
        self.assert_blocked_without_child("ASSET_PLAN_EPISODE_SCOPE_DIFFERS_FROM_CORE")

    def test_explicit_historical_default_replay_keeps_legacy_behavior(self):
        self.ctx.config = {}
        (self.runtime / "qingshan.json").write_text("{}")
        self.confirmation.unlink()
        self.assertEqual(pipeline.portable_asset_plan_admission(self.ctx, "S3")["status"],
                         "NOT_APPLICABLE")

    def test_real_core_cli_paid_resume_refuses_missing_or_changed_plan_without_network(self):
        orders, _, _ = _write_fixture(self.engine, owner="owner-test")
        config_path = self.runtime / "qingshan.json"
        config = json.loads(config_path.read_text())
        config["generation"].update(paid_requests_enabled=True, budget_cap_credits_per_episode=8000)
        config["storyclaw"]["paid_requests_enabled"] = True
        config_path.write_text(json.dumps(config))
        state_path = self.runtime / "runtime/pipeline_state/E01.json"
        state = json.loads(state_path.read_text())
        state["schema"] = pipeline.SCHEMA
        state_path.write_text(json.dumps(state))
        hook = self.engine / "offline-hook"
        hook.mkdir()
        attempts = hook / "network-attempts.jsonl"
        (hook / "sitecustomize.py").write_text(
            "import os, socket\n"
            "def deny(self, address):\n"
            "    with open(os.environ['TEST_NETWORK_ATTEMPTS'], 'a') as f: f.write(repr(address)+'\\n')\n"
            "    raise RuntimeError('offline test forbids all socket connects')\n"
            "socket.socket.connect = deny\n"
        )
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": os.pathsep.join((str(hook), str(ROOT), str(TOOLS))),
            "NALU_ENGINE_ROOT": str(ROOT), "NALU_RUNTIME_ROOT": str(self.runtime),
            "NALU_WORK_ROOT": str(self.runtime / "offline-work"),
            "NALU_VENV_PYTHON": sys.executable, "NALU_IGNORE_DEPLOYMENT_PIN": "1",
            "NALU_SUPERVISOR_ORDERS_PATH": str(orders), "NALU_PAID_ORDER_SEQ": "1",
            "NALU_LATEST_ORDER_SEQ": "1", "NALU_LINE_OWNER_ID": "owner-test",
            "NALU_POLICY_PROFILE": "LEGACY_EPISODE_COMPAT",
            "TEST_NETWORK_ATTEMPTS": str(attempts),
        }
        confirmation_bytes = self.confirmation.read_bytes()
        for mode, expected in (("missing", "user_confirmation_missing"),
                               ("changed", "asset_plan_sha256_mismatch")):
            with self.subTest(mode=mode):
                if mode == "missing":
                    self.confirmation.unlink()
                else:
                    self.confirmation.write_bytes(confirmation_bytes)
                    self.plan.write_text(self.plan.read_text() + "\n")
                result = subprocess.run(
                    [sys.executable, "-B", str(TOOLS / "nalu_pipeline.py"), "run", "--episode", "E01",
                     "--from", "S3", "--until", "S3", "--paid", "--s3-subjects", "CHAR-LEAD"],
                    env=env, capture_output=True, text=True, timeout=30,
                )
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 2, output)
                self.assertIn("PAID STEPS ENABLED", output)
                self.assertIn(expected, output)
                self.assertFalse(attempts.exists(), output)
                state = json.loads((self.runtime / "runtime/pipeline_state/E01.json").read_text())
                self.assertEqual(state["stages"]["S3"]["status"], pipeline.BLOCKED)
                self.assertFalse((self.runtime / "offline-work/E01/identity").exists())


if __name__ == "__main__":
    unittest.main()


class PaidConfigLockTest(unittest.TestCase):
    """ROGER-20260926-S4-PAID-LOCK-PROPAGATION: legacy-profile lock propagation is fail-closed."""
    ORDER = {"id": "ORDER-1", "seq": 1, "orders_file_sha256": "0" * 64}

    def test_legacy_sets_lock_only_with_config_and_order(self):
        self.assertTrue(pipeline.paid_config_lock(is_current=False, config_paid_enabled=True,
                                                  storyclaw_paid_enabled=False, paid_order=self.ORDER))

    def test_legacy_fail_closed_without_config(self):
        self.assertFalse(pipeline.paid_config_lock(is_current=False, config_paid_enabled=False,
                                                   storyclaw_paid_enabled=True, paid_order=self.ORDER))

    def test_legacy_fail_closed_without_paid_order(self):
        for order in (None, {}):
            self.assertFalse(pipeline.paid_config_lock(is_current=False, config_paid_enabled=True,
                                                       storyclaw_paid_enabled=True, paid_order=order))

    def test_current_profile_unchanged(self):
        for cfg in (True, False):
            for sc in (True, False):
                for order in (None, self.ORDER):
                    self.assertEqual(cfg and sc, pipeline.paid_config_lock(
                        is_current=True, config_paid_enabled=cfg, storyclaw_paid_enabled=sc, paid_order=order))
