import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.shot_media_admission_gate import (
    KEYFRAME_REQUIRED_GATES,
    P0_OBJECTIVE_GATES,
    P0_OBJECTIVE_METHODS,
    NO_CHARACTER_IDENTITY_METHOD,
    VIDEO_REQUIRED_GATES,
    aggregate_template_defects,
    compute_input_template_id,
    evaluate,
    precheck_submission_inputs,
    population_scope_from_q1,
    validate_retry_change,
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ShotMediaAdmissionGateTests(unittest.TestCase):
    def setUp(self):
        self.registry = {"gates": [
            {"gate_id": value, "parameters": {
                "canonical_views_min": 3,
                "sample_frames_per_source_min": 3,
                "embedding_cosine_pass_threshold": 0.45,
            } if value == "CHARACTER-IDENTITY-ADMISSION" else {}}
            for value in VIDEO_REQUIRED_GATES
        ]}

    def fixture(self, root: Path, kind="KEYFRAME_VIDEO_SUBMIT"):
        asset = root / "asset.png"
        asset.write_bytes(b"exact-media")
        asset_sha = digest(asset)
        required = KEYFRAME_REQUIRED_GATES if kind == "KEYFRAME_VIDEO_SUBMIT" else VIDEO_REQUIRED_GATES
        evidence = []
        for index, gate_id in enumerate(required):
            report = root / f"evidence-{index}.json"
            report_payload = {"gate_id": gate_id, "status": "PASS"}
            if gate_id in P0_OBJECTIVE_GATES:
                verification = {
                    "method": P0_OBJECTIVE_METHODS[gate_id],
                    "decision": "PASS",
                    "checks": [{"question": "closed", "answer": "PASS"}],
                }
                if gate_id == "CHARACTER-IDENTITY-ADMISSION":
                    verification.update({
                        "pass_threshold": 0.45,
                        "canonical_views_min": 3,
                        "sample_frames_per_source_min": 3,
                        "decisions": [{"character_id": "CHAR-A", "decision": "PASS"}],
                    })
                report_payload["objective_verification"] = verification
            report.write_text(json.dumps(report_payload), encoding="utf-8")
            evidence.append({
                "gate_id": gate_id,
                "status": "PASS",
                "reviewed_asset_sha256": asset_sha,
                "evidence_path": str(report),
                "evidence_sha256": digest(report),
                "original_resolution_review": index == 0,
                "reviewer_type": "HUMAN_AND_AI" if gate_id in P0_OBJECTIVE_GATES else "AI_VISUAL",
            })
        payload = {
            "kind": kind,
            "asset_path": str(asset),
            "asset_sha256": asset_sha,
            "evidence": evidence,
        }
        if kind == "VIDEO_ASSEMBLY":
            payload["technical_qa"] = {
                "status": "TECHNICAL_PASS_CONTENT_UNREVIEWED",
                "reviewed_asset_sha256": asset_sha,
            }
        return payload

    def test_keyframe_requires_exact_sha_registered_content_admission(self):
        with TemporaryDirectory() as directory:
            report = evaluate(self.fixture(Path(directory)), self.registry, Path(directory))
            self.assertEqual(report["status"], "ADMITTED", report["failures"])
            self.assertEqual(report["downstream_status"], "ADMITTED_FOR_VIDEO_SUBMIT")

    def test_cosmetic_conditional_admission_preserves_failed_evidence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self.fixture(root)
            row = next(r for r in payload['evidence']
                       if r['gate_id'] == 'ACTION-SHOT-DESIGN-AND-STATE-HANDOFF')
            path = Path(row['evidence_path'])
            evidence = json.loads(path.read_text())
            evidence['status'] = 'FAIL_NOT_ADMITTED'
            evidence['objective_verification']['decision'] = 'FAIL'
            evidence['objective_verification']['checks'] = [
                {'question': 'screen slot', 'answer': 'FAIL'}]
            path.write_text(json.dumps(evidence))
            row.update(status='FAIL_NOT_ADMITTED', evidence_sha256=digest(path),
                       defect_tier='P2', p2_within_budget=True,
                       qa_status='ADVISORY', automatic_paid_regeneration=False)
            report = evaluate(payload, self.registry, root)
            self.assertEqual(report['status'], 'ADMITTED_WITH_P2', report['failures'])
            self.assertIn(row['gate_id'], report['conditional_p2_registered_gates'])
            self.assertNotIn(row['gate_id'], report['passing_registered_gates'])
            self.assertEqual(json.loads(path.read_text())['objective_verification']['decision'], 'FAIL')

    def test_identity_evidence_must_cover_every_declared_character(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory))
            identity = next(
                row for row in payload["evidence"]
                if row["gate_id"] == "CHARACTER-IDENTITY-ADMISSION"
            )
            evidence_path = Path(identity["evidence_path"])
            evidence_payload = json.loads(evidence_path.read_text(encoding="utf-8"))
            evidence_payload["objective_verification"]["canonical_characters"] = ["CHAR-A", "CHAR-B"]
            evidence_path.write_text(json.dumps(evidence_payload), encoding="utf-8")
            identity["evidence_sha256"] = digest(evidence_path)
            report = evaluate(payload, self.registry, Path(directory))
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any(
                "p0_identity_canonical_character_coverage_incomplete" in row
                for row in report["failures"]
            ))

    def test_advisory_and_unregistered_metric_cannot_admit_or_block(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory))
            payload["evidence"][0]["status"] = "ADVISORY_NOT_A_GATE"
            payload["evidence"].append({"gate_id": "PELVIS-PIXEL-RATIO", "status": "FAIL"})
            report = evaluate(payload, self.registry, Path(directory))
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("advisory_not_admission" in row for row in report["diagnostics"]))
            self.assertTrue(any("unregistered_gate_downgraded" in row for row in report["diagnostics"]))
            self.assertFalse(any("PELVIS-PIXEL-RATIO" in row for row in report["failures"]))

    def test_technical_pass_alone_never_admits_video(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory), "VIDEO_ASSEMBLY")
            payload["evidence"] = []
            report = evaluate(payload, self.registry, Path(directory))
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("required_registered_gate_not_pass" in row for row in report["failures"]))

    def test_video_requires_honest_technical_status(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory), "VIDEO_ASSEMBLY")
            payload["technical_qa"]["status"] = "PASS_ALL_QA"
            report = evaluate(payload, self.registry, Path(directory))
            self.assertIn("technical_qa_status_missing_or_dishonest", report["failures"])

    def test_genuine_line_owner_acceptance_admits_a_raw_technical_fail(self):
        # nalu D-72 extended to Q2 (2026-09-25): a Roger GATE_FAIL_ACCEPTANCE order,
        # already verified once upstream by post_generation_qa_runner via
        # roger_gate_acceptance.find_acceptance, must also clear this gate — sha-
        # bound to THIS exact asset, never a blanket waiver.
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory), "VIDEO_ASSEMBLY")
            asset_sha = payload["asset_sha256"]
            payload["technical_qa"]["status"] = "TECHNICAL_FAIL"
            payload["technical_qa"]["line_owner_acceptance"] = {
                "self_issued": False, "issued_by": "Roger",
                "media_sha256": asset_sha, "media_sha256_bound_by_order": asset_sha,
                "order_seq": 5, "order_id": "ROGER-20260925-E08-POST-GENERATION-QA-ADMISSION-SEQ005",
            }
            report = evaluate(payload, self.registry, Path(directory))
            self.assertNotIn("technical_qa_status_missing_or_dishonest", report["failures"])
            self.assertEqual(report["status"], "ADMITTED", report["failures"])

    def test_line_owner_acceptance_bound_to_a_different_asset_is_refused(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory), "VIDEO_ASSEMBLY")
            payload["technical_qa"]["status"] = "TECHNICAL_FAIL"
            other_sha = "b" * 64
            payload["technical_qa"]["line_owner_acceptance"] = {
                "self_issued": False, "issued_by": "Roger",
                "media_sha256": other_sha, "media_sha256_bound_by_order": other_sha,
                "order_seq": 5, "order_id": "ROGER-20260925-...",
            }
            report = evaluate(payload, self.registry, Path(directory))
            self.assertIn("technical_qa_status_missing_or_dishonest", report["failures"])

    def test_self_issued_acceptance_is_refused(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory), "VIDEO_ASSEMBLY")
            asset_sha = payload["asset_sha256"]
            payload["technical_qa"]["status"] = "TECHNICAL_FAIL"
            payload["technical_qa"]["line_owner_acceptance"] = {
                "self_issued": True, "issued_by": "Roger",
                "media_sha256": asset_sha, "media_sha256_bound_by_order": asset_sha,
                "order_seq": 5, "order_id": "ROGER-20260925-...",
            }
            report = evaluate(payload, self.registry, Path(directory))
            self.assertIn("technical_qa_status_missing_or_dishonest", report["failures"])

    def test_unrelated_evidence_payload_cannot_be_wrapped_as_pass(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory))
            evidence = Path(payload["evidence"][0]["evidence_path"])
            evidence.write_text(json.dumps({"gate_id": "OTHER-GATE", "status": "PASS"}), encoding="utf-8")
            payload["evidence"][0]["evidence_sha256"] = digest(evidence)
            report = evaluate(payload, self.registry, Path(directory))
            self.assertTrue(any("evidence_gate_id_mismatch" in value for value in report["failures"]))

    def test_precheck_blocks_missing_canonical_anchor(self):
        task = {
            "canonical_characters": ["CHAR-A", "CHAR-B"],
            "canonical_props": ["PROP-X"],
            "reference_image_sequence": [
                {"role": "character", "entity_id": "CHAR-A", "path": "a.png"},
                {"role": "prop", "entity_id": "PROP-X", "path": "x.png"},
            ],
        }
        report = precheck_submission_inputs(task)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["failure_code"], "MISSING_ANCHOR_FOR_CANONICAL_ENTITY")
        self.assertEqual(report["missing_characters"], ["CHAR-B"])

    def test_precheck_accepts_every_canonical_anchor(self):
        task = {
            "canonical_characters": ["CHAR-A"],
            "canonical_props": ["PROP-X"],
            "reference_image_sequence": [
                {"role": "character", "entity_id": "CHAR-A", "path": "a.png"},
                {"role": "prop", "entity_id": "PROP-X", "path": "x.png"},
            ],
        }
        self.assertEqual(precheck_submission_inputs(task)["status"], "PASS")

    def test_offscreen_voice_ledger_does_not_require_a_visible_face(self):
        task = {"canonical_characters": ["CHAR-A"],
                "reference_image_sequence": [{"role": "character", "entity_id": "CHAR-A", "path": "a.png"}],
                "blocking": {"characters": [{"character_id": "CHAR-A"}, {"character_id": "CHAR-VOICE"}]},
                "action_end_blocking": {"characters": [{"character_id": "CHAR-VOICE"}]},
                "ordered_prompt_specs": [{"cast": [{"character_id": "CHAR-VOICE", "face_visibility": "OFFSCREEN_VOICE_ONLY"}]}]}
        self.assertEqual(precheck_submission_inputs(task)["status"], "PASS")
        task["canonical_characters"].append("CHAR-VOICE")
        self.assertEqual(precheck_submission_inputs(task)["missing_characters"], ["CHAR-VOICE"])
        task["canonical_characters"].pop()
        task["ordered_prompt_specs"].append({"cast": [{"character_id": "CHAR-VOICE", "face_visibility": "VISIBLE"}]})
        self.assertEqual(precheck_submission_inputs(task)["missing_characters"], ["CHAR-VOICE"])
        task["ordered_prompt_specs"] = []
        self.assertEqual(precheck_submission_inputs(task)["missing_characters"], ["CHAR-VOICE"])

    def test_semantic_keyframe_policy_rejects_label_only_contact_sheet(self):
        task = {
            "media_stage": "KEYFRAME",
            "require_semantic_anchor_evidence": True,
            "canonical_characters": ["CHAR-A"],
            "reference_image_sequence": [
                {"role": "character", "entity_id": "CHAR-A", "path": "contact-sheet.png"}
            ],
        }
        report = precheck_submission_inputs(task)
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("SEMANTIC_ANCHOR_EVIDENCE_MISSING", report["failures"])

    def test_semantic_keyframe_policy_accepts_exact_source_and_qa(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "native.png"
            qa = root / "qa.json"
            source.write_bytes(b"native")
            qa.write_text("{}", encoding="utf-8")
            task = {
                "media_stage": "KEYFRAME",
                "require_semantic_anchor_evidence": True,
                "canonical_props": ["PROP-X"],
                "reference_image_sequence": [{
                    "role": "prop", "entity_id": "PROP-X", "path": str(source),
                    "sha256": digest(source), "qa_report": str(qa),
                    "asset_origin": "CANONICAL_PROP_REGISTRY",
                }],
            }
            self.assertEqual(precheck_submission_inputs(task, root=root)["status"], "PASS")

    def test_semantic_video_policy_requires_q1_exact_sha(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            frame = root / "frame.png"
            frame.write_bytes(b"frame")
            frame_sha = digest(frame)
            q1 = root / "q1.json"
            q1.write_text(json.dumps({
                "status": "ADMITTED", "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "asset_sha256": frame_sha,
            }), encoding="utf-8")
            task = {
                "media_stage": "VIDEO", "require_semantic_anchor_evidence": True,
                "canonical_characters": ["CHAR-A"], "exact_first_frame_sha256": frame_sha,
                "start_frame_admission_ref": str(q1),
                "reference_image_sequence": [
                    {"role": "character", "entity_id": "CHAR-A", "path": str(frame)}
                ],
            }
            self.assertEqual(precheck_submission_inputs(task, root=root)["status"], "PASS")

    def test_e57_video_rejects_start_frame_without_population_scope_evidence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            frame = root / "frame.png"
            frame.write_bytes(b"frame")
            frame_sha = digest(frame)
            q1 = root / "q1.json"
            q1.write_text(json.dumps({
                "status": "ADMITTED", "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "asset_sha256": frame_sha,
            }), encoding="utf-8")
            task = {
                "episode": "E57", "media_stage": "VIDEO", "require_semantic_anchor_evidence": True,
                "canonical_characters": ["CHAR-A"], "exact_first_frame_sha256": frame_sha,
                "start_frame_admission_ref": str(q1),
                "provider_scope_projection": {"visible_living_entity_instance_total": 1},
                "reference_image_sequence": [
                    {"role": "character", "entity_id": "CHAR-A", "path": str(frame)}
                ],
            }
            report = precheck_submission_inputs(task, root=root)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("Q1_POPULATION_SCOPE_VERIFICATION_MISSING", report["failures"])

    def test_e57_video_accepts_exact_population_scope_evidence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            frame = root / "frame.png"
            frame.write_bytes(b"frame")
            frame_sha = digest(frame)
            q1 = root / "q1.json"
            q1.write_text(json.dumps({
                "status": "ADMITTED", "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "asset_sha256": frame_sha,
                "population_scope_verification": {
                    "schema": "qingshan.exact_output_population_scope_verification.v1",
                    "status": "PASS", "reviewed_asset_sha256": frame_sha,
                    "expected_visible_living_entity_count": 1,
                    "observed_visible_living_entity_count": 1,
                    "observed_unbound_living_entity_count": 0,
                },
            }), encoding="utf-8")
            task = {
                "episode": "E57", "media_stage": "VIDEO", "require_semantic_anchor_evidence": True,
                "canonical_characters": ["CHAR-A"], "exact_first_frame_sha256": frame_sha,
                "start_frame_admission_ref": str(q1),
                "provider_scope_projection": {"visible_living_entity_instance_total": 1},
                "reference_image_sequence": [
                    {"role": "character", "entity_id": "CHAR-A", "path": str(frame)}
                ],
            }
            self.assertEqual(precheck_submission_inputs(task, root=root)["status"], "PASS")

    def test_physical_video_requires_exact_action_role_verification(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            frame = root / "frame.png"
            frame.write_bytes(b"physical-frame")
            frame_sha = digest(frame)
            q1 = root / "q1.json"
            q1.write_text(json.dumps({
                "status": "ADMITTED",
                "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "asset_sha256": frame_sha,
            }), encoding="utf-8")
            task = {
                "media_stage": "VIDEO",
                "require_semantic_anchor_evidence": True,
                "require_exact_output_action_role_evidence": True,
                "canonical_characters": ["CHAR-A"],
                "exact_first_frame_sha256": frame_sha,
                "start_frame_admission_ref": str(q1),
                "reference_image_sequence": [
                    {"role": "character", "entity_id": "CHAR-A", "path": str(frame)}
                ],
            }
            report = precheck_submission_inputs(task, root=root)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("Q1_ACTION_ROLE_VERIFICATION_MISSING", report["failures"])

    def test_physical_video_accepts_exact_action_role_verification(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            frame = root / "frame.png"
            frame.write_bytes(b"physical-frame")
            frame_sha = digest(frame)
            q1 = root / "q1.json"
            q1.write_text(json.dumps({
                "status": "ADMITTED",
                "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "asset_sha256": frame_sha,
                "action_role_verification": {
                    "schema": "qingshan.exact_output_action_role_verification.v1",
                    "status": "PASS",
                    "reviewed_asset_sha256": frame_sha,
                    "interaction_state": "PRE_CONTACT",
                    "initiator_entity_id": "CHAR-ATTACKER",
                    "target_entity_id": "CHAR-A",
                    "prop_ownership": [{
                        "prop_id": "PROP-KNIFE",
                        "owner_entity_id": "CHAR-ATTACKER",
                    }],
                    "forbidden_role_reversal": True,
                },
            }), encoding="utf-8")
            task = {
                "media_stage": "VIDEO",
                "require_semantic_anchor_evidence": True,
                "machine_contract": {
                    "interaction_topology_contract": {"required": True},
                },
                "canonical_characters": ["CHAR-A"],
                "exact_first_frame_sha256": frame_sha,
                "start_frame_admission_ref": str(q1),
                "reference_image_sequence": [
                    {"role": "character", "entity_id": "CHAR-A", "path": str(frame)}
                ],
            }
            report = precheck_submission_inputs(task, root=root)
            self.assertEqual(report["status"], "PASS", report)
            self.assertEqual(report["action_role_evidence_status"], "PASS")

    def test_physical_video_rejects_wrong_action_sha_and_missing_target(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            frame = root / "frame.png"
            frame.write_bytes(b"physical-frame")
            frame_sha = digest(frame)
            q1 = root / "q1.json"
            q1.write_text(json.dumps({
                "status": "ADMITTED",
                "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "asset_sha256": frame_sha,
                "action_role_verification": {
                    "schema": "qingshan.exact_output_action_role_verification.v1",
                    "status": "PASS",
                    "reviewed_asset_sha256": "wrong-sha",
                    "interaction_state": "CONTACT_RESULT",
                    "initiator_entity_id": "CHAR-ATTACKER",
                    "target_entity_id": "",
                    "prop_ownership": [],
                    "forbidden_role_reversal": True,
                },
            }), encoding="utf-8")
            task = {
                "media_stage": "VIDEO",
                "require_semantic_anchor_evidence": True,
                "interaction_topology_contract": {"required": True},
                "canonical_characters": ["CHAR-A"],
                "exact_first_frame_sha256": frame_sha,
                "start_frame_admission_ref": str(q1),
                "reference_image_sequence": [
                    {"role": "character", "entity_id": "CHAR-A", "path": str(frame)}
                ],
            }
            report = precheck_submission_inputs(task, root=root)
            self.assertEqual(report["status"], "FAIL")
            self.assertIn("Q1_ACTION_ROLE_SHA_MISMATCH", report["failures"])
            self.assertIn("Q1_ACTION_ROLE_TARGET_MISSING", report["failures"])

    def test_video_missing_semantic_policy_declaration_fails_loudly(self):
        task = {
            "media_stage": "VIDEO",
            "canonical_characters": ["CHAR-A"],
            "reference_image_sequence": [
                {"role": "character", "entity_id": "CHAR-A", "path": "frame.png"}
            ],
        }
        report = precheck_submission_inputs(task)
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("SEMANTIC_ANCHOR_POLICY_NOT_DECLARED", report["failures"])
        self.assertTrue(report["semantic_anchor_policy_enforced"])

    def test_every_p0_gate_accepts_only_structured_objective_ai_evidence(self):
        for gate_id in P0_OBJECTIVE_GATES:
            with self.subTest(gate_id=gate_id), TemporaryDirectory() as directory:
                payload = self.fixture(Path(directory))
                evidence = next(row for row in payload["evidence"] if row["gate_id"] == gate_id)
                evidence["reviewer_type"] = "AI_VISUAL"
                evidence_path = Path(evidence["evidence_path"])
                verification = {
                    "method": P0_OBJECTIVE_METHODS[gate_id],
                    "decision": "PASS",
                    "checks": [{"question": "closed", "answer": "PASS"}],
                }
                if gate_id == "CHARACTER-IDENTITY-ADMISSION":
                    verification.update({
                        "pass_threshold": 0.45,
                        "canonical_views_min": 3,
                        "sample_frames_per_source_min": 3,
                        "decisions": [{"character_id": "CHAR-A", "decision": "PASS"}],
                    })
                evidence_path.write_text(json.dumps({
                    "gate_id": gate_id, "status": "PASS",
                    "objective_verification": verification,
                }), encoding="utf-8")
                evidence["evidence_sha256"] = digest(evidence_path)
                report = evaluate(payload, self.registry, Path(directory))
                self.assertEqual(report["status"], "ADMITTED", report["failures"])

    def test_p0_ai_visual_cannot_self_assert_unstructured_pass(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory))
            evidence = next(row for row in payload["evidence"] if row["gate_id"] == "CHARACTER-IDENTITY-ADMISSION")
            evidence["reviewer_type"] = "AI_VISUAL"
            evidence_path = Path(evidence["evidence_path"])
            evidence_path.write_text(json.dumps({
                "gate_id": "CHARACTER-IDENTITY-ADMISSION",
                "status": "PASS",
            }), encoding="utf-8")
            evidence["evidence_sha256"] = digest(evidence_path)
            report = evaluate(payload, self.registry, Path(directory))
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any("p0_objective_method_invalid" in row for row in report["failures"]))

    def test_p0_human_and_ai_label_cannot_bypass_objective_identity_evidence(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory))
            evidence = next(
                row for row in payload["evidence"]
                if row["gate_id"] == "CHARACTER-IDENTITY-ADMISSION"
            )
            evidence_path = Path(evidence["evidence_path"])
            evidence_path.write_text(json.dumps({
                "gate_id": "CHARACTER-IDENTITY-ADMISSION",
                "status": "PASS",
            }), encoding="utf-8")
            evidence["evidence_sha256"] = digest(evidence_path)
            report = evaluate(payload, self.registry, Path(directory))
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(any(
                "p0_objective_method_invalid" in row for row in report["failures"]
            ))

    def test_character_free_insert_can_objectively_pass_identity_scope(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory))
            evidence = next(
                row for row in payload["evidence"]
                if row["gate_id"] == "CHARACTER-IDENTITY-ADMISSION"
            )
            evidence["reviewer_type"] = "AI_VISUAL"
            evidence_path = Path(evidence["evidence_path"])
            evidence_path.write_text(json.dumps({
                "gate_id": "CHARACTER-IDENTITY-ADMISSION",
                "status": "PASS",
                "objective_verification": {
                    "method": NO_CHARACTER_IDENTITY_METHOD,
                    "decision": "PASS",
                    "canonical_characters": [],
                    "checks": [
                        {"question": "No human or animal character is visible", "answer": "PASS"},
                        {"question": "No extra character was generated", "answer": "PASS"},
                    ],
                },
            }), encoding="utf-8")
            evidence["evidence_sha256"] = digest(evidence_path)
            report = evaluate(payload, self.registry, Path(directory))
            self.assertEqual(report["status"], "ADMITTED", report["failures"])

    def test_p2_within_budget_is_conditionally_admitted(self):
        with TemporaryDirectory() as directory:
            payload = self.fixture(Path(directory))
            payload["evidence"][0].update({
                "status": "FAIL_P2",
                "defect_tier": "P2",
                "p2_within_budget": True,
                "defect": "minor edge softness",
            })
            report = evaluate(payload, self.registry, Path(directory))
            self.assertEqual(report["status"], "ADMITTED_WITH_P2", report["failures"])
            self.assertEqual(len(report["p2_defect_ledger"]), 1)

    def test_retry_must_change_attributed_variable(self):
        report = validate_retry_change({
            "failure_attribution": "MISSING_REFERENCE_ANCHOR",
            "changed_variables": ["PROMPT"],
        })
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("RETRY_CHANGED_WRONG_VARIABLE", report["failures"])

    def test_same_attribution_twice_requires_switch_coverage(self):
        report = validate_retry_change({
            "failure_attribution": "PROMPT_SEMANTICS",
            "changed_variables": ["PROMPT"],
            "same_attribution_consecutive_count": 2,
        })
        self.assertIn("SWITCH_COVERAGE_REQUIRED", report["failures"])

    def test_first_video_content_failure_requires_full_coverage_redesign(self):
        report = validate_retry_change({
            "retry_attempt": 2,
            "failure_attribution": "PROMPT_SEMANTICS",
            "prior_failure_classifications": ["PROMPT_SEMANTICS"],
            "changed_variables": ["PROMPT"],
        })
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("VIDEO_CONTENT_RETRY_REQUIRES_EXECUTION_PROMPT_REDESIGN", report["failures"])

    def test_model_stochastic_retry_keeps_input_unchanged(self):
        self.assertEqual(validate_retry_change({
            "failure_attribution": "MODEL_STOCHASTIC",
            "changed_variables": [],
        })["status"], "PASS")
        report = validate_retry_change({
            "failure_attribution": "MODEL_STOCHASTIC",
            "changed_variables": ["PROMPT"],
        })
        self.assertIn("RETRY_CHANGED_WRONG_VARIABLE", report["failures"])

    def test_canonical_mismatch_never_resubmits_media(self):
        report = validate_retry_change({
            "failure_attribution": "CANONICAL_MISMATCH",
            "changed_variables": ["QA_TARGET"],
        })
        self.assertIn("CANONICAL_MISMATCH_MEDIA_RETRY_FORBIDDEN", report["failures"])

    def test_template_defect_ignores_success_with_stale_attribution(self):
        base = {
            "global_space_map_id": "GSM-1",
            "canonical_characters": ["CHAR-A"],
            "reference_image_sequence": [
                {"role": "character", "entity_id": "CHAR-A", "path": "a.png"}
            ],
            "failure_attribution": "PROMPT_SEMANTICS",
        }
        report = aggregate_template_defects([
            {**base, "task_key": "U1", "state": "qa_pass"},
            {**base, "task_key": "U2", "state": "qa_pass"},
        ])
        self.assertEqual(report["status"], "PASS_NO_TEMPLATE_DEFECT")

    def test_template_defect_aggregates_without_serial_wait(self):
        base = {
            "global_space_map_id": "GSM-1",
            "canonical_characters": ["CHAR-A"],
            "reference_image_sequence": [
                {"role": "character", "entity_id": "CHAR-A", "path": "a.png"}
            ],
            "failure_attribution": "MISSING_REFERENCE_ANCHOR",
        }
        template_id = compute_input_template_id(base)
        report = aggregate_template_defects([
            {**base, "task_key": "U1", "input_template_id": template_id},
            {**base, "task_key": "U2", "input_template_id": template_id},
        ])
        self.assertEqual(report["status"], "TEMPLATE_DEFECT")
        self.assertFalse(report["serial_wait_introduced"])


class PopulationQ1ProjectionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.frame = self.root / "frame.png"
        self.frame.write_bytes(b"reviewed-image")
        self.sha = digest(self.frame)
        self.contract = {
            "character_entities": [{"character_id": "CHAR-A", "canonical_name": "Alice"}],
            "non_character_entities": [
                {"entity_id": "PROP-CAT", "name": "Cat", "kind": "CREATURE"},
                {"entity_id": "PROP-BAG", "name": "Bag", "kind": "PROP"},
            ],
        }
        self.projection = {"visible_entity_instance_counts": {"CHAR-A": 1},
                           "visible_living_entity_instance_total": 1, "background_population_count": 0}
        self.item = {
            "item_id": "S1", "request_item": {"unit_id": "U1", "media": [
                {"role": "KEYFRAME", "path": str(self.frame), "sha256": self.sha}]},
            "observed": {"observed_visible_characters": ["Alice"], "observed_visible_props": []},
            "answers": {"cast_exactly_as_declared": "PASS", "props_exactly_as_declared": "PASS"},
            "observation": "Alice alone, face visible.",
        }
        self.write_sources()

    def write_json(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def write_sources(self):
        review = self.write_json("review.json", {"episode": "E67", "kind": "keyframe", "items": [self.item]})
        self.evidence = {
            "episode": "E67", "unit_id": "U1", "reviewed_asset_sha256": self.sha,
            "objective_verification": {
                "method": "VLM_STRUCTURED_STATE_QA_V1", "reviewer": "test-reviewer",
                "review_file": str(review), "review_file_sha256": digest(review),
                "observed": self.item["observed"],
                "checks": [{"question_id": k, "answer": v, "reviewer_answer": v}
                           for k, v in self.item["answers"].items()],
            },
        }
        evidence = self.write_json("evidence.json", self.evidence)
        self.request = {
            "episode": "E67", "unit_id": "U1", "shot_id": "S1",
            "asset_path": str(self.frame), "asset_sha256": self.sha,
            "evidence": [{"gate_id": "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF",
                          "reviewed_asset_sha256": self.sha, "evidence_path": str(evidence),
                          "evidence_sha256": digest(evidence)}],
        }
        self.write_json("admission_request.json", self.request)

    def project(self):
        return population_scope_from_q1(self.root, episode="E67", unit_id="U1", expected_sha=self.sha,
                                        projection=self.projection, entity_contract=self.contract, root=self.root)

    def test_observed_single_person_projects_and_real_consumer_accepts(self):
        population = self.project()
        self.assertEqual(population["status"], "PASS")
        self.assertEqual(population["observed_visible_living_entity_counts"], {"CHAR-A": 1})
        self.assertEqual(population["source_review"]["sha256"], digest(self.root / "review.json"))
        admission = self.write_json("admission.json", {
            "status": "ADMITTED", "asset_sha256": self.sha, "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
            "population_scope_verification": population,
        })
        task = {"episode": "E67", "media_stage": "VIDEO", "require_semantic_anchor_evidence": True,
                "canonical_characters": ["CHAR-A"], "start_frame_sha256": self.sha,
                "start_frame_admission_ref": str(admission), "provider_scope_projection": self.projection,
                "reference_image_sequence": [{"role": "character", "entity_id": "CHAR-A", "path": str(self.frame)}]}
        self.assertEqual(precheck_submission_inputs(task, root=self.root)["status"], "PASS")

    def test_creature_counts_as_living_bag_does_not(self):
        self.item["observed"]["observed_visible_props"] = ["Cat", "Bag"]
        self.projection.update(visible_entity_instance_counts={"CHAR-A": 1, "PROP-CAT": 1},
                               visible_living_entity_instance_total=2)
        self.write_sources()
        result = self.project()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["observed_visible_living_entity_count"], 2)

    def test_tolerated_unbound_person_stays_failed_and_observed(self):
        self.item["observed"]["observed_visible_characters"].append("UNDECLARED:foreground shoulder")
        self.item["answers"]["cast_exactly_as_declared"] = "FAIL"
        self.write_sources()
        self.write_json("admission_result.json", {"status": "ADMITTED_WITH_P2", "standing_policy_admission": {}})
        result = self.project()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["observed_unbound_living_entity_count"], 1)
        self.assertIn("UNDECLARED:foreground shoulder", result["observed_unbound_living_entities"])

    def test_nonliving_prop_failure_keeps_counts_and_failed_source_check(self):
        self.item["answers"]["props_exactly_as_declared"] = "FAIL"
        self.item["observed"]["observed_visible_props"] = ["Bag"]
        self.write_sources()
        result = self.project()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["source_checks"]["props_exactly_as_declared"], "FAIL")
        self.assertEqual(result["observed_visible_living_entity_counts"], {"CHAR-A": 1})

    def test_missing_creature_still_fails_with_prop_failure(self):
        self.item["answers"]["props_exactly_as_declared"] = "FAIL"
        self.projection.update(visible_entity_instance_counts={"CHAR-A": 1, "PROP-CAT": 1},
                               visible_living_entity_instance_total=2)
        self.write_sources()
        result = self.project()
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("Q1_POPULATION_OBSERVED_ENTITY_COUNTS_MISMATCH", result["failures"])

    def test_explicit_nonliving_observation_preserves_prop_defect(self):
        self.item["observed"].update(observed_visible_props=["UNDECLARED:book"],
                                     observed_nonliving_props=["UNDECLARED:book"])
        self.item["answers"]["props_exactly_as_declared"] = "FAIL"
        self.write_sources()
        result = self.project()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["source_checks"]["props_exactly_as_declared"], "FAIL")

    def test_nonliving_classification_cannot_hide_known_creature(self):
        self.item["observed"].update(observed_visible_props=["Cat"], observed_nonliving_props=["Cat"])
        self.write_sources()
        self.assertEqual(self.project()["status"], "FAIL")

    def test_nonliving_classification_requires_visible_observation(self):
        self.item["observed"]["observed_nonliving_props"] = ["UNDECLARED:book"]
        self.write_sources()
        self.assertEqual(self.project()["status"], "FAIL")

    def test_unresolved_prop_cannot_hide_creature_with_failed_prop_check(self):
        self.item["answers"]["props_exactly_as_declared"] = "FAIL"
        self.item["observed"]["observed_visible_props"] = ["UNDECLARED:animal silhouette"]
        self.write_sources()
        result = self.project()
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("Q1_POPULATION_OBSERVED_ENTITY_UNRESOLVED:UNDECLARED:animal silhouette", result["failures"])

    def test_expected_count_never_creates_an_observation(self):
        self.item["observed"]["observed_visible_characters"] = []
        self.write_sources()
        result = self.project()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["observed_visible_living_entity_count"], 0)

    def test_duplicate_observed_person_is_not_deduplicated(self):
        self.item["observed"]["observed_visible_characters"] = ["Alice", "Alice"]
        self.write_sources()
        result = self.project()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["observed_visible_living_entity_count"], 2)

    def test_multi_instance_presence_needs_explicit_review(self):
        self.projection.update(visible_entity_instance_counts={"CHAR-A": 2}, visible_living_entity_instance_total=2)
        self.assertIn("Q1_POPULATION_EXPLICIT_INSTANCE_REVIEW_REQUIRED", self.project()["failures"])

    def test_stale_image_fails(self):
        self.frame.write_bytes(b"replacement")
        self.assertIn("Q1_POPULATION_CURRENT_ASSET_SHA_MISMATCH", self.project()["failures"])

    def test_stale_review_fails(self):
        (self.root / "review.json").write_text("{}", encoding="utf-8")
        self.assertIn("Q1_POPULATION_REVIEW_SHA_MISMATCH", self.project()["failures"])

    def test_stale_evidence_fails(self):
        (self.root / "evidence.json").write_text("{}", encoding="utf-8")
        self.assertIn("Q1_POPULATION_SOURCE_EVIDENCE_SHA_MISMATCH", self.project()["failures"])

    def test_wrong_unit_fails(self):
        self.request["unit_id"] = "U2"
        self.write_json("admission_request.json", self.request)
        self.assertIn("Q1_POPULATION_REQUEST_BINDING_MISMATCH", self.project()["failures"])

    def test_rehashed_evidence_cannot_change_original_observations(self):
        self.evidence["objective_verification"]["observed"] = {"observed_visible_characters": []}
        evidence = self.write_json("evidence.json", self.evidence)
        self.request["evidence"][0]["evidence_sha256"] = digest(evidence)
        self.write_json("admission_request.json", self.request)
        self.assertIn("Q1_POPULATION_OBSERVATION_CONTENT_MISMATCH", self.project()["failures"])

    def test_new_wave_readiness_is_per_unit_and_does_not_mutate_posted_tasks(self):
        import copy
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        runtime_tools = Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"
        sys.path.insert(0, str(runtime_tools))
        import nalu_pipeline as pipeline
        ctx = SimpleNamespace(episode="E67", p=SimpleNamespace(preprod_reports=self.root))
        task = {"unit_id": "U1", "remote_task_id": "already-posted-id",
                "provider_scope_projection": self.projection}
        before = copy.deepcopy(task)
        seen = []
        def projected(*args, **kwargs):
            seen.append(kwargs["unit_id"])
            return {"status": "FAIL", "failures": ["EXTRA_PERSON"]} if kwargs["unit_id"] == "U1" else {"status": "PASS"}
        with patch("tools.shot_media_admission_gate.population_scope_from_q1", side_effect=projected):
            blocked = pipeline.s6_population_readiness(ctx, "U1", self.frame, task, self.contract)
            independent = pipeline.s6_population_readiness(ctx, "U2", self.frame, task, self.contract)
        self.assertEqual(blocked["status"], "FAIL")
        self.assertEqual(independent["status"], "PASS")
        self.assertEqual(seen, ["U1", "U2"])
        self.assertEqual(task, before)

    def test_missing_population_projection_does_not_invent_a_pass(self):
        import sys
        from types import SimpleNamespace
        runtime_tools = Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"
        sys.path.insert(0, str(runtime_tools))
        import nalu_pipeline as pipeline
        ctx = SimpleNamespace(episode="E67", p=SimpleNamespace(preprod_reports=self.root))
        self.assertIsNone(pipeline.s6_population_readiness(ctx, "U1", self.frame, {}, self.contract))


if __name__ == "__main__":
    unittest.main()
