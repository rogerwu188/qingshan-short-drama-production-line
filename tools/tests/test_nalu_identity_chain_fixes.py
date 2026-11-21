"""Roger 2026-09-18 identity chain fixes ①–④ (nalu line): source-photo likeness at the PASS threshold,
face plate first in keyframe references with a non-character cap, one headshot plate per visible
character on every video unit, and 3/4 / profile faces measured in Q1."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT))


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


with patch.dict(os.environ, {
    "NALU_ENGINE_ROOT": str(ROOT),
    "NALU_RUNTIME_ROOT": tempfile.mkdtemp(),
}):
    lock = load("identity_qa_lock")
    kfm = load("build_keyframe_manifest")
    q1 = load("keyframe_q1_builder")


class SourceLikeness(unittest.TestCase):
    def test_suffixed_source_photo_is_found_and_never_another_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "CHAR-QINMING__SOURCE_V2_TANG.png").write_bytes(b"x")
            (folder / "CHAR-LIANGWANQING.png").write_bytes(b"x")
            (folder / "E05_CHAR-LUWENHUI__FRONT_NEUTRAL_HEADSHOT_1.png").write_bytes(b"x")
            self.assertEqual(lock.find_operator_source("CHAR-QINMING", folder).name, "CHAR-QINMING__SOURCE_V2_TANG.png")
            self.assertEqual(lock.find_operator_source("CHAR-LIANGWANQING", folder).name, "CHAR-LIANGWANQING.png")
            self.assertIsNone(lock.find_operator_source("CHAR-LU", folder))
            self.assertIsNone(lock.find_operator_source("CHAR-LUWENHUI", folder))

    def test_any_plate_below_pass_threshold_fails(self):
        scores = [{"plate": "/p/FRONT.png", "cosine_vs_source": 0.351},
                  {"plate": "/p/TQ.png", "cosine_vs_source": 0.407},
                  {"plate": "/p/FULL.png", "cosine_vs_source": 0.559}]
        failures = lock.source_likeness_failures(scores, 0.45)
        self.assertEqual(len(failures), 2)
        self.assertTrue(all(f.startswith("SOURCE_LIKENESS_BELOW_PASS_THRESHOLD:") for f in failures))
        self.assertEqual(lock.source_likeness_failures([{"plate": "a", "cosine_vs_source": 0.8}], 0.45), [])


@unittest.skipUnless(importlib.util.find_spec("PIL"), "media adapter Pillow required; run in production media venv")
class ExistingIdentityViewIntake(unittest.TestCase):
    """Historical views are additive review inputs, not generated task aliases."""

    def setUp(self):
        from PIL import Image
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vlm = load("vlm_review_protocol")
        self.paths = SimpleNamespace(
            episode="E02", scope_id="SERIES", series_id="SERIES",
            character_sources=self.root / "series/character_sources",
            plates=self.root / "E02/identity/plates",
            identity=self.root / "E02/identity")
        self.paths.plates.mkdir(parents=True)
        self.photo = self.paths.character_sources / "CHAR-A/old_portrait.png"
        self.photo.parent.mkdir(parents=True)
        Image.new("RGB", (406, 410), "red").save(self.photo)
        self.item = {"character_id": "CHAR-A", "path": str(self.photo),
                     "sha256": lock.sha256_file(self.photo),
                     "declared_view": "FRONT_NEUTRAL_HEADSHOT",
                     "source_kind": "HISTORICAL_IDENTITY_DERIVATIVE"}
        self.intake = self.root / "intake.json"
        self.data = {"schema": self.vlm.EXISTING_IDENTITY_SCHEMA, "episode": "E02",
                     "scope_id": "SERIES", "items": [self.item]}
        self.deliverables = ["FULL_BODY_STANDING", "FRONT_NEUTRAL_HEADSHOT", "THREE_QUARTER_BUST"]
        self.subject = {"item_id": "CHAR-A", "asset_id": "CHAR-A", "category": "characters",
                        "expectations": {"card_deliverables": self.deliverables}}

    def _bound(self):
        self.intake.write_text(json.dumps(self.data))
        return self.vlm.existing_identity_media(self.intake, self.paths, {"CHAR-A": self.subject})

    def test_real_declared_view_and_aspect_survive_lock_artifacts(self):
        media = self._bound()["CHAR-A"]
        self.vlm.validate_existing_identity_media([{**self.subject, "media": media}], self.paths)
        artifacts = lock._artifacts([self.photo], self.deliverables, media)
        self.assertEqual(artifacts[0]["role"], "FRONT_NEUTRAL_HEADSHOT")
        self.assertEqual(artifacts[0]["aspect_ratio"], "203:205")
        self.assertEqual(artifacts[0]["sha256"], self.item["sha256"])
        self.assertFalse(artifacts[0]["canonical_identity_reference"])
        self.assertNotIn("provider_task_id", artifacts[0])

    def test_missing_file_rejected(self):
        self.photo.unlink()
        with self.assertRaisesRegex(ValueError, "FILE_MISSING"):
            self._bound()

    def test_wrong_sha_rejected(self):
        self.item["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA_MISMATCH"):
            self._bound()

    def test_wrong_character_and_symlink_rejected(self):
        other = self.paths.character_sources / "CHAR-B/other.png"
        other.parent.mkdir(parents=True)
        other.write_bytes(self.photo.read_bytes())
        self.item["path"] = str(other)
        with self.assertRaisesRegex(ValueError, "CHARACTER_PATH_MISMATCH"):
            self._bound()
        link = self.photo.parent / "borrowed.png"
        link.symlink_to(other)
        self.item["path"] = str(link)
        with self.assertRaisesRegex(ValueError, "CHARACTER_PATH_MISMATCH"):
            self._bound()

    def test_wrong_scope_or_episode_rejected(self):
        for field in ("scope_id", "episode"):
            with self.subTest(field=field):
                previous = self.data[field]
                self.data[field] = "OTHER"
                with self.assertRaisesRegex(ValueError, "SCOPE_OR_SCHEMA"):
                    self._bound()
                self.data[field] = previous

    def test_unknown_character_or_undeclared_view_rejected(self):
        self.item["character_id"] = "CHAR-OTHER"
        with self.assertRaisesRegex(ValueError, "SUBJECT_OR_VIEW"):
            self._bound()
        self.item["character_id"] = "CHAR-A"
        self.item["declared_view"] = "MULTIVIEW_REFERENCE_SHEET"
        with self.assertRaisesRegex(ValueError, "SUBJECT_OR_VIEW"):
            self._bound()

    def test_duplicate_sha_cannot_fill_multiple_views(self):
        self.data["items"].append({**self.item, "declared_view": "THREE_QUARTER_BUST"})
        with self.assertRaisesRegex(ValueError, "DUPLICATE_SHA"):
            self._bound()

    def test_current_generation_copy_cannot_be_called_historical(self):
        (self.paths.plates / "new-task.png").write_bytes(self.photo.read_bytes())
        with self.assertRaisesRegex(ValueError, "CURRENT_GENERATION_NOT_REFERENCE"):
            self._bound()

    def test_provider_claim_and_invalid_image_rejected(self):
        self.item["provider_task_id"] = "invented"
        with self.assertRaisesRegex(ValueError, "FIELDS_INVALID"):
            self._bound()
        self.item.pop("provider_task_id")
        self.photo.write_bytes(b"not an image")
        self.item["sha256"] = lock.sha256_file(self.photo)
        with self.assertRaisesRegex(ValueError, "IMAGE_INVALID"):
            self._bound()

    def test_intake_or_image_changed_after_request_rejected(self):
        media = self._bound()["CHAR-A"]
        request = [{**self.subject, "media": media}]
        self.intake.write_text(self.intake.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "INTAKE_BINDING_INVALID"):
            self.vlm.validate_existing_identity_media(request, self.paths)
        media = self._bound()["CHAR-A"]
        self.photo.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA_MISMATCH"):
            self.vlm.validate_existing_identity_media([{**self.subject, "media": media}], self.paths)

    def test_media_declared_view_tampering_rejected(self):
        media = self._bound()["CHAR-A"]
        media[0]["declared_view"] = "THREE_QUARTER_BUST"
        with self.assertRaisesRegex(ValueError, "MEDIA_BINDING_MISMATCH"):
            self.vlm.validate_existing_identity_media([{**self.subject, "media": media}], self.paths)

    def test_official_request_preserves_all_generated_plates_and_null_template(self):
        from PIL import Image
        generated = self.paths.plates / "E02_CHAR-A_real-task.png"
        Image.new("RGB", (9, 16), "blue").save(generated)
        self._bound()
        exp = SimpleNamespace(shots={}, library={}, contract={}, character_ids=lambda: ["CHAR-A"],
                              character_name_to_id=lambda: {}, forbidden_terms=lambda: [],
                              identity_subjects=lambda: [dict(self.subject)])
        with patch.object(self.vlm, "QaPaths", return_value=self.paths), \
                patch.object(self.vlm, "Expectations", return_value=exp), \
                patch.object(self.vlm, "RUNTIME_PREPRODUCTION", self.root / "preproduction"):
            request = self.vlm.build_request("identity", "E02", identity_intake=self.intake,
                                             out=self.root / "request.json")
        media = request["items"][0]["media"]
        self.assertEqual(sum(m["role"] == "IDENTITY_PLATE" for m in media), 2)
        self.assertIn(str(generated), [m["path"] for m in media])
        self.assertEqual(media[1]["declared_view"], "FRONT_NEUTRAL_HEADSHOT")
        self.assertEqual(request["items"][0]["expectations"]["card_deliverables"], self.deliverables)
        template = self.vlm.example_answers(request)
        self.assertIsNone(template["items"][0]["answers"]["all_required_views_present"])
        self.assertTrue(template[self.vlm.TEMPLATE_MARKER])

    def test_materialiser_refuses_changed_source_before_writes_or_measurement(self):
        media = self._bound()["CHAR-A"]
        self.photo.unlink()
        with patch.object(lock, "QaPaths", return_value=self.paths), \
                patch.object(lock, "Expectations", return_value=SimpleNamespace()), \
                patch.object(lock, "write_json") as writer, \
                patch.object(lock, "measure_plate_identity") as measure:
            result = lock.materialise("E02", {"items": [{"request_item": {**self.subject, "media": media}}]},
                                      self.root / "unused.json")
        self.assertEqual(result["status"], "MATERIALISATION_BLOCKED")
        writer.assert_not_called()
        measure.assert_not_called()

    def test_no_intake_keeps_legacy_generated_artifacts(self):
        expected = {"role": "FULL_BODY_STANDING", "canonical_identity_reference": True,
                    "media_type": "image/png", "path": str(self.photo),
                    "sha256": lock.sha256_file(self.photo), "aspect_ratio": "9:16"}
        self.assertEqual(lock._artifacts([self.photo], self.deliverables), [expected])

    def test_imported_view_is_measured_and_cannot_bypass_measurement_failure(self):
        from PIL import Image
        generated = self.paths.plates / "E02_CHAR-A_real-task.png"
        Image.new("RGB", (9, 16), "blue").save(generated)
        imported = self._bound()["CHAR-A"]
        media = [self.vlm._media_row(generated, "IDENTITY_PLATE"), *imported,
                 self.vlm._media_row(self.photo, "OPERATOR_SOURCE_REFERENCE")]
        self.paths.identity_library = self.root / "identity_library.json"
        self.paths.asset_library = self.root / "asset_library.json"
        self.paths.character_registry = self.root / "registry.json"
        self.paths.asset_requirements = self.root / "requirements.json"
        self.paths.identity_qa = self.root / "identity_qa.json"
        submitted_path = self.root / "submitted.json"
        submitted_path.write_text("{}")
        submitted = {"items": [{"item_id": "CHAR-A", "verdict": "PASS",
                                "request_item": {**self.subject, "media": media},
                                "answers": {"all_required_views_present": "PASS"}}]}
        for decision in ("FAIL", "PASS"):
            with self.subTest(measurement=decision):
                library = {"schema": lock.LIBRARY_SCHEMA, "project_id": "SERIES",
                           "assets": {"characters": {"CHAR-A": {"specification": {}}}}}
                self.paths.identity_library.write_text(json.dumps(library))
                self.paths.asset_library.write_text(json.dumps(library))
                measurement = {"decision": decision, "method": "TEST_DOUBLE",
                               "failures": ["SYNTHETIC_MEASUREMENT_FAIL"] if decision == "FAIL" else []}
                with patch.object(lock, "QaPaths", return_value=self.paths), \
                        patch.object(lock, "Expectations", return_value=SimpleNamespace()), \
                        patch.object(lock, "measure_plate_identity", return_value=measurement) as measure, \
                        patch.object(lock, "build_registry", return_value={}) as registry:
                    result = lock.materialise("E02", submitted, submitted_path)
                measure.assert_called_once_with("CHAR-A", [generated, self.photo.resolve()], self.photo)
                saved = json.loads(self.paths.identity_library.read_text())["assets"]["characters"]["CHAR-A"]
                self.assertEqual(result["status"], decision)
                if decision == "FAIL":
                    self.assertNotEqual(saved["status"], "LOCKED")
                    registry.assert_not_called()
                else:
                    # Synthetic PASS proves plumbing only; no production QA is asserted.
                    self.assertEqual(saved["artifacts"][1]["role"], "FRONT_NEUTRAL_HEADSHOT")
                    self.assertEqual(saved["artifacts"][1]["sha256"], self.item["sha256"])
                    self.assertEqual(saved["artifacts"][1]["aspect_ratio"], "203:205")


LIB = {"assets": {"characters": {"CHAR-A": {"status": "LOCKED", "artifacts": [
    {"role": "FULL_BODY_STANDING", "path": "/x/E02_CHAR-A_full.png", "sha256": "1"},
    {"role": "FRONT_NEUTRAL_HEADSHOT", "path": "/x/E02_CHAR-A__FRONT_NEUTRAL_HEADSHOT_2.png", "sha256": "2"},
    {"role": "THREE_QUARTER_BUST", "path": "/x/E02_CHAR-A__THREE_QUARTER_BUST_3.png", "sha256": "3"}]}}}}


class KeyframeReferences(unittest.TestCase):
    def test_pending_binding_uses_deterministic_registration_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "asset_library.json"
            library.write_text("{}\n")
            inputs = SimpleNamespace(
                asset_library={"assets": {}},
                asset_library_path=library,
                engine_root=root,
                awaited_asset_dir=root / "awaited",
            )
            row = kfm.entity_binding(
                inputs, "character", "characters", "CHAR-ZHOUQING", "周青", "CHARACTER"
            )
            self.assertEqual(
                row["path"], str((root / "awaited/characters/CHAR-ZHOUQING.json").resolve())
            )
            self.assertEqual(row["binding_status"], "PENDING_ASSET_LIBRARY_ARTIFACT")
            self.assertFalse(Path(row["path"]).exists())

    def test_face_role_leads_and_headshot_plate_is_selected(self):
        self.assertEqual(kfm.BINDING_ROLE_ORDER.index("character"), kfm.BINDING_ROLE_ORDER.index("subspace_layout") + 1)   # first slot the engine gate allows
        self.assertLess(kfm.BINDING_ROLE_ORDER.index("character"), kfm.BINDING_ROLE_ORDER.index("scene"))
        _, art = kfm.library_artifact(LIB, "characters", "CHAR-A", kfm.CHARACTER_FACE_VIEW)
        self.assertEqual(art["role"], "FRONT_NEUTRAL_HEADSHOT")
        _, art = kfm.library_artifact(LIB, "characters", "CHAR-A", kfm.CHARACTER_WARDROBE_VIEW)
        self.assertEqual(art["role"], "FULL_BODY_STANDING")
        _, art = kfm.library_artifact(LIB, "characters", "CHAR-A")
        self.assertEqual(art["role"], "FULL_BODY_STANDING")  # historical default unchanged

    def test_non_character_references_capped_at_five_face_never_dropped(self):
        rows = ([{"role": "episode_global_space_map", "path": "/x/map-episode.png"},
                 {"role": "global_space_map", "path": "/x/map-global.png"},
                 {"role": "subspace_layout", "path": "/x/map-subspace.png"}]
                + [{"role": "character", "entity_id": "CHAR-A", "path": "/x/face-a.png"},
                   {"role": "character", "entity_id": "CHAR-B", "path": "/x/face-b.png"},
                   {"role": "scene", "path": "/x/scene.png"}]
                + [{"role": "character_wardrobe", "entity_id": "CHAR-A", "path": "/x/wardrobe-a.png"},
                   {"role": "character_wardrobe", "entity_id": "CHAR-B", "path": "/x/wardrobe-b.png"}]
                + [{"role": "prop", "entity_id": f"PROP-{i}", "path": f"/x/prop-{i}.png"} for i in range(4)])
        kept, dropped = kfm.cap_non_character_bindings(
            rows, wardrobe_decision=kfm.wardrobe_reference_decision("NALU-YEWUJIANG", episode="E12"), wardrobe_text_present=True)
        non_char = [r for r in kept if r["role"] not in ("character", "character_wardrobe")]
        self.assertEqual(len(non_char), 8)   # gate-mandatory rows are never dropped, only reported
        self.assertTrue(any(str(r["dropped_reason"]).startswith("OVER_CAP_NOT_DROPPED") for r in dropped))
        self.assertEqual(sum(1 for r in kept if r["role"] == "character_wardrobe"), 0)   # declared work + 服装锁 text present: wardrobe plates drop
        self.assertEqual(len(kept), 10)   # 3 maps + 2 faces + scene + 4 declared props: gate-mandatory rows stay even over 9
        self.assertEqual([r["role"] for r in kept][3:5], ["character", "character"])
        self.assertIn("subspace_layout", [r["role"] for r in kept]); self.assertEqual(sum(1 for r in kept if r["role"] == "prop"), 4)
        self.assertIn("scene", [r["role"] for r in kept])
        self.assertTrue(all(r["role"] in ("prop", "character_wardrobe") for r in dropped))
        self.assertIn("episode_global_space_map", [r["role"] for r in kept])
        order = [kfm.BINDING_ROLE_ORDER.index(r["role"]) for r in kept]
        self.assertEqual(order, sorted(order))


class Q1PoseExemption(unittest.TestCase):
    def test_three_quarter_and_profile_are_measured(self):
        for marker in ("THREE_QUARTER_TURNED_TO_LUZE_NOT_MEASURABLE", "PROFILE_LISTENING_NOT_MEASURABLE",
                       "HIGH_ANGLE_HEAD_DOWN_NOT_MEASURABLE", "MEDIUM_COLLAR_SHADOW_CHIN_ONLY_NOT_MEASURABLE",
                       "UP_TILTED_PROFILE_NOT_MEASURABLE", "VISIBLE_PER_FRAME_CONTENT"):
            self.assertFalse(q1.pose_exempt(marker), marker)

    def test_only_no_face_poses_are_exempt(self):
        for marker in ("BACK_TO_CAMERA_WALKING_NOT_MEASURABLE", "BACK_THREE_QUARTER_NOT_MEASURABLE",
                       "FAR_FIGURE_FACE_NOT_MEASURABLE", "SMALL_TODDLER_BEHIND_BROTHER_NOT_MEASURABLE",
                       "OFFSCREEN_VOICE_ONLY", "ENTERS_IN_SHOT_NOT_IN_FIRST_FRAME"):
            self.assertTrue(q1.pose_exempt(marker), marker)

    def test_face_measurable_ids_uses_the_narrowed_rule(self):
        item = {"expectations": {"required_visible_character_ids": ["A", "B", "C"], "cast": [
            {"character_id": "A", "face_visibility": "THREE_QUARTER_TURNED_NOT_MEASURABLE"},
            {"character_id": "B", "face_visibility": "BACK_TO_CAMERA"},
            {"character_id": "C"}]}}
        self.assertEqual(q1.face_measurable_ids(item), ["A", "C"])


class VideoUnitPlates(unittest.TestCase):
    def test_storyclaw_legacy_shot_gets_stable_states_and_location(self):
        spec = importlib.util.spec_from_file_location("bnp_storyclaw", TOOLS / "build_nalu_preproduction.py")
        try:
            bnp = importlib.util.module_from_spec(spec)
            sys.modules["bnp_storyclaw"] = bnp
            spec.loader.exec_module(bnp)
        except Exception as exc:  # noqa: BLE001 - the engine module needs the full engine tree
            self.skipTest(f"build_nalu_preproduction not importable here: {exc}")
        contract = {
            "scene_states": [{
                "scene_id": "S1", "weather": "夜", "lighting": "月光",
            }],
            "character_entities": [],
            "non_character_entities": [],
            "shots": [{
                "shot_id": "E01-S01-01", "scene_id": "S1", "target_seconds": 2,
                "shot_size": "中景", "camera": "固定", "axis": "东向西", "blocking": "主体抬手",
                "prompt_spec": {"action": {"primary_action": "主体抬手"}},
            }],
        }
        plan_rows = [{
            "shot_id": "E01-S01-01", "room_id": "ROOM-S1", "zone_id": "ZONE-S1",
            "zone_ids": ["ZONE-S1"], "angle_id": "ANGLE-S1", "axis_id": "AXIS-S1",
            "subspace_id": "SUBSPACE-S1", "global_space_map_id": "GSM-S1", "prop_ids": [],
        }]
        index = SimpleNamespace(
            episode_map_id="EGSM-E01",
            rooms={"ROOM-S1": {"name": "山洞"}},
            zones={"ZONE-S1": {"name": "洞内区"}},
            elements=lambda _room_id: [],
        )
        engine = SimpleNamespace(dialogue_limit=50, dialogue_length=len)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "NALU_POLICY_PROFILE": "LEGACY_EPISODE_COMPAT",
        }, clear=False):
            root = Path(tmp)
            contract_path, gsm_path = root / "contract.json", root / "gsm.json"
            contract_path.write_text("{}\n")
            gsm_path.write_text("{}\n")
            manifest, _ = bnp.build_editorial(
                contract, plan_rows, index, engine, "E01", contract_path, gsm_path, root
            )
        shot = manifest["shots"][0]
        self.assertEqual(shot["entry_state"], "动作开始前：主体处于初始状态")
        self.assertEqual(shot["completion_state"], "动作完成后：主体抬手")
        self.assertEqual(shot["prompt_spec"]["space"]["location"], "ROOM-S1")
        self.assertEqual(shot["prompt_spec"]["action"]["start_state"], shot["entry_state"])

    def test_current_portable_shot_requires_authored_endpoints(self):
        spec = importlib.util.spec_from_file_location(
            "bnp_current_portable", TOOLS / "build_nalu_preproduction.py"
        )
        try:
            bnp = importlib.util.module_from_spec(spec)
            sys.modules["bnp_current_portable"] = bnp
            spec.loader.exec_module(bnp)
        except Exception as exc:  # noqa: BLE001 - engine module needs full tree
            self.skipTest(f"build_nalu_preproduction not importable here: {exc}")
        contract = {
            "scene_states": [{"scene_id": "S1"}],
            "character_entities": [],
            "non_character_entities": [],
            "shots": [{
                "shot_id": "E01-S01-01", "scene_id": "S1", "target_seconds": 2,
                "prompt_spec": {"action": {"primary_action": "主体抬手"}},
            }],
        }
        plan_rows = [{
            "shot_id": "E01-S01-01", "room_id": "ROOM-S1",
            "zone_ids": [], "subspace_id": "SUBSPACE-S1",
            "global_space_map_id": "GSM-S1", "prop_ids": [],
        }]
        index = SimpleNamespace(
            episode_map_id="EGSM-E01", rooms={}, zones={},
            elements=lambda _room_id: [],
        )
        engine = SimpleNamespace(dialogue_limit=50, dialogue_length=len)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "NALU_POLICY_PROFILE": "CURRENT_PORTABLE",
        }, clear=False):
            root = Path(tmp)
            contract_path, gsm_path = root / "contract.json", root / "gsm.json"
            contract_path.write_text("{}\n")
            gsm_path.write_text("{}\n")
            with self.assertRaisesRegex(
                RuntimeError,
                r"CURRENT_PORTABLE_SHOT_ENDPOINTS_REQUIRED:E01-S01-01:entry_state,completion_state",
            ):
                bnp.build_editorial(
                    contract, plan_rows, index, engine, "E01",
                    contract_path, gsm_path, root,
                )

    def test_every_visible_character_gets_its_headshot_after_the_keyframe(self):
        spec = importlib.util.spec_from_file_location("bnp", TOOLS / "build_nalu_preproduction.py")
        try:
            bnp = importlib.util.module_from_spec(spec); sys.modules["bnp"] = bnp; spec.loader.exec_module(bnp)
        except Exception as exc:  # noqa: BLE001 - the engine module needs the full engine tree
            self.skipTest(f"build_nalu_preproduction not importable here: {exc}")
        with tempfile.TemporaryDirectory() as tmp:
            plates = {}
            for cid in ("CHAR-A", "CHAR-B"):
                p = Path(tmp) / f"{cid}__FRONT_NEUTRAL_HEADSHOT.png"; p.write_bytes(cid.encode()); plates[cid] = p
            rows, dropped, missing = bnp.identity_plate_reference_rows(
                ["CHAR-A", "CHAR-B", "CHAR-C"], lambda cid: plates.get(cid), existing_paths=["/k/E06-S01-01-keyframe-v1.png"])
            self.assertEqual([r["character_id"] for r in rows], ["CHAR-A", "CHAR-B"])
            self.assertEqual(missing, ["CHAR-C"]); self.assertEqual(dropped, [])
            rows, dropped, _ = bnp.identity_plate_reference_rows(["CHAR-A", "CHAR-B"], lambda cid: plates.get(cid),
                                                                  existing_paths=[f"/k/{i}.png" for i in range(8)])
            self.assertEqual([r["character_id"] for r in rows], ["CHAR-A"]); self.assertEqual(dropped, ["CHAR-B"])


if __name__ == "__main__":
    unittest.main()
