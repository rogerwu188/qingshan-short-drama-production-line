"""S5 must not re-POST a keyframe whose current image is already admitted.

The third instance of D-46.  E11 (2026-10-09): 50 keyframes were paid for, harvested and admitted;
a later free rebuild moved every prompt's bytes, and S5 — unlike S6 — had no rule excluding work
that is already done, so the next paid S5 would have re-POSTed all 50 (550 credits) to re-render
images Q1 had just approved.  Only the shot whose admission actually failed needed a POST.
"""
import hashlib
import importlib
import json
import os
import sys
import unittest
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
for _p in (str(TOOLS), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class KeyframeNeedsPostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = importlib.import_module("nalu_pipeline")

    def _ctx(self, keyframes: Path, manifest: Path) -> SimpleNamespace:
        return SimpleNamespace(p=SimpleNamespace(keyframes=keyframes, keyframe_manifest=manifest))

    def _run(self, tmp: str, shots, admitted, files):
        keyframes = Path(tmp) / "keyframes"
        keyframes.mkdir(parents=True, exist_ok=True)
        for name, body in files.items():
            (keyframes / name).write_bytes(body)
        tasks = [{"task_key": f"{shot}-KEYFRAME-V1", "shot_id": shot,
                  "output_contract": {"expected_output_path": f"{shot}-keyframe-v1.png"}}
                 for shot in shots]
        manifest = Path(tmp) / "manifest.json"
        manifest.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
        results = []
        for shot, state in admitted.items():
            row = {"item_id": shot, "unit_id": f"VU-{shot}", "status": state}
            if state != "NONE":
                name = f"{shot}-keyframe-v1.png"
                if (keyframes / name).is_file():
                    row["asset_sha256"] = _sha(keyframes / name)
                else:
                    row["asset_sha256"] = "0" * 64
            results.append(row)
        index = {"results": results, "status": "PARTIAL"}
        return self.mod.keyframe_needs_post(self._ctx(keyframes, manifest), index)

    def test_an_admitted_current_image_needs_no_post(self) -> None:
        with TemporaryDirectory() as tmp:
            need, done = self._run(tmp, ["E11-S01-01"], {"E11-S01-01": "ADMITTED"},
                                   {"E11-S01-01-keyframe-v1.png": b"admitted-bytes"})
        self.assertEqual(need, [])
        self.assertEqual(done, ["E11-S01-01-KEYFRAME-V1"])

    def test_a_rejected_image_needs_a_post(self) -> None:
        with TemporaryDirectory() as tmp:
            need, done = self._run(tmp, ["E11-S02-01"], {"E11-S02-01": "FAIL"},
                                   {"E11-S02-01-keyframe-v1.png": b"has-an-ocr-hit"})
        self.assertEqual(need, ["E11-S02-01-KEYFRAME-V1"])
        self.assertEqual(done, [])

    def test_a_shot_with_no_image_needs_a_post(self) -> None:
        with TemporaryDirectory() as tmp:
            need, done = self._run(tmp, ["E11-S03-01"], {"E11-S03-01": "FAIL"}, {})
        self.assertEqual(need, ["E11-S03-01-KEYFRAME-V1"])

    def test_a_line_owner_accepted_keyframe_needs_no_post(self) -> None:
        with TemporaryDirectory() as tmp:
            need, _ = self._run(tmp, ["E11-S05-05"],
                                {"E11-S05-05": "ADMITTED_BY_LINE_OWNER_ORDER"},
                                {"E11-S05-05-keyframe-v1.png": b"accepted"})
        self.assertEqual(need, [])

    def test_an_admitted_image_that_was_later_re_replaced_is_not_done(self) -> None:
        """The admitted sha must be the image on disk now, not some earlier one."""
        with TemporaryDirectory() as tmp:
            keyframes = Path(tmp) / "keyframes"
            keyframes.mkdir(parents=True)
            (keyframes / "E11-S04-01-keyframe-v1.png").write_bytes(b"the-re-render")
            tasks = [{"task_key": "E11-S04-01-KEYFRAME-V1", "shot_id": "E11-S04-01",
                      "output_contract": {"expected_output_path": "E11-S04-01-keyframe-v1.png"}}]
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
            stored = Path(tmp) / "stored.png"
            stored.write_bytes(b"the-old-image-that-was-admitted")
            index = {"results": [{"item_id": "E11-S04-01", "unit_id": "E11-VU-007",
                                  "status": "ADMITTED", "asset_sha256": _sha(stored)}]}
            need, done = self.mod.keyframe_needs_post(self._ctx(keyframes, manifest), index)
        self.assertEqual(need, ["E11-S04-01-KEYFRAME-V1"],
                         "an admitted sha that is not the file on disk must not count as done")
        self.assertEqual(done, [])

    def test_a_shot_the_review_does_not_cover_is_done_when_an_image_exists(self) -> None:
        """Mid-unit keyframes are not Q1's subject; their generation is complete either way."""
        with TemporaryDirectory() as tmp:
            need, done = self._run(tmp, ["E11-S01-04"], {"E11-S01-01": "ADMITTED"},
                                   {"E11-S01-04-keyframe-v1.png": b"generated-earlier"})
        self.assertEqual(need, [])
        self.assertEqual(done, ["E11-S01-04-KEYFRAME-V1"])

    def test_a_shot_the_review_does_not_cover_and_with_no_image_needs_a_post(self) -> None:
        with TemporaryDirectory() as tmp:
            need, done = self._run(tmp, ["E11-S01-04"], {"E11-S01-01": "ADMITTED"}, {})
        self.assertEqual(need, ["E11-S01-04-KEYFRAME-V1"])
        self.assertEqual(done, [])


class ExplicitS5RepairTests(unittest.TestCase):
    """Synthetic evidence only; no provider call or production runtime writes."""

    def setUp(self):
        from tools import s5_keyframe_repair as repair
        from tools import submit_giggle_image_manifest as submitter
        self.repair, self.submitter = repair, submitter
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.txdir = self.root / "workflow/tasks/giggle_submit_transactions/E67"
        self.txdir.mkdir(parents=True)
        self.frames = self.root / "keyframes"
        self.frames.mkdir()
        self.contract = self.put("contract.json", {"schema": "test.contract", "episode": "E67"})
        self.old_prompt = self.put("old.txt", "Authored entry. Original execution prompt.")
        self.new_prompt = self.put("repair.txt", "Authored entry. Redesigned execution prompt.")
        self.sibling_prompt = self.put("sibling.txt", "Unchanged successful sibling prompt.")
        self.old_image = self.put("old-image.png", "synthetic original image bytes")
        self.current_image = self.frames / "E67-S01-01-keyframe-v1.png"
        self.current_image.write_bytes(self.old_image.read_bytes())
        self.task = {"task_key": "E67-S01-01-KEYFRAME-V1", "shot_id": "E67-S01-01",
                     "video_unit_id": "E67-VU-001", "episode": "E67",
                     "tool_type": "image_generation", "image_purpose": "SHOT_KEYFRAME",
                     "prompt_file": str(self.old_prompt), "prompt_sha256": _sha(self.old_prompt),
                     "source_script_sha256": _sha(self.contract), "model": "gpt-image-2-fast",
                     "aspect_ratio": "9:16", "resolution": "1K", "reference_bindings": [],
                     "output_contract": {"expected_output_path": str(self.current_image)}}
        sibling = {**copy.deepcopy(self.task), "task_key": "E67-S01-02-KEYFRAME-V1",
                   "shot_id": "E67-S01-02", "video_unit_id": "E67-VU-002",
                   "prompt_file": str(self.sibling_prompt), "prompt_sha256": _sha(self.sibling_prompt)}
        self.base = {"episode": "E67", "tasks": [self.task, sibling], "generated_at": "unchanged"}
        self.base_path = self.put("base-manifest.json", self.base)
        self.manifest = self.put("manifest.json", self.base)
        self.old_tx = self.bind_transaction(self.task, "original-task-id")
        harvest = {"results": [{"task_key": self.task["task_key"], "task_id": "original-task-id",
                                 "remote_status": "completed", "sha256": _sha(self.old_image)}]}
        self.old_harvest = self.put("old-harvest.json", harvest)
        self.harvest = self.put("harvest.json", harvest)
        self.receipt = self.review("keyframe")
        self.plan = {"schema": self.repair.SCHEMA, "episode": "E67", "repair_id": "P1-ONLY-R1",
                     "contract_sha256": _sha(self.contract), "base_manifest": self.ref(self.base_path),
                     "prior_harvest_report": self.ref(self.old_harvest),
                     "repairs": [{"task_key": self.task["task_key"], "shot_id": self.task["shot_id"],
                                  "video_unit_id": self.task["video_unit_id"],
                                  "old_image": self.ref(self.old_image), "old_prompt": self.ref(self.old_prompt),
                                  "new_prompt": self.ref(self.new_prompt), "failed_review": self.ref(self.receipt),
                                  "material_change": "Explicitly correct the observed wrong time of day."}]}
        self.plan_path = self.put("plan.json", self.plan)

    def put(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n"
                        if isinstance(value, dict) else value, encoding="utf-8")
        return path

    def ref(self, path):
        return {"path": str(path), "sha256": _sha(path)}

    def bind_transaction(self, task, task_id):
        path = self.submitter.transaction_path(self.txdir, task)
        tx = {"task_key": task["task_key"], "submission_fingerprint": self.submitter.submission_fingerprint(task),
              "prompt_sha256": task["prompt_sha256"], "state": "SUBMITTED_TASK_ID_BOUND", "task_id": task_id}
        path.write_text(json.dumps(tx), encoding="utf-8")
        return path

    def review(self, kind):
        item_id = self.task["shot_id"] if kind == "keyframe" else self.task["video_unit_id"]
        item = {"item_id": item_id, "shot_id": self.task["shot_id"],
                "media": [{"role": "KEYFRAME" if kind == "keyframe" else "START_FRAME_KEYFRAME",
                           "path": str(self.current_image), "sha256": _sha(self.old_image)}]}
        request = self.put(kind + "-request.json", {"kind": kind, "episode": "E67", "request_id": "test-review",
                                                   "items": [item]})
        answer = {"item_id": item_id, "answers": {"period": "FAIL"},
                  "observed": {"time": ["day"]}, "observation": "Synthetic fixture: daylight instead of the authored night.",
                  "defects": [{"code": "WRONG_DAYLIGHT", "severity": "P1", "description": "Synthetic fixture."}]}
        answers = self.put(kind + "-answers.json", {"request_sha256": _sha(request), "reviewer": "test-reviewer",
                                                   "items": [answer]})
        verdict = {**answer, "verdict": "REJECT", "validation_failures": [], "failed_answers": ["period"],
                   "request_item": item}
        return self.put(kind + "-submitted.json", {"schema": "nalu.vlm_review_submitted.v1", "kind": kind,
                       "episode": "E67", "request_id": "test-review", "reviewer": "test-reviewer",
                       "reviewed_at": "2026-11-01T00:00:00Z", "validation": {"status": "PASS", "failures": []},
                       "request_path": str(request), "request_sha256": _sha(request),
                       "answers_path": str(answers), "answers_sha256": _sha(answers), "items": [verdict]})

    def prepare(self):
        return self.repair.prepare(self.plan_path, episode="E67", contract_path=self.contract,
                                   manifest_path=self.manifest, keyframe_dir=self.frames,
                                   transaction_dir=self.txdir, harvest_status_path=self.harvest)

    def save_plan(self):
        self.put("plan.json", self.plan)

    def add_request_review(self):
        from tools.provider_request_digest import task_request_digest
        digest = task_request_digest(self.task, prompt_text=self.new_prompt.read_text(),
                                     reference_paths=[])["request_sha256"]
        self.request_review = {"schema": "qingshan.provider_request_review.v1",
            "episode": "E67", "task_key": self.task["task_key"], "verdict": "PASS",
            "reviewer": "synthetic-reviewer", "review_method": "TEST_ONLY",
            "reviewed_at": "2026-11-03T00:00:00Z", "observation": "Synthetic redesigned request.",
            "request_sha256": digest, "evidence": [self.ref(self.new_prompt)]}
        self.request_review_path = self.put("request-review.json", self.request_review)
        self.plan["repairs"][0]["request_review_receipt"] = self.ref(self.request_review_path)
        self.save_plan()
        return digest

    def test_repair_binds_actual_request_review_and_preserves_sibling(self):
        digest = self.add_request_review()
        manifest, _ = self.prepare()
        self.assertEqual(manifest["tasks"][0]["reviewed_request_sha256"], digest)
        self.assertEqual(manifest["tasks"][1], self.base["tasks"][1])
        self.put("manifest.json", manifest)
        self.repair.validate_execution_task(manifest["tasks"][0], self.root)

    def test_repair_declares_only_verified_prior_fingerprints(self):
        from tools.provider_request_digest import require_no_silent_resubmission
        self.add_request_review()
        manifest, _ = self.prepare()
        task = manifest["tasks"][0]
        original_fp = self.submitter.submission_fingerprint(self.task)
        self.assertEqual(task.get("supersedes_submission_fingerprints"), [original_fp])
        require_no_silent_resubmission(task, self.txdir, self.submitter.submission_fingerprint(task))
        self.assertEqual(task["retry_attempt"], 2)
        self.assertTrue(task["no_further_automatic_retry"])
        self.assertEqual(json.loads(self.old_tx.read_text())["task_id"], "original-task-id")
        self.assertEqual(manifest["tasks"][1], self.base["tasks"][1])

    def test_repair_review_tampering_refuses_before_post(self):
        self.add_request_review()
        manifest, _ = self.prepare(); self.put("manifest.json", manifest)
        self.request_review_path.write_text(self.request_review_path.read_text() + "\n")
        with mock.patch.object(self.submitter, "ROOT", self.root), \
             mock.patch.object(self.submitter, "_request") as post:
            with self.assertRaisesRegex(ValueError, "REQUEST_REVIEW_SHA_MISMATCH"):
                self.submitter.submit_one(manifest["tasks"][0], self.root / "receipts", self.txdir)
            post.assert_not_called()

    def test_repair_wrong_request_digest_refuses(self):
        self.add_request_review()
        self.request_review["request_sha256"] = "0" * 64
        self.put("request-review.json", self.request_review)
        self.plan["repairs"][0]["request_review_receipt"] = self.ref(self.request_review_path)
        self.save_plan()
        with self.assertRaisesRegex(ValueError, "REQUEST_CHANGED_SINCE_REVIEW"):
            self.prepare()

    def test_repair_does_not_reuse_original_request_review(self):
        self.base["tasks"][0]["reviewed_request_sha256"] = "a" * 64
        self.base["tasks"][0]["request_review_receipt"] = {"path": "old"}
        self.put("base-manifest.json", self.base); self.put("manifest.json", self.base)
        self.plan["base_manifest"] = self.ref(self.base_path); self.save_plan()
        manifest, _ = self.prepare()
        self.assertNotIn("reviewed_request_sha256", manifest["tasks"][0])
        self.assertNotIn("request_review_receipt", manifest["tasks"][0])

    def add_scene_projection(self):
        """Synthetic reviewed excerpt; never a production review receipt."""
        self.scene = {"scene_id": "E67-S01", "time_id": "night", "weather": "dry indoors",
                      "lighting": "warm lamp light on both people's faces"}
        self.shot = {"shot_id": self.task["shot_id"], "scene_id": "E67-S01",
                     "entry_state": "a web and insects; no people visible"}
        self.put("contract.json", {"episode": "E67", "shots": [self.shot], "scene_states": [self.scene]})
        for task in self.base["tasks"]:
            task["source_script_sha256"] = _sha(self.contract)
        self.put("base-manifest.json", self.base); self.put("manifest.json", self.base)
        self.put("repair.txt", "A web and insects, dry indoors, warm lamp light. No people visible.")
        self.projection = {"schema": "qingshan.reviewed_entry_scene_projection.v1", "episode": "E67",
                           "contract_sha256": _sha(self.contract), "shot_id": self.shot["shot_id"],
                           "scene_id": self.shot["scene_id"], "entry_state": self.shot["entry_state"],
                           "source_fields": {k: self.scene[k] for k in ("time_id", "weather", "lighting")},
                           "entry_fields": {"weather": "dry indoors", "lighting": "warm lamp light"},
                           "prompt_sha256": _sha(self.new_prompt), "review_status": "PASS",
                           "reviewer": "synthetic-test-reviewer", "reviewed_at": "2026-11-01T00:00:00Z",
                           "reason": "Synthetic fixture: the source light is retained without offscreen people."}
        self.projection_path = self.put("projection.json", self.projection)
        self.plan["contract_sha256"] = _sha(self.contract)
        self.plan["base_manifest"] = self.ref(self.base_path)
        self.plan["repairs"][0]["new_prompt"] = self.ref(self.new_prompt)
        self.plan["repairs"][0]["scene_state_projection_ref"] = self.ref(self.projection_path)
        self.save_plan()

    def test_reviewed_authored_excerpt_is_bound_and_rechecked_on_resume(self):
        self.add_scene_projection()
        manifest, _ = self.prepare()
        task = manifest["tasks"][0]
        self.assertEqual(task["scene_state_projection_ref"], self.ref(self.projection_path))
        self.assertEqual(manifest["tasks"][1], self.base["tasks"][1])
        self.put("manifest.json", manifest)
        self.bind_transaction(task, "repair-task-id")
        with mock.patch.object(self.submitter, "_request") as post:
            result = self.submitter.submit_one(task, self.root / "receipts", self.txdir)
            post.assert_not_called()
        self.assertTrue(result["recovered_from_transaction"])
        self.projection_path.write_text(self.projection_path.read_text() + "\n")
        with mock.patch.object(self.submitter, "_request") as post:
            with self.assertRaisesRegex(ValueError, "SCENE_PROJECTION_SHA_MISMATCH"):
                self.prepare()  # Official stage resume validates before recovery.
            post.assert_not_called()

    def test_projection_changed_before_new_post_is_rejected_at_submitter_boundary(self):
        self.add_scene_projection()
        manifest, _ = self.prepare(); self.put("manifest.json", manifest)
        self.projection_path.write_text(self.projection_path.read_text() + "\n")
        with mock.patch.object(self.submitter, "ROOT", self.root), \
             mock.patch.object(self.submitter, "_request") as post:
            with self.assertRaisesRegex(ValueError, "SCENE_PROJECTION_SHA_MISMATCH"):
                self.submitter.submit_one(manifest["tasks"][0], self.root / "receipts", self.txdir)
            post.assert_not_called()

    def test_projection_drift_or_unreviewed_excerpt_refuses_without_post(self):
        self.add_scene_projection()
        cases = {"episode": ("episode", "E68", "EPISODE_MISMATCH"),
                 "contract": ("contract_sha256", "0" * 64, "CONTRACT_MISMATCH"),
                 "shot": ("shot_id", "E67-S01-02", "SCOPE_MISMATCH"),
                 "scene": ("scene_id", "E67-S02", "SCOPE_MISMATCH"),
                 "entry": ("entry_state", "different entry", "ENTRY_CHANGED"),
                 "prompt": ("prompt_sha256", "0" * 64, "PROMPT_CHANGED"),
                 "review": ("review_status", "DRAFT", "REVIEW_MISSING"),
                 "source": ("source_fields", {**self.projection["source_fields"], "lighting": "daylight"}, "SOURCE_CHANGED"),
                 "invented": ("entry_fields", {"weather": "dry indoors", "lighting": "moonlight"}, "NOT_AUTHORED_EXCERPT"),
                 "not_in_prompt": ("entry_fields", {"weather": "dry indoors", "lighting": "both people's faces"}, "NOT_IN_PROMPT")}
        for name, (field, value, error) in cases.items():
            with self.subTest(name=name):
                payload = copy.deepcopy(self.projection); payload[field] = value
                self.put("projection.json", payload)
                self.plan["repairs"][0]["scene_state_projection_ref"] = self.ref(self.projection_path)
                self.save_plan()
                before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
                with mock.patch.object(self.submitter, "_request") as post:
                    with self.assertRaisesRegex(ValueError, error):
                        self.prepare()
                    post.assert_not_called()
                self.assertTrue(all(p.read_bytes() == body for p, body in before.items()))

    def test_projection_is_optional_and_does_not_rewrite_legacy_task(self):
        manifest, _ = self.prepare()
        self.assertNotIn("scene_state_projection_ref", manifest["tasks"][0])

    def test_official_registration_preserves_projection_on_both_row_kinds(self):
        register = importlib.import_module("prompt_batch_register")
        from tools import episode_prompt_batch_gate as gate
        self.add_scene_projection()
        first = copy.deepcopy(self.task)
        first["scene_state_projection_ref"] = self.ref(self.projection_path)
        second = copy.deepcopy(self.base["tasks"][1])
        second["scene_state_projection_ref"] = {"path": str(self.root / "second-projection.json"), "sha256": "b" * 64}
        pre = self.root / "work/E67/preproduction"; pre.mkdir(parents=True)
        (pre / "E67_KEYFRAME_IMAGE_MANIFEST_V1.json").write_text(json.dumps({"tasks": [first, second]}))
        (pre / "E67_VIDEO_UNIT_GROUPING_PLAN_V1.json").write_text(json.dumps({"units": [
            {"unit_id": "E67-VU-001", "editorial_shot_ids": [first["shot_id"], second["shot_id"]]}]}))
        vp = self.put("video.txt", "Synthetic planned video prompt.")
        (pre / "E67_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.planned_prompts.json").write_text(
            json.dumps({"rows": [{"unit_id": "E67-VU-001", **self.ref(vp)}]}))
        qa = self.root / "qa"; qa.mkdir()
        for uid, task in (("E67-VU-001", first), (second["shot_id"], second)):
            (qa / (uid + ".json")).write_text(json.dumps({
                "status": "PASS", "unit_id": uid, "execution_id": "synthetic-test",
                "scope": "PLANNED_PROMPTS_AND_CROSS_UNIT_CONTINUITY", "cross_unit_continuity_checked": True,
                "keyframe_prompt_sha256": task["prompt_sha256"], "video_prompt_sha256": self.ref(vp)["sha256"]}))
        policy = self.put("policy.json", {})
        argv = ["prompt_batch_register", "--episode", "E67", "--execution-id", "synthetic-test",
                "--qa-dir", str(qa), "--report", str(self.root / "register-report.json")]
        with mock.patch.object(register, "WORK", self.root / "work"), \
             mock.patch.object(register, "ENGINE", self.root), mock.patch.object(register, "RUNTIME", self.root), \
             mock.patch.object(gate, "resolve_policy_path", return_value=policy), \
             mock.patch.object(gate, "registration_write_path", return_value=policy), \
             mock.patch.dict(register.os.environ, {}, clear=False), \
             mock.patch.object(sys, "argv", argv), mock.patch("builtins.print"):
            self.assertEqual(register.main(), 0)
        rows = json.loads((pre / "E67_PROMPT_BATCH_V1.json").read_text())["rows"]
        self.assertEqual(rows[0]["keyframe_prompt"]["scene_state_projection_ref"], first["scene_state_projection_ref"])
        self.assertEqual(rows[1]["row_kind"], "SECOND_KEYFRAME_OF_UNIT")
        self.assertEqual(rows[1]["keyframe_prompt"]["scene_state_projection_ref"], second["scene_state_projection_ref"])

    def scoped_registration_fixture(self, *, external_author_files=False, external_neighbor=False):
        from tools import episode_prompt_batch_gate as gate
        self.batch_gate = gate
        self.register = importlib.import_module("prompt_batch_register")
        self.batch_qa = importlib.import_module("prompt_batch_qa")
        if external_author_files:
            outside = TemporaryDirectory(); self.addCleanup(outside.cleanup)
            self.external_author_dir = Path(outside.name)
            new_prompt = self.external_author_dir / "repair.txt"
            new_prompt.write_bytes(self.new_prompt.read_bytes()); self.new_prompt = new_prompt
            self.plan["repairs"][0]["new_prompt"] = self.ref(self.new_prompt)
            self.plan_path = self.external_author_dir / "plan.json"
            self.plan_path.write_text(json.dumps(self.plan))
        if external_neighbor:
            outside = TemporaryDirectory(); self.addCleanup(outside.cleanup)
            self.neighbor_prompt = Path(outside.name) / 'previous-repair.txt'
            self.neighbor_prompt.write_text('Synthetic previously repaired neighbor.')
            self.base['tasks'][1]['prompt_file'] = str(self.neighbor_prompt)
            self.base['tasks'][1]['prompt_sha256'] = _sha(self.neighbor_prompt)
            self.base_path.write_text(json.dumps(self.base))
            self.plan['base_manifest'] = self.ref(self.base_path)
            self.save_plan()
        self.pre = self.root / "work/E67/preproduction"; self.pre.mkdir(parents=True)
        self.manifest = self.pre / "E67_KEYFRAME_IMAGE_MANIFEST_V1.json"
        self.manifest.write_text(json.dumps(self.base))
        repaired, _ = self.prepare()
        self.manifest.write_text(json.dumps(repaired))
        self.repaired_task = repaired["tasks"][0]
        units = [{"unit_id": t["video_unit_id"], "editorial_shot_ids": [t["shot_id"]]}
                 for t in repaired["tasks"]]
        (self.pre / "E67_VIDEO_UNIT_GROUPING_PLAN_V1.json").write_text(json.dumps({"units": units}))
        planned = []
        for i, unit in enumerate(units):
            vp = self.put(f"video-{i}.txt", f"Synthetic full-neighbor video context {i}.")
            planned.append({"unit_id": unit["unit_id"], **self.ref(vp)})
        (self.pre / "E67_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.planned_prompts.json").write_text(json.dumps({"rows": planned}))
        self.qa_dir = self.root / "prompt-qa"; self.qa_dir.mkdir()
        self.policy = self.root / "workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json"
        self.policy.parent.mkdir(parents=True)
        self.policy.write_text(json.dumps({"task_key_execution_prefixes": {"E67-": "FULL"},
                                          "executions": {"FULL": {"old": "unchanged"}}}))
        self.old_full = self.pre / "E67_PROMPT_BATCH_V1.json"
        self.old_full.write_text('{"historical_full_batch":"unchanged"}\n')
        self.old_full_bytes = self.old_full.read_bytes()
        self.assertEqual(self.run_scoped_register(), 2)  # Explicitly unreviewed, no invented PASS.
        self.batch_path = self.pre / f"E67_PROMPT_BATCH_S5_REPAIR_{_sha(self.plan_path)[:16]}.json"
        self.batch = json.loads(self.batch_path.read_text())
        context_sha = self.batch["execution_scope"]["context_sha256"]
        self.digest_path = self.put("synthetic-digest.json", {
            "execution_id": "REPAIR", "context_sha256": context_sha,
            "rows": [{"unit_id": u["unit_id"], "deterministic_status": "PASS" if i == 0 else "FAIL",
                      "checks": [], "notes": []} for i, u in enumerate(units)]})
        self.answers_path = self.put("synthetic-answers.json", {
            "reviewer": "synthetic-test-reviewer", "review_method": "OFFLINE_FIXTURE",
            "reviewed_at": "2026-11-01T00:00:00Z", "context_sha256": context_sha,
            "units": {units[0]["unit_id"]: {"verdict": "PASS", "observation": "Synthetic selected prompt and both neighbors reviewed.",
                                                  "cross_unit_continuity_checked": True}}})
        with mock.patch.object(self.batch_qa, "load", return_value=(self.pre, {}, {}, self.batch, {})), \
             mock.patch("builtins.print"):
            result = self.batch_qa.receipts("E67", self.digest_path, self.answers_path, self.qa_dir)
        self.assertEqual(result, {"written": 1, "pass": 1, "failed": []})
        self.assertEqual(self.run_scoped_register(), 0)
        self.batch = json.loads(self.batch_path.read_text())

    def run_scoped_register(self):
        argv = ["prompt_batch_register", "--episode", "E67", "--execution-id", "REPAIR",
                "--qa-dir", str(self.qa_dir), "--report", str(self.root / "register-report.json"),
                "--s5-repair-plan", str(self.plan_path)]
        with mock.patch.object(self.register, "WORK", self.root / "work"), \
             mock.patch.object(self.register, "ENGINE", self.root), mock.patch.object(self.register, "RUNTIME", self.root), \
             mock.patch.dict(os.environ, {"NALU_RUNTIME_ROOT": str(self.root)}), \
             mock.patch.object(sys, "argv", argv), mock.patch("builtins.print"):
            return self.register.main()

    def check_scoped_batch(self, task=None, artifact_kind="keyframe_prompt"):
        with mock.patch.dict(os.environ, {"NALU_RUNTIME_ROOT": str(self.root)}):
            return self.batch_gate.require_generation_batch(task or self.repaired_task, self.root,
                                                            artifact_kind=artifact_kind)

    def test_scoped_s5_selected_pass_context_failure_not_promoted_and_full_batch_unchanged(self):
        self.scoped_registration_fixture()
        self.assertEqual(self.check_scoped_batch()["status"], "PASS")
        self.assertEqual(len(self.batch["rows"]), 1)
        self.assertEqual(len(self.batch["context_rows"]), 2)
        self.assertTrue(all(r["mode"] == "CONTEXT_ONLY" and "prompt_qa" not in r for r in self.batch["context_rows"]))
        self.assertFalse((self.qa_dir / "E67-VU-002.json").exists())
        self.assertEqual(json.loads(self.digest_path.read_text())["rows"][1]["deterministic_status"], "FAIL")
        self.assertEqual(self.old_full.read_bytes(), self.old_full_bytes)
        policy = json.loads(self.policy.read_text())
        self.assertEqual(policy["task_key_execution_prefixes"], {"E67-": "FULL"})
        self.assertEqual(policy["executions"]["FULL"], {"old": "unchanged"})

    def test_scoped_s5_rejects_nonselected_wrong_episode_wrong_plan_and_s6_before_post(self):
        self.scoped_registration_fixture()
        cases = []
        sibling = copy.deepcopy(self.base["tasks"][1]); sibling["s5_execution_repair"] = self.repaired_task["s5_execution_repair"]
        cases.append((sibling, "keyframe_prompt", "OUTSIDE_SCOPE"))
        wrong_ep = copy.deepcopy(self.repaired_task); wrong_ep["episode"] = "E68"
        cases.append((wrong_ep, "keyframe_prompt", "OUTSIDE_SCOPE"))
        wrong_plan = copy.deepcopy(self.repaired_task); wrong_plan["s5_execution_repair"]["sha256"] = "0" * 64
        cases.append((wrong_plan, "keyframe_prompt", "NOT_REGISTERED"))
        cases.append((self.repaired_task, "video_prompt", "OUTSIDE_SCOPE"))
        no_marker = {k: v for k, v in self.repaired_task.items() if k != "s5_execution_repair"}
        no_marker["execution_id"] = "REPAIR"
        cases.append((no_marker, "keyframe_prompt", "OUTSIDE_SCOPE"))
        for task, kind, error in cases:
            with self.subTest(task=task.get("task_key"), kind=kind, error=error), \
                 mock.patch.object(self.submitter, "_request") as post:
                with self.assertRaisesRegex(ValueError, error):
                    self.check_scoped_batch(task, kind)
                post.assert_not_called()

    def test_scoped_s5_changed_selected_or_neighbor_prompt_blocks(self):
        self.scoped_registration_fixture()
        for path in (self.new_prompt, self.sibling_prompt, self.root / "video-1.txt"):
            original = path.read_bytes()
            with self.subTest(path=path.name):
                path.write_bytes(original + b"changed")
                with self.assertRaises(ValueError):
                    self.check_scoped_batch()
                path.write_bytes(original)

    def test_scoped_s5_missing_neighbor_fails_even_if_context_hash_is_recomputed(self):
        self.scoped_registration_fixture()
        batch = copy.deepcopy(self.batch); batch["context_rows"].pop()
        batch["execution_scope"]["context_sha256"] = self.batch_gate.context_digest(batch["context_rows"])
        self.batch_path.write_text(json.dumps(batch))
        policy = json.loads(self.policy.read_text())
        policy["executions"]["REPAIR"]["execution_scope"] = batch["execution_scope"]
        self.policy.write_text(json.dumps(policy))
        with self.assertRaisesRegex(ValueError, "INCOMPLETE_OR_UNORDERED_NEIGHBOR_CONTEXT"):
            self.check_scoped_batch()

    def test_scoped_s5_unreviewed_old_answers_cannot_acquire_context_sha(self):
        self.scoped_registration_fixture()
        answers = json.loads(self.answers_path.read_text()); answers.pop("context_sha256")
        self.answers_path.write_text(json.dumps(answers))
        out = self.root / "must-not-write-qa"
        with mock.patch.object(self.batch_qa, "load", return_value=(self.pre, {}, {}, self.batch, {})):
            with self.assertRaisesRegex(ValueError, "CONTEXT_NOT_EXPLICITLY_BOUND"):
                self.batch_qa.receipts("E67", self.digest_path, self.answers_path, out)
        self.assertFalse(out.exists())

    def test_scoped_registration_does_not_accept_mutated_plan(self):
        self.scoped_registration_fixture()
        before_batch, before_policy = self.batch_path.read_bytes(), self.policy.read_bytes()
        self.plan["repairs"][0]["video_unit_id"] = "E67-VU-002"; self.save_plan()
        with self.assertRaisesRegex(ValueError, "PLAN_NOT_PREPARED"):
            self.run_scoped_register()
        self.assertEqual(self.batch_path.read_bytes(), before_batch)
        self.assertEqual(self.policy.read_bytes(), before_policy)

    def test_scoped_s5_exact_external_author_files_do_not_trust_their_directory_or_qa(self):
        self.scoped_registration_fixture(external_author_files=True)
        self.assertEqual(self.check_scoped_batch()["status"], "PASS")
        scope = self.batch["execution_scope"]
        unrelated = self.external_author_dir / "unbound.txt"; unrelated.write_text("not a bound prompt")
        self.assertIsNone(self.batch_gate._s5_repair_external_path(self.root, scope, self.ref(unrelated), kind="keyframe_prompt"))
        self.assertIsNone(self.batch_gate._s5_repair_external_path(self.root, scope, self.ref(self.new_prompt), kind="video_prompt"))
        qa_path = self.qa_dir / "E67-VU-001.json"
        external_qa = self.external_author_dir / "qa.json"; external_qa.write_bytes(qa_path.read_bytes())
        self.batch["rows"][0]["prompt_qa"] = self.ref(external_qa)
        self.batch_path.write_text(json.dumps(self.batch))
        with self.assertRaisesRegex(ValueError, "ARTIFACT_OUTSIDE_PROJECT.*prompt_qa"):
            self.check_scoped_batch()

    def test_later_repair_retains_bound_external_neighbor_without_authorizing_it(self):
        self.scoped_registration_fixture(external_neighbor=True)
        self.assertEqual(self.check_scoped_batch()['status'], 'PASS')
        scope = self.batch['execution_scope']
        self.assertEqual(self.batch_gate._s5_repair_external_path(
            self.root, scope, self.ref(self.neighbor_prompt), kind='keyframe_context'), self.neighbor_prompt.resolve())
        self.assertIsNone(self.batch_gate._s5_repair_external_path(
            self.root, scope, self.ref(self.neighbor_prompt), kind='keyframe_prompt'))
        with self.assertRaises(ValueError):
            self.check_scoped_batch(self.base['tasks'][1])

    def test_later_repair_neighbor_byte_drift_blocks_before_post(self):
        self.scoped_registration_fixture(external_neighbor=True)
        self.neighbor_prompt.write_text('Changed unreviewed neighbor')
        with mock.patch.object(self.submitter, '_request') as post:
            with self.assertRaisesRegex(ValueError, 'CONTEXT_PROMPT_MISMATCH'):
                self.check_scoped_batch()
            post.assert_not_called()

    def test_later_repair_base_snapshot_drift_cannot_expand_context_trust(self):
        self.scoped_registration_fixture(external_neighbor=True)
        self.base_path.write_text(self.base_path.read_text() + '\n')
        self.assertIsNone(self.batch_gate._s5_repair_external_path(
            self.root, self.batch['execution_scope'], self.ref(self.neighbor_prompt), kind='keyframe_context'))

    def test_scoped_s5_selected_fail_receipt_still_blocks(self):
        self.scoped_registration_fixture()
        qa_path = self.qa_dir / "E67-VU-001.json"
        qa = json.loads(qa_path.read_text()); qa["status"] = "FAIL"
        qa_path.write_text(json.dumps(qa))
        self.assertEqual(self.run_scoped_register(), 2)
        with self.assertRaisesRegex(ValueError, "PROMPT_QA_NOT_PASS"):
            self.check_scoped_batch()

    def test_scoped_s5_context_only_or_unknown_context_cannot_become_executable(self):
        self.scoped_registration_fixture()
        extra = copy.deepcopy(self.batch["context_rows"][1])
        extra.update(unit_id="UNKNOWN", parent_unit_id="E67-VU-002", row_kind="SECOND_KEYFRAME_OF_UNIT")
        self.batch["context_rows"].append(extra)
        self.batch["execution_scope"]["context_sha256"] = self.batch_gate.context_digest(self.batch["context_rows"])
        self.batch_path.write_text(json.dumps(self.batch))
        policy = json.loads(self.policy.read_text())
        policy["executions"]["REPAIR"]["execution_scope"] = self.batch["execution_scope"]
        self.policy.write_text(json.dumps(policy))
        with self.assertRaisesRegex(ValueError, "UNKNOWN_OR_MISSING_CONTEXT_ROW"):
            self.check_scoped_batch()

    def test_scoped_s5_real_submitter_stops_on_stale_context_with_zero_post(self):
        self.scoped_registration_fixture()
        (self.root / "video-1.txt").write_text("Changed unrepaired neighbor.")
        with mock.patch.dict(os.environ, {"NALU_RUNTIME_ROOT": str(self.root)}), \
             mock.patch.object(self.submitter, "ROOT", self.root), \
             mock.patch.object(self.submitter, "_request") as post:
            with self.assertRaisesRegex(ValueError, "CONTEXT_PROMPT_MISMATCH"):
                self.submitter.submit_one(self.repaired_task, self.root / "receipts", self.txdir)
            post.assert_not_called()

    def test_scoped_s5_real_reentry_recovers_bound_task_without_post(self):
        self.scoped_registration_fixture()
        self.bind_transaction(self.repaired_task, "already-bound-repair")
        with mock.patch.object(self.submitter, "ROOT", self.root), \
             mock.patch.object(self.submitter, "_request") as post:
            result = self.submitter.submit_one(self.repaired_task, self.root / "receipts", self.txdir)
            post.assert_not_called()
        self.assertEqual(result["task_id"], "already-bound-repair")
        self.assertTrue(result["recovered_from_transaction"])

    def test_changes_only_selected_execution_keeps_sibling_and_all_old_bytes(self):
        before = {p: p.read_bytes() for p in (self.old_prompt, self.old_image, self.old_tx,
                                             self.manifest, self.sibling_prompt, self.current_image)}
        manifest, report = self.prepare()
        self.assertEqual(manifest["tasks"][1], self.base["tasks"][1])
        task = manifest["tasks"][0]
        self.assertEqual(task["task_key"], self.task["task_key"])
        self.assertEqual(task["source_script_sha256"], self.task["source_script_sha256"])
        self.assertEqual(task["retry_attempt"], 2)
        self.assertEqual(task["creative_attempt_ordinal"], 2)
        self.assertEqual(task["prior_prompt_sha256"], [self.task["prompt_sha256"]])
        self.assertEqual(report["new_submission_task_keys"], [task["task_key"]])
        self.assertTrue(all(p.read_bytes() == data for p, data in before.items()))

    def test_sfe_only_failure_is_accepted_without_inventing_q1_failure(self):
        sfe = self.review("start_frame")
        self.plan["repairs"][0]["failed_review"] = self.ref(sfe)
        self.save_plan()
        task = self.prepare()[0]["tasks"][0]
        self.assertEqual(task["failure_memory"][0]["kind"], "start_frame")

    def test_bound_repair_resume_recovers_real_submitter_with_zero_post(self):
        manifest, _ = self.prepare()
        self.put("manifest.json", manifest)
        task = manifest["tasks"][0]
        self.bind_transaction(task, "repair-task-id")
        again, report = self.prepare()
        self.assertEqual(manifest, again)
        self.assertEqual(report["new_submission_task_keys"], [])
        self.assertEqual(report["resume_task_keys"], [task["task_key"]])
        with mock.patch.object(self.submitter, "_request") as post:
            result = self.submitter.submit_one(task, self.root / "receipts", self.txdir)
            post.assert_not_called()
        self.assertEqual(result["task_id"], "repair-task-id")
        self.assertTrue(result["recovered_from_transaction"])
        self.assertEqual(json.loads(self.old_tx.read_text())["task_id"], "original-task-id")

    def test_downloaded_repair_does_not_repost_even_if_old_q1_rejected(self):
        manifest, _ = self.prepare()
        self.put("manifest.json", manifest)
        task = manifest["tasks"][0]
        self.bind_transaction(task, "repair-task-id")
        self.current_image.write_bytes(b"new synthetic repaired image")
        self.put("harvest.json", {"results": [{"task_key": task["task_key"], "task_id": "repair-task-id",
                                               "remote_status": "completed", "sha256": _sha(self.current_image)}]})
        _, report = self.prepare()
        self.assertEqual(report["execution_task_keys"], [])
        self.assertEqual(report["completed_task_keys"], [task["task_key"]])

    def test_missing_or_tampered_evidence_fails_closed_without_post_or_writes(self):
        cases = ("contract", "new_prompt", "old_image", "receipt", "pass_receipt", "manifest",
                 "old_transaction", "unresolved", "wrong_task", "same_prompt", "wrong_media")
        for case in cases:
            with self.subTest(case=case):
                saved = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
                if case == "contract": self.contract.write_text("changed")
                elif case == "new_prompt": self.new_prompt.write_text("changed after sha")
                elif case == "old_image": self.old_image.write_text("not the reviewed image")
                elif case == "receipt": self.receipt.write_text("changed after sha")
                elif case in {"pass_receipt", "wrong_media"}:
                    row = json.loads(self.receipt.read_text())
                    if case == "pass_receipt": row["items"][0]["verdict"] = "PASS"
                    else: row["items"][0]["request_item"]["media"][0]["sha256"] = "0" * 64
                    self.put(self.receipt.name, row)
                    self.plan["repairs"][0]["failed_review"] = self.ref(self.receipt)
                    self.save_plan()
                elif case == "manifest":
                    changed = copy.deepcopy(self.base); changed["tasks"][1]["model"] = "unauthorised-model"
                    self.put("manifest.json", changed)
                elif case in {"old_transaction", "unresolved"}:
                    row = json.loads(self.old_tx.read_text())
                    row["state"] = "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION"
                    self.old_tx.write_text(json.dumps(row))
                elif case == "wrong_task":
                    self.plan["repairs"][0]["task_key"] = "NEW-KEY-TO-BYPASS-RETRY"
                    self.save_plan()
                elif case == "same_prompt":
                    self.plan["repairs"][0]["new_prompt"] = self.ref(self.old_prompt)
                    self.save_plan()
                before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
                with mock.patch.object(self.submitter, "_request") as post:
                    with self.assertRaises((ValueError, OSError)):
                        self.prepare()
                    post.assert_not_called()
                self.assertTrue(all(p.read_bytes() == body for p, body in before.items()))
                for path, data in saved.items(): path.write_bytes(data)
                self.plan = json.loads(self.plan_path.read_text())

    def test_an_unknown_current_image_is_not_treated_as_success(self):
        self.current_image.write_bytes(b"unbound unexpected image")
        with self.assertRaisesRegex(ValueError, "CURRENT_IMAGE_CHANGED"):
            self.prepare()

    def test_submitter_rechecks_mutated_plan_before_any_post(self):
        manifest, _ = self.prepare()
        self.put("manifest.json", manifest)
        self.plan_path.write_text(self.plan_path.read_text() + "\n")
        with mock.patch.object(self.submitter, "ROOT", self.root), \
             mock.patch.object(self.submitter, "_request") as post:
            with self.assertRaisesRegex(ValueError, "PLAN_SHA_MISMATCH"):
                self.submitter.submit_one(manifest["tasks"][0], self.root / "receipts", self.txdir)
            post.assert_not_called()

    def test_submitter_rejects_attempt_counter_or_reference_drift(self):
        manifest, _ = self.prepare()
        self.put("manifest.json", manifest)
        for field, value in (("retry_attempt", 1), ("reference_images", ["wrong-person.png"])):
            task = copy.deepcopy(manifest["tasks"][0]); task[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "EXECUTION_TASK_DRIFT"):
                self.repair.validate_execution_task(task, self.root)

    def test_real_d11_materialisation_can_change_only_its_authority_fields(self):
        authority = importlib.import_module("materialize_paid_authorization")
        self.base["tasks"][0]["blocking_note"] = "Awaiting source-receipted paid authority."
        self.put("base-manifest.json", self.base); self.put("manifest.json", self.base)
        self.plan["base_manifest"] = self.ref(self.base_path); self.save_plan()
        manifest, _ = self.prepare(); self.put("manifest.json", manifest)
        authorised = copy.deepcopy(manifest)
        authority.materialise_manifest(
            authorised, [authorised["tasks"][0]],
            order={"id": "TEST-ORDER", "seq": 1, "latest_order_seq": 1, "issued_by": "test-owner",
                   "paid_stages": ["S5"], "orders_file": "fixture.json", "orders_file_sha256": "a" * 64,
                   "source_receipt": {}}, guard_report_path=self.root / "guard.json", episode="E67")
        self.assertNotIn("blocking_note", authorised["tasks"][0])
        self.repair.validate_execution_task(authorised["tasks"][0], self.root)

    def test_parallel_sibling_intent_does_not_poison_this_tasks_validation(self):
        original_task, original_image, original_archive = self.task, self.current_image, self.old_image
        self.task = self.base["tasks"][1]
        self.current_image = self.frames / "E67-S01-02-keyframe-v1.png"
        self.task["output_contract"] = {"expected_output_path": str(self.current_image)}
        self.old_image = self.put("old-image-2.png", "synthetic sibling rejected image")
        self.current_image.write_bytes(self.old_image.read_bytes())
        receipt = self.review("start_frame")
        new_prompt = self.put("repair-2.txt", "Second task materially redesigned execution prompt.")
        self.bind_transaction(self.task, "original-task-2")
        harvest = json.loads(self.old_harvest.read_text())
        harvest["results"].append({"task_key": self.task["task_key"], "task_id": "original-task-2",
                                   "remote_status": "completed", "sha256": _sha(self.old_image)})
        self.put("old-harvest.json", harvest); self.put("harvest.json", harvest)
        self.plan["repairs"].append({"task_key": self.task["task_key"], "shot_id": self.task["shot_id"],
                                     "video_unit_id": self.task["video_unit_id"],
                                     "old_image": self.ref(self.old_image), "old_prompt": self.ref(self.sibling_prompt),
                                     "new_prompt": self.ref(new_prompt), "failed_review": self.ref(receipt),
                                     "material_change": "Explicit second task repair."})
        self.put("base-manifest.json", self.base); self.put("manifest.json", self.base)
        self.plan["base_manifest"] = self.ref(self.base_path)
        self.plan["prior_harvest_report"] = self.ref(self.old_harvest)
        self.save_plan()
        self.task, self.current_image, self.old_image = original_task, original_image, original_archive
        manifest, _ = self.prepare(); self.put("manifest.json", manifest)
        first, second = manifest["tasks"]
        tx_path = self.bind_transaction(first, "inflight-task")
        tx = json.loads(tx_path.read_text()); tx["state"] = "INTENT_RECORDED"; tx.pop("task_id")
        tx_path.write_text(json.dumps(tx))
        self.repair.validate_execution_task(second, self.root)
        with self.assertRaisesRegex(ValueError, "CURRENT_TRANSACTION_UNRESOLVED"):
            self.prepare()  # A later whole-stage restart must reconcile that intent first.

    def test_actual_attempt_history_is_not_reset_to_first_attempt(self):
        earlier = copy.deepcopy(self.task)
        earlier["prompt_sha256"] = "e" * 64
        self.bind_transaction(earlier, "earlier-task-id")
        task = self.prepare()[0]["tasks"][0]
        self.assertEqual(task["retry_attempt"], 3)
        self.assertEqual(len(task["prior_prompt_sha256"]), 2)

    def test_existing_image_retry_cap_is_not_bypassed_by_a_repair_plan(self):
        for n in range(9):
            earlier = copy.deepcopy(self.task)
            earlier["prompt_sha256"] = hashlib.sha256(f"old attempt {n}".encode()).hexdigest()
            self.bind_transaction(earlier, f"earlier-task-{n}")
        with mock.patch.object(self.submitter, "_request") as post:
            with self.assertRaisesRegex(ValueError, "RETRY_CAP_EXCEEDED"):
                self.prepare()
            post.assert_not_called()

    def stage_context(self):
        preprod = self.root / "preproduction"; preprod.mkdir(exist_ok=True)
        library = self.put("library.json", {})
        anchor = self.put("anchor.json", {})
        p = SimpleNamespace(contract=self.contract, preprod=preprod, identity_library=library,
                            keyframes=self.frames, keyframe_manifest=self.manifest,
                            anchor_plan=anchor, keyframe_harvest_status=self.harvest,
                            keyframe_manifest_report=preprod / "build-report.json",
                            keyframe_entry_gate=preprod / "entry.json", preprod_reports=preprod,
                            keyframe_submit=preprod / "submit.json", keyframe_harvest_dir=self.root / "harvest")
        return SimpleNamespace(p=p, args=SimpleNamespace(s5_repair_plan=self.plan_path), episode="E67",
                               run=mock.Mock(return_value={"exit_code": 0}), say=mock.Mock(),
                               paid_step=mock.Mock(), max_parallel=6,
                               planned_credits=lambda stage: 124,
                               cost_plan={"price_basis": {"image_credits_per_task": 2}})

    def test_official_stage_refuses_invalid_plan_before_authority_or_paid_step(self):
        npl = importlib.import_module("nalu_pipeline")
        ctx = self.stage_context()
        self.plan["contract_sha256"] = "0" * 64; self.save_plan()
        with mock.patch.object(npl, "previs_gate", return_value={"blocked": False}), \
             mock.patch.object(npl, "s5_keyframes_missing", return_value=[]), \
             mock.patch.object(npl, "ENGINE", self.root), \
             mock.patch.object(npl, "materialize_paid_authorization") as authority, \
             mock.patch.object(self.submitter, "_request") as post:
            result = npl.stage_s5(ctx)
        self.assertEqual(result.status, npl.BLOCKED)
        ctx.run.assert_not_called(); ctx.paid_step.assert_not_called()
        authority.assert_not_called(); post.assert_not_called()

    def test_official_stage_selects_only_explicit_repair_and_keeps_budget_guard(self):
        npl = importlib.import_module("nalu_pipeline")
        ctx = self.stage_context()
        ctx.paid_step.return_value = (npl.HARD_STOP, {"exit_code": 2})
        with mock.patch.object(npl, "previs_gate", return_value={"blocked": False}), \
             mock.patch.object(npl, "s5_keyframes_missing", return_value=[]), \
             mock.patch.object(npl, "ENGINE", self.root), \
             mock.patch.object(npl, "materialize_paid_authorization", return_value=(npl.PASS, self.manifest, {})) as authority, \
             mock.patch.object(self.submitter, "_request") as post:
            result = npl.stage_s5(ctx)
        self.assertEqual(result.status, npl.HARD_STOP)
        self.assertEqual(authority.call_args.kwargs["task_keys"], [self.task["task_key"]])
        argv = ctx.paid_step.call_args.args[0]
        self.assertIn("--task-key", argv)
        self.assertEqual(argv[-1], self.task["task_key"])
        self.assertEqual(ctx.paid_step.call_args.kwargs["planned_credits"], 2)
        self.assertFalse(any("build_keyframe_manifest.py" in str(call) for call in ctx.run.call_args_list))
        post.assert_not_called()

    def test_completed_sticky_repair_resume_has_no_authority_or_paid_call(self):
        npl = importlib.import_module("nalu_pipeline")
        ctx = self.stage_context()
        manifest, _ = self.prepare(); self.put("manifest.json", manifest)
        task = manifest["tasks"][0]
        self.bind_transaction(task, "repair-task-id")
        self.current_image.write_bytes(b"repaired bytes")
        self.put("harvest.json", {"results": [{"task_key": task["task_key"], "task_id": "repair-task-id",
                                               "remote_status": "completed", "sha256": _sha(self.current_image)}]})
        ctx.args.s5_repair_plan = None  # Normal resume must not rebuild the original prompt.
        with mock.patch.object(npl, "previs_gate", return_value={"blocked": False}), \
             mock.patch.object(npl, "s5_keyframes_missing", return_value=[]), \
             mock.patch.object(npl, "ENGINE", self.root), \
             mock.patch.object(npl, "materialize_paid_authorization") as authority, \
             mock.patch.object(npl, "s5_finish_q1", return_value="actual-review-required") as review:
            result = npl.stage_s5(ctx)
        self.assertEqual(result, "actual-review-required")
        authority.assert_not_called(); ctx.paid_step.assert_not_called(); review.assert_called_once()
        self.assertEqual(self.old_prompt.read_text(), "Authored entry. Original execution prompt.")

    def test_pipeline_cli_repair_is_s5_only(self):
        npl = importlib.import_module("nalu_pipeline")
        args = npl.build_parser().parse_args(["run", "--episode", "E67", "--from", "S1", "--until", "S5",
                                              "--s5-repair-plan", str(self.plan_path)])
        with mock.patch.object(npl, "Ctx") as ctx, self.assertRaises(SystemExit):
            npl.cmd_run(args)
        ctx.assert_not_called()


if __name__ == "__main__":
    unittest.main()
