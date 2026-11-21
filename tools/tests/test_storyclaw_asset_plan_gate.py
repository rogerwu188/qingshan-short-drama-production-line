import copy
import json
import tempfile
import unittest
from pathlib import Path

from tools import storyclaw_asset_plan_gate as gate


class StoryClawAssetPlanGateTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.private = Path(self._temp.name).resolve() / "private"
        self.private.mkdir()
        self.layers_dir = self.private / "writer_layers/TEST/E01"
        self.layers_dir.mkdir(parents=True)
        self.contract = self.layers_dir / "E01_GENERATION_CONTRACT_v1.json"
        self.contract.write_text(json.dumps({
            "schema": "qingshan.generation_contract.v3",
            "episode": "E01",
            "protagonist_ids": ["CHAR-LEAD"],
            "character_entities": [
                {"character_id": "CHAR-LEAD", "canonical_name": "主角", "aliases": []},
                {"character_id": "CHAR-ALLY", "canonical_name": "同伴", "aliases": []},
            ],
            "scene_states": [
                {"scene_id": "SCENE-A", "location_id": "LOC-A"},
                {"scene_id": "SCENE-B", "location_id": "LOC-B"},
            ],
            "shots": [
                {"shot_id": "E01-S01-01", "scene_id": "SCENE-A", "prompt_spec": {
                    "props": [{"prop_id": "PROP-SWORD"}],
                }},
                {"shot_id": "E01-S02-01", "scene_id": "SCENE-B", "prompt_spec": {
                    "props": [{"entity_id": "PROP-BOOK"}, {"prop_id": "PROP-SWORD"}],
                }},
            ],
        }), encoding="utf-8")
        self.layers = {
            "narrative_canonical": self.layers_dir / "E01_NARRATIVE_CANONICAL_v1.md",
            "directing_script": self.layers_dir / "E01_DIRECTING_SCRIPT_v1.md",
            "generation_contract": self.contract,
            "writer_manifest": self.layers_dir / "E01_manifest_v1.json",
        }
        self.layers["narrative_canonical"].write_text("narrative", encoding="utf-8")
        self.layers["directing_script"].write_text("directing", encoding="utf-8")
        self.layers["writer_manifest"].write_text("{}", encoding="utf-8")
        self.s1 = self.private / "pipeline_state/E01.json"
        self.s1.parent.mkdir(parents=True)
        self.s1.write_text(json.dumps({
            "episode": "E01",
            "series_scope": {"scope_id": "TEST"},
            "stages": {"S1": {"status": "PASS"}},
        }), encoding="utf-8")
        self.seq29 = self.private / "pipeline_logs/E01/seq29.json"
        self.seq29.parent.mkdir(parents=True)
        self.seq29.write_text(json.dumps({
            "schema": "nalu.writer_selfcheck_seq29.v1",
            "episode": "E01",
            "enforced": True,
            "status": "PASS",
        }), encoding="utf-8")
        self.s2 = self.private / "pipeline_logs/E01/S2_PREPRODUCTION_RECEIPT.json"
        self.s2.write_text(json.dumps({
            "schema": "nalu.s2_preproduction_receipt.v1",
            "episode": "E01",
            "series_scope_id": "TEST",
            "stage": "S2",
            "status": "PASS",
            "generation_contract_sha256": gate.sha256_file(self.contract),
            "writer_manifest_sha256": gate.sha256_file(self.layers["writer_manifest"]),
            "global_space_map_sha256": "1" * 64,
            "asset_requirements_sha256": "2" * 64,
            "preproduction_report_sha256": "3" * 64,
            "keyframes_included": False,
        }), encoding="utf-8")
        self.assets = self.private / "assets"
        self.assets.mkdir()
        for name in ("lead.jpg", "scene-a.jpg", "sword.jpg"):
            (self.assets / name).write_bytes(("bytes-" + name).encode())
        self.evidence = self._evidence()
        self.plan_path = self.private / "asset_plans/E01_ASSET_MATCH_PLAN.json"
        self.plan_path.parent.mkdir()
        self.plan = self._valid_plan()
        self._write_plan()

    def _evidence(self):
        return gate.build_script_evidence(
            episode="E01",
            series_scope_id="TEST",
            generation_contract_path=self.contract,
            layer_paths=self.layers,
            s1_gate_evidence_path=self.s1,
            s2_gate_evidence_path=self.s2,
            seq29_report_path=self.seq29,
            private_roots=[self.private],
        )

    def _match(self, entity_type, entity_id, filename, **extra):
        path = self.assets / filename
        return {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "source_path": str(path),
            "source_sha256": gate.sha256_file(path),
            "rights_basis": "USER_CONFIRMED_PRIVATE_PROJECT_USE",
            **extra,
        }

    def _valid_plan(self):
        proposals = [
            {"entity_type": "character", "entity_id": "CHAR-ALLY", "model": "gpt-image-2-fast", "prompt": "ally portrait", "estimated_credits": 11, "rights_and_identity_note": "Synthetic character proposal; confirm identity and use rights."},
            {"entity_type": "scene", "entity_id": "SCENE-B", "model": "gpt-image-2-fast", "prompt": "scene B", "estimated_credits": 12.5, "rights_and_identity_note": "Synthetic scene proposal for this private project."},
            {"entity_type": "prop", "entity_id": "PROP-BOOK", "model": "gpt-image-2-fast", "prompt": "book reference", "estimated_credits": "3.5", "rights_and_identity_note": "Synthetic prop proposal for this private project."},
        ]
        return {
            "schema": gate.PLAN_SCHEMA,
            "status": "PROPOSED",
            "episode": "E01",
            "series_scope_id": "TEST",
            "script_evidence": self.evidence,
            "script_evidence_sha256": self.evidence["script_evidence_sha256"],
            "script_summary": "The lead and ally move through two scenes.",
            "assumptions": [],
            "risks": [],
            "rights_and_identity_notes": [
                "Uploaded references require the user's right to use them; AI proposals remain private until separately released."
            ],
            "character_matches": [self._match(
                "character", "CHAR-LEAD", "lead.jpg",
                media_kind="photo", source_kind="USER_UPLOAD",
            )],
            "scene_matches": [self._match("scene", "SCENE-A", "scene-a.jpg")],
            "prop_matches": [self._match("prop", "PROP-SWORD", "sword.jpg")],
            "ai_generation_proposals": proposals,
            "total_estimated_credits": 27,
        }

    def _write_plan(self):
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")

    def _plan_kwargs(self):
        return {
            "episode": "E01",
            "series_scope_id": "TEST",
            "generation_contract_path": self.contract,
            "layer_paths": self.layers,
            "s1_gate_evidence_path": self.s1,
            "s2_gate_evidence_path": self.s2,
            "seq29_report_path": self.seq29,
            "private_roots": [self.private],
            "allowed_models": {"gpt-image-2-fast"},
        }

    def test_complete_plan_passes_and_extracts_all_script_entities(self):
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["required_entities"]["character"], ["CHAR-ALLY", "CHAR-LEAD"])
        self.assertEqual(report["required_entities"]["scene"], ["SCENE-A", "SCENE-B"])
        self.assertEqual(report["required_entities"]["prop"], ["PROP-BOOK", "PROP-SWORD"])
        self.assertEqual(report["total_estimated_credits"], "27.0")

    def test_empty_plan_cannot_pass(self):
        self.plan.update({
            "character_matches": [], "scene_matches": [], "prop_matches": [],
            "ai_generation_proposals": [], "total_estimated_credits": 0,
        })
        self._write_plan()
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIn("REQUIRED_ENTITY_UNCOVERED:character:CHAR-LEAD", report["failures"])
        self.assertIn("REQUIRED_ENTITY_UNCOVERED:scene:SCENE-A", report["failures"])
        self.assertIn("REQUIRED_ENTITY_UNCOVERED:prop:PROP-SWORD", report["failures"])

    def test_every_match_list_is_required_even_when_ai_covers_items(self):
        self.plan.pop("scene_matches")
        self._write_plan()
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("MATCH_LIST_MISSING:scene_matches", report["failures"])

    def test_matched_asset_must_be_private_real_and_sha_bound(self):
        outside = Path(self._temp.name) / "outside.jpg"
        outside.write_bytes(b"outside")
        row = self.plan["scene_matches"][0]
        row["source_path"] = str(outside.resolve())
        row["source_sha256"] = "0" * 64
        self._write_plan()
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("MATCH_SOURCE_NOT_PRIVATE:scene:SCENE-A", report["failures"])
        self.assertIn("MATCH_SOURCE_SHA256_MISMATCH:scene:SCENE-A", report["failures"])

    def test_ai_proposal_requires_allowed_model_prompt_and_numeric_cost(self):
        row = self.plan["ai_generation_proposals"][0]
        row["model"] = "unapproved-model"
        row["prompt"] = ""
        row["estimated_credits"] = True
        self.plan["total_estimated_credits"] = 16
        self._write_plan()
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("AI_PROPOSAL_MODEL_NOT_ALLOWED:character:CHAR-ALLY", report["failures"])
        self.assertIn("AI_PROPOSAL_PROMPT_MISSING:character:CHAR-ALLY", report["failures"])
        self.assertIn("AI_PROPOSAL_ESTIMATED_CREDITS_INVALID:character:CHAR-ALLY", report["failures"])

    def test_protagonist_needs_user_uploaded_photo_or_explicit_ai_plan(self):
        self.plan["character_matches"][0]["source_kind"] = "LIBRARY_MATCH"
        self._write_plan()
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("PROTAGONIST_REQUIRES_USER_PHOTO_OR_AI:CHAR-LEAD", report["failures"])

        self.plan["character_matches"] = []
        self.plan["ai_generation_proposals"].append({
            "entity_type": "character", "entity_id": "CHAR-LEAD",
            "model": "gpt-image-2-fast", "prompt": "create lead portrait",
            "estimated_credits": 11,
            "rights_and_identity_note": "Synthetic protagonist; user must approve identity and use rights.",
        })
        self.plan["total_estimated_credits"] = 38
        self._write_plan()
        self.assertEqual(
            gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())["status"],
            "PASS",
        )

    def test_total_cost_must_equal_exact_proposal_sum(self):
        self.plan["total_estimated_credits"] = 26.99
        self._write_plan()
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("TOTAL_ESTIMATED_CREDITS_MISMATCH", report["failures"])

    def _historical_plan(self):
        row = self.plan["character_matches"][0]
        row["source_kind"] = "HISTORICAL_GENERATED_IDENTITY"
        self.history_path = self.private / "historical-library.json"
        self.review_path = self.private / "current-reference-review.json"
        self.history = {
            "schema": "qingshan.asset_library.v1", "episode": "E00",
            "project_id": "TEST", "assets": {"characters": {"CHAR-LEAD": {
                "asset_id": "CHAR-LEAD", "category": "characters",
                # Neither this status nor any old PASS is admission authority.
                "status": "DRAFT", "qa": {"status": "NOT_VERIFIED",
                    "review_path": "/missing/historical-approval.json"},
                "artifacts": [{"role": "canonical_identity_reference",
                    "path": "/missing/old-location.jpg", "sha256": row["source_sha256"]}],
            }}},
        }
        row["historical_identity_reuse"] = {
            "library_path": str(self.history_path),
            "current_review_path": str(self.review_path),
        }
        self.review = {
            "schema": gate.HISTORICAL_REVIEW_SCHEMA,
            "status": "REUSE_REFERENCE_REVIEWED", "episode": "E01",
            "series_scope_id": "TEST", "entity_id": "CHAR-LEAD",
            "source_path": row["source_path"], "source_sha256": row["source_sha256"],
            "review_scope": "EXACT_REFERENCE_REUSE_ONLY",
            "reviewer_type": "AGENT", "reviewer_id": "test-agent",
            "image_actually_viewed": True, "identity_changed": False,
            "human_review_claimed": False, "historical_owner_approval_claimed": False,
            "observation": "Test fixture only: unchanged single character reference.",
            "reviewed_at_utc": "2026-10-31T01:02:03Z",
        }
        self._write_historical()
        return row

    def _write_historical(self):
        self.history_path.write_text(json.dumps(self.history), encoding="utf-8")
        reuse = self.plan["character_matches"][0]["historical_identity_reuse"]
        reuse["library_sha256"] = gate.sha256_file(self.history_path)
        self.review["historical_library_sha256"] = reuse["library_sha256"]
        self.review_path.write_text(json.dumps(self.review), encoding="utf-8")
        reuse["current_review_sha256"] = gate.sha256_file(self.review_path)
        self._write_plan()

    def _historical_report(self):
        return gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())

    def test_historical_same_identity_allows_current_agent_review_without_old_approval(self):
        self._historical_plan()
        before = {str(p): p.read_bytes() for p in self.private.rglob("*") if p.is_file()}
        report = self._historical_report()
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.private.rglob("*") if p.is_file()})
        self.assertEqual(json.loads(self.plan_path.read_text())["character_matches"][0]["source_kind"],
                         "HISTORICAL_GENERATED_IDENTITY")

    def test_historical_library_schema_scope_episode_and_identity_are_bound(self):
        self._historical_plan()
        baseline = copy.deepcopy(self.history)
        mutations = [
            ("schema", "invented", "LIBRARY_SCHEMA_INVALID"),
            ("project_id", "OTHER", "LIBRARY_SCOPE_MISMATCH"),
            ("series_scope_id", "OTHER", "LIBRARY_SCOPE_MISMATCH"),
            ("episode", "E01", "LIBRARY_NOT_PRIOR_EPISODE"),
            ("episode", "E02", "LIBRARY_NOT_PRIOR_EPISODE"),
            ("episode", "", "LIBRARY_NOT_PRIOR_EPISODE"),
            ("assets", {"characters": {}}, "LIBRARY_CHARACTER_MISMATCH"),
        ]
        for key, value, failure in mutations:
            with self.subTest(key=key, value=value):
                self.history = copy.deepcopy(baseline)
                self.history[key] = value
                self._write_historical()
                self.assertIn(f"HISTORICAL_IDENTITY_{failure}:CHAR-LEAD", self._historical_report()["failures"])

    def test_historical_wardrobe_scene_and_new_image_cannot_be_identity_reuse(self):
        self._historical_plan()
        baseline = copy.deepcopy(self.history)
        for mutation in ("character", "category", "role", "sha"):
            with self.subTest(mutation=mutation):
                self.history = copy.deepcopy(baseline)
                old = self.history["assets"]["characters"]["CHAR-LEAD"]
                if mutation == "character": old["asset_id"] = "CHAR-OTHER"
                if mutation == "category": old["category"] = "scenes"
                if mutation == "role": old["artifacts"][0]["role"] = "WARDROBE_REFERENCE"
                if mutation == "sha": old["artifacts"][0]["sha256"] = "0" * 64
                self._write_historical()
                self.assertEqual(self._historical_report()["status"], "BLOCKED")

    def test_historical_current_image_bytes_must_still_match(self):
        self._historical_plan()
        (self.assets / "lead.jpg").write_bytes(b"new identity")
        self.assertIn("MATCH_SOURCE_SHA256_MISMATCH:character:CHAR-LEAD", self._historical_report()["failures"])

    def test_historical_reuse_cannot_override_new_identity_or_owner_image_review_contract(self):
        self._historical_plan()
        contract = json.loads(self.contract.read_text())
        for mode, status in (
            ("AUTHORIZED_NEW_IMAGE_PENDING_REVIEW", "PENDING_CURRENT_EPISODE_ADMISSION"),
            ("EXISTING_REFERENCE_REVIEW_REQUIRED", "AUTHORIZED_TO_CREATE_PENDING_OWNER_IMAGE_REVIEW"),
        ):
            with self.subTest(mode=mode, status=status):
                contract["character_entities"][0].update(
                    identity_source={"mode": mode}, identity_binding_status=status)
                self.contract.write_text(json.dumps(contract))
                s2 = json.loads(self.s2.read_text())
                s2["generation_contract_sha256"] = gate.sha256_file(self.contract)
                self.s2.write_text(json.dumps(s2))
                self.evidence = self._evidence()
                self.plan["script_evidence"] = self.evidence
                self.plan["script_evidence_sha256"] = self.evidence["script_evidence_sha256"]
                self._write_plan()
                self.assertIn("HISTORICAL_IDENTITY_CURRENT_CONTRACT_REQUIRES_NEW_IDENTITY_OR_OWNER_REVIEW:CHAR-LEAD",
                              self._historical_report()["failures"])

    def test_historical_receipt_rejects_owner_claims_identity_change_and_unviewed_image(self):
        self._historical_plan()
        baseline = copy.deepcopy(self.review)
        for field, value in (
            ("reviewer_type", "LINE_OWNER"), ("human_review_claimed", True),
            ("historical_owner_approval_claimed", True), ("identity_changed", True),
            ("image_actually_viewed", False), ("image_actually_viewed", 1),
            ("identity_changed", 0), ("review_scope", "NEW_IDENTITY_APPROVED"),
            ("status", "PASS"), ("entity_id", "CHAR-OTHER"),
            ("source_sha256", "0" * 64), ("source_path", "/another/image.jpg"),
            ("series_scope_id", "OTHER"), ("episode", "E00"),
        ):
            with self.subTest(field=field, value=value):
                self.review = copy.deepcopy(baseline)
                self.review[field] = value
                self._write_historical()
                self.assertIn(f"HISTORICAL_IDENTITY_REVIEW_FIELD_MISMATCH:{field}:CHAR-LEAD",
                              self._historical_report()["failures"])

    def test_historical_review_requires_attribution_observation_and_timestamp(self):
        self._historical_plan()
        baseline = copy.deepcopy(self.review)
        for field in ("reviewer_id", "observation", "reviewed_at_utc"):
            with self.subTest(field=field):
                self.review = copy.deepcopy(baseline)
                self.review.pop(field)
                self._write_historical()
                self.assertEqual(self._historical_report()["status"], "BLOCKED")

    def test_historical_evidence_is_required_private_sha_bound_and_parseable(self):
        self._historical_plan()
        for prefix, file in (("library", self.history_path), ("current_review", self.review_path)):
            for mutation in ("missing", "tampered", "outside", "json"):
                with self.subTest(prefix=prefix, mutation=mutation):
                    self._write_historical()
                    reuse = self.plan["character_matches"][0]["historical_identity_reuse"]
                    if mutation == "missing": file.unlink()
                    elif mutation == "tampered": file.write_text("{}")
                    elif mutation == "outside":
                        outside = Path(self._temp.name) / "outside.json"
                        outside.write_bytes(file.read_bytes())
                        reuse[prefix + "_path"] = str(outside)
                    else:
                        file.write_text("not-json")
                        reuse[prefix + "_sha256"] = gate.sha256_file(file)
                    self._write_plan()
                    self.assertEqual(self._historical_report()["status"], "BLOCKED")
                    reuse[prefix + "_path"] = str(file)
        self.plan["character_matches"][0].pop("historical_identity_reuse")
        self._write_plan()
        self.assertIn("HISTORICAL_IDENTITY_EVIDENCE_MISSING:CHAR-LEAD", self._historical_report()["failures"])

    def test_historical_library_only_or_fake_user_upload_label_is_not_enough(self):
        row = self._historical_plan()
        row["historical_identity_reuse"].pop("current_review_path")
        self._write_plan()
        self.assertEqual(self._historical_report()["status"], "BLOCKED")
        for source_kind in ("USER_UPLOAD", "LIBRARY_MATCH"):
            row["source_kind"] = source_kind
            self._write_plan()
            self.assertIn("HISTORICAL_IDENTITY_SOURCE_KIND_MISMATCH:CHAR-LEAD", self._historical_report()["failures"])

    def test_historical_reference_branch_also_validates_supporting_characters(self):
        row = self._historical_plan()
        row["entity_id"] = "CHAR-ALLY"
        self.plan["ai_generation_proposals"][0]["entity_id"] = "CHAR-LEAD"
        self._write_plan()
        self.assertIn("HISTORICAL_IDENTITY_LIBRARY_CHARACTER_MISMATCH:CHAR-ALLY", self._historical_report()["failures"])

    def test_historical_reference_branch_never_covers_scene(self):
        self._historical_plan()
        scene = self.plan["scene_matches"][0]
        scene.update(copy.deepcopy(self.plan["character_matches"][0]))
        scene.update(entity_type="scene", entity_id="SCENE-A")
        self._write_plan()
        self.assertIn("HISTORICAL_IDENTITY_NOT_CHARACTER:SCENE-A", self._historical_report()["failures"])

    def test_historical_legacy_single_panel_derivation_requires_exact_identity(self):
        self._historical_plan()
        self.history["schema"] = "ai_drama.production_asset_library.v1"
        ref = self.history["assets"]["characters"]["CHAR-LEAD"]["artifacts"][0]
        ref.pop("role")
        ref.update(view="FRONT_PANEL", derivation={"entity_id": "CHAR-LEAD",
            "sha256": ref["sha256"], "operation": "CROP_ONLY_NO_GENERATION"})
        self._write_historical()
        self.assertEqual(self._historical_report()["status"], "PASS")
        ref["derivation"]["operation"] = "GENERATE_NEW_FACE"
        self._write_historical()
        self.assertEqual(self._historical_report()["status"], "BLOCKED")

    def test_surviving_home_alias_keeps_original_script_digest(self):
        alias = self.private.parent / "home-alias"
        alias.symlink_to(self.private, target_is_directory=True)
        evidence = self.plan["script_evidence"]
        for binding in [*evidence["layers"].values(), evidence["s1_gate_evidence"],
                        evidence["s2_preproduction_evidence"], evidence["writer_selfcheck_seq29"]]:
            binding["path"] = str(alias / Path(binding["path"]).relative_to(self.private))
        evidence.pop("script_evidence_sha256")
        evidence["script_evidence_sha256"] = gate._canonical_sha256(evidence)
        self.plan["script_evidence_sha256"] = evidence["script_evidence_sha256"]
        self._write_plan()
        before = self.plan_path.read_bytes()
        result = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertEqual(result["status"], "PASS", result["failures"])
        self.assertEqual(result["script_evidence_sha256"], evidence["script_evidence_sha256"])
        self.assertEqual(self.plan_path.read_bytes(), before)
        alias.unlink()
        result = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("SCRIPT_EVIDENCE_BINDING_MISMATCH", result["failures"])

    def test_equal_bytes_at_different_file_do_not_rebind_approval(self):
        evidence = copy.deepcopy(self.evidence)
        copied = self.private / "copy.md"
        copied.write_bytes(self.layers["narrative_canonical"].read_bytes())
        evidence["layers"]["narrative_canonical"]["path"] = str(copied)
        evidence.pop("script_evidence_sha256")
        evidence["script_evidence_sha256"] = gate._canonical_sha256(evidence)
        self.assertFalse(gate._same_script_files(evidence, self.evidence))
        tampered = copy.deepcopy(self.evidence)
        tampered["script_evidence_sha256"] = "0" * 64
        self.assertFalse(gate._same_script_files(tampered, self.evidence))

    def test_historical_agent_review_does_not_replace_owner_plan_confirmation(self):
        self._historical_plan()
        root = self.private / "receipts"
        root.mkdir()
        agent_receipt = root / "agent-not-owner.json"
        agent_receipt.write_bytes(self.review_path.read_bytes())
        report = gate.validate_confirmation_receipt(agent_receipt,
            **self._receipt_kwargs(agent_receipt, gate.sha256_file(agent_receipt)))
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIn("RECEIPT_FIELD_MISMATCH:line_owner_id", report["failures"])
        owner_receipt = root / "owner.json"
        owner_receipt.write_text(json.dumps(self._receipt()))
        kwargs = self._receipt_kwargs(owner_receipt, gate.sha256_file(owner_receipt))
        self.assertEqual(gate.validate_confirmation_receipt(owner_receipt, **kwargs)["status"], "PASS")
        self.review["identity_changed"] = True
        self._write_historical()
        self.assertEqual(gate.validate_confirmation_receipt(owner_receipt, **kwargs)["status"], "BLOCKED")

    def test_duplicate_match_and_ai_proposal_is_ambiguous(self):
        self.plan["ai_generation_proposals"].append({
            "entity_type": "scene", "entity_id": "SCENE-A",
            "model": "gpt-image-2-fast", "prompt": "duplicate", "estimated_credits": 1,
            "rights_and_identity_note": "Synthetic scene proposal.",
        })
        self.plan["total_estimated_credits"] = 28
        self._write_plan()
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("REQUIRED_ENTITY_AMBIGUOUS:scene:SCENE-A", report["failures"])

    def test_any_writer_layer_change_invalidates_plan(self):
        self.layers["directing_script"].write_text("changed", encoding="utf-8")
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("SCRIPT_EVIDENCE_BINDING_MISMATCH", report["failures"])
        self.assertIn("SCRIPT_EVIDENCE_SHA256_MISMATCH", report["failures"])

    def test_s1_and_seq29_must_be_real_current_pass_evidence(self):
        s1 = json.loads(self.s1.read_text())
        s1["series_scope"]["scope_id"] = "OTHER"
        self.s1.write_text(json.dumps(s1), encoding="utf-8")
        seq29 = json.loads(self.seq29.read_text())
        seq29["enforced"] = False
        self.seq29.write_text(json.dumps(seq29), encoding="utf-8")
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("S1_EVIDENCE_SCOPE_MISMATCH", report["failures"])
        self.assertIn("SEQ29_REPORT_NOT_ENFORCED", report["failures"])

    def test_s2_free_preproduction_receipt_is_required_and_script_bound(self):
        s2 = json.loads(self.s2.read_text())
        s2["status"] = "BLOCKED"
        s2["generation_contract_sha256"] = "0" * 64
        self.s2.write_text(json.dumps(s2), encoding="utf-8")
        report = gate.validate_asset_plan(self.plan_path, **self._plan_kwargs())
        self.assertIn("S2_EVIDENCE_NOT_PASS", report["failures"])
        self.assertIn("S2_CONTRACT_SHA256_MISMATCH", report["failures"])

    def _receipt(self):
        report = gate.require_valid_asset_plan(self.plan_path, **self._plan_kwargs())
        return {
            "schema": gate.CONFIRMATION_RECEIPT_SCHEMA,
            "status": "CONFIRMED",
            "episode": "E01",
            "series_scope_id": "TEST",
            "line_owner_id": "owner-1",
            "verbatim": "确认整套素材方案并按预算执行。",
            "message_or_event_id": "storyclaw-message-123",
            "asset_plan_sha256": report["asset_plan_sha256"],
            "script_evidence_sha256": report["script_evidence_sha256"],
            "confirmed_at_utc": "2026-09-20T12:00:00Z",
        }

    def _receipt_kwargs(self, receipt_path, receipt_sha):
        return {
            "receipt_root": self.private / "receipts",
            "expected_receipt_sha256": receipt_sha,
            "expected_line_owner_id": "owner-1",
            "plan_path": self.plan_path,
            **self._plan_kwargs(),
        }

    def test_private_sha_bound_line_owner_receipt_passes(self):
        root = self.private / "receipts"
        root.mkdir()
        receipt = root / "confirm.json"
        receipt.write_text(json.dumps(self._receipt()), encoding="utf-8")
        report = gate.validate_confirmation_receipt(
            receipt, **self._receipt_kwargs(receipt, gate.sha256_file(receipt))
        )
        self.assertEqual(report["status"], "PASS", report)

    def test_receipt_outside_configured_root_and_wrong_sha_are_rejected(self):
        (self.private / "receipts").mkdir()
        receipt = self.private / "elsewhere.json"
        receipt.write_text(json.dumps(self._receipt()), encoding="utf-8")
        report = gate.validate_confirmation_receipt(
            receipt, **self._receipt_kwargs(receipt, "0" * 64)
        )
        self.assertIn("RECEIPT_OUTSIDE_CONFIGURED_ROOT", report["failures"])
        self.assertIn("RECEIPT_SHA256_MISMATCH", report["failures"])

    def test_configured_receipt_root_must_itself_be_private(self):
        outside_root = Path(self._temp.name) / "outside-receipts"
        outside_root.mkdir()
        receipt = outside_root / "confirm.json"
        receipt.write_text(json.dumps(self._receipt()), encoding="utf-8")
        kwargs = self._receipt_kwargs(receipt, gate.sha256_file(receipt))
        kwargs["receipt_root"] = outside_root.resolve()
        report = gate.validate_confirmation_receipt(receipt.resolve(), **kwargs)
        self.assertIn("RECEIPT_ROOT_NOT_PRIVATE", report["failures"])

    def test_arbitrary_confirmation_json_is_rejected(self):
        root = self.private / "receipts"
        root.mkdir()
        receipt = root / "fake.json"
        receipt.write_text(json.dumps({"status": "CONFIRMED"}), encoding="utf-8")
        report = gate.validate_confirmation_receipt(
            receipt, **self._receipt_kwargs(receipt, gate.sha256_file(receipt))
        )
        self.assertIn("RECEIPT_FIELD_MISMATCH:schema", report["failures"])
        self.assertIn("RECEIPT_FIELD_MISMATCH:line_owner_id", report["failures"])
        self.assertIn("RECEIPT_VERBATIM_MISSING", report["failures"])
        self.assertIn("RECEIPT_MESSAGE_OR_EVENT_ID_MISSING", report["failures"])
        self.assertIn("RECEIPT_CONFIRMED_AT_UTC_INVALID", report["failures"])

    def test_script_change_after_confirmation_invalidates_receipt(self):
        root = self.private / "receipts"
        root.mkdir()
        receipt = root / "confirm.json"
        receipt.write_text(json.dumps(self._receipt()), encoding="utf-8")
        receipt_sha = gate.sha256_file(receipt)
        self.layers["narrative_canonical"].write_text("changed", encoding="utf-8")
        report = gate.validate_confirmation_receipt(
            receipt, **self._receipt_kwargs(receipt, receipt_sha)
        )
        self.assertEqual(report["status"], "BLOCKED")
        self.assertTrue(any(
            value.startswith("ASSET_PLAN_NOT_VALID:SCRIPT_EVIDENCE_")
            for value in report["failures"]
        ))


if __name__ == "__main__":
    unittest.main()
