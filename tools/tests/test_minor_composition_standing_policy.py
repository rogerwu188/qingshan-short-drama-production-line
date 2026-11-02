"""Offline fixtures: truthful STRICT camera failure + narrowly delegated admission.

No production/runtime files, provider calls, credentials or image generation.
Only the expensive OCR/identity measurements and subprocess wrapper are fixtures;
the Q1 materialiser, admission gate, SFE writer, pickup and compiler are real.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))
from tools import minor_composition_policy as policy
from tools import shot_media_admission_gate as gate
from tools.grouped_anchor_semantic_contract import validate_start_anchor_semantics
import keyframe_q1_builder as q1
import start_frame_evidence_writer as sfe
import build_nalu_preproduction as preprod
import vlm_review_protocol as vlm

EP, UNIT, SHOT = "E02", "E02-VU-001", "E02-S01-01"


class StandingPolicyFixtures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.image = self.root / "fixture.png"
        self.image.write_bytes(b"synthetic test image, NOT a production review")
        self.asset = policy.file_ref(self.image)
        self.paths = SimpleNamespace(qa_root=self.root / "qa", q1_dir=self.root / "q1",
                                     preprod_reports=self.root / "preprod-reports",
                                     start_frames=self.root / "start-frames.json",
                                     start_frame_evidence_mirror=self.root / "mirror")
        self.source = {"schema": "storyclaw.asset_plan_confirmation_receipt.v1", "status": "CONFIRMED",
                       "episode": EP, "line_owner_id": "test-owner", "verbatim": "fixture delegation",
                       "message_or_event_id": "fixture:explicit-user-delegation"}
        source_ref = self.write("source.json", self.source)
        source_ref.update({k: self.source[k] for k in ("verbatim", "message_or_event_id")})
        self.requests, self.answers, self.submitted = {}, {}, {}
        self.policy = {"schema": policy.SCHEMA, "status": "ACTIVE", "episode": EP,
                       "issuer": "test-owner", "authority_type": policy.AUTHORITY,
                       "human_viewed_asset": False, "source_is_delegation_not_visual_approval": True,
                       "source_receipt": source_ref,
                       "items": [{"unit_id": UNIT, "asset": self.asset, "non_plot_impact": True}]}
        for kind in ("keyframe", "start_frame"):
            self.make_review(kind)
        self.policy_path = self.root / "policy.json"
        self.write("policy.json", self.policy)
        self.env = patch.dict(os.environ, {policy.ENV: str(self.policy_path)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.registry = {"gates": [{"gate_id": g, "parameters": {
            "embedding_cosine_pass_threshold": .45, "canonical_views_min": 3,
            "sample_frames_per_source_min": 1}} for g in policy.GATES]}
        self.registry_path = Path(self.write("registry.json", self.registry)["path"])
        self.expected = {"required_visible_characters": ["Alice"], "required_visible_props": [],
                         "required_space_anchors": ["room", "counter"]}
        self.write("start-frames.json", {"units": [{"unit_id": UNIT, "reference_path": str(self.image)}]})

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return policy.file_ref(path)

    def make_review(self, kind):
        item_id = SHOT if kind == "keyframe" else UNIT
        questionnaire = deepcopy(vlm.QUESTIONNAIRES[kind])
        # Use production questionnaires; creature-only extension remains N/A
        # only if the current questionnaire actually declares that option.
        questionnaire = {k: v for k, v in questionnaire.items() if k in policy.REQUIRED_QUESTIONS[kind]}
        expected = {"required_visible_characters": ["Alice"], "required_visible_character_ids": ["CHAR-A"],
                    "cast": [{"character_id": "CHAR-A", "character": "Alice", "face_visibility": "FULL_FACE_WITH_HEADROOM"}],
                    "required_visible_props": [], "required_space_anchors": ["room", "counter"],
                    "entry_state": "Alice waiting", "forbidden_completion_state": "Alice gone"}
        req_item = {"item_id": item_id, "unit_id": UNIT, "shot_id": SHOT, "expectations": expected,
                    "media": [{"role": "KEYFRAME" if kind == "keyframe" else "START_FRAME_KEYFRAME", **self.asset}]}
        if kind == "start_frame":
            expected.pop("required_visible_character_ids")  # Actual SFE uses names, Q1 carries canonical IDs.
        request = {"schema": "nalu.vlm_review_request.v1", "kind": kind, "episode": EP,
                   "questionnaire": questionnaire, "items": [req_item]}
        req_ref = self.write(kind + "-request.json", request)
        values = {k: "PASS" if "PASS" in v["enum"] else "YES" for k, v in questionnaire.items()}
        values[policy.CAMERA_Q1 if kind == "keyframe" else policy.CAMERA_SFE] = "FAIL" if kind == "keyframe" else "NO"
        if kind == "start_frame":
            values["empty_establishing_frame"] = "NO"
            values["all_required_props_visible"] = "NOT_APPLICABLE"
        item = {"item_id": item_id, "unit_id": UNIT, "media_reviewed": [str(self.image)],
                "media_sha256": [self.asset], "answers": values,
                "observed": {"observed_visible_characters": ["Alice"], "observed_visible_props": [],
                             "observed_space_anchors": ["room", "counter"]},
                "observation": "Synthetic offline fixture with a slightly wider camera framing.",
                "defects": [{"code": "SHOT_SIZE_TOO_WIDE", "severity": "P2", "description": "Slightly wide, no story impact."}]}
        answers = {"schema": "nalu.vlm_review_answers.v1", "request_sha256": req_ref["sha256"],
                   "items": [item]}
        ans_ref = self.write(kind + "-answers.json", answers)
        self.requests[kind], self.answers[kind] = request, answers
        self.policy["items"][0][kind] = {"request": req_ref, "answers": ans_ref}
        submitted = {"schema": "nalu.vlm_review_submitted.v1", "kind": kind, "episode": EP, "questionnaire": questionnaire,
                     "visual_post_qa_profile": "STRICT", "validation": {"status": "PASS"},
                     "request_path": req_ref["path"], "request_sha256": req_ref["sha256"],
                     "answers_path": ans_ref["path"], "answers_sha256": ans_ref["sha256"],
                     "items": [{**deepcopy(item), "request_item": req_item, "verdict": "REJECT"}]}
        self.submitted[kind] = submitted
        self.write(kind + "-submitted.json", submitted)

    def refresh_answers(self, kind):
        ref = self.write(kind + "-answers.json", self.answers[kind])
        self.policy["items"][0][kind]["answers"] = ref
        item = deepcopy(self.answers[kind]["items"][0])
        item.update(request_item=self.requests[kind]["items"][0], verdict="REJECT")
        self.submitted[kind].update(answers_sha256=ref["sha256"], items=[item])
        self.write("policy.json", self.policy)
        self.write(kind + "-submitted.json", self.submitted[kind])

    def bind_submitted(self, kind):
        self.policy["items"][0][kind]["submitted"] = policy.file_ref(self.root / (kind + "-submitted.json"))
        self.write("policy.json", self.policy)

    def use_legacy_media_binding(self):
        for kind in self.answers:
            item = self.answers[kind]["items"][0]
            item.pop("media_sha256")
            item.pop("unit_id")
            item["defects"] = [
                {"severity": "P2", "code": "FRAMING_WIDER_THAN_AUTHORED_MCU", "description": "Slightly wide."},
                {"severity": "P2", "code": "EYELINE_NEAR_CAMERA", "description": "Slight non-story eyeline deviation."}]
            self.refresh_answers(kind)
            self.bind_submitted(kind)

    def materialise_q1(self, identity_decision="PASS", ocr_fail=False):
        crop = self.root / "face-crop.png"
        crop.write_bytes(b"offline synthetic face crop")
        measurement = {"per_keyframe": {SHOT: [{"character_id": "CHAR-A", "decision": identity_decision,
                                                "cosine_vs_locked_plate": .8, "aggregate_median": .8,
                                                "canonical_view_count": 3, "sample_frame_count": 1,
                                                "sample_frame_path": str(crop), "sample_frame_sha256": policy.file_ref(crop)["sha256"]}]},
                       "sample_frames_per_source_achieved_min": 1, "canonical_views_achieved_min": 3}
        report = {"objective_verification": {"method": "INSIGHTFACE_COSINE_V1", "pass_threshold": .45,
                  "decisions": [{"source_id": EP + ":STILL:" + SHOT, "character_id": "CHAR-A",
                                 "decision": identity_decision, "aggregate_median": .8,
                                 "canonical_view_count": 3, "sample_scores": [.8]}]}}
        identity_ref = self.write("identity.json", report)
        measurement.update(engine_report=identity_ref["path"], engine_report_sha256=identity_ref["sha256"])
        ocr_report = {"status": "PASS", "recognitions": []}
        ocr_ref = self.write("ocr.json", ocr_report)
        ocr = {SHOT: {"report": ocr_report, "report_path": ocr_ref["path"],
                      "report_sha256": ocr_ref["sha256"], "exit_code": 3 if ocr_fail else 0}}

        def real_gate(argv, **kwargs):
            request = json.loads(Path(argv[argv.index("--admission") + 1]).read_text())
            result = gate.evaluate(request, self.registry, self.root)
            Path(argv[argv.index("--out") + 1]).write_text(json.dumps(result))
            return SimpleNamespace(returncode=0 if result["status"] == "ADMITTED_WITH_P2" else 2, stdout="", stderr="")

        with patch.object(q1, "ENGINE", self.root), patch.object(q1, "QaPaths", return_value=self.paths), \
             patch.object(q1, "Expectations", return_value=SimpleNamespace(forbidden_terms=lambda: ["phone"])), \
             patch.object(q1, "measure_still_identity", return_value=measurement), \
             patch.object(q1, "still_gate_registry", return_value=self.registry_path), \
             patch.object(q1, "still_identity_policy", return_value=self.registry["gates"][0]["parameters"]), \
             patch.object(q1, "ocr_keyframes", return_value=ocr), patch.object(q1.subprocess, "run", side_effect=real_gate):
            index = q1.materialise(EP, self.submitted["keyframe"], self.root / "keyframe-submitted.json")
        return index["results"][0]

    def materialise_sfe(self):
        with patch.object(sfe, "ENGINE", self.root), patch.object(sfe, "QaPaths", return_value=self.paths), \
             patch.object(sfe, "Expectations"), patch.object(sfe, "line_owner_orders", return_value=([], "")):
            index = sfe.materialise(EP, self.submitted["start_frame"], self.root / "start_frame-submitted.json")
        self.evidence_path = Path(index["units"][0]["evidence_path"])
        return json.loads(self.evidence_path.read_text())

    def pickup(self):
        anchor = {"units": [{"unit_id": UNIT, "reference_image_task_keys": [SHOT],
                             "reference_image_paths": [str(self.image)]}]}
        self.spec = {"cast": [{"character": "Alice"}], "props": [],
                     "space": {"location": "room", "subspace": "counter"},
                     "action": {"start_state": "Alice waiting"},
                     "visual_design": {"still_prompt_contract": "entry only"}}
        editorial = {"shots": [{"shot_id": SHOT, "prompt_spec": self.spec}]}
        return preprod.build_start_frame_contracts(anchor, editorial, self.root)[0]

    def compile(self, contract):
        return validate_start_anchor_semantics(contract, unit_id=UNIT, first_reference=self.asset,
                                               first_prompt_spec=self.spec, camera_plan={},
                                               required_space_anchors=["room", "counter"], root=self.root)

class StandingPolicyTests(StandingPolicyFixtures):
    def test_real_q1_sfe_pickup_compile_preserve_reject_and_false(self):
        row = self.materialise_q1()
        self.assertEqual(row["status"], "ADMITTED_WITH_P2", row)
        self.assertEqual(row["vlm_verdict"], "REJECT")
        raw = json.loads(Path(row["admission_request"]).read_text())
        failed = [r for r in raw["evidence"] if r["gate_id"] in {policy.ACTION_GATE, policy.SCENE_GATE}]
        self.assertTrue(all(r["status"] == "FAIL_NOT_ADMITTED" and r["defect_tier"] == "P2" for r in failed))
        evidence = self.materialise_sfe()
        self.assertEqual(evidence["status"], policy.ADMITTED, evidence)
        self.assertFalse(evidence["camera_start_framing_match"])
        self.assertEqual(evidence["original_review_verdict"], "REJECT")
        self.assertNotIn("line_owner_acceptance", evidence)
        self.assertFalse(evidence["standing_policy_admission"]["human_viewed_asset"])
        compiled = self.compile(self.pickup())
        self.assertEqual(compiled["status"], policy.ADMITTED)
        self.assertFalse(compiled["camera_start_framing_match"])
        for kind in self.answers:
            self.assertEqual(json.loads((self.root / (kind + "-answers.json")).read_text()), self.answers[kind])

    def test_no_config_keeps_strict_reject(self):
        with patch.dict(os.environ):
            os.environ.pop(policy.ENV, None)
            row = self.materialise_q1()
        self.assertEqual(row["status"], "FAIL")
        self.assertNotIn("standing_policy_admission", row)
        self.assertEqual(self.materialise_sfe()["status"], "FAIL")

    def test_near_lens_requires_explicit_non_plot_classification(self):
        for kind in self.answers:
            self.answers[kind]["items"][0]["defects"][0]["code"] = "EYELINE_NEAR_LENS"
            self.refresh_answers(kind)
        self.assertEqual(self.materialise_q1()["status"], "ADMITTED_WITH_P2")
        self.policy["items"][0]["non_plot_impact"] = False
        self.write("policy.json", self.policy)
        self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_equivalent_camera_codes_accept_only_original_p2_scope(self):
        for code in ("FRAMING_WIDER_THAN_AUTHORED_MCU", "EYELINE_NEAR_CAMERA"):
            with self.subTest(code=code):
                for kind in self.answers:
                    self.answers[kind]["items"][0]["defects"][0]["code"] = code
                    self.refresh_answers(kind)
                self.assertEqual(self.materialise_q1()["status"], "ADMITTED_WITH_P2")
                self.assertEqual(self.materialise_sfe()["status"], policy.ADMITTED)

    def test_missing_answer_media_sha_requires_formal_receipt_and_preserves_original_qa(self):
        self.use_legacy_media_binding()
        original = {kind: (self.root / (kind + "-answers.json")).read_bytes() for kind in self.answers}
        row = self.materialise_q1()
        self.assertEqual(row["status"], "ADMITTED_WITH_P2", row)
        evidence = self.materialise_sfe()
        self.assertEqual(evidence["status"], policy.ADMITTED, evidence)
        self.assertFalse(evidence["camera_start_framing_match"])
        self.assertEqual(evidence["original_review_verdict"], "REJECT")
        self.assertEqual(self.compile(self.pickup())["status"], policy.ADMITTED)
        for kind in original:
            self.assertEqual((self.root / (kind + "-answers.json")).read_bytes(), original[kind])
            self.assertNotIn("media_sha256", self.answers[kind]["items"][0])
            binding = self.policy["items"][0][kind]
            ref = binding.pop("submitted")
            self.write("policy.json", self.policy)
            self.assertEqual(self.materialise_q1()["status"], "FAIL")
            binding["submitted"] = ref
            self.write("policy.json", self.policy)

    def test_legacy_binding_rejects_missing_or_drifted_media_and_submitted_bytes(self):
        self.use_legacy_media_binding()
        for kind in self.answers:
            binding = self.policy["items"][0][kind]
            for path in (self.image, self.root / (kind + "-submitted.json")):
                before = path.read_bytes()
                for mutation in ("missing", "sha_drift"):
                    with self.subTest(kind=kind, path=path.name, mutation=mutation):
                        try:
                            if mutation == "missing":
                                path.unlink()
                            else:
                                path.write_bytes(before + b" ")
                            with self.assertRaises(ValueError):
                                policy._review(binding, kind, EP, UNIT, self.asset)
                        finally:
                            path.write_bytes(before)

    def test_legacy_binding_rejects_semantically_invalid_rehashed_receipt(self):
        self.use_legacy_media_binding()
        for kind in self.answers:
            original = deepcopy(self.submitted[kind])
            mutations = [
                lambda s: s.update(schema="not-a-submitted-review"),
                lambda s: s.update(episode="E99"),
                lambda s: s.update(kind="other"),
                lambda s: s.update(validation={"status": "FAIL"}),
                lambda s: s.update(validation={"status": "PASS", "failures": ["bad"]}),
                lambda s: s.update(request_sha256="0" * 64),
                lambda s: s.update(answers_sha256="0" * 64),
                lambda s: s["items"][0].update(verdict="PASS"),
                lambda s: s["items"][0].update(validation_failures=["bad"]),
                lambda s: s["items"][0]["request_item"]["media"][0].update(sha256="0" * 64),
                lambda s: s["items"][0].update(observed={}),
                lambda s: s["items"].append(deepcopy(s["items"][0])),
            ]
            for number, mutate in enumerate(mutations):
                with self.subTest(kind=kind, mutation=number):
                    changed = deepcopy(original)
                    mutate(changed)
                    self.write(kind + "-submitted.json", changed)
                    self.bind_submitted(kind)
                    with self.assertRaises(ValueError):
                        policy._review(self.policy["items"][0][kind], kind, EP, UNIT, self.asset)
            self.write(kind + "-submitted.json", original)
            self.bind_submitted(kind)

    def test_legacy_binding_cannot_replace_explicit_bad_media_sha_or_non_camera_failure(self):
        self.use_legacy_media_binding()
        originals = deepcopy(self.answers)
        for kind in self.answers:
            for value in (None, [], [{**self.asset, "sha256": "0" * 64}]):
                with self.subTest(kind=kind, explicit_media_sha=value):
                    self.answers[kind] = deepcopy(originals[kind])
                    self.answers[kind]["items"][0]["media_sha256"] = value
                    self.refresh_answers(kind)
                    self.bind_submitted(kind)
                    self.assertEqual(self.materialise_q1()["status"], "FAIL")
            camera = policy.CAMERA_Q1 if kind == "keyframe" else policy.CAMERA_SFE
            for key in policy.REQUIRED_QUESTIONS[kind] - {camera, "empty_establishing_frame"}:
                for value in ("FAIL", "UNCERTAIN"):
                    with self.subTest(kind=kind, question=key, value=value):
                        self.answers[kind] = deepcopy(originals[kind])
                        self.answers[kind]["items"][0]["answers"][key] = value
                        self.refresh_answers(kind)
                        self.bind_submitted(kind)
                        self.assertEqual(self.materialise_q1()["status"], "FAIL")
            self.answers[kind] = deepcopy(originals[kind])
            self.refresh_answers(kind)
            self.bind_submitted(kind)
        for decision in ("FAIL", "SWITCH_COVERAGE", "ADMIT_BEST_EFFORT", "UNCERTAIN"):
            with self.subTest(identity_decision=decision):
                self.assertEqual(self.materialise_q1(identity_decision=decision)["status"], "FAIL")
        self.assertEqual(self.materialise_q1(ocr_fail=True)["status"], "FAIL")

    def test_all_other_q1_failures_or_uncertainty_rejected(self):
        original = deepcopy(self.answers["keyframe"])
        for key in policy.REQUIRED_QUESTIONS["keyframe"] - {policy.CAMERA_Q1}:
            for value in ("FAIL", "UNCERTAIN"):
                with self.subTest(question=key, value=value):
                    self.answers["keyframe"] = deepcopy(original)
                    self.answers["keyframe"]["items"][0]["answers"][key] = value
                    self.refresh_answers("keyframe")
                    self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_p0_p1_unknown_defects_and_undeclared_cast_rejected(self):
        original = deepcopy(self.answers["keyframe"])
        for defect in ({"severity": "P1", "code": "SHOT_SIZE_TOO_WIDE"},
                       {"severity": "P0", "code": "SHOT_SIZE_TOO_WIDE"},
                       {"severity": "P2", "code": "EXTRA_PERSON"},
                       {"severity": "P2", "code": "SCREEN_SLOT_VARIATION"},
                       {"severity": "P2", "code": "SHOT_SIZE_TOO_WIDE", "question_ids": ["props_exactly_as_declared"]}):
            with self.subTest(defect=defect):
                self.answers["keyframe"] = deepcopy(original)
                self.answers["keyframe"]["items"][0]["defects"] = [defect]
                self.refresh_answers("keyframe")
                self.assertEqual(self.materialise_q1()["status"], "FAIL")
        self.answers["keyframe"] = original
        self.answers["keyframe"]["items"][0]["observed"]["observed_visible_characters"].append("Unknown")
        self.refresh_answers("keyframe")
        self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_machine_identity_fail_boundary_and_ocr_fail_not_waived(self):
        for decision in ("FAIL", "SWITCH_COVERAGE", "ADMIT_BEST_EFFORT", "UNCERTAIN"):
            with self.subTest(decision=decision):
                row = self.materialise_q1(identity_decision=decision)
                self.assertEqual(row["status"], "FAIL", row)
                self.assertNotIn("standing_policy_admission", row)
        self.assertEqual(self.materialise_q1(ocr_fail=True)["status"], "FAIL")

    def test_source_receipt_cannot_act_as_policy_or_fake_human_approval(self):
        with patch.dict(os.environ, {policy.ENV: str(self.root / "source.json")}):
            self.assertEqual(self.materialise_q1()["status"], "FAIL")
        for key, value in (("human_viewed_asset", True), ("issuer", "somebody-else"),
                           ("source_is_delegation_not_visual_approval", False), ("episode", "E99")):
            with self.subTest(key=key):
                changed = deepcopy(self.policy)
                changed[key] = value
                self.write("policy.json", changed)
                self.assertEqual(self.materialise_q1()["status"], "FAIL")
        for key in ("verbatim", "message_or_event_id", "sha256", "path"):
            with self.subTest(source_field=key):
                changed = deepcopy(self.policy)
                changed["source_receipt"][key] = "not-the-real-source"
                self.write("policy.json", changed)
                self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_wrong_unit_episode_or_media_record_and_policy_revoked_with_rehashed_ref(self):
        row = self.materialise_q1()
        original = row["standing_policy_admission"]
        for key, value in (("unit_id", "E02-VU-099"), ("episode", "E99"), ("human_viewed_asset", True)):
            with self.subTest(key=key):
                record = deepcopy(original)
                record[key] = value
                with self.assertRaises(ValueError):
                    policy.verify_admission(record, episode=EP, unit_id=UNIT, asset_sha256=self.asset["sha256"])
        with self.assertRaises(ValueError):
            policy.verify_admission(original, episode=EP, unit_id=UNIT, asset_sha256="0" * 64)
        self.policy["status"] = "REVOKED"
        ref = self.write("policy.json", self.policy)
        original["policy_receipt"] = ref
        with self.assertRaisesRegex(ValueError, "POLICY_INACTIVE"):
            policy.verify_admission(original, episode=EP, unit_id=UNIT, asset_sha256=self.asset["sha256"])

    def test_source_request_answers_media_and_evidence_sha_tampering_rejected(self):
        row = self.materialise_q1()
        record = row["standing_policy_admission"]
        paths = [self.root / "source.json", self.image, self.root / "keyframe-request.json",
                 self.root / "keyframe-answers.json", self.root / "start_frame-answers.json",
                 self.root / "identity.json", self.root / "ocr.json",
                 Path(record["q1_evidence"][0]["path"])]
        for path in paths:
            with self.subTest(path=path.name):
                before = path.read_bytes()
                try:
                    path.write_bytes(before + b" ")
                    with self.assertRaises(ValueError):
                        policy.verify_admission(record, episode=EP, unit_id=UNIT, asset_sha256=self.asset["sha256"])
                finally:
                    path.write_bytes(before)

    def test_submitted_qa_cannot_be_different_from_bound_answers(self):
        self.submitted["keyframe"]["items"][0]["answers"]["cast_exactly_as_declared"] = "FAIL"
        self.assertEqual(self.materialise_q1()["status"], "FAIL")
        self.submitted["keyframe"]["items"][0]["answers"]["cast_exactly_as_declared"] = "PASS"
        self.materialise_q1()
        self.submitted["start_frame"]["items"][0]["observed"]["observed_visible_characters"] = []
        with self.assertRaisesRegex(ValueError, "SFE_REVIEW_FILE_CONTENT_MISMATCH"):
            self.materialise_sfe()

    def test_sfe_other_gaps_and_uncertainty_never_admitted(self):
        original = deepcopy(self.answers["start_frame"])
        for key, value in (("entry_state_only", "FAIL"), ("space_match", "NO"),
                           ("all_required_characters_visible", "FAIL"), ("all_required_props_visible", "FAIL"),
                           ("empty_establishing_frame", "YES"), (policy.CAMERA_SFE, "UNCERTAIN")):
            with self.subTest(question=key):
                self.answers["start_frame"] = deepcopy(original)
                self.answers["start_frame"]["items"][0]["answers"][key] = value
                self.refresh_answers("start_frame")
                self.assertEqual(self.materialise_q1()["status"], "FAIL")
                self.assertEqual(self.materialise_sfe()["status"], "FAIL")

    def test_revocation_blocks_pickup_compile_and_submission_precheck(self):
        row = self.materialise_q1()
        self.materialise_sfe()
        contract = self.pickup()
        self.compile(contract)
        self.policy["status"] = "REVOKED"
        self.write("policy.json", self.policy)
        self.assertTrue(self.pickup()["status"].startswith("BLOCKED"))
        with self.assertRaises(ValueError):
            self.compile(contract)
        result = gate.precheck_submission_inputs(
            {"episode": EP, "unit_id": UNIT, "media_stage": "VIDEO", "canonical_characters": [],
             "canonical_props": [], "require_semantic_anchor_evidence": True,
             "start_frame_admission_ref": row["admission_result"], "exact_first_frame_sha256": self.asset["sha256"]},
            root=self.root)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("Q1_STANDING_POLICY_INVALID", json.dumps(result))

    def test_compiler_rejects_record_and_observation_drift(self):
        self.materialise_q1()
        evidence = self.materialise_sfe()
        contract = self.pickup()
        for key, value in (("space_match", False), ("empty_establishing_frame", True),
                           ("observed_visible_characters", []), ("reference_sha256", "0" * 64)):
            with self.subTest(key=key):
                changed = deepcopy(contract)
                changed[key] = value
                with self.assertRaises(ValueError):
                    self.compile(changed)
        evidence["standing_policy_admission"]["human_viewed_asset"] = True
        self.evidence_path.write_text(json.dumps(evidence))
        with self.assertRaises(ValueError):
            self.compile(contract)


class ReviewedNonPlotPolicyTests(StandingPolicyFixtures):
    def setUp(self):
        super().setUp()
        self.prepare_non_plot()

    def prepare_non_plot(self, variant="edge"):
        self.policy["schema"] = policy.NON_PLOT_SCHEMA
        crop = self.root / "face-crop.png"
        crop.write_bytes(b"offline synthetic face crop")
        contract = {"episode": EP, "shots": [{"shot_id": SHOT, "prompt_spec": {"cast": [
            {"character_id": "CHAR-A", "character": "Alice", "first_frame_visible": True}]}}]}
        label = "UNDECLARED:background passerby" if variant == "background" else "UNDECLARED:right blurred shoulder"
        review = {"reviewed_by": "offline-fixture-agent", "human_viewed_asset": False,
                  "asset_sha256": self.asset["sha256"], "source_contract": self.write("contract.json", contract),
                  "source_contract_shot_id": SHOT, "future_video_behavior_verified": False,
                  "must_recheck_in_video": sorted(policy.VIDEO_RECHECKS),
                  "declared_subjects": [{"character_id": "CHAR-A", "character": "Alice", "face_observed": True,
                      "identity_measurement_decision": "PASS", "measurement": {
                          "character_id": "CHAR-A", "decision": "PASS", "cosine_vs_locked_plate": .8,
                          "aggregate_median": .8, "canonical_view_count": 3, "sample_frame_count": 1,
                          "sample_frame_path": str(crop), "sample_frame_sha256": policy.file_ref(crop)["sha256"],
                          "output_sha256": self.asset["sha256"], "entity_id": "CHAR-A"}}],
                  "incidental_presence": [{"observed_label": label,
                      "visibility": "BACKGROUND_EXTRA" if variant == "background" else "SHOULDER_ONLY",
                      "region": "right edge" if variant != "background" else "distant background",
                      "actual_pixels_observed": "Synthetic fixture only; anonymous partial presence.",
                      "named_identity": "UNVERIFIED", "story_role": "NON_PLOT",
                      "speech_and_action": "NOT_VERIFIED_IN_STILL"}]}
        self.policy["items"][0]["non_plot_review"] = review
        for kind in self.answers:
            answer = self.answers[kind]["items"][0]
            qa = answer["answers"]
            if kind == "keyframe":
                qa[policy.CAST_Q1], qa[policy.IDENTITY_Q1] = "FAIL", "UNCERTAIN"
            answer["observed"]["observed_visible_characters"] = ["Alice", label]
            incidental_code = "UNDECLARED_VISIBLE_PERSON" if variant == "background" else "UNDECLARED_FOREGROUND_PERSON"
            codes = [incidental_code]
            if variant == "background":
                qa[policy.CAMERA_Q1 if kind == "keyframe" else policy.CAMERA_SFE] = "PASS" if kind == "keyframe" else "YES"
                codes.append("GROUND_WEATHER_MISMATCH")
                if kind == "keyframe":
                    qa["lighting_palette_and_time_match"] = "FAIL"
            elif variant == "wardrobe":
                codes.append("ROBE_DAMAGE_LOCATION_DRIFT")
                if kind == "keyframe":
                    qa["wardrobe_matches_bible"] = "FAIL"
            answer["defects"] = [{"code": c, "severity": "P2", "description": "Original fixture defect."} for c in codes]
            accepted = []
            for code in codes:
                if kind == "keyframe":
                    covered = policy.NON_PLOT_QUESTIONS[code] & {k for k, v in qa.items() if v in {"FAIL", "UNCERTAIN"}}
                else:
                    covered = {policy.CAMERA_SFE} if code == incidental_code and qa[policy.CAMERA_SFE] == "NO" else set()
                accepted.append({"code": code, "severity": "P2", "covered_questions": sorted(covered),
                                 "non_plot_impact_reason": "Fixture review: no changed story role or missing subject."})
            self.policy["items"][0][kind]["non_plot_classification"] = {
                "observed_facts": "Original face remains visible; extra presence is not identified as a named character.",
                "accepted_defects": accepted}
        self.save_reviews()

    def save_reviews(self):
        for kind in self.answers:
            self.refresh_answers(kind)
            self.bind_submitted(kind)
        self.write("policy.json", self.policy)

    def test_edge_background_and_wardrobe_real_consumers_preserve_identity_fail(self):
        for variant in ("edge", "background", "wardrobe"):
            with self.subTest(variant=variant):
                self.prepare_non_plot(variant)
                before = {k: (self.root / (k + "-answers.json")).read_bytes() for k in self.answers}
                row = self.materialise_q1()
                self.assertEqual(row["status"], "ADMITTED_WITH_P2", row)
                self.assertEqual(row["vlm_verdict"], "REJECT")
                request = json.loads(Path(row["admission_request"]).read_text())
                identity = next(r for r in request["evidence"] if r["gate_id"] == policy.ID_GATE)
                self.assertEqual(identity["status"], "FAIL_NOT_ADMITTED")
                self.assertEqual(identity["policy_admission_status"], policy.ADMITTED)
                payload = json.loads(Path(identity["evidence_path"]).read_text())
                self.assertEqual(payload["objective_verification"]["decision"], "FAIL")
                self.assertEqual(payload["objective_verification"]["checks"][1]["answer"], "UNCERTAIN")
                self.assertEqual(payload["objective_verification"]["decisions"][0]["decision"], "PASS")
                evidence = self.materialise_sfe()
                self.assertEqual(evidence["status"], policy.ADMITTED, evidence)
                self.assertEqual(evidence["camera_start_framing_match"], variant == "background")
                self.assertEqual(self.compile(self.pickup())["status"], policy.ADMITTED)
                self.assertFalse(evidence["standing_policy_admission"]["human_viewed_asset"])
                self.assertNotIn("line_owner_acceptance", evidence)
                for kind in self.answers:
                    self.assertEqual((self.root / (kind + "-answers.json")).read_bytes(), before[kind])
                # Restore a clean source fixture for the next variant.
                self.answers["keyframe"]["items"][0]["answers"]["lighting_palette_and_time_match"] = "PASS"
                self.answers["keyframe"]["items"][0]["answers"][policy.CAMERA_Q1] = "FAIL"
                self.answers["start_frame"]["items"][0]["answers"][policy.CAMERA_SFE] = "NO"

    def test_original_camera_schema_never_admits_incidental_cast(self):
        self.policy["schema"] = policy.SCHEMA
        self.write("policy.json", self.policy)
        self.assertEqual(self.materialise_q1()["status"], "FAIL")
        with patch.dict(os.environ):
            os.environ.pop(policy.ENV)
            self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_background_original_sfe_pass_with_p2_is_not_rewritten_as_reject(self):
        self.prepare_non_plot("background")
        self.submitted["start_frame"]["items"][0]["verdict"] = "PASS_WITH_P2"
        self.write("start_frame-submitted.json", self.submitted["start_frame"])
        self.bind_submitted("start_frame")
        self.assertEqual(self.materialise_q1()["status"], "ADMITTED_WITH_P2")
        evidence = self.materialise_sfe()
        self.assertEqual(evidence["status"], policy.ADMITTED, evidence)
        self.assertEqual(evidence["original_review_verdict"], "PASS_WITH_P2")
        self.assertEqual(evidence["blockers"], [])
        self.assertEqual(self.compile(self.pickup())["status"], policy.ADMITTED)
        self.policy["status"] = "REVOKED"
        self.write("policy.json", self.policy)
        self.assertEqual(self.materialise_sfe()["status"], "FAIL")

    def test_exact_existing_edge_codes_with_camera_synonyms(self):
        for code in sorted(policy.INCIDENTAL_CODES - {"UNDECLARED_VISIBLE_PERSON"}):
            self.prepare_non_plot()
            for kind in self.answers:
                self.answers[kind]["items"][0]["defects"][0]["code"] = code
                self.policy["items"][0][kind]["non_plot_classification"]["accepted_defects"][0]["code"] = code
                camera_code = "FRAMING_WIDER_THAN_AUTHORED_MCU"
                self.answers[kind]["items"][0]["defects"].append({"code": camera_code, "severity": "P2"})
                self.policy["items"][0][kind]["non_plot_classification"]["accepted_defects"].append({
                    "code": camera_code, "severity": "P2", "non_plot_impact_reason": "Fixture: only wider framing.",
                    "covered_questions": [policy.CAMERA_Q1 if kind == "keyframe" else policy.CAMERA_SFE]})
            self.save_reviews()
            self.assertEqual(self.materialise_q1()["status"], "ADMITTED_WITH_P2")

    def test_declared_measurement_and_source_contract_scope_must_match(self):
        original = deepcopy(self.policy)
        for mutate in (lambda r: r.update(source_contract_shot_id="OTHER-SHOT"),
                       lambda r: r["declared_subjects"][0].update(character_id="CHAR-WRONG"),
                       lambda r: r["declared_subjects"][0].update(face_observed=False),
                       lambda r: r["declared_subjects"][0]["measurement"].update(aggregate_median=.99),
                       lambda r: r.update(future_video_behavior_verified=True),
                       lambda r: r.update(must_recheck_in_video=[])):
            self.policy = deepcopy(original)
            mutate(self.policy["items"][0]["non_plot_review"])
            self.write("policy.json", self.policy)
            self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_wrong_face_missing_subject_and_unclassified_answers_rejected(self):
        originals = deepcopy(self.answers)
        for kind, key, value in (("keyframe", policy.IDENTITY_Q1, "FAIL"),
                                 ("keyframe", "shows_entry_state_only", "FAIL"),
                                 ("keyframe", "props_exactly_as_declared", "FAIL"),
                                 ("keyframe", "no_p0_defect_present", "FAIL"),
                                 ("keyframe", "no_anachronism_from_closed_set", "FAIL"),
                                 ("keyframe", policy.CAMERA_Q1, "UNCERTAIN"),
                                 ("start_frame", "all_required_characters_visible", "FAIL"),
                                 ("start_frame", "entry_state_only", "FAIL"),
                                 ("start_frame", "space_match", "NO")):
            with self.subTest(kind=kind, question=key, value=value):
                self.answers = deepcopy(originals)
                self.answers[kind]["items"][0]["answers"][key] = value
                self.save_reviews()
                self.assertEqual(self.materialise_q1()["status"], "FAIL")
        for kind in self.answers:
            self.answers = deepcopy(originals)
            self.answers[kind]["items"][0]["observed"]["observed_visible_characters"].remove("Alice")
            self.save_reviews()
            self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_identity_boundary_and_period_engine_failures_rejected(self):
        for decision in ("FAIL", "SWITCH_COVERAGE", "ADMIT_BEST_EFFORT", "UNCERTAIN"):
            with self.subTest(decision=decision):
                self.assertEqual(self.materialise_q1(identity_decision=decision)["status"], "FAIL")
        self.assertEqual(self.materialise_q1(ocr_fail=True)["status"], "FAIL")

    def test_p0_p1_unknown_defect_and_uncovered_failure_rejected(self):
        original = deepcopy(self.answers)
        for kind in self.answers:
            for field, value in (("severity", "P0"), ("severity", "P1"), ("code", "WRONG_FACE"), ("code", "UNKNOWN_P2")):
                with self.subTest(kind=kind, field=field, value=value):
                    self.answers = deepcopy(original)
                    self.answers[kind]["items"][0]["defects"][0][field] = value
                    self.save_reviews()
                    self.assertEqual(self.materialise_q1()["status"], "FAIL")
        self.answers = original
        self.policy["items"][0]["keyframe"]["non_plot_classification"]["accepted_defects"][0]["covered_questions"] = [policy.CAMERA_Q1]
        self.save_reviews()
        self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_named_or_story_participant_or_unobserved_presence_not_admitted(self):
        original = deepcopy(self.policy)
        for field, value in (("named_identity", "Bob"), ("story_role", "ATTACKER"), ("visibility", "VISIBLE_WRONG_FACE"),
                             ("actual_pixels_observed", ""), ("speech_and_action", "VERIFIED_SILENT")):
            with self.subTest(field=field):
                self.policy = deepcopy(original)
                self.policy["items"][0]["non_plot_review"]["incidental_presence"][0][field] = value
                self.write("policy.json", self.policy)
                self.assertEqual(self.materialise_q1()["status"], "FAIL")
        self.policy = deepcopy(original)
        self.policy["items"][0]["non_plot_review"]["human_viewed_asset"] = True
        self.write("policy.json", self.policy)
        self.assertEqual(self.materialise_q1()["status"], "FAIL")

    def test_source_contract_media_and_measurement_sha_drift_rejected(self):
        record = self.materialise_q1()["standing_policy_admission"]
        for path in (self.image, self.root / "source.json", self.root / "contract.json", self.root / "identity.json", self.root / "face-crop.png",
                     self.root / "keyframe-submitted.json", self.root / "start_frame-answers.json"):
            with self.subTest(path=path.name):
                before = path.read_bytes()
                try:
                    path.write_bytes(before + b" ")
                    with self.assertRaises(ValueError):
                        policy.verify_admission(record, episode=EP, unit_id=UNIT, asset_sha256=self.asset["sha256"])
                finally:
                    path.write_bytes(before)

    def test_technical_and_registry_failures_cannot_be_accepted_as_p2(self):
        row = self.materialise_q1()
        request = json.loads(Path(row["admission_request"]).read_text())
        for status in ("FAIL", "UNKNOWN", "PASS", None):
            changed = deepcopy(request)
            changed["technical_qa"]["status"] = status
            self.assertEqual(gate.evaluate(changed, self.registry, self.root)["status"], "FAIL")
        registry = deepcopy(self.registry)
        for item in registry["gates"]:
            if item["gate_id"] == policy.ID_GATE:
                item["parameters"]["embedding_cosine_pass_threshold"] = .9
        self.assertEqual(gate.evaluate(request, registry, self.root)["status"], "FAIL")
        changed = deepcopy(request)
        source = next(r for r in changed["evidence"] if r["gate_id"] == policy.ID_GATE)
        copied = self.write("unbound-identity-evidence.json", json.loads(Path(source["evidence_path"]).read_text()))
        source.update(evidence_path=copied["path"], evidence_sha256=copied["sha256"])
        self.assertEqual(gate.evaluate(changed, self.registry, self.root)["status"], "FAIL")

    def test_revocation_still_blocks_existing_sfe_compiler_and_submission_precheck(self):
        row = self.materialise_q1()
        self.materialise_sfe()
        contract = self.pickup()
        self.compile(contract)
        self.policy["status"] = "REVOKED"
        self.write("policy.json", self.policy)
        self.assertTrue(self.pickup()["status"].startswith("BLOCKED"))
        with self.assertRaises(ValueError):
            self.compile(contract)
        result = gate.precheck_submission_inputs(
            {"episode": EP, "unit_id": UNIT, "media_stage": "VIDEO", "canonical_characters": [],
             "canonical_props": [], "require_semantic_anchor_evidence": True,
             "start_frame_admission_ref": row["admission_result"], "exact_first_frame_sha256": self.asset["sha256"]}, root=self.root)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("Q1_STANDING_POLICY_INVALID", json.dumps(result))

    def test_unknown_machine_failure_and_coverage_gap_rejected_on_reconsumption(self):
        record = self.materialise_q1()["standing_policy_admission"]
        original_ref = next(r for r in record["q1_evidence"] if r["gate_id"] == policy.ID_GATE)
        path = Path(original_ref["path"])
        original = json.loads(path.read_text())
        for mutate in (lambda v: v["failures"].append("UNKNOWN_DETECTOR_FAILURE"),
                       lambda v: v.update(decisions=[]),
                       lambda v: v.update(canonical_characters=[]),
                       lambda v: v["decisions"][0].update(aggregate_median=.2)):
            changed = deepcopy(original)
            mutate(changed["objective_verification"])
            path.write_text(json.dumps(changed))
            original_ref.update(policy.file_ref(path))
            with self.assertRaises(ValueError):
                policy.verify_admission(record, episode=EP, unit_id=UNIT, asset_sha256=self.asset["sha256"])


if __name__ == "__main__":
    unittest.main()
