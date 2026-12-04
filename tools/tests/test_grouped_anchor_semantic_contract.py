import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.grouped_anchor_semantic_contract import validate_start_anchor_semantics


class GroupedAnchorSemanticContractTests(unittest.TestCase):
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

    def _fixture(self, root: Path, evidence_path: Path, evidence_sha: str, tail: Path, tail_sha: str):
        evidence = root / "evidence.json"
        evidence.write_text(json.dumps({
            "status": "PASS", "reference_path": str(evidence_path), "reference_sha256": evidence_sha,
            "observed_visible_characters": ["白鲤"], "observed_visible_props": [],
            "observed_space_anchors": ["帘口"], "camera_start_framing_match": True,
            "space_match": True, "empty_establishing_frame": False,
        }), encoding="utf-8")
        contract = {
            "status": "PASS", "reference_path": str(tail), "reference_sha256": tail_sha,
            "evidence_ref": str(evidence), "observed_visible_characters": ["白鲤"],
            "observed_visible_props": [], "observed_space_anchors": ["帘口"],
            "camera_start_framing_match": True, "space_match": True,
            "empty_establishing_frame": False,
        }
        return contract, dict(
            unit_id="U3", first_reference={"path": str(tail), "sha256": tail_sha},
            first_prompt_spec={"cast": [{"character": "白鲤", "face_visibility": "VISIBLE_PER_FRAME_CONTENT"}]},
            camera_plan={"start_framing": "白鲤与帘口同框"},
            required_space_anchors=["帘口"], root=root,
        )

    def test_accepts_receipt_on_byte_identical_copy_at_other_path(self):
        # E01 2026-12-04: review request named keyframes/…-keyframe-v1.png, the
        # compiler resolved the identical tail copy real_final_frames/U2.png.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keyframe = root / "keyframes" / "k.png"
            tail = root / "real_final_frames" / "U2.png"
            for p in (keyframe, tail):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"same-image")
            sha = hashlib.sha256(b"same-image").hexdigest()
            contract, kw = self._fixture(root, keyframe, sha, tail, sha)
            validate_start_anchor_semantics(contract, **kw)

    def test_rejects_receipt_at_other_path_with_different_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keyframe = root / "k.png"
            tail = root / "U2.png"
            keyframe.write_bytes(b"old-image")
            tail.write_bytes(b"new-image")
            contract, kw = self._fixture(
                root, keyframe, hashlib.sha256(b"old-image").hexdigest(),
                tail, hashlib.sha256(b"new-image").hexdigest())
            with self.assertRaisesRegex(ValueError, "evidence reference path mismatch"):
                validate_start_anchor_semantics(contract, **kw)


if __name__ == "__main__":
    unittest.main()
