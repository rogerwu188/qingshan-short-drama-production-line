#!/usr/bin/env python3
"""焚骨宴 E06 on device ...0301 (2026-12-07): the S6 Q2 reviewer judged VU-010 「油腻」 (skin_finish_natural FAIL), but
its one S6 redo had already been spent on a burned-text retry, so the engine's Q2 auto redo skipped it
(ALREADY_REDONE_ONCE) and nothing carried the 油腻 to the S7 final fix round.  The owner rule says such a unit is redone
in the final fix round, never accepted: S6 now records it (``q2_oily_owed``) and the round treats it as a confirmed
SKIN_SHEEN owner redo from the owner reserve."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for _path in (str(ROOT), str(NALU_TOOLS), str(ROOT / "tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import final_fix_round as ffr  # noqa: E402

# The paid 「油腻」 rules these tests pin (owner rules 2026-12-04 / B 2026-12-11) live on behind the revert switch:
# since the owner's approval 2026-12-14 the free S7 face de-shine handles 「油腻」 (test_face_deshine.py covers that).
_OILY_REVERT_PREV = None


def setUpModule():  # noqa: N802 - unittest / pytest module hook
    global _OILY_REVERT_PREV
    _OILY_REVERT_PREV = os.environ.get("NALU_OILY_PAID_REDO")
    os.environ["NALU_OILY_PAID_REDO"] = "1"


def tearDownModule():  # noqa: N802
    if _OILY_REVERT_PREV is None:
        os.environ.pop("NALU_OILY_PAID_REDO", None)
    else:
        os.environ["NALU_OILY_PAID_REDO"] = _OILY_REVERT_PREV

SEGMENTS = [{"unit_id": f"E06-VU-0{i:02d}", "output_start": float(i * 6), "output_end": float(i * 6 + 6)}
            for i in range(1, 12)]


class OwedFindingTests(unittest.TestCase):
    def _mapped(self, checklist):
        found = ffr.collect_findings({}, checklist)
        return ffr.mark_owner_redo(ffr.route_processing(ffr.dedupe(ffr.map_findings(found, SEGMENTS)), []))

    @staticmethod
    def _measured(uid):
        return {"items": {"QA-SKIN-SHEEN-DRIFT": {"measured_flags": [
            {"source": "S6_SKIN_SHEEN", "unit_id": uid, "detail": "OVER_SHARPENED"}]}}}

    def test_owed_unit_is_a_triggering_owner_redo(self):
        # OILY_BAR_V1 (owner rule B 2026-12-11): the Q2 judgement plus a second signal on the unit (the measurement)
        mapped = self._mapped({"s6_q2_oily_owed": [{"unit_id": "E06-VU-010", "reason": "ALREADY_REDONE_ONCE"}],
                               **self._measured("E06-VU-010")})
        rows = [f for f in mapped if f.get("unit_id") == "E06-VU-010"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "SKIN_SHEEN")
        self.assertEqual(rows[0]["owner_redo"], "OILY_FACE")
        self.assertTrue(ffr.triggered(False, mapped))
        self.assertEqual(ffr.owner_redo_units(mapped), ["E06-VU-010"])

    def test_owed_unit_alone_is_mild_and_accepted_under_default_terms(self):
        # 焚骨宴 E09 VU-005/007/008/009: only the S6 Q2 judgement, the final review never saw 油腻 there
        mapped = self._mapped({"s6_q2_oily_owed": [{"unit_id": "E06-VU-010", "reason": "ALREADY_REDONE_ONCE"}]})
        rows = [f for f in mapped if f.get("unit_id") == "E06-VU-010"]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["oily_mild_accepted"])
        self.assertEqual((rows[0]["class"], rows[0]["trigger"], rows[0]["owner_redo"]), (ffr.RECORD, False, None))
        self.assertEqual(ffr.owner_redo_units(mapped), [])
        plan = ffr.plan_paid(mapped, budget=45, headroom=1000, unit_cost=lambda uid: 30, owner_budget=60)
        self.assertEqual(plan["selected"], [])
        self.assertNotIn(ffr.OWNER_REDO_UNFUNDED, [r.get("reason") for r in plan["skipped"]])

    def test_owed_unit_planned_from_owner_reserve_or_unfunded(self):
        mapped = self._mapped({"s6_q2_oily_owed": [{"unit_id": "E06-VU-010"}], **self._measured("E06-VU-010")})
        plan = ffr.plan_paid(mapped, budget=0, headroom=1000, unit_cost=lambda uid: 30, owner_budget=60)
        self.assertEqual([r["unit_id"] for r in plan["selected"]], ["E06-VU-010"])
        plan = ffr.plan_paid(mapped, budget=0, headroom=10, unit_cost=lambda uid: 30, owner_budget=60)
        self.assertEqual([r["reason"] for r in plan["skipped"]], [ffr.OWNER_REDO_UNFUNDED])

    def test_owed_unit_no_longer_lifts_a_measured_sheen_elsewhere(self):
        # OILY_BAR_V1: 焚骨宴 E09 VU-003/004/010 were redone (≈42 credits) on the measurement alone because 油腻 was
        # confirmed on ANOTHER unit; a measured-only unit is mild now
        checklist = {"s6_q2_oily_owed": [{"unit_id": "E06-VU-010"}],
                     "items": {"QA-SKIN-SHEEN-DRIFT": {"measured_flags": [
                         {"source": "S6_SKIN_SHEEN", "unit_id": "E06-VU-004", "detail": "SPECULAR_SHEEN"}]}}}
        mapped = self._mapped(checklist)
        self.assertNotIn("E06-VU-004", ffr.owner_redo_units(mapped))
        row = next(f for f in mapped if f.get("unit_id") == "E06-VU-004")
        self.assertTrue(row["oily_mild_accepted"])

    def test_no_rows_no_finding(self):
        self.assertEqual(ffr.q2_oily_owed_findings(None), [])
        self.assertEqual(ffr.q2_oily_owed_findings([{"reason": "x"}]), [])


class PipelineRecordTests(unittest.TestCase):
    def test_record_and_feed_bound_to_clip(self):
        import nalu_pipeline as np_
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media, reports = root / "video", root / "reports"
            media.mkdir()
            reports.mkdir()
            (media / "E06-VU-010.mp4").write_bytes(b"take-1")
            said = []
            ctx = SimpleNamespace(episode="E06", dry=False, say=said.append,
                                  p=SimpleNamespace(video_media=media, preprod_reports=reports,
                                                    assembly=root / "assembly"))
            decision = {"skipped": [
                {"unit_id": "E06-VU-010", "failures": ["skin_sheen"], "reason": "ALREADY_REDONE_ONCE"},
                {"unit_id": "E06-VU-003", "failures": ["role_reversed"], "reason": "ALREADY_REDONE_ONCE"}]}
            self.assertEqual(np_.s6_q2_record_oily_owed(ctx, decision, "r.json"), ["E06-VU-010"])
            rows = np_.final_fix_s6_rows(ctx, {}).get("s6_q2_oily_owed") or []
            self.assertEqual([r["unit_id"] for r in rows], ["E06-VU-010"])
            (media / "E06-VU-010.mp4").write_bytes(b"take-2")  # redone: the owed row is of an older take
            self.assertNotIn("s6_q2_oily_owed", np_.final_fix_s6_rows(ctx, {}))


if __name__ == "__main__":
    unittest.main()
