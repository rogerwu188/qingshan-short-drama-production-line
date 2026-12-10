"""Final review on gemini-4-hydrogen for passes B / D + final-cut camera-wobble suspects for A / E (owner 2026-12-10,
焚骨宴 E07/E08 A/B: 评审与测试/Codex模型分级AB/Gemini4Hydrogen对比.md).

Offline: Gemini is a fake ``post`` and the wobble detector a fake ``detect``; no ffmpeg / network / OpenCV."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(TOOLS), str(ROOT / "tools"), str(ROOT), str(Path(__file__).resolve().parent)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import gemini_review_passes as mp  # noqa: E402
import gemini_video_review as gvr  # noqa: E402
from test_nalu_gemini_multipass import _Base, _pack_and_request  # noqa: E402

H = "gemini-4-hydrogen"


class ModelTableTest(unittest.TestCase):
    def test_b_and_d_on_hydrogen_a_e_pro_c_flash(self):
        self.assertEqual(mp.PASS_MODELS, {"A": mp.PRO_MODEL, "B": H, "C": mp.FLASH_MODEL, "D": H, "E": mp.PRO_MODEL})
        self.assertEqual(mp.resolve_pass_models({}), mp.PASS_MODELS)

    def test_hydrogen_price_is_recorded_not_flash(self):
        self.assertEqual(mp.MODEL_PRICES[H], (100.5, 502.5))
        self.assertIs(gvr.PRICES, mp.MODEL_PRICES)
        usage = {"promptTokenCount": 103310, "candidatesTokenCount": 2465}
        self.assertAlmostEqual(gvr.actual_credits(H, usage), 11.62, delta=0.02)   # E08 pass A, engine-table basis

    def test_hydrogen_estimate_bills_video_at_high_rate(self):
        # E08 pass D at DEFAULT counted 77k tokens on Hydrogen: the estimate must not assume 66 tokens / frame
        d = mp.estimate_pass(H, mp.MODEL_PRICES, pid="D", duration=128, fps=2, res="DEFAULT", prompt_chars=0)
        d_high = mp.estimate_pass(H, mp.MODEL_PRICES, pid="D", duration=128, fps=2, res="HIGH", prompt_chars=0)
        self.assertEqual(d, d_high)
        pro = mp.estimate_pass(mp.PRO_MODEL, mp.MODEL_PRICES, pid="D", duration=128, fps=2, res="DEFAULT",
                               prompt_chars=0)
        pro_high = mp.estimate_pass(mp.PRO_MODEL, mp.MODEL_PRICES, pid="D", duration=128, fps=2, res="HIGH",
                                    prompt_chars=0)
        self.assertLess(pro, pro_high)

    def test_hydrogen_all_switch_moves_a_and_e_only(self):
        models = mp.resolve_pass_models({"NALU_GEMINI_HYDROGEN_ALL": "1"})
        self.assertEqual(models, {"A": H, "B": H, "C": mp.FLASH_MODEL, "D": H, "E": H})
        self.assertEqual(mp.resolve_pass_models({"NALU_GEMINI_HYDROGEN_ALL": "0"}), mp.PASS_MODELS)
        # explicit per-pass / common overrides still win
        self.assertEqual(mp.resolve_pass_models({"NALU_GEMINI_HYDROGEN_ALL": "1",
                                                 "NALU_GEMINI_REVIEW_MODEL_A": mp.PRO_MODEL})["A"], mp.PRO_MODEL)
        self.assertEqual(set(mp.resolve_pass_models({"NALU_GEMINI_REVIEW_MODEL": "m"}).values()), {"m"})

    def test_hydrogen_pass_falls_back_to_flash_like_pro(self):
        ladder = mp.pass_ladder("B", H)
        self.assertEqual(ladder[0][0], H)
        self.assertEqual(ladder[-1][0], mp.FALLBACK_MODEL)


def _scan(rows):
    return {"status": "OK", "shots": rows}


class WobbleSuspectTest(unittest.TestCase):
    CONTEXT = {"shots": [{"unit": "VU-010", "start": 104.0, "end": 117.8}, {"unit": "VU-011", "start": 117.8,
                                                                            "end": 124.8}]}

    def test_measured_set_motion_becomes_suspect_even_when_detector_says_clean(self):
        # E08: 110.6-117.8 / 117.8-121.3 are real wobbles the detector classifies CLEAN (no coupling / reversals)
        rows = [{"start": 100.0, "end": 104.0, "status": "CLEAN", "excursion_pct": 0.3},
                {"start": 110.62, "end": 117.79, "status": "CLEAN", "excursion_pct": 2.999, "jitter_pct": 0.144,
                 "reversals_per_s": 0.429, "coupling": 0.415},
                {"start": 117.79, "end": 121.29, "status": "CLEAN", "excursion_pct": 5.043},
                {"start": 121.29, "end": 124.0, "status": "NOT_MEASURABLE"}]
        out = mp.final_cut_wobble_suspects(_scan(rows), self.CONTEXT, 7)
        self.assertEqual([s["window"] for s in out], [[110.62, 117.79], [117.79, 121.29]])
        self.assertEqual([s["id"] for s in out], ["S8", "S9"])
        self.assertEqual([s.get("unit") for s in out], ["VU-010", "VU-011"])
        self.assertTrue(all(s["kind"] == "camera_wobble" for s in out))
        self.assertIn("2.999%", out[0]["why"])
        self.assertEqual(out[0]["measured"]["coupling"], 0.415)

    def test_wobble_verdict_below_floor_kept_and_s6_duplicates_skipped(self):
        rows = [{"start": 10.0, "end": 14.0, "status": "WOBBLE", "excursion_pct": 0.9},
                {"start": 20.0, "end": 24.0, "status": "CLEAN", "excursion_pct": 4.0}]
        out = mp.final_cut_wobble_suspects(_scan(rows), {}, 0, existing=[{"window": [19.8, 24.2]}])
        self.assertEqual([s["window"] for s in out], [[10.0, 14.0]])

    def test_limit_keeps_largest_moves_in_time_order(self):
        rows = [{"start": float(i), "end": float(i) + 1, "excursion_pct": 1.0 + i} for i in range(6)]
        out = mp.final_cut_wobble_suspects(_scan(rows), {}, 0, limit=3)
        self.assertEqual([s["window"][0] for s in out], [3.0, 4.0, 5.0])

    def test_scan_measures_each_cut_inside_its_edges_and_fails_open(self):
        seen = []

        def detect(video, a, b):
            seen.append((round(a, 2), round(b, 2)))
            if a > 5:
                raise RuntimeError("boom")
            return {"status": "CLEAN", "metrics": {"excursion_pct": 1.5, "jitter_pct": 0.1}}
        scan = mp.scan_final_cut_wobble(Path("v.mp4"), [{"start": 0.0, "end": 3.0}, {"start": 3.0, "end": 3.5},
                                                        {"start": 6.0, "end": 9.0}], detect=detect)
        self.assertEqual(seen, [(0.08, 2.92), (6.08, 8.92)])   # the 0.5 s cut is too short to measure
        self.assertEqual([r["status"] for r in scan["shots"]], ["CLEAN", "FAIL_OPEN"])
        self.assertEqual(scan["shots"][0]["excursion_pct"], 1.5)


class ReviewWiringTest(_Base):
    def test_final_cut_wobble_reaches_passes_a_and_e_only(self):
        captured: list = []
        detect = lambda v, a, b: {"status": "CLEAN", "metrics": {"excursion_pct": 3.2 if a > 3 else 0.2}}  # noqa
        record = self.run_review(captured, wobble_detect=detect)
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["final_cut_wobble_scan"]["suspects"], 1)
        by = {c["name"]: c["prompt"] for c in captured}
        self.assertIn("camera_wobble", by["PICTURE_AI_ARTEFACTS"])
        self.assertIn("3.2%", by["PICTURE_AI_ARTEFACTS"])
        for name in ("IDENTITY_CONTINUITY", "SOUND", "DIRECTOR_CRAFT"):
            self.assertNotIn("成片实测（人物已遮掉", by[name], name)
        ids = [c["id"] for c in record["suspect_checks"] if (c.get("suspect") or {}).get("kind") == "camera_wobble"]
        self.assertEqual(len(ids), 1)

    def test_models_recorded_per_pass(self):
        captured: list = []
        record = self.run_review(captured, wobble_detect=lambda v, a, b: {"status": "CLEAN", "metrics": {}})
        self.assertEqual(record["models"]["B"], H)
        self.assertEqual(record["models"]["D"], H)
        self.assertEqual(record["passes"]["B"]["model"], H)
        bodies = {c["name"]: c for c in captured}
        self.assertTrue(all(c["headers"] is not None for c in bodies.values()))

    def test_scan_off_switch(self):
        self.env["NALU_FINAL_WOBBLE_SCAN"] = "off"
        called = []
        record = self.run_review([], wobble_detect=lambda v, a, b: called.append(1) or {})
        self.assertEqual(called, [])
        self.assertNotIn("final_cut_wobble_scan", record)

    def test_no_picture_pass_no_scan(self):
        called = []
        with tempfile.TemporaryDirectory() as tmp:
            req = _pack_and_request(Path(tmp))
            gvr.run(request_path=req, out=Path(tmp) / "g.json", post=lambda *a, **k: (500, b"{}"),
                    transcoder=lambda v, o, **k: o.write_bytes(b"x") or o, environ=self.env, context={"cards": []},
                    passes=("C",), wobble_detect=lambda v, a, b: called.append(1) or {})
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
