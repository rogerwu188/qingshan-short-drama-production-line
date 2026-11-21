import hashlib
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.grouped_anchor_semantic_contract import validate_start_anchor_semantics
from tools.prop_state_contract import (
    PROP_EVIDENCE_SCHEMA, PROP_OBSERVATIONS_SCHEMA, attach_prop_visual_evidence,
    compile_prop_states, entry_state_sha256, prop_evidence_path,
)


class PropVisualEvidenceBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.image = self.root / "frame.png"
        self.image.write_bytes(b"actual-image")
        self.ref = {"path": str(self.image), "sha256": self.sha(self.image)}
        state = {"owner": "actor", "hand": "right", "position": "table", "disposition": "closed"}
        self.spec = {"props": [{"prop_id": "P1", "prop": "box", "state": {"entry": state, "exit": dict(state)}}]}
        self.sfe = self.root / "sfe.json"
        self.sfe.write_text(json.dumps({
            "episode": "E1", "unit_id": "U1", "shot_id": "S1", "status": "PASS",
            "reference_path": str(self.image), "reference_sha256": self.ref["sha256"],
            "observed_visible_props": ["box"], "blockers": [],
        }))
        self.obs = {"schema": PROP_OBSERVATIONS_SCHEMA, "episode": "E1", "unit_id": "U1", "shot_id": "S1",
                    "reviewer": "test-visual-reviewer", "review_method": "TEST", "reviewed_at": "2026-01-01T00:00:00Z",
                    "reference_path": str(self.image), "reference_sha256": self.ref["sha256"],
                    "sfe_evidence_ref": str(self.sfe), "sfe_evidence_sha256": self.sha(self.sfe),
                    "scope": "VISIBLE_START_STATE_ONLY", "props": [{
                        "prop_id": "P1", "prop_name": "box", "verdict": "PASS",
                        "authored_entry_state_sha256": entry_state_sha256(self.spec["props"][0]),
                        "observed_state": {"owner": "visible actor grips it", "hand": "right fingers",
                                           "position": "rests on table", "disposition": "lid is down"},
                        "not_claimed": ["Cannot inspect the contents or future motion"],
                    }]}
        self.source = self.root / "review.json"
        self.receipt = prop_evidence_path(self.root, "U1")
        self.kw = dict(root=self.root, episode="E1", unit_id="U1", shot_id="S1", reference=self.ref,
                       semantic_contract={"evidence_ref": str(self.sfe)})

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def materialise(self):
        self.source.write_text(json.dumps(self.obs))
        self.receipt.parent.mkdir(parents=True, exist_ok=True)
        self.receipt.write_text(json.dumps({"schema": PROP_EVIDENCE_SCHEMA,
            "observations_file": str(self.source), "observations_file_sha256": self.sha(self.source),
            "observations": self.obs}))

    def test_presence_alone_never_confirms_state(self):
        result = attach_prop_visual_evidence(self.spec, **self.kw)
        _, failures = compile_prop_states(result, source_id="S1")
        self.assertEqual(failures, ["START_FRAME_PROP_STATE_NOT_VISUALLY_CONFIRMED:S1:P1"])

    def test_exact_visual_observation_bridges_without_changing_input_or_sfe(self):
        original, sfe_sha = deepcopy(self.spec), self.sha(self.sfe)
        self.materialise()
        result = attach_prop_visual_evidence(self.spec, **self.kw)
        states, failures = compile_prop_states(result, source_id="S1")
        self.assertEqual(failures, [])
        self.assertEqual(self.spec, original)
        self.assertEqual(self.sha(self.sfe), sfe_sha)
        self.assertEqual(states[0]["entry"], original["props"][0]["state"]["entry"])
        visual = states[0]["start_frame_visual_confirmation"]
        self.assertEqual(visual["evidence_sha256"], self.sha(self.receipt))
        self.assertEqual(visual["not_claimed"], self.obs["props"][0]["not_claimed"])

    def test_stale_image_is_rejected(self):
        self.materialise()
        self.image.write_bytes(b"different-image")
        with self.assertRaisesRegex(ValueError, "IMAGE_BINDING_MISMATCH"):
            attach_prop_visual_evidence(self.spec, **self.kw)

    def test_stale_sfe_is_rejected(self):
        self.materialise()
        self.sfe.write_text(self.sfe.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "SFE_SHA_MISMATCH"):
            attach_prop_visual_evidence(self.spec, **self.kw)

    def test_rewritten_review_source_is_rejected(self):
        self.materialise()
        self.source.write_text(self.source.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "SOURCE_CHANGED"):
            attach_prop_visual_evidence(self.spec, **self.kw)

    def test_changed_authored_state_is_rejected(self):
        self.materialise()
        self.spec["props"][0]["state"]["entry"]["hand"] = "left"
        with self.assertRaisesRegex(ValueError, "ENTRY_SHA_MISMATCH"):
            attach_prop_visual_evidence(self.spec, **self.kw)

    def test_wrong_unit_or_shot_is_rejected(self):
        for field in ("episode", "unit_id", "shot_id"):
            with self.subTest(field=field):
                saved = self.obs[field]
                self.obs[field] = "other"
                self.materialise()
                with self.assertRaisesRegex(ValueError, "MISMATCH"):
                    attach_prop_visual_evidence(self.spec, **self.kw)
                self.obs[field] = saved

    def test_fail_or_uncertain_is_not_pass(self):
        for verdict in ("FAIL", "UNCERTAIN"):
            self.obs["props"][0]["verdict"] = verdict
            self.materialise()
            with self.assertRaisesRegex(ValueError, "NOT_PASS"):
                attach_prop_visual_evidence(self.spec, **self.kw)

    def test_hidden_prop_is_never_promoted(self):
        self.spec["props"][0]["visibility_scope"] = "HIDDEN_UNTIL_ACTION"
        self.materialise()
        with self.assertRaisesRegex(ValueError, "HIDDEN_PROP_NOT_VISUALLY_VERIFIABLE"):
            attach_prop_visual_evidence(self.spec, **self.kw)

    def test_partial_observations_do_not_grant_other_prop_confirmation(self):
        extra = deepcopy(self.spec["props"][0])
        extra["prop_id"], extra["prop"] = "P2", "cup"
        self.spec["props"].append(extra)
        self.materialise()
        result = attach_prop_visual_evidence(self.spec, **self.kw)
        _, failures = compile_prop_states(result, source_id="S1")
        self.assertEqual(failures, ["START_FRAME_PROP_STATE_NOT_VISUALLY_CONFIRMED:S1:P2"])

    def test_entry_failure_cannot_be_promoted_by_supplement(self):
        sfe = json.loads(self.sfe.read_text())
        sfe["blockers"] = ["START_FRAME_NOT_ENTRY_STATE_ONLY"]
        self.sfe.write_text(json.dumps(sfe))
        self.obs["sfe_evidence_sha256"] = self.sha(self.sfe)
        self.materialise()
        with self.assertRaisesRegex(ValueError, "ENTRY_NOT_CONFIRMED"):
            attach_prop_visual_evidence(self.spec, **self.kw)

    def test_formal_writer_roundtrip_keeps_original_sfe(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"))
        import start_frame_evidence_writer as writer
        from tools import prop_state_contract
        frames, editorial = self.root / "frames.json", self.root / "editorial.json"
        frames.write_text(json.dumps({"units": [{"unit_id": "U1", "reference_path": str(self.image),
                                                  "derived_from": {"shot_id": "S1"}}]}))
        editorial.write_text(json.dumps({"shots": [{"shot_id": "S1", "prompt_spec": self.spec}]}))
        self.source.write_text(json.dumps(self.obs))
        sfe_sha = self.sha(self.sfe)
        with patch.object(writer, "ENGINE", self.root), \
             patch.object(writer, "QaPaths", return_value=SimpleNamespace(start_frames=frames, editorial=editorial)), \
             patch.object(writer, "engine_module", return_value=prop_state_contract), \
             patch.object(writer, "evidence_path", return_value=self.sfe), \
             patch.object(writer, "REVIEWER_ID", self.obs["reviewer"]), \
             patch.object(writer, "REVIEW_METHOD", self.obs["review_method"]):
            receipt = writer.materialise_prop_states("E1", self.source)
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["prop_count"], 1)
        self.assertEqual(self.sha(self.sfe), sfe_sha)
        result = attach_prop_visual_evidence(self.spec, **self.kw)
        self.assertEqual(compile_prop_states(result, source_id="S1")[1], [])


class GroupedAnchorSemanticContractTests(unittest.TestCase):
    def test_existing_alias_preserves_exact_evidence_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "frame.png"
            image.write_bytes(b"image")
            alias = root / "alias.png"
            alias.symlink_to(image)
            image_sha = hashlib.sha256(image.read_bytes()).hexdigest()
            payload = {"status":"PASS", "reference_path":str(image), "reference_sha256":image_sha,
                       "observed_visible_characters":[], "observed_visible_props":[],
                       "observed_space_anchors":["ROOM"], "camera_start_framing_match":True,
                       "space_match":True, "empty_establishing_frame":True}
            evidence = root / "evidence.json"
            evidence.write_text(json.dumps(payload))
            contract = dict(payload, evidence_ref=str(evidence))
            kwargs = dict(unit_id="U1", first_reference={"path":str(alias),"sha256":image_sha},
                          first_prompt_spec={}, camera_plan={}, required_space_anchors=["ROOM"], root=root)
            validate_start_anchor_semantics(contract, **kwargs)
            alias.unlink()
            alias.write_bytes(image.read_bytes())
            with self.assertRaisesRegex(ValueError, "reference path"):
                validate_start_anchor_semantics(contract, **kwargs)

    def test_rejects_empty_anchor_when_first_beat_requires_actor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "start.png"
            image.write_bytes(b"image")
            image_sha = hashlib.sha256(image.read_bytes()).hexdigest()
            evidence = root / "evidence.json"
            evidence.write_text(json.dumps({
                "status": "PASS", "reference_path": str(image), "reference_sha256": image_sha,
                "observed_visible_characters": [], "observed_visible_props": [],
                "observed_space_anchors": ["帘口"], "camera_start_framing_match": True,
                "space_match": True, "empty_establishing_frame": True,
            }), encoding="utf-8")
            contract = {
                "status": "PASS", "reference_path": str(image), "reference_sha256": image_sha,
                "evidence_ref": str(evidence), "observed_visible_characters": [],
                "observed_visible_props": [], "observed_space_anchors": ["帘口"],
                "camera_start_framing_match": True, "space_match": True,
                "empty_establishing_frame": True,
            }
            with self.assertRaisesRegex(ValueError, "missing visible characters"):
                validate_start_anchor_semantics(
                    contract, unit_id="U2",
                    first_reference={"path": str(image), "sha256": image_sha},
                    first_prompt_spec={"cast": [{"character": "白鲤", "face_visibility": "VISIBLE_PER_FRAME_CONTENT"}]},
                    camera_plan={"start_framing": "白鲤与帘口同框"},
                    required_space_anchors=["帘口"], root=root,
                )


if __name__ == "__main__":
    unittest.main()
