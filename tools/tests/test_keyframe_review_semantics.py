"""Explicit prop scopes and authored-back review, using synthetic offline fixtures.

No generated media is judged by this test. Fixture PASS represents a supplied
review; tests prove bindings/negative boundaries, not visual recognition.
"""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))
sys.path.insert(0, str(ROOT))
from tools import keyframe_review_semantics as s
from tools.shot_media_admission_gate import _objective_p0_pass
with patch.dict(os.environ, {"NALU_ENGINE_ROOT": str(ROOT)}):
    import vlm_review_protocol as vlm
    import keyframe_q1_builder as q1


class Props(unittest.TestCase):
    def projection(self):
        return s.project_prop_visibility({
            "props": [{"prop": "drawer"}, {"prop": "ginseng", "visibility_scope": "HIDDEN_UNTIL_ACTION"}],
            "prop_visibility_review": {"schema": s.PROP_SCHEMA,
                "optional_visible_props": [{"prop": "crow", "prop_id": "CROW", "source_ref": "authored beat 2"}]}})

    def test_separate_required_allowed_and_forbidden(self):
        p = self.projection()
        self.assertEqual(p["required_visible_props"], ["drawer"])
        self.assertEqual(p["allowed_visible_props"], ["crow", "drawer"])
        self.assertEqual(p["forbidden_visible_props"], ["ginseng"])

    def test_optional_present_or_absent_both_valid(self):
        for seen in (["drawer"], ["crow", "drawer"]):
            self.assertEqual(s.prop_observation_failures(self.projection(), {"observed_visible_props": seen}), [])

    def test_empty_required_is_not_permission_for_new_story_props(self):
        p = s.project_prop_visibility({"props": [], "action": {"start_state": "looking toward a crow"}})
        self.assertEqual(p["allowed_visible_props"], [])
        self.assertIn("UNDECLARED_PROP_OBSERVED:crow", s.prop_observation_failures(p, {"observed_visible_props": ["crow"]}))

    def test_explicit_optional_can_exist_with_no_required(self):
        p = self.projection()
        p["required_visible_props"] = []
        self.assertEqual(s.prop_observation_failures(p, {"observed_visible_props": ["crow"]}), [])

    def test_missing_required_hidden_and_undeclared_remain_failure(self):
        for seen, code in (([], "REQUIRED_PROP_NOT_OBSERVED:drawer"),
                (["drawer", "ginseng"], "FORBIDDEN_PROP_OBSERVED:ginseng"),
                (["drawer", "gun"], "UNDECLARED_PROP_OBSERVED:gun")):
            self.assertIn(code, s.prop_observation_failures(self.projection(), {"observed_visible_props": seen}))

    def test_optional_cannot_override_hidden(self):
        spec = {"props": [{"prop": "crow", "visibility_scope": "OFFSCREEN"}],
                "prop_visibility_review": self.projection()["prop_visibility_review"]}
        with self.assertRaisesRegex(ValueError, "CONFLICT"):
            s.project_prop_visibility(spec)

    def test_missing_author_source_not_inferred(self):
        with self.assertRaisesRegex(ValueError, "AUTHOR_SOURCE"):
            s.project_prop_visibility({"prop_visibility_review": {"schema": s.PROP_SCHEMA,
                "optional_visible_props": [{"prop": "crow", "prop_id": "CROW"}]}})

    def test_legacy_request_not_reinterpreted(self):
        self.assertEqual(s.prop_observation_failures({"required_visible_props": []},
                                                    {"observed_visible_props": ["crow"]}), [])


class BackReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.image = self.folder / "still.png"
        self.image.write_bytes(b"synthetic keyframe fixture, not actual vision")
        self.ref = self.folder / "reference.png"
        self.ref.write_bytes(b"synthetic locked reference")
        self.source, self.library = self.folder / "editorial.json", self.folder / "library.json"
        self.spec = {"cast": [{"character_id": "A", "character": "role A", "face_visibility": "INTENTIONAL_DEPARTING_BACK_VIEW"}]}
        self.source.write_text(json.dumps({"shots": [{"shot_id": "SHOT", "prompt_spec": self.spec}]}))
        self.library.write_text(json.dumps({"assets": {"characters": {"A": {
            "status": "LOCKED", "qa": {"status": "PASS"}, "lock": {"identity_lock": {
                "canonical_view_paths": [str(self.ref)],
                "canonical_view_sha256": {str(self.ref): s.digest(self.ref)}}}}}}}))
        self.contract = s.project_back_review(self.spec, shot_id="SHOT", editorial_path=self.source,
                                              library_path=self.library)
        self.item = {"item_id": "SHOT", "unit_id": "UNIT", "media": [
            {"role": "KEYFRAME", **s.bound_file(self.image)}], "expectations": {
            "authored_back_view_review": self.contract, "cast": self.spec["cast"],
            "required_visible_character_ids": ["A"], **s.project_prop_visibility({})},
            "closed_vocabulary": {"characters": ["A"], "props": [], "space_anchors": [], "forbidden_terms": []}}
        self.row = {"item_id": "SHOT", "answers": {k: "PASS" for k in vlm.QUESTIONNAIRES["keyframe"]},
            "observation": "Synthetic fixture reviewer observation; this is not a production visual review.",
            "observed": {k: [] for k in vlm.OBSERVED_FIELDS["keyframe"]}, "defects": [],
            "back_view_continuity_evidence": {"schema": s.BACK_SCHEMA, "output_sha256": s.digest(self.image),
                "face_verified": False, "characters": [{"character_id": "A", "decision": "PASS",
                    "observed_features": "Synthetic distinguishing hair and body continuity observation from reviewed references.",
                    "references": self.contract["reference_media"]}]}}
        self.row["answers"].update({"each_visible_character_identity_recognisable": "NOT_APPLICABLE", s.BACK_QUESTION: "PASS"})
        self.row["observed"]["observed_visible_characters"] = ["A"]
        self.questions = {**copy.deepcopy(vlm.QUESTIONNAIRES["keyframe"]),
                          s.BACK_QUESTION: {"question": "back continuity?", "enum": vlm.PFN, "maps_to": []}}

    def validate(self, row=None, item=None):
        return s.validate_back_review(item or self.item, row or self.row, s.digest(self.image))

    def full_validate(self, row=None, item=None):
        request = {"kind": "keyframe", "questionnaire": self.questions, "items": [item or self.item],
                   "visual_post_qa_profile": "STRICT"}
        answer = {"schema": vlm.SCHEMA_ANSWERS, "request_sha256": "bound-request-sha",
                  "reviewer": vlm.REVIEWER_ID, "reviewed_at": "2026-11-01T00:00:00Z", "items": [row or self.row]}
        return vlm.validate_answers(request, "bound-request-sha", answer)

    def verification(self, row=None):
        return q1.build_identity_verification(row or self.row, self.questions, s.digest(self.image), [],
            {"per_keyframe": {}}, declared_characters=["A"], request_item=self.item)

    def test_complete_bound_review_only_verifies_nonface_continuity(self):
        self.assertFalse(self.validate()["face_verified"])
        failures, rows = self.full_validate()
        self.assertEqual(failures, [])
        self.assertEqual(rows[0]["verdict"], "PASS")
        self.assertEqual(rows[0]["back_view_continuity_evidence"], self.row["back_view_continuity_evidence"])
        v, failures, method = self.verification()
        self.assertEqual(failures, [])
        self.assertEqual(method, s.BACK_METHOD)
        self.assertFalse(v["face_verified"])
        self.assertEqual(v["face_identity_review_answer"], "NOT_APPLICABLE")
        self.assertNotIn("each_visible_character_identity_recognisable", {c["question_id"] for c in v["checks"]})
        self.assertEqual(_objective_p0_pass("CHARACTER-IDENTITY-ADMISSION", {"objective_verification": v}, {}), (True, ""))

    def test_original_uncertain_review_remains_rejected(self):
        row = copy.deepcopy(self.row)
        row["answers"].pop(s.BACK_QUESTION)
        row["answers"]["each_visible_character_identity_recognisable"] = "UNCERTAIN"
        v, failures, method = q1.build_identity_verification(row, vlm.QUESTIONNAIRES["keyframe"],
            s.digest(self.image), [], {"per_keyframe": {}}, declared_characters=["A"])
        self.assertEqual(method, "REVIEWER_STRUCTURED_IDENTITY_POSE_EXEMPT_D16")
        self.assertEqual(v["decision"], "FAIL")
        self.assertTrue(failures)

    def test_not_a_frontal_profile_or_detector_failure_exemption(self):
        for pose in ("FRONT", "PROFILE", "FACE_OUT_OF_FRAME", "FAR_FIGURE", "OFFSCREEN_VOICE_ONLY"):
            self.assertEqual(s.back_cast({"cast": [{"character_id": "A", "face_visibility": pose}]}), [])
        self.assertEqual(s.back_cast({"cast": self.spec["cast"] + [{"character_id": "B", "face_visibility": "FRONT"}]}), [])

    def test_uncertain_or_not_applicable_continuity_not_admitted(self):
        for value in ("FAIL", "UNCERTAIN", "NOT_APPLICABLE"):
            row = copy.deepcopy(self.row)
            row["answers"][s.BACK_QUESTION] = value
            row["defects"] = [{"code": "BACK_UNCERTAIN", "severity": "P1", "description": "Synthetic fixture cannot distinguish the role from current reference evidence."}]
            with self.assertRaises(ValueError):
                self.validate(row)
            v, failures, _ = self.verification(row)
            self.assertEqual(v["decision"], "FAIL")
            self.assertTrue(failures)
            self.assertFalse(_objective_p0_pass("CHARACTER-IDENTITY-ADMISSION", {"objective_verification": v}, {})[0])
            self.assertEqual(self.full_validate(row)[1][0]["verdict"], "REJECT")

    def test_no_facial_pass_or_wrong_person_may_use_route(self):
        for key, value in (("each_visible_character_identity_recognisable", "PASS"), ("cast_exactly_as_declared", "FAIL")):
            row = copy.deepcopy(self.row)
            row["answers"][key] = value
            with self.assertRaises(ValueError):
                self.validate(row)

    def test_missing_proof_or_references_rejected(self):
        for mutation in (lambda r: r.pop("back_view_continuity_evidence"),
                         lambda r: r["back_view_continuity_evidence"]["characters"][0].update(references=[]),
                         lambda r: r["back_view_continuity_evidence"]["characters"][0].update(character_id="B"),
                         lambda r: r["back_view_continuity_evidence"].update(face_verified=True)):
            row = copy.deepcopy(self.row)
            mutation(row)
            with self.assertRaises(ValueError):
                self.validate(row)

    def test_source_library_media_reference_sha_drift_rejected(self):
        for path in (self.source, self.library, self.image, self.ref):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                with self.assertRaises(ValueError):
                    self.validate()
                path.write_bytes(original)

    def test_missing_media_and_missing_locked_reference_rejected(self):
        for path in (self.image, self.ref):
            original = path.read_bytes()
            path.unlink()
            with self.assertRaises((ValueError, OSError)):
                self.validate()
            path.write_bytes(original)

    def test_forged_pose_or_role_binding_rejected(self):
        for field, value in (("face_visibility", "FRONT"), ("character_id", "B")):
            item = copy.deepcopy(self.item)
            item["expectations"]["cast"][0][field] = value
            with self.assertRaises(ValueError):
                self.validate(item=item)

    def test_gate_rechecks_proof_and_is_still_only(self):
        v, _, _ = self.verification()
        for field, value in (("back_view_review_proof", {}), ("checks", []), ("face_verified", True),
                             ("canonical_characters", ["B"]), ("decision", "FAIL")):
            bad = copy.deepcopy(v)
            bad[field] = value
            self.assertFalse(_objective_p0_pass("CHARACTER-IDENTITY-ADMISSION", {"objective_verification": bad}, {})[0])
        self.assertFalse(_objective_p0_pass("CHARACTER-IDENTITY-ADMISSION", {"objective_verification": v, "kind": "VIDEO_ASSEMBLY"}, {})[0])

    def test_other_failed_gates_remain_reject(self):
        for key in ("lighting_palette_and_time_match", "props_exactly_as_declared", "shows_entry_state_only",
                    "no_anachronism_from_closed_set", "no_p0_defect_present"):
            row = copy.deepcopy(self.row)
            row["answers"][key] = "FAIL"
            row["defects"] = [{"code": "REAL_FAILURE", "severity": "P1", "description": "Synthetic independent required condition remains failed despite back review."}]
            self.assertEqual(self.full_validate(row)[1][0]["verdict"], "REJECT")

    def test_prop_false_pass_rejected_without_rewriting_failed_observation(self):
        row = copy.deepcopy(self.row)
        row["observed"]["observed_visible_props"] = ["UNDECLARED:crow"]
        self.assertTrue(any("UNDECLARED_PROP" in f for f in self.full_validate(row)[0]))
        row["answers"]["props_exactly_as_declared"] = "FAIL"
        row["defects"] = [{"code": "UNDECLARED_PROP", "severity": "P1", "description": "A synthetic unapproved story prop is actually observed in this test fixture."}]
        self.assertEqual(self.full_validate(row)[0], [])
        self.assertEqual(self.full_validate(row)[1][0]["verdict"], "REJECT")

    def test_new_request_contains_bound_references_and_explicit_questions(self):
        row = copy.deepcopy(self.item)
        row["media_path"] = str(self.image)
        row.pop("media")
        exp = SimpleNamespace(character_ids=lambda: ["A"], character_name_to_id=lambda: {},
                              contract={"non_character_entities": [{"entity_id": "KNIFE", "name": "knife", "kind": "PROP"}]},
                              shots={}, library={}, identity_subjects=lambda: [], forbidden_terms=lambda: [],
                              keyframe_items=lambda: [row])
        with patch.object(vlm, "Expectations", return_value=exp), patch.object(vlm, "QaPaths"), \
                patch.object(vlm, "write_json"), patch.dict(os.environ, {"NALU_VISUAL_POST_QA_PROFILE": "STRICT"}):
            request = vlm.build_request("keyframe", "E01", out=self.folder / "request.json")
        self.assertIn(s.BACK_QUESTION, request["questionnaire"])
        self.assertIn("allowed_visible_props", request["questionnaire"]["props_exactly_as_declared"]["question"])
        refs = [r for r in request["items"][0]["media"] if r["role"] == "LOCKED_ROLE_CONTINUITY_REFERENCE"]
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["sha256"], s.digest(self.ref))
        item = request["items"][0]
        self.assertIn("knife", item["closed_vocabulary"]["props"])
        self.assertNotIn("knife", item["expectations"]["allowed_visible_props"])
        self.assertIn("UNDECLARED_PROP_OBSERVED:knife", s.prop_observation_failures(
            item["expectations"], {"observed_visible_props": ["knife"]}))


class ComponentClarification(unittest.TestCase):
    """Real compiler/request/submit/Q1 action consumer, synthetic files only."""
    def setUp(self):
        import build_nalu_preproduction as compiler
        import nalu_qa_common as common
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.image = self.folder / "still.png"
        self.image.write_bytes(b"synthetic fixture, not production pixels")
        self.prompt = self.folder / "prompt.txt"
        self.prompt.write_text("Only cloth shoulder straps visible; body and contents remain hidden.")
        self.parent = {"prop_id": "P-BAG", "prop": "bag"}
        self.source = self.folder / "contract.json"
        self.contract = {"episode": "E01", "scene_states": [{"scene_id": "S1"}],
            "character_entities": [], "non_character_entities": [], "shots": [{
                "shot_id": "SHOT", "scene_id": "S1", "target_seconds": 2, "shot_size": "中近景",
                "camera": "固定", "axis": "东向西", "blocking": "站立",
                "entry_state": "Character wears a bag on the back", "completion_state": "Character remains standing",
                "prompt_spec": {"props": [], "continuity_reference_props": [{**self.parent,
                    "reference_scope": "OFFSCREEN_CONTINUITY_ONLY_NOT_REQUIRED_IN_FRAME"}],
                    "prop_visibility_review": {"schema": s.PROP_SCHEMA, "optional_visible_props": []}}}]}
        self.write(self.source, self.contract)
        gsm = self.write(self.folder / "gsm.json", {})
        layout = [{"shot_id": "SHOT", "room_id": "ROOM", "zone_id": "ZONE", "zone_ids": ["ZONE"],
                   "angle_id": "ANGLE", "axis_id": "AXIS", "subspace_id": "SUBSPACE",
                   "global_space_map_id": "GSM", "prop_ids": []}]
        index = SimpleNamespace(episode_map_id="MAP", rooms={"ROOM": {"name": "room"}},
                                zones={"ZONE": {"name": "zone"}}, elements=lambda _: [])
        self.editorial, _ = compiler.build_editorial(self.contract, layout, index,
            SimpleNamespace(dialogue_limit=50, dialogue_length=len), "E01", self.source, gsm, self.folder)
        self.editorial_path = self.write(self.folder / "editorial.json", self.editorial)
        self.plan = self.write(self.folder / "plan.json", {"episode": "E01",
            "contract_sha256": s.digest(self.source),
            "repairs": [{"shot_id": "SHOT", "new_prompt": s.bound_file(self.prompt)}]})
        self.sidecar = self.folder / "clarification.json"
        self.clarification = {"schema": s.COMPONENT_SCHEMA, "episode": "E01",
            "clarified_by": {"id": "synthetic-test-orchestrator", "type": "AI_ORCHESTRATOR", "human_viewed": False},
            "authorization_basis": "Synthetic fixture delegation, not a production authorisation",
            "source_contract": s.bound_file(self.source), "repair_plan": s.bound_file(self.plan),
            "items": [{"shot_id": "SHOT", "image": s.bound_file(self.image),
                "approved_prompt": s.bound_file(self.prompt), "parent_prop": self.parent,
                "source_entry_state": self.contract["shots"][0]["entry_state"],
                "allowed_components": ["cloth_shoulder_straps"], "parent_body_visible": False,
                "contents_visible": False, "rationale": "Explicit technical scope: straps only; no parent body or contents."}]}
        self.write(self.sidecar, self.clarification)
        self.exp = common.Expectations.__new__(common.Expectations)
        self.exp.episode, self.exp.contract, self.exp.library = "E01", self.contract, {}
        self.exp.shots = {r["shot_id"]: r for r in self.editorial["shots"]}
        self.exp.units = {"UNIT": {"editorial_shot_ids": ["SHOT"]}}
        self.exp.p = SimpleNamespace(contract=self.source, editorial=self.editorial_path,
            anchor_plan=self.folder / "anchors.json", preprod=self.folder, keyframe=lambda _: self.image,
            qa_root=self.folder / "qa", q1_dir=self.folder / "qa/q1")
        self.exp.character_name_to_id = lambda: {}
        self.exp.character_ids = lambda: []
        self.exp.forbidden_terms = lambda: []
        self.exp.identity_subjects = lambda: []
        self.exp.seq19_expectations = lambda _: {}
        self.request_path = self.folder / "request.json"
        self.request = self.request_build()
        self.answer = {"schema": vlm.SCHEMA_ANSWERS, "request_sha256": s.digest(self.request_path),
            "reviewer": vlm.REVIEWER_ID, "reviewed_at": "2026-11-01T00:00:00Z", "items": [{
                "item_id": "SHOT", "answers": {k: "PASS" for k in self.request["questionnaire"]},
                "observation": "Synthetic fixture observed only cloth straps, not the bag body or contents.",
                "observed": {**{k: [] for k in vlm.OBSERVED_FIELDS["keyframe"]},
                    "observed_visible_props": ["bag"], "prop_component_observations": [{
                        "parent_prop": self.parent, "visible_components": ["cloth_shoulder_straps"],
                        "parent_body_visible": False, "contents_visible": False,
                        "observation": "Only the cloth shoulder straps appear; the bag body is behind the torso."}]},
                "defects": []}]}

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def request_build(self):
        with patch.object(vlm, "Expectations", return_value=self.exp), patch.object(vlm, "QaPaths"), \
                patch.dict(os.environ, {"NALU_VISUAL_POST_QA_PROFILE": "STRICT"}):
            return vlm.build_request("keyframe", "E01", prop_component_clarifications=self.sidecar,
                                     out=self.request_path)

    def failures(self, answer=None):
        return vlm.validate_answers(self.request, s.digest(self.request_path), answer or self.answer)[0]

    def test_compiler_and_real_request_keep_explicit_prop_projection(self):
        spec = self.editorial["shots"][0]["prompt_spec"]
        self.assertEqual(spec["prop_visibility_review"], self.contract["shots"][0]["prompt_spec"]["prop_visibility_review"])
        exp = self.request["items"][0]["expectations"]
        self.assertEqual(exp["allowed_visible_props"], [])
        self.assertEqual(exp["props"], [])
        self.assertEqual(exp["prop_component_clarification"]["declaration"]["allowed_components"], ["cloth_shoulder_straps"])
        self.assertEqual(self.failures(), [])

    def test_real_submit_and_q1_action_consumer_recheck_component_scope(self):
        answers = self.write(self.folder / "answers.json", self.answer)
        submitted_path = self.folder / "submitted.json"
        _, submitted = vlm.submit(self.request_path, answers, out=submitted_path, materialise=False)
        self.assertEqual(submitted["validation"]["status"], "PASS")
        for tampered in (False, True):
            original = self.prompt.read_bytes()
            if tampered:
                self.prompt.write_bytes(original + b" changed")
            captured = {}
            original_writer = q1._evidence_file
            def stop_after_action(path, **kwargs):
                if kwargs["gate_id"] == q1.ACTION_GATE:
                    captured.update(kwargs["verification"])
                    raise RuntimeError("TEST_STOP_BEFORE_ADMISSION_SUBPROCESS")
                return original_writer(path, **kwargs)
            with patch.object(q1, "QaPaths", return_value=self.exp.p), \
                    patch.object(q1, "Expectations", return_value=self.exp), \
                    patch.object(q1, "still_gate_registry"), \
                    patch.object(q1, "measure_still_identity", return_value={"per_keyframe": {}}), \
                    patch.object(q1, "ocr_keyframes", return_value={"SHOT": {}}), \
                    patch.object(q1, "build_period_verification", return_value=({"decision": "PASS"}, [])), \
                    patch.object(q1, "build_identity_verification", return_value=({"decision": "PASS"}, [], "SYNTHETIC")), \
                    patch.object(q1, "_evidence_file", side_effect=stop_after_action):
                with self.assertRaisesRegex(RuntimeError, "TEST_STOP"):
                    q1.materialise("E01", submitted, submitted_path)
            self.assertEqual(captured["decision"], "FAIL" if tampered else "PASS")
            self.prompt.write_bytes(original)

    def test_parent_body_contents_or_other_component_not_covered(self):
        for field, value in (("parent_body_visible", True), ("contents_visible", True),
                             ("visible_components", ["bag_body"]), ("contents_visible", None)):
            answer = copy.deepcopy(self.answer)
            answer["items"][0]["observed"]["prop_component_observations"][0][field] = value
            self.assertTrue(any("OUTSIDE_SCOPE" in f for f in self.failures(answer)))

    def test_parent_label_without_qualified_observation_still_fails(self):
        answer = copy.deepcopy(self.answer)
        answer["items"][0]["observed"].pop("prop_component_observations")
        self.assertTrue(any("UNDECLARED_PROP_OBSERVED:bag" in f for f in self.failures(answer)))

    def test_no_component_seen_is_not_mandatory(self):
        answer = copy.deepcopy(self.answer)
        answer["items"][0]["observed"].update(observed_visible_props=[], prop_component_observations=[])
        self.assertEqual(self.failures(answer), [])

    def test_wrong_sha_in_source_prompt_image_sidecar_or_plan_fails(self):
        for path in (self.source, self.prompt, self.image, self.sidecar, self.plan):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                self.assertTrue(any("SHA_MISMATCH" in f for f in self.failures()))
                path.write_bytes(original)

    def test_other_image_cannot_reuse_component_proof(self):
        self.request["items"][0]["media"][0]["sha256"] = "0" * 64
        self.assertTrue(any("REQUEST_IMAGE_MISMATCH" in f for f in self.failures()))

    def test_unrelated_continuity_prop_never_becomes_allowed(self):
        answer = copy.deepcopy(self.answer)
        answer["items"][0]["observed"]["observed_visible_props"].append("UNDECLARED:box")
        self.assertTrue(any("UNDECLARED_PROP_OBSERVED:UNDECLARED:box" in f for f in self.failures(answer)))

    def test_wrong_entry_or_full_parent_permission_refused(self):
        for field, value in (("source_entry_state", "unrelated source"), ("parent_body_visible", True),
                             ("allowed_components", ["bag"])):
            changed = copy.deepcopy(self.clarification)
            changed["items"][0][field] = value
            self.write(self.sidecar, changed)
            with self.assertRaises(ValueError):
                self.request_build()


if __name__ == "__main__":
    unittest.main()
