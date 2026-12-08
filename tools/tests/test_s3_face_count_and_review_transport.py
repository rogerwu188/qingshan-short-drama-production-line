"""Mac test lines 2026-12-08.

L02 (苏长今): the three-quarter bust held a second InsightFace detection -- the oni mask at her waist -- and the
identity lock failed FACE_COUNT_NOT_ONE with no redo and no acceptance path.  Now a second detection the reviewer
cleared as "one person" on the same bytes never blocks; a real one gets the S3 redo with a revised prompt; and a
line-owner default acceptance can cover a face-count-only measurement failure.

L03 (en mafia): the identity review thread was refused twice with HTTP 413 (36 PNGs, 117 MB); S2 had reused an
asset requirements file still holding AUTHORING_REQUIRED_* sentinels.  Now the reviewer opens <=1024 px JPEG
previews, oversized requests are split into item batches (merged + submitted by the engine), a 413 retries smaller,
and S2 rebuilds requirements that carry sentinels or are older than their overlay.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT,
           ROOT / "skills" / "nalu-claude-code" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

SUBJECT = [1.0, 0.0, 0.0]
MASK = [0.0, 1.0, 0.0]


class _Backend:
    def __init__(self, faces_by_name):
        self.faces = faces_by_name

    def detect(self, path):
        return [dict(f) for f in self.faces[Path(path).name]]


def _cos(a, b):
    num = sum(x * y for x, y in zip(a, b))
    den = (sum(x * x for x in a) ** 0.5) * (sum(y * y for y in b) ** 0.5)
    return num / den


class FaceCountMeasurementTests(unittest.TestCase):
    def setUp(self):
        self.lock = importlib.import_module("identity_qa_lock")
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.head, self.bust = base / "E01_CHAR-X__FRONT.png", base / "E01_CHAR-X__BUST.png"
        for p in (self.head, self.bust):
            p.write_bytes(p.name.encode())
        faces = {self.head.name: [{"embedding": SUBJECT, "det_score": 0.9, "bbox": [0, 0, 10, 10], "area": 0.13}],
                 self.bust.name: [{"embedding": MASK, "det_score": 0.67, "bbox": [0, 90, 5, 99], "area": 0.027},
                                  {"embedding": SUBJECT, "det_score": 0.88, "bbox": [0, 0, 6, 8], "area": 0.048}]}
        gate = SimpleNamespace(InsightFaceBackend=lambda model: _Backend(faces), _cosine=_cos)
        self.patch = mock.patch.object(self.lock, "engine_module", return_value=gate)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_second_detection_cleared_by_reviewer_does_not_block(self):
        m = self.lock.measure_plate_identity("CHAR-X", [self.head, self.bust], None, reviewer_single_subject=True)
        self.assertEqual(m["decision"], "PASS", m["failures"])
        row = m["face_count_adjudication"][0]
        self.assertEqual(row["decision"], "SECONDARY_DETECTION_NOT_A_PERSON")
        self.assertEqual(row["face_count"], 2)
        # the subject is the larger face, and it is what cross-view measured
        self.assertEqual(row["subject_face"]["area"], 0.048)
        self.assertAlmostEqual(m["cross_view_scores"][0]["cosine_vs_anchor"], 1.0)

    def test_second_detection_without_reviewer_clearance_is_face_count_failure(self):
        m = self.lock.measure_plate_identity("CHAR-X", [self.head, self.bust], None, reviewer_single_subject=False)
        self.assertEqual(m["decision"], "FAIL")
        self.assertEqual(len(m["failures"]), 1)
        self.assertTrue(self.lock.is_face_count_failure(m["failures"][0]))
        self.assertTrue(m["failures"][0].endswith(":2"))
        self.assertFalse(self.lock.is_face_count_failure("CROSS_VIEW_IDENTITY_BELOW_PASS_THRESHOLD:x:0.1"))

    def test_reviewer_answer_counts_only_on_the_reviewed_bytes(self):
        sha = hashlib.sha256(self.bust.read_bytes()).hexdigest()
        item = {"answers": {"single_subject_no_clone_no_extra_person": "PASS"},
                "request_item": {"media": [{"role": "IDENTITY_PLATE", "path": str(self.bust), "sha256": sha}]}}
        self.assertTrue(self.lock.reviewer_saw_single_subject(item))
        item["request_item"]["media"][0]["sha256"] = "0" * 64
        self.assertFalse(self.lock.reviewer_saw_single_subject(item))
        item["request_item"]["media"][0]["sha256"] = sha
        item["answers"]["single_subject_no_clone_no_extra_person"] = "FAIL"
        self.assertFalse(self.lock.reviewer_saw_single_subject(item))


class FaceCountAcceptanceTests(unittest.TestCase):
    def test_acceptance_records_the_face_count_blocker(self):
        lock = importlib.import_module("identity_qa_lock")
        fake = SimpleNamespace(
            normalize_gate_id=lambda g: g,
            find_acceptance_any_binding=lambda orders, **kw: (orders[0], "CHAR-X"),
            acceptance_record=lambda order, **kw: {"order_seq": order["seq"], "detectors": kw["failing"]})
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(sys.modules, {"roger_gate_acceptance": fake}):
            plate = Path(d) / "p.png"
            plate.write_bytes(b"x")
            order = {"seq": 2, "decision": {"gate_id": lock.GATE_ID, "detectors": ["CHAR-X:CHAR-X"]}}
            fc = ["PLATE_EMBEDDING_FAILED:p.png:FACE_COUNT_NOT_ONE:/p.png:2"]
            rec = lock.line_owner_identity_acceptance([order], episode="E01", asset_id="CHAR-X", verdict="PASS",
                                                      plates=[plate], issuer="o", review_path=Path(d) / "r.json",
                                                      measurement_failures=fc)
            self.assertEqual(rec["accepted_blockers"], fc)
            rec = lock.line_owner_identity_acceptance([order], episode="E01", asset_id="CHAR-X", verdict="REJECT",
                                                      plates=[plate], issuer="o", review_path=Path(d) / "r.json",
                                                      measurement_failures=fc)
            self.assertEqual(rec["accepted_blockers"], ["VLM_REVIEW_REJECT", *fc])


class FaceCountRedoTests(unittest.TestCase):
    def test_measured_second_face_becomes_a_single_subject_finding(self):
        np_ = importlib.import_module("nalu_pipeline")
        rev = importlib.import_module("redo_prompt_revision")
        with tempfile.TemporaryDirectory() as d:
            ident = Path(d)
            review = ident / "E01-identity_submitted.json"
            fc = "PLATE_EMBEDDING_FAILED:E01_CHAR-X__BUST.png:FACE_COUNT_NOT_ONE:/x/E01_CHAR-X__BUST.png:2"
            (ident / "E01_IDENTITY_QA_LOCK.json").write_text(json.dumps({
                "review_file": str(review),
                "subjects": [{"asset_id": "CHAR-X", "qa_status": "FAIL", "blockers": [fc]},
                             {"asset_id": "CHAR-Y", "qa_status": "PASS", "blockers": []}]}))
            ctx = SimpleNamespace(episode="E01", p=SimpleNamespace(identity=ident))
            found = np_.s3_face_count_findings(ctx, review)
            self.assertEqual(found, {"CHAR-X": [fc]})
            self.assertEqual(np_.s3_face_count_findings(ctx, ident / "other_submitted.json"), {})
            item = np_.s3_with_face_count_finding({"item_id": "CHAR-X", "verdict": "PASS"}, found["CHAR-X"])
            self.assertIn("single_subject_no_clone_no_extra_person", item["failed_answers"])
            corr = rev.review_corrections(item, rev.IDENTITY_RULES_ZH)
            self.assertEqual(corr[0]["finding"], "single_subject_no_clone_no_extra_person")
            self.assertIn("2 张人脸", corr[0]["sentence"])
            self.assertIn("只有这一个人", corr[0]["sentence"])


class AssetRequirementsReuseTests(unittest.TestCase):
    def _paths(self, d: Path, overlay: bool = False):
        prompts = d / "prompts"
        prompts.mkdir()
        ar = d / "asset_requirements.json"
        ar.write_text(json.dumps({"assets": {"characters": [{"sex": "male"}]}}))
        ov = d / "asset_requirements_overlay.json"
        if overlay:
            ov.write_text("{}")
        return SimpleNamespace(asset_requirements=ar, prompt_dir=prompts, overlay=ov if overlay else None)

    def test_complete_build_is_reusable(self):
        np_ = importlib.import_module("nalu_pipeline")
        with tempfile.TemporaryDirectory() as d:
            p = self._paths(Path(d))
            (p.prompt_dir / "E01-CHAR-X.txt").write_text("a man")
            # a derived, transaction-bound prompt is never the trigger (never rewritten)
            (p.prompt_dir / "E01-CHAR-X__DISTINCT_R1.txt").write_text("AUTHORING_REQUIRED_SEX")
            self.assertEqual(np_.episode_inputs_not_reusable(p), [])

    def test_sentinels_or_a_newer_overlay_force_a_rebuild(self):
        np_ = importlib.import_module("nalu_pipeline")
        with tempfile.TemporaryDirectory() as d:
            p = self._paths(Path(d), overlay=True)
            past = time.time() - 60
            os.utime(p.asset_requirements, (past, past))
            p.asset_requirements.write_text('{"sex": "AUTHORING_REQUIRED_SEX"}')
            os.utime(p.asset_requirements, (past, past))
            (p.prompt_dir / "E01-CHAR-X.txt").write_text("AUTHORING_REQUIRED_APPARENT_AGE_RANGE")
            self.assertEqual(np_.episode_inputs_not_reusable(p),
                             ["SENTINEL_IN_REQUIREMENTS", "SENTINEL_IN_PROMPTS", "OVERLAY_NEWER_THAN_REQUIREMENTS"])


class S2RefreshBeforeS3Tests(unittest.TestCase):
    def test_requirements_newer_than_the_s2_manifest_need_a_recompile(self):
        np_ = importlib.import_module("nalu_pipeline")
        with tempfile.TemporaryDirectory() as d:
            ar, ed = Path(d) / "asset_requirements.json", Path(d) / "E01_EDITORIAL_SEEDANCE_MANIFEST_V1.json"
            ar.write_text("{}")
            ed.write_text("{}")
            p = SimpleNamespace(asset_requirements=ar, editorial=ed)
            self.assertEqual(np_.s3_requirements_newer_than_s2(p), "")
            past = time.time() - 600
            os.utime(ed, (past, past))
            self.assertTrue(np_.s3_requirements_newer_than_s2(p).startswith("ASSET_REQUIREMENTS_NEWER_THAN_S2"))


class ReviewTransportTests(unittest.TestCase):
    def setUp(self):
        self.rs = importlib.import_module("review_subthread")
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _png(self, name, size=(1152, 2048)):
        from PIL import Image
        path = self.base / name
        Image.new("RGB", size, (120, 60, 30)).save(path)
        return path

    def _request(self, n_items=4):
        items = []
        for i in range(n_items):
            items.append({"item_id": f"CHAR-{i}", "media": [
                {"role": "IDENTITY_PLATE", "path": str(self._png(f"p{i}_{v}.png")), "media_type": "IMAGE"}
                for v in range(3)]})
        req = {"schema": "x", "kind": "identity", "episode": "E01", "items": items,
               "references": {"global": [str(self._png("ref.png", (600, 400)))]}}
        path = self.base / "E01-identity-T_request.json"
        path.write_text(json.dumps(req))
        return path

    def test_preview_is_a_small_jpeg(self):
        from PIL import Image
        src = self._png("big.png")
        dst = self.base / "out" / "big.jpg"
        self.assertTrue(self.rs.make_preview(src, dst, 1024, 85))
        with Image.open(dst) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertLessEqual(max(im.size), 1024)
            self.assertEqual(im.size, (576, 1024))

    def test_large_request_splits_into_item_batches_that_keep_references(self):
        req = self._request(4)
        units, previews = self.rs.plan_units(req, None, self.base / "m", 0, 1, [0])
        self.assertEqual(len(units), 4)  # a budget below one item -> one item per batch
        self.assertTrue(all(u["batch"] for u in units))
        sub = json.loads(Path(units[0]["request"]).read_text())
        self.assertEqual([i["item_id"] for i in sub["items"]], ["CHAR-0"])
        self.assertEqual(sub["batch_of"]["request"], str(req))
        self.assertIn("references", sub)
        self.assertTrue(units[0]["request"].endswith("_request.json"))
        self.assertTrue(all(Path(v).suffix == ".jpg" for v in previews.values()))
        whole, _ = self.rs.plan_units(req, None, self.base / "m", 0, self.rs.BATCH_IMAGE_BYTES, [0])
        self.assertEqual(len(whole), 1)
        self.assertFalse(whole[0]["batch"])

    def test_prompt_points_the_reviewer_at_previews_and_batch_validation(self):
        req = self._request(2)
        units, previews = self.rs.plan_units(req, None, self.base / "m", 0, 1, [0])
        with mock.patch.object(self.rs.cp, "contract_path", return_value=self.base / "none.md"), \
                mock.patch.object(self.rs.cp, "roots", return_value=(self.base, self.base)):
            text = self.rs.reviewer_prompt("E01", [Path(units[0]["request"])], "pid", previews=previews,
                                           batches={units[0]["request"]: units[0]})
        self.assertIn("--no-materialise", text)
        self.assertIn("JPEG", text)
        self.assertIn(next(iter(previews.values())), text)

    def test_merge_orders_items_and_binds_the_full_request(self):
        req = self._request(2)
        units, _ = self.rs.plan_units(req, None, self.base / "m", 0, 1, [0])
        for u in units:
            Path(u["answers"]).write_text(json.dumps({"reviewer": "claude-code-nalu-vlm", "reviewed_at": "T1",
                                                      "request_sha256": "sub", "items": [
                                                          {"item_id": u["item_ids"][0], "answers": {}}]}))
        with mock.patch.object(self.rs.subprocess, "run",
                               return_value=SimpleNamespace(returncode=0, stdout="{}", stderr="")) as run, \
                mock.patch.object(self.rs.cp, "roots", return_value=(self.base, self.base)):
            out = self.rs.merge_and_submit(req, list(reversed(units)))
        self.assertEqual(out["status"], "SUBMITTED")
        merged = json.loads(self.rs.answers_path(req).read_text())
        self.assertEqual([i["item_id"] for i in merged["items"]], ["CHAR-0", "CHAR-1"])
        self.assertEqual(merged["request_sha256"], hashlib.sha256(req.read_bytes()).hexdigest())
        self.assertIn("submit", run.call_args[0][0])

    def test_413_counts_only_in_error_events(self):
        log = self.base / "t.jsonl"
        doc = {"type": "item.completed", "item": {"type": "command_execution",
                                                   "aggregated_output": "| HTTP 413 Payload Too Large | docs |"}}
        log.write_text(json.dumps(doc) + "\n")
        self.assertFalse(self.rs.log_has_too_large_error(log))
        err = {"type": "error", "message": "unexpected status 413 Payload Too Large: <!DOCTYPE html>"}
        log.write_text(json.dumps(doc) + "\n" + json.dumps(err) + "\n")
        self.assertTrue(self.rs.log_has_too_large_error(log))

    def test_hopsapi_413_page_is_recognised(self):
        self.assertTrue(self.rs.TOO_LARGE_RE.search('"message": "413 Payload Too Large: <!DOCTYPE html>"'))
        self.assertFalse(self.rs.TOO_LARGE_RE.search("scored 0.413 on frame 4130"))


if __name__ == "__main__":
    unittest.main()
