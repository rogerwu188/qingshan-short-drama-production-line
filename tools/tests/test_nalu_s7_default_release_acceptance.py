"""S7 releases a rejected/failed final cut only on a line-owner default-terms order bound to the candidate sha
(line owner 2026-11-07, field device …1324 E01: a rejected final review must not stop ~100 unattended machines)."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402

QA = {"stage_gate_rows": [{"gate_id": "AUDIENCE-SCORE", "status": "FAIL"},
                          {"gate_id": "FINAL-CUT-QUALITY", "status": "REJECT_RECUT"},
                          {"gate_id": "SUBTITLES", "status": "PASS"}],
      "stage_gate_summary": "/x/summary.json", "blockers": ["FINAL_PHASE_REGISTERED_GATE_EVIDENCE_OR_REVIEW_NOT_PASS"]}
EXPECTED = ["final:FINAL_AUDIENCE_REVIEW_REJECTED", "final:AUDIENCE-SCORE", "final:FINAL-CUT-QUALITY"]


class DefaultReleaseAcceptanceTest(unittest.TestCase):
    def ctx(self, tmp: Path):
        cand = tmp / "E01_final_candidate_9x16.mp4"
        cand.write_bytes(b"cut")
        (tmp / "final_qa").mkdir()
        return SimpleNamespace(episode="E01", p=SimpleNamespace(final_candidate=cand, assembly=tmp),
                               authority={"orders_path": str(tmp / "orders.json"), "line_owner_id": "owner",
                                          "latest_order_seq": 3},
                               authority_blockers=[], say=lambda *_a: None), hashlib.sha256(b"cut").hexdigest()

    def test_no_order_blocks_and_names_every_failure(self):
        with tempfile.TemporaryDirectory() as d:
            ctx, _sha = self.ctx(Path(d))
            with mock.patch.object(npl._rga, "_orders", return_value=[]):
                out = npl.s7_default_release_acceptance(ctx, QA, True)
        self.assertEqual(out["status"], npl.BLOCKED)
        self.assertEqual(out["failing"], EXPECTED)
        self.assertTrue(out["blockers"][0].startswith("FINAL_RELEASE_DEFAULT_ACCEPTANCE_ORDER_REQUIRED:"))

    def test_no_order_names_the_exact_order_for_the_heartbeat(self):
        # S7_GATE_ORDERS_NEEDED (2026-12-09): codex_production records exactly this order (no Codex wake-up)
        with tempfile.TemporaryDirectory() as d:
            ctx, sha = self.ctx(Path(d))
            with mock.patch.object(npl._rga, "_orders", return_value=[]):
                out = npl.s7_default_release_acceptance(ctx, QA, True)
        self.assertEqual(out["order_needed"], {"gate_id": "FINAL-RELEASE-DEFAULT-ACCEPTANCE", "detectors": EXPECTED,
                                               "media": [f"final={ctx.p.final_candidate}"], "media_sha256": sha,
                                               "acceptable": True})

    def test_bound_order_releases_and_keeps_fail(self):
        with tempfile.TemporaryDirectory() as d:
            ctx, sha = self.ctx(Path(d))
            order = {"seq": 3, "id": "O3", "issued_by": "owner", "order": "默认条款",
                     "decision": {"media_sha256_by_item": {"final": sha}}}
            with mock.patch.object(npl._rga, "_orders", return_value=[order]), \
                    mock.patch.object(npl._rga, "find_acceptance", return_value=order) as find:
                out = npl.s7_default_release_acceptance(ctx, QA, True)
            self.assertEqual(find.call_args.kwargs["failing"], EXPECTED)
            self.assertEqual(find.call_args.kwargs["media_item_id"], "final")
            record = json.loads(Path(out["record_path"]).read_text(encoding="utf-8"))
        self.assertEqual(out["status"], npl.PASS)
        self.assertEqual(record["gate_status_kept"], "FAIL")
        self.assertTrue(record["final_audience_review_rejected"])

    def summary(self, tmp: Path, failures: dict[str, list[str]]) -> dict:
        path = tmp / "summary.json"
        path.write_text(json.dumps({"results": [{"gate_id": g, "status": "FAIL", "failures": f}
                                                for g, f in failures.items()]}), encoding="utf-8")
        return {"stage_gate_summary": str(path),
                "stage_gate_rows": [{"gate_id": g, "status": "FAIL", "first_failure": f[0]}
                                    for g, f in failures.items()]}

    def test_line_unproduced_evidence_is_released_on_the_order(self):
        with tempfile.TemporaryDirectory() as d:
            ctx, _sha = self.ctx(Path(d))
            qa = self.summary(Path(d), {
                "RELEASE-SIGNOFF-INTEGRITY": ["required_evidence_missing:watch_report:missing:/rt/E01.APPROVED.json",
                                              "required_evidence_missing:ci_report:missing:/x"],
                "AUDIENCE-SCORE": ["verdict REJECT_RECUT"]})
            with mock.patch.object(npl._rga, "_orders", return_value=[]):
                out = npl.s7_default_release_acceptance(ctx, qa, False)
        self.assertEqual(out["failing"], ["final:AUDIENCE-SCORE", "final:RELEASE-SIGNOFF-INTEGRITY"])
        self.assertTrue(out["blockers"][0].startswith("FINAL_RELEASE_DEFAULT_ACCEPTANCE_ORDER_REQUIRED:"))

    def test_other_missing_evidence_is_never_released(self):
        with tempfile.TemporaryDirectory() as d:
            ctx, _sha = self.ctx(Path(d))
            qa = self.summary(Path(d), {"FINAL-CUT-EVENT-LEDGER": ["required_evidence_missing:event_ledger:missing:/x"]})
            out = npl.s7_default_release_acceptance(ctx, qa, True)
        self.assertEqual(out, {"status": npl.BLOCKED, "blockers": ["FINAL_EVIDENCE_MISSING:FINAL-CUT-EVENT-LEDGER"]})

    def test_no_bgm_episode_releases_the_missing_stem_on_the_order(self):
        """Mac line L02 E02 2026-12-08: an explicit BGM opt-out has no S6 music task, so no bgm_stem can exist."""
        def run(profile: str) -> dict:
            with tempfile.TemporaryDirectory() as d:
                ctx, _sha = self.ctx(Path(d))
                project = Path(d) / "E01_agentcut_project.json"
                project.write_text(json.dumps({"metadata": {"audio_profile_binding": {
                    "resolved_audio_profile_id": profile}}}), encoding="utf-8")
                ctx.p.agentcut_project = project
                qa = self.summary(Path(d), {"BGM-SOURCE-PRIORITY-AUTHENTICITY": [
                    "required_evidence_missing:bgm_stem:missing:/x/E01_bgm_stem.wav"]})
                with mock.patch.object(npl._rga, "_orders", return_value=[]):
                    return npl.s7_default_release_acceptance(ctx, qa, False)
        out = run("NATIVE_MULTIMODAL_NO_EXTERNAL_BGM")
        self.assertEqual(out["failing"], ["final:BGM-SOURCE-PRIORITY-AUTHENTICITY"])
        self.assertEqual(run("NATIVE_MULTIMODAL_SELECTIVE_BGM"),
                         {"status": npl.BLOCKED, "blockers": ["FINAL_EVIDENCE_MISSING:BGM-SOURCE-PRIORITY-AUTHENTICITY"]})

    def test_no_gate_rows_is_an_evidence_problem(self):
        with tempfile.TemporaryDirectory() as d:
            ctx, _sha = self.ctx(Path(d))
            out = npl.s7_default_release_acceptance(ctx, {"blockers": ["X"]}, False)
        self.assertEqual(out, {"status": npl.BLOCKED, "blockers": ["X"]})


if __name__ == "__main__":
    unittest.main()


class CameraGateOrderNeededTest(unittest.TestCase):
    """S7_GATE_ORDERS_NEEDED (Mac lines L02 E04 / L03 E03, 2026-12-09): a camera-motion FAIL without an order names the
    exact §5 order (detectors = the gate's own failures, media camera_motion=<candidate>, bound sha); a metrics gap is
    an evidence problem and is marked not acceptable."""

    def run_gate(self, summary: dict, exit_code: int = 0) -> dict:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            cand = tmp / "E01_final_candidate_9x16.mp4"
            cand.write_bytes(b"cut")
            project = tmp / "project.json"
            project.write_text(json.dumps({"timeline": {"videoTracks": [{"clips": [
                {"source": str(tmp / "VU-001.mp4"), "metadata": {"source_id": "E01-VU-001"}}]}]}}))

            def run(argv, name=None, **_kw):
                out = Path(str(argv[argv.index("--out") + 1]))
                out.write_text(json.dumps({"summary": summary}))
                return {"name": name, "exit_code": exit_code}

            ctx = SimpleNamespace(episode="E01", run=run, max_parallel=1,
                                  p=SimpleNamespace(agentcut_project=project, assembly=tmp, preprod=tmp,
                                                    contract=tmp / "contract.json", final_candidate=cand),
                                  authority={"orders_path": str(tmp / "orders.json"), "line_owner_id": "owner"})
            res = SimpleNamespace(details={"commands": {}}, receipts=[])
            with mock.patch.object(npl._rga, "_orders", return_value=[]):
                step = npl.s7_camera_motion_gate(ctx, res)
            return {"step": step, "cand": str(cand), "sha": hashlib.sha256(b"cut").hexdigest()}

    def test_fail_names_the_order(self):
        out = self.run_gate({"locked_off_share": 0.5, "targets": {"locked_off_share_min": 0.55},
                             "unstable_reversal_ge_1_per_s": 0})
        need = out["step"]["order_needed"]
        self.assertEqual(need, {"gate_id": "FINAL-CUT-CAMERA-MOTION",
                                "detectors": ["CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT:0.5"],
                                "media": [f"camera_motion={out['cand']}",
                                          f"CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT={out['cand']}"],
                                "media_sha256": out["sha"],
                                "acceptable": True})

    def test_metrics_gap_is_not_acceptable(self):
        out = self.run_gate({}, exit_code=1)
        self.assertFalse(out["step"]["order_needed"]["acceptable"])


class AudienceOrderNeededTest(unittest.TestCase):
    def test_measured_detector_fails_name_the_order(self):
        gate = {"failures": ["loudness:FAIL:WINDOW_LUFS", "dialogue_coverage:FAIL"],
                "detectors": {"loudness": "FAIL", "dialogue_coverage": "FAIL", "hook": "PASS"}}
        failing = npl._rga.failing_detectors(gate)
        need = npl.s7_audience_order_needed(gate, failing, Path("/c.mp4"), "ab" * 32)
        self.assertEqual(need["detectors"], ["dialogue_coverage", "loudness"])
        self.assertEqual(need["media"], ["loudness=/c.mp4", "dialogue_coverage=/c.mp4"])
        self.assertTrue(need["acceptable"])

    def test_evidence_problems_are_not_acceptable(self):
        for gate in ({"failures": ["AUDIENCE_DETECTOR_REPORT_STALE_MEDIA_SHA"], "detectors": {}},
                     {"failures": ["loudness:FAIL", "hook:MISSING"], "detectors": {"loudness": "FAIL"}}):
            need = npl.s7_audience_order_needed(gate, npl._rga.failing_detectors(gate), Path("/c.mp4"), "ab" * 32)
            self.assertFalse(need["acceptable"], gate)
