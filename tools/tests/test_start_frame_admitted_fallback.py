"""START_FRAME_RESOLVES_TO_ADMITTED_KEYFRAME_V1: on the S6 rebuild a unit's start frame resolves to an existing,
Q1-admitted keyframe (fleet .23 E01, 2026-12-29: an engine update between S5 and S6 re-grouped S03 from 10 to 8
units; VU-005 / VU-008 opened on S03-03 / S03-12, which S5 never drew, and S6 stopped on
ARE_START_FRAME_MEDIA_NOT_BOUND although every drawn frame was admitted)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_nalu_preproduction as bnp  # noqa: E402

DRAWN = ["S01-01", "S03-01", "S03-02", "S03-05", "S03-06", "S03-07", "S03-09", "S03-14"]
GROUPS = {  # the 8-unit re-grouping of the .23 E01 case
    "E01-VU-001": ["S01-01", "S01-02"],
    "E01-VU-004": ["S03-01", "S03-02"],
    "E01-VU-005": ["S03-03", "S03-04", "S03-05"],
    "E01-VU-006": ["S03-06", "S03-07", "S03-08"],
    "E01-VU-007": ["S03-09", "S03-10", "S03-11"],
    "E01-VU-008": ["S03-12", "S03-13", "S03-14"],
}


def _sid(short: str) -> str:
    return f"E01-{short}"


class Case:
    def __init__(self, tmp: str, drawn=DRAWN, admitted=None):
        admitted = drawn if admitted is None else admitted
        self.out = Path(tmp)
        self.kf = self.out / "keyframes"
        self.kf.mkdir()
        shots = sorted({s for g in GROUPS.values() for s in g} | set(drawn))
        self.editorial = {"shots": [{"shot_id": _sid(s), "prompt_spec": {}} for s in shots]}
        for short in drawn:
            self.frame(short).write_bytes(f"image {short}".encode())
        for i, short in enumerate(admitted):
            q1 = self.out / "reports" / "qa" / "q1" / f"E01-VU-{i + 1:03d}"
            q1.mkdir(parents=True)
            (q1 / "admission_result.json").write_text(json.dumps({
                "downstream_status": "ADMITTED_FOR_VIDEO_SUBMIT",
                "asset_sha256": bnp.sha256_file(self.frame(short))}))
        self.full = {"units": [{"unit_id": u, "editorial_shot_ids": [_sid(s) for s in g]} for u, g in GROUPS.items()]}
        self.anchor = {"missing_anchor_shot_ids": [_sid(g[0]) for g in GROUPS.values() if not self.frame(g[0]).is_file()],
                       "units": [{"unit_id": u, "reference_image_task_keys": [_sid(g[0])],
                                  "reference_image_paths": [str(self.frame(g[0]))],
                                  "opening_anchor_contract": {"source": "NEW_EVENT_GENERATED_KEYFRAME",
                                                              "materialized_path": str(self.frame(g[0]))}}
                                 for u, g in GROUPS.items()]}

    def frame(self, short: str) -> Path:
        return self.kf / f"{_sid(short)}-keyframe-v1.png"

    def resolve(self, **kw):
        return bnp.resolve_start_keyframe_fallbacks(self.anchor, self.editorial, self.kf,
                                                    bnp.admitted_keyframe_shas(self.out), full_grouping=self.full, **kw)

    def start(self, unit_id: str) -> str:
        unit = next(u for u in self.anchor["units"] if u["unit_id"] == unit_id)
        return Path(unit["reference_image_paths"][0]).name


class AdmittedStartFrameFallbackTests(unittest.TestCase):

    def test_missing_start_frames_resolve_to_nearest_unused_admitted_frame_of_the_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Case(tmp)
            rows = case.resolve()
            self.assertEqual({r["unit_id"]: r["fallback_shot_id"] for r in rows},
                             {"E01-VU-005": "E01-S03-02", "E01-VU-008": "E01-S03-07"})
            self.assertEqual(case.start("E01-VU-005"), "E01-S03-02-keyframe-v1.png")
            self.assertEqual(case.start("E01-VU-008"), "E01-S03-07-keyframe-v1.png")
            # units whose own keyframe exists keep it; every start frame now exists
            self.assertEqual(case.start("E01-VU-006"), "E01-S03-06-keyframe-v1.png")
            self.assertEqual(case.anchor["missing_anchor_shot_ids"], [])
            for unit in case.anchor["units"]:
                self.assertTrue(Path(unit["reference_image_paths"][0]).is_file(), unit["unit_id"])
            # the unit's own entry shot stays the semantic contract key
            unit5 = next(u for u in case.anchor["units"] if u["unit_id"] == "E01-VU-005")
            self.assertEqual(unit5["reference_image_task_keys"][0], "E01-S03-03")
            self.assertEqual(unit5["opening_anchor_contract"]["materialized_path"], str(case.frame("S03-02")))
            self.assertEqual(unit5["start_keyframe_fallback"]["relation"], "EARLIER_SHOT_SAME_SCENE")

    def test_unadmitted_frames_are_never_chosen(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Case(tmp, admitted=[s for s in DRAWN if s not in ("S03-02", "S03-07")])
            rows = {r["unit_id"]: r["fallback_shot_id"] for r in case.resolve()}
            self.assertEqual(rows["E01-VU-005"], "E01-S03-05")      # later shot inside its own unit
            self.assertEqual(rows["E01-VU-008"], "E01-S03-14")

    def test_no_later_shot_outside_the_unit_and_no_other_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Case(tmp, drawn=["S01-01", "S03-01", "S03-06", "S03-09"])
            case.resolve()
            # VU-005 has only frames other units open on, or later shots of other units: stays missing
            self.assertEqual(case.start("E01-VU-005"), "E01-S03-03-keyframe-v1.png")
            self.assertIn("E01-S03-03", case.anchor["missing_anchor_shot_ids"])

    def test_excluded_and_tail_opened_units_are_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Case(tmp)
            unit8 = next(u for u in case.anchor["units"] if u["unit_id"] == "E01-VU-008")
            unit8["opening_anchor_contract"]["source"] = "PREVIOUS_UNIT_REAL_FINAL_FRAME"
            rows = case.resolve(exclude_units={"E01-VU-005"})
            self.assertEqual(rows, [])
            self.assertEqual(case.start("E01-VU-005"), "E01-S03-03-keyframe-v1.png")

    def test_start_frame_contract_and_compile_judge_the_fallback_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Case(tmp)
            for row in case.editorial["shots"]:
                row["prompt_spec"] = {"cast": [], "props": [], "action": {"start_state": f"entry {row['shot_id']}"},
                                      "space": {"location": "LOC", "subspace": f"SUB-{row['shot_id']}"},
                                      "visual_design": {"still_prompt_contract": "entry only"}}
            case.resolve()
            rows = {r["unit_id"]: r for r in bnp.build_start_frame_contracts(case.anchor, case.editorial, case.out,
                                                                              case.full)}
            unit5 = rows["E01-VU-005"]
            self.assertEqual(unit5["derived_from"]["shot_id"], "E01-S03-02")
            self.assertEqual(unit5["required_space_anchors"], ["LOC", "SUB-E01-S03-02"])
            self.assertEqual(unit5["start_keyframe_fallback"]["missing_shot_id"], "E01-S03-03")
            self.assertEqual(rows["E01-VU-006"]["derived_from"]["shot_id"], "E01-S03-06")
            self.assertNotIn("start_keyframe_fallback", rows["E01-VU-006"])
        src = (ROOT / "tools" / "compile_grouped_seedance_manifest.py").read_text(encoding="utf-8")
        call = src[src.index("fallback_row = shot_by_id.get("):src.index("root=ROOT,", src.index("fallback_row = shot_by_id.get("))]
        self.assertIn('anchor.get("required_start_space_anchors")', call)
        self.assertIn('fallback_row.get("prompt_spec")', call)

    def test_fallback_runs_only_on_the_s6_rebuild(self):
        src = (TOOLS / "build_nalu_preproduction.py").read_text(encoding="utf-8")
        hook = src.index("resolve_start_keyframe_fallbacks(\n")
        guard = src.rindex("if args.ready_units:", 0, hook)
        self.assertLess(hook - guard, 400)
        call = src[hook:src.index("start_frame_overrides=start_frame_overrides)", hook)]
        # the CONTINUITY_V1 ledger's own-start set holds every new-event unit: excluding it disabled the fallback
        self.assertNotIn("exclude_units=set(own_start_units)", call)
        # nor the submitted-without-tail set: after the POST the re-entry rebuild lost VU-005/008's start frames
        self.assertIn("exclude_units=set(tail_rejected_units)", call)
        self.assertNotIn("as_submitted_own_units", call)


if __name__ == "__main__":
    unittest.main()
