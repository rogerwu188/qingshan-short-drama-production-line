"""Authored coverage edges survive grouping and arbitrary ready-unit waves."""
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.build_video_unit_anchor_plan import build
from tools.compile_video_unit_plan import (
    attach_continuous_coverage_dependencies, compile_grouping_spec, validate_compiled_plan,
)
from tools.opening_anchor_chain_gate import validate_opening_anchor_chain
from tools.tests import test_compile_video_unit_plan as grouping_fixtures
from tools.tests.test_opening_anchor_chain_gate_structured_state import _state_contract


def fixture():
    state = _state_contract()
    camera = {"shot_scale": "MEDIUM", "camera_position_id": "CAM-A", "axis_id": "AX-A",
              "lens_intent": "50MM", "motion_family": "LOCKED"}
    units, shots = [], []
    for n in range(1, 63):
        sid = f"SHOT-{n:03}"
        units.append({"unit_id": f"E99-VU-{n:03}", "scene_id": "ROOM",
                      "editorial_shot_ids": [sid], "camera_plan": deepcopy(camera),
                      "persistent_state_contract": deepcopy(state),
                      "shot_state_contracts": [{"shot_id": sid, "camera_state": deepcopy(camera),
                                                "persistent_state_contract": deepcopy(state)}]})
        shots.append({"shot_id": sid, "scene_id": "ROOM", "prompt_spec": {}})
    attach_continuous_coverage_dependencies(
        units, [["SHOT-010", "SHOT-011"], ["SHOT-039", "SHOT-040"]],
        authority={"generation_contract": "synthetic-contract.json", "generation_contract_sha256": "a" * 64})
    return {"episode": "E99", "units": units}, {"shots": shots}


class ContinuousCoverageTailTests(unittest.TestCase):
    def test_compile_consumes_source_coverage_not_scene_adjacency(self):
        fixture_test = grouping_fixtures.CompileVideoUnitPlanTest()
        fixture_test.setUp()
        spec = fixture_test.spec
        spec["continuous_coverage_groups"] = [["SH01", "SH02"]]
        plan = compile_grouping_spec(fixture_test.production, spec)
        # Coverage wholly within one unit creates no extra task dependency.
        self.assertFalse(any(u.get("real_tail_dependency") for u in plan["units"]))
        spec["continuous_coverage_groups"] = [["SH02", "SH03"]]
        with self.assertRaisesRegex(ValueError, "CONTINUOUS_COVERAGE_BOUNDARY_INVALID"):
            compile_grouping_spec(fixture_test.production, spec)

    def test_compiled_split_coverage_is_preserved_and_validated(self):
        fixture_test = grouping_fixtures.CompileVideoUnitPlanTest()
        fixture_test.setUp()
        spec, production = fixture_test.spec, fixture_test.production
        first, last = spec["groups"]
        first["editorial_shot_ids"] = ["SH01"]
        middle = deepcopy(first)
        middle.update(unit_id="U01B", editorial_shot_ids=["SH02"],
                      transition_contract=grouping_fixtures.transition("U01", "U01B", "S01", "S01"))
        middle["transition_contract"]["target_initial_state"]["camera_framing"] = middle["camera_plan"]["start_framing"]
        last["transition_contract"] = grouping_fixtures.transition("U01B", "U02")
        spec["groups"] = [first, middle, last]
        spec["continuous_coverage_groups"] = [["SH01", "SH02"]]
        spec["continuous_coverage_authority"] = {"generation_contract_sha256": "a" * 64}
        plan = compile_grouping_spec(production, spec)
        self.assertEqual(plan["units"][1]["real_tail_dependency"]["previous_unit_id"], "U01")
        self.assertFalse(plan["units"][2].get("real_tail_dependency"))
        validate_compiled_plan(production, plan)
        plan["units"][1]["real_tail_dependency"]["previous_unit_id"] = "U02"
        with self.assertRaisesRegex(ValueError, "continuous coverage dependency mismatch"):
            validate_compiled_plan(production, plan)

    def test_exact_two_edges_and_sixty_independent_heads(self):
        grouping, editorial = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            plan = build(grouping, editorial, Path(tmp))
        dependent = [(u["opening_anchor_contract"]["previous_unit_id"], u["unit_id"])
                     for u in plan["units"] if "PREVIOUS_UNIT_REAL_FINAL_FRAME" in
                     u["anchor_count_decision"]["anchor_roles"]]
        self.assertEqual(dependent, [("E99-VU-010", "E99-VU-011"), ("E99-VU-039", "E99-VU-040")])
        self.assertEqual(len(plan["units"]) - len(dependent), 60)

    def test_singleton_and_mixed_wave_keep_full_episode_predecessor(self):
        grouping, editorial = fixture()
        for indices in ([10], [39], [1, 10, 39, 50]):
            wave = {"schema": "grouping.partial_ready.wave", "units": [deepcopy(grouping["units"][n]) for n in indices]}
            with tempfile.TemporaryDirectory() as tmp:
                full = build(grouping, editorial, Path(tmp))
                result = build(wave, editorial, Path(tmp), full_grouping=grouping)
            expected = {row["unit_id"]: row for row in full["units"]}
            for row in result["units"]:
                self.assertEqual(row, expected[row["unit_id"]])
        with self.assertRaisesRegex(ValueError, "WAVE_ANCHOR_FULL_GROUPING_REQUIRED"):
            build(wave, editorial, Path("/nonexistent"))

    def test_wrong_or_erased_predecessor_is_not_reinterpreted_as_new_event(self):
        grouping, editorial = fixture()
        successor = deepcopy(grouping["units"][10])
        successor["previous_unit_final_frame"] = {
            "path": "/not-real.png", "sha256": "a" * 64, "previous_unit_id": "E99-VU-009"}
        with self.assertRaisesRegex(ValueError, "PREVIOUS_FINAL_FRAME_PREDECESSOR_MISMATCH"):
            build({"units": [successor]}, editorial, Path("/nonexistent"), full_grouping=grouping)
        successor.pop("real_tail_dependency")
        with self.assertRaisesRegex(ValueError, "WAVE_ANCHOR_FULL_PLAN_MISMATCH"):
            build({"units": [successor]}, editorial, Path("/nonexistent"), full_grouping=grouping)

    def test_missing_stale_wrong_tail_block_real_submit_precheck(self):
        from tools import submit_giggle_video_manifest_v2 as submitter
        grouping, editorial = fixture()
        successor = deepcopy(grouping["units"][10])
        with tempfile.TemporaryDirectory() as tmp:
            tail = Path(tmp) / "E99-VU-010.png"
            tail.write_bytes(b"synthetic materialized tail, not production media")
            digest = hashlib.sha256(tail.read_bytes()).hexdigest()
            successor["previous_unit_final_frame"] = {
                "path": str(tail), "sha256": digest, "previous_unit_id": "E99-VU-010"}
            row = build({"units": [successor]}, editorial, Path(tmp), full_grouping=grouping)["units"][0]
            task = {**deepcopy(successor), **row, "semantic_video_unit": True,
                    "scene_first_unit": False, "reference_images": [str(tail)], "reference_sha256": [digest]}
            self.assertEqual(validate_opening_anchor_chain(task), [])
            for defect, expected in (("missing", "NOT_MATERIALIZED"), ("stale", "SHA_INVALID"),
                                     ("wrong", "PREDECESSOR_MISMATCH")):
                broken = deepcopy(task)
                if defect == "missing":
                    broken["opening_anchor_contract"]["materialized_path"] = ""
                elif defect == "stale":
                    broken["opening_anchor_contract"]["sha256"] = "0" * 64
                else:
                    broken["opening_anchor_contract"]["previous_unit_id"] = "E99-VU-009"
                # This is the exact pre-submit function; rejection occurs before
                # camera/prompt compilation, image transport, or provider calls.
                with patch.object(submitter, "validate_submission_camera") as camera:
                    with self.assertRaisesRegex(ValueError, expected):
                        submitter.validate_grouped_creative_task(broken, "")
                    camera.assert_not_called()

    def test_noncontiguous_coverage_and_camera_cut_fail_closed(self):
        grouping, editorial = fixture()
        with self.assertRaisesRegex(ValueError, "CONTINUOUS_COVERAGE_NOT_CONTIGUOUS"):
            attach_continuous_coverage_dependencies(grouping["units"], [["SHOT-010", "SHOT-012"]], authority={})
        grouping["units"][10]["camera_plan"]["shot_scale"] = "CLOSE_UP"
        grouping["units"][10]["transition_contract"] = {"plot_motivation": "synthetic changed camera"}
        with self.assertRaisesRegex(ValueError, "CONTINUOUS_COVERAGE_REQUIRES_UNCHANGED_CAMERA"):
            build(grouping, editorial, Path("/nonexistent"))


if __name__ == "__main__":
    unittest.main()
