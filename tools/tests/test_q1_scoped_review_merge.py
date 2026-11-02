"""Offline regression: subset Q1 upserts and per-item, SHA-bound review policy."""
import copy
import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))
sys.path.insert(0, str(ROOT))
with patch.dict(os.environ, {"NALU_ENGINE_ROOT": str(ROOT)}):
    import nalu_pipeline as pipeline
    import keyframe_q1_builder as q1
    import start_frame_evidence_writer as sfe
    import vlm_review_protocol as vlm
    from visual_review_policy import policy_snapshot


class ScopedReviews(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.reviews = self.root / "reviews" / "E01"
        self.reviews.mkdir(parents=True)
        self.ctx = SimpleNamespace(episode="E01")
        self.addCleanup(patch.stopall)
        patch.object(pipeline, "REVIEWS_ROOT", self.root / "reviews").start()
        patch.object(pipeline, "REVIEWER_ID", vlm.REVIEWER_ID).start()

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def frame(self, shot):
        path = self.root / f"{shot}.png"
        path.write_bytes(f"synthetic frame {shot}".encode())
        return path

    def review(self, name, shot, profile="STRICT", *, frame=None, timestamp="2026-11-01T00:00:00Z"):
        frame = frame or self.frame(shot)
        item = {"item_id": shot, "unit_id": f"U-{shot}", "shot_id": shot,
            "media": [{"role": "KEYFRAME", "path": str(frame), "sha256": vlm.sha256_file(frame)}],
            "expectations": {"required_visible_character_ids": [], "cast": []},
            "closed_vocabulary": {"characters": [], "props": [], "space_anchors": [], "forbidden_terms": []}}
        questions = copy.deepcopy(vlm.QUESTIONNAIRES["keyframe"])
        questions["camera_framing_and_axis_match"]["question"] += f" source={name}"
        request = {"schema": vlm.SCHEMA_REQUEST, "request_id": name, "episode": "E01", "kind": "keyframe",
                   "items": [item], "questionnaire": questions, "visual_post_qa_profile": profile,
                   "visual_post_qa_policy": policy_snapshot(profile)}
        req_path = self.write(self.reviews / f"{name}_request.json", request)
        answers = {"schema": vlm.SCHEMA_ANSWERS, "request_sha256": vlm.sha256_file(req_path),
            "reviewer": vlm.REVIEWER_ID, "reviewed_at": timestamp, "items": [{"item_id": shot,
                "answers": {k: "FAIL" if k == "camera_framing_and_axis_match" else "PASS" for k in questions},
                "observed": {k: [] for k in vlm.OBSERVED_FIELDS["keyframe"]},
                "observation": "Synthetic offline camera composition fixture; not a production visual judgment.",
                "defects": [{"code": "COMPOSITION_VARIATION", "severity": "P2",
                    "question_ids": ["camera_framing_and_axis_match"],
                    "description": "Synthetic slightly wider framing, no identity or story defect in this fixture."}]}]}
        ans_path = self.write(self.reviews / f"{name}_answers.json", answers)
        sub_path = self.reviews / f"{name}_submitted.json"
        _, record = vlm.submit(req_path, ans_path, out=sub_path, materialise=False)
        self.assertEqual(record["validation"]["status"], "PASS")
        record.pop("_written_to", None)
        record["submitted_at"] = timestamp
        self.write(sub_path, record)
        return sub_path, record

    def merge(self, shots):
        path, covered, missing = pipeline.merge_keyframe_answers(self.ctx, shots)
        return path, vlm.read_json(path) if path else None, covered, missing

    def test_one_weak_and_61_strict_keep_individual_policies_and_questionnaires(self):
        for i in range(1, 63):
            self.review(f"review-{i:03}", f"S{i:03}", "WEAK" if i == 15 else "STRICT")
        path, merged, _, missing = self.merge([f"S{i:03}" for i in range(1, 63)])
        self.assertEqual(missing, [])
        self.assertEqual(merged["visual_post_qa_profile"], "STRICT")
        profiles = {}
        for item in merged["items"]:
            context = vlm.keyframe_review_context(merged, item, path)
            profiles[item["item_id"]] = context["profile"]
            self.assertIn(f"source=review-{item['item_id'][1:]}", context["questionnaire"]["camera_framing_and_axis_match"]["question"])
        self.assertEqual([s for s, p in profiles.items() if p == "WEAK"], ["S015"])
        self.assertEqual(sum(p == "STRICT" for p in profiles.values()), 61)

    def test_newest_timestamp_not_filename_controls_selection(self):
        frame = self.frame("S1")
        self.review("zzz-old-weak", "S1", "WEAK", frame=frame, timestamp="2026-11-01T00:00:00Z")
        latest, _ = self.review("aaa-new-strict", "S1", "STRICT", frame=frame, timestamp="2026-11-01T01:00:00Z")
        path, merged, _, _ = self.merge(["S1"])
        self.assertEqual(vlm.keyframe_review_context(merged, merged["items"][0], path)["review_path"], str(latest))
        self.assertEqual(merged["items"][0]["verdict"], "REJECT")

    def test_default_submit_keeps_consumed_review_sha_immutable(self):
        path, record = self.review("review", "S1", "WEAK")
        consumed = []
        def materialise(kind, episode, payload, source):
            consumed.append(vlm.sha256_file(source))
            return {"status": "SYNTHETIC_OFFLINE_MATERIALISATION", "bound_review_sha": consumed[-1]}
        with patch.object(vlm, "materialise_kind", side_effect=materialise):
            _, returned = vlm.submit(Path(record["request_path"]), Path(record["answers_path"]), out=path)
        self.assertEqual(vlm.sha256_file(path), consumed[0])
        self.assertIsNone(vlm.read_json(path)["materialisation"])
        sidecar = vlm.read_json(path.with_name(path.stem + "_materialisation.json"))
        self.assertEqual(sidecar["submitted_sha256"], consumed[0])
        self.assertEqual(sidecar["materialisation"], returned["materialisation"])

    def test_source_request_answers_and_media_drift_rejected(self):
        source, record = self.review("review", "S1", "WEAK")
        path, merged, _, _ = self.merge(["S1"])
        for target in (source, Path(record["request_path"]), Path(record["answers_path"]), self.root / "S1.png"):
            original = target.read_bytes()
            target.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "SHA_MISMATCH"):
                vlm.keyframe_review_context(merged, merged["items"][0], path)
            target.write_bytes(original)

    def test_missing_sources_and_altered_merged_answers_not_accepted(self):
        self.review("review", "S1", "WEAK")
        path, merged, _, _ = self.merge(["S1"])
        changed = copy.deepcopy(merged)
        changed["items"][0]["answers"]["camera_framing_and_axis_match"] = "PASS"
        with self.assertRaisesRegex(ValueError, "CONTENT_MISMATCH"):
            vlm.keyframe_review_context(changed, changed["items"][0], path)
        changed = copy.deepcopy(merged)
        changed["_item_review_sources"] = {}
        with self.assertRaisesRegex(ValueError, "SOURCE_MISSING"):
            vlm.keyframe_review_context(changed, changed["items"][0], path)

    def test_weak_policy_cannot_be_relabelled_in_receipt(self):
        source, record = self.review("review", "S1", "STRICT")
        record.update(visual_post_qa_profile="WEAK", visual_post_qa_policy=policy_snapshot("WEAK"))
        self.write(source, record)
        with self.assertRaisesRegex(ValueError, "POLICY_MISMATCH"):
            vlm.keyframe_review_context(record, record["items"][0], source)

    def test_current_pixels_never_receive_old_media_review(self):
        self.review("old", "S1", "WEAK")
        (self.root / "S1.png").write_bytes(b"regenerated pixels")
        path, _, covered, missing = self.merge(["S1"])
        self.assertIsNone(path)
        self.assertEqual(covered, [])
        self.assertEqual(missing, ["S1"])

    def index_row(self, n):
        path = self.frame(f"I{n:03}")
        source = self.write(self.root / f"index-source-{n}.json", {"source": n})
        return {"unit_id": f"U{n:03}", "item_id": f"I{n:03}", "asset_path": str(path),
                "asset_sha256": vlm.sha256_file(path), "status": "ADMITTED",
                "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "review_provenance": {"visual_post_qa_profile": "STRICT", "request_file": str(source),
                                      "request_file_sha256": vlm.sha256_file(source)}}

    def test_single_unit_update_retains_other_61_byte_for_byte(self):
        rows = [self.index_row(i) for i in range(1, 63)]
        updated = copy.deepcopy(rows[14])
        updated["review_provenance"]["visual_post_qa_profile"] = "WEAK"
        updated["status"] = "ADMITTED_WITH_P2"
        merged = q1.merge_q1_index_results({"episode": "E01", "results": rows}, [updated], "E01")
        self.assertEqual(len(merged), 62)
        self.assertEqual(merged[:14] + merged[15:], rows[:14] + rows[15:])
        self.assertEqual(merged[14], updated)

    def test_stale_incoming_unit_wrong_shot_or_episode_fail_closed(self):
        row = self.index_row(1)
        existing = {"episode": "E01", "results": [row]}
        bad = copy.deepcopy(row)
        bad["item_id"] = "OTHER_SHOT"
        with self.assertRaisesRegex(ValueError, "UNIT_SHOT"):
            q1.merge_q1_index_results(existing, [bad], "E01")
        with self.assertRaisesRegex(ValueError, "EPISODE"):
            q1.merge_q1_index_results(existing, [row], "E02")
        Path(row["asset_path"]).write_bytes(b"replacement pixels")
        with self.assertRaisesRegex(ValueError, "MEDIA_SHA"):
            q1.merge_q1_index_results(existing, [row], "E01")

    def test_unrelated_stale_row_is_retained_but_cannot_submit(self):
        first, second = self.index_row(1), self.index_row(2)
        Path(second["asset_path"]).write_bytes(b"replacement pixels")
        path = self.root / "index.json"
        self.write(path, {"episode": "E01", "results": [first, second]})
        result = q1.write_merged_q1_index(path, {"episode": "E01", "results": [first]})
        self.assertEqual(result["unit_count"], 2)
        self.assertEqual(result["provider_request_binding_summary"]["row_count"], 2)
        self.assertEqual(result["video_submission_allowed_unit_ids"], ["U001"])
        self.assertEqual(result["results"][1]["asset_sha256"], second["asset_sha256"])
        self.assertEqual(result["results"][1]["status"], "STALE_MEDIA_REVIEW_REQUIRED")

    def test_request_sha_change_during_qa_cannot_replace_current_index(self):
        row = self.index_row(1)
        Path(row["review_provenance"]["request_file"]).write_text("changed request")
        with self.assertRaisesRegex(ValueError, "REQUEST_FILE_SHA"):
            q1.merge_q1_index_results({}, [row], "E01")

    def test_concurrent_index_upserts_do_not_lose_unrelated_rows(self):
        path = self.root / "index.json"
        rows = [self.index_row(i) for i in range(1, 17)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda r: q1.write_merged_q1_index(path, {"episode": "E01", "results": [r]}), rows))
        self.assertEqual(vlm.read_json(path)["results"], rows)

    def test_corrupt_index_not_silently_overwritten(self):
        path = self.root / "index.json"
        path.write_text("not json")
        with self.assertRaisesRegex(ValueError, "UNREADABLE"):
            q1.write_merged_q1_index(path, {"episode": "E01", "results": [self.index_row(1)]})
        self.assertEqual(path.read_text(), "not json")

    def test_materialiser_uses_each_original_policy_and_preserves_other_index_rows(self):
        self.review("strict", "S1", "STRICT")
        self.review("weak", "S2", "WEAK")
        merged_path, merged, _, _ = self.merge(["S1", "S2"])
        paths = SimpleNamespace(q1_dir=self.root / "qa/q1", qa_root=self.root / "qa")
        registry = self.write(self.root / "registry.json", {})
        untouched = self.index_row(9)
        self.write(paths.q1_dir / "E01_KEYFRAME_Q1_INDEX.json", {"episode": "E01", "results": [untouched]})
        gate_requests = []
        def fake_gate(argv, **kw):
            request = vlm.read_json(Path(argv[argv.index("--admission") + 1]))
            gate_requests.append(request)
            admitted = all(r["status"] == "PASS_ORIGINAL_RESOLUTION" or r.get("qa_status") == "ADVISORY"
                           for r in request["evidence"])
            self.write(Path(argv[argv.index("--out") + 1]), {"status": "ADMITTED_WITH_P2" if admitted else "REJECTED",
                "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT" if admitted else "FAIL_NOT_ADMITTED"})
            return SimpleNamespace(returncode=0 if admitted else 2, stdout="", stderr="")
        ocr = {s: {"report_path": "synthetic-ocr", "report": {"status": "PASS"}} for s in ("S1", "S2")}
        with patch.object(q1, "QaPaths", return_value=paths), \
             patch.object(q1, "Expectations", return_value=SimpleNamespace(forbidden_terms=lambda: [])), \
             patch.object(q1, "still_gate_registry", return_value=registry), \
             patch.object(q1, "measure_still_identity", return_value={"status": "PASS"}) as measured, \
             patch.object(q1, "ocr_keyframes", return_value=ocr), \
             patch.object(q1, "build_period_verification", return_value=({"decision": "PASS"}, [])), \
             patch.object(q1, "build_identity_verification", return_value=({"decision": "PASS"}, [], "SYNTHETIC_TEST_ONLY")), \
             patch.object(q1.subprocess, "run", side_effect=fake_gate):
            index = q1.materialise("E01", merged, merged_path)
        self.assertEqual(index["unit_count"], 3)
        by_unit = {r["unit_id"]: r for r in index["results"]}
        self.assertEqual(by_unit["U009"], untouched)
        self.assertEqual(by_unit["U-S1"]["downstream_status"], "FAIL_NOT_ADMITTED")
        self.assertEqual(by_unit["U-S2"]["downstream_status"], "ADMITTED_FOR_VIDEO_SUBMIT")
        for unit in ("U-S1", "U-S2"):
            row = by_unit[unit]
            self.assertEqual(row["provider_request_binding"]["review"]["request_sha256"],
                             row["review_provenance"]["request_file_sha256"])
        self.assertEqual(index["provider_request_binding_summary"]["row_count"], 3)
        self.assertEqual([r["review_provenance"]["visual_post_qa_profile"] for r in gate_requests], ["STRICT", "WEAK"])
        self.assertEqual(measured.call_args.kwargs["report_scope"], vlm.sha256_file(merged_path))
        self.assertFalse((paths.qa_root / "E01_KEYFRAME_IDENTITY_MEASUREMENT.json").exists())
        self.assertTrue((paths.qa_root / "keyframe_review_runs" / vlm.sha256_file(merged_path) /
                         "E01_KEYFRAME_IDENTITY_MEASUREMENT.json").is_file())


class ScopedStartFrames(unittest.TestCase):
    """Same scoped-upsert contract for the actual SFE materialiser (offline only)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def row(self, n):
        image = self.root / f"image-{n}.png"
        image.write_bytes(f"synthetic image {n}".encode())
        request = self.write(self.root / f"request-{n}.json", {"request": n})
        review = self.write(self.root / f"review-{n}.json", {"review": n})
        row = {"unit_id": f"U{n:03}", "shot_id": f"S{n:03}", "status": "PASS",
               "reference_path": str(image), "reference_sha256": sfe.sha256_file(image),
               "review_file": str(review), "review_file_sha256": sfe.sha256_file(review),
               "review_request_file": str(request), "review_request_file_sha256": sfe.sha256_file(request),
               "blockers": []}
        evidence = self.write(self.root / f"evidence-{n}.json", {"episode": "E01", **row})
        return {**row, "evidence_path": str(evidence), "evidence_sha256": sfe.sha256_file(evidence)}

    def test_twelve_updates_keep_other_fifty_and_original_provenance(self):
        rows = [self.row(n) for n in range(1, 63)]
        index = self.root / "index.json"
        self.write(index, {"episode": "E01", "units": rows})
        result = sfe.write_merged_sfe_index(index, {"episode": "E01", "units": rows[:12],
                "review_file": "latest-twelve-only", "review_file_sha256": "latest-sha"})
        self.assertEqual(result["units"], rows)
        self.assertEqual(result["unit_count"], 62)
        self.assertEqual(result["provider_request_binding_summary"]["row_count"], 62)
        self.assertEqual(result["pass_count"], 62)
        self.assertEqual(len(result["updated_unit_ids"]), 12)
        self.assertEqual(result["review_scope"], "PER_UNIT_ORIGINAL_REVIEW_PROVENANCE")
        self.assertNotIn("review_file", result)
        self.assertEqual(result["last_update_review_file"], "latest-twelve-only")

    def test_legacy_rows_get_only_their_own_receipt_provenance(self):
        first, second = self.row(1), self.row(2)
        legacy = {k: v for k, v in second.items() if not k.startswith("review_") and k != "shot_id"}
        result = sfe.merge_sfe_index_units({"episode": "E01", "units": [legacy]}, [first], "E01")
        self.assertEqual(result[1], second)

    def test_unrelated_changed_pixels_are_retained_but_not_admitted(self):
        first, second = self.row(1), self.row(2)
        Path(second["reference_path"]).write_bytes(b"new unreviewed pixels")
        index = self.root / "index.json"
        self.write(index, {"episode": "E01", "units": [first, second]})
        result = sfe.write_merged_sfe_index(index, {"episode": "E01", "units": [first]})
        self.assertEqual(result["pass_count"], 1)
        self.assertEqual(result["status"], "PARTIAL_1_OF_2")
        self.assertEqual(result["units"][1]["status"], "STALE_MEDIA_REVIEW_REQUIRED")
        self.assertEqual(result["units"][1]["reference_sha256"], second["reference_sha256"])
        self.assertEqual(result["units"][1]["review_file"], second["review_file"])
        with self.assertRaisesRegex(ValueError, "MEDIA_SHA"):
            sfe.merge_sfe_index_units({}, [second], "E01")

    def test_wrong_episode_shot_and_source_drift_fail_closed(self):
        row = self.row(1)
        existing = {"episode": "E01", "units": [row]}
        with self.assertRaisesRegex(ValueError, "EPISODE"):
            sfe.merge_sfe_index_units(existing, [row], "E02")
        with self.assertRaisesRegex(ValueError, "UNIT_SHOT"):
            sfe.merge_sfe_index_units(existing, [{**row, "shot_id": "S999"}], "E01")
        for field in ("review_request_file", "review_file", "evidence_path"):
            path = Path(row[field])
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "SHA"):
                sfe.merge_sfe_index_units({}, [row], "E01")
            retained = sfe.merge_sfe_index_units(existing, [], "E01")[0]
            self.assertEqual(retained["status"], "STALE_REVIEW_REQUIRED")
            path.write_bytes(original)

    def test_concurrent_upserts_and_corrupt_index(self):
        rows = [self.row(n) for n in range(1, 9)]
        index = self.root / "index.json"
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda row: sfe.write_merged_sfe_index(index,
                 {"episode": "E01", "units": [row]}), rows))
        self.assertEqual(sfe.read_json(index)["units"], rows)
        index.write_text("not json")
        with self.assertRaisesRegex(ValueError, "UNREADABLE"):
            sfe.write_merged_sfe_index(index, {"episode": "E01", "units": [rows[0]]})
        self.assertEqual(index.read_text(), "not json")

    def review(self):
        image = self.root / "new.png"
        image.write_bytes(b"synthetic SFE media")
        item = {"item_id": "U001", "unit_id": "U001", "shot_id": "S001",
                "media": [{"role": "START_FRAME_KEYFRAME", "path": str(image), "sha256": sfe.sha256_file(image)}],
                "expectations": {"required_visible_characters": [], "required_visible_props": [],
                                 "required_space_anchors": []},
                "closed_vocabulary": {"characters": [], "props": [], "space_anchors": []}}
        request = {"schema": vlm.SCHEMA_REQUEST, "request_id": "sfe-test", "episode": "E01",
                   "kind": "start_frame", "items": [item], "questionnaire": vlm.QUESTIONNAIRES["start_frame"]}
        req_path = self.write(self.root / "request.json", request)
        answers = {"schema": vlm.SCHEMA_ANSWERS, "request_sha256": sfe.sha256_file(req_path),
                   "reviewer": vlm.REVIEWER_ID, "reviewed_at": "2026-11-01T00:00:00Z",
                   "items": [{"item_id": "U001", "answers": {"entry_state_only": "PASS",
                       "camera_start_framing_match": "YES", "space_match": "YES", "empty_establishing_frame": "YES",
                       "all_required_characters_visible": "PASS", "all_required_props_visible": "PASS"},
                       "observed": {k: [] for k in vlm.OBSERVED_FIELDS["start_frame"]},
                       "observation": "Synthetic offline empty-frame fixture only; not a production review.", "defects": []}]}
        ans_path = self.write(self.root / "answers.json", answers)
        sub_path = self.root / "submitted.json"
        code, record = vlm.submit(req_path, ans_path, out=sub_path, materialise=False)
        self.assertEqual(code, 0, record)
        return sub_path, record

    def test_actual_materialiser_upserts_and_submit_keeps_sha_immutable(self):
        sub_path, record = self.review()
        old = self.row(2)
        paths = SimpleNamespace(start_frames=self.root / "contracts.json", q1_dir=self.root / "qa/q1",
                                start_frame_evidence_mirror=self.root / "mirror", preprod_reports=self.root / "reports")
        index = paths.preprod_reports / "E01_START_FRAME_EVIDENCE_INDEX.json"
        self.write(index, {"episode": "E01", "units": [old]})
        with patch.object(sfe, "ENGINE", self.root), patch.object(sfe, "QaPaths", return_value=paths), \
             patch.object(sfe, "Expectations"), patch.object(sfe, "line_owner_orders", return_value=([], "")):
            result = sfe.materialise("E01", record, sub_path)
        self.assertEqual(result["unit_count"], 2)
        self.assertEqual(result["units"][1], old)
        fresh = result["units"][0]
        self.assertEqual(fresh["review_request_file_sha256"], record["request_sha256"])
        self.assertEqual(fresh["review_answers_file_sha256"], record["answers_sha256"])
        consumed = []
        def materialise(kind, episode, payload, source):
            consumed.append(sfe.sha256_file(source))
            return {"status": "OFFLINE_TEST_ONLY"}
        with patch.object(vlm, "materialise_kind", side_effect=materialise):
            vlm.submit(Path(record["request_path"]), Path(record["answers_path"]), out=sub_path)
        self.assertEqual(sfe.sha256_file(sub_path), consumed[0])
        self.assertIsNone(sfe.read_json(sub_path)["materialisation"])
        self.assertEqual(sfe.read_json(sub_path.with_name("submitted_materialisation.json"))["submitted_sha256"], consumed[0])

    def test_altered_in_memory_review_never_materialises(self):
        sub_path, record = self.review()
        record["items"][0]["observation"] = "Not the persisted observation"
        with patch.object(sfe, "QaPaths"), patch.object(sfe, "Expectations"):
            with self.assertRaisesRegex(ValueError, "REVIEW_FILE_CONTENT_MISMATCH"):
                sfe.materialise("E01", record, sub_path)


if __name__ == "__main__":
    unittest.main()
