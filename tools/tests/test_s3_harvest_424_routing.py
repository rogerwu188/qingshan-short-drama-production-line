"""Fleet 0301 E02 S3 (2026-12-04): a failed S3 harvest whose only failures are uncharged upstream 424s must reach
the heartbeat's outage cooldown (HOPSAPI_IMAGE_PROVIDER_OUTAGE only), not IDENTITY_HARVEST_FAILED, which wakes the
producer to judge a provider-side failure."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, REPO / "tools", REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline  # noqa: E402
import paid_run_status  # noqa: E402

R424 = {"remote_status": "failed", "failure_class": "HOPSAPI_PROVIDER_ERROR_424"}


class HarvestRouteTest(unittest.TestCase):
    def test_single_task_all_424_is_outage(self):
        route = nalu_pipeline.harvest_424_route({"results": [{"task_key": "CHAR-A", **R424}]})
        self.assertEqual(route, {"route": "OUTAGE", "rejected": ["CHAR-A"]})

    def test_424_with_completed_task_is_rejection(self):
        route = nalu_pipeline.harvest_424_route({"results": [
            {"task_key": "CHAR-A", **R424}, {"task_key": "CHAR-B", "remote_status": "completed"}]})
        self.assertEqual(route["route"], "REJECTED")
        self.assertEqual(route["rejected"], ["CHAR-A"])

    def test_424_mixed_with_other_failure_is_other(self):
        route = nalu_pipeline.harvest_424_route({"results": [
            {"task_key": "CHAR-A", **R424}, {"task_key": "CHAR-B", "remote_status": "failed"}]})
        self.assertEqual(route["route"], "OTHER")

    def test_no_424_is_other(self):
        self.assertEqual(nalu_pipeline.harvest_424_route({"results": [{"remote_status": "failed"}]})["route"],
                         "OTHER")
        self.assertEqual(nalu_pipeline.harvest_424_route({})["route"], "OTHER")

    def test_outage_blocker_alone_routes_to_cooldown_wait(self):
        state = {"stages": {"S3": {"status": "BLOCKED", "blockers": ["HOPSAPI_IMAGE_PROVIDER_OUTAGE"]}}}
        out = paid_run_status.classify(state, "S3", "S3")
        self.assertEqual(out["verdict"], paid_run_status.WAIT)
        state["stages"]["S3"]["blockers"].append("IDENTITY_HARVEST_FAILED")
        self.assertEqual(paid_run_status.classify(state, "S3", "S3")["verdict"], paid_run_status.ACT)

    def test_s3_branch_uses_the_route(self):
        src = (TOOLS / "nalu_pipeline.py").read_text(encoding="utf-8")
        self.assertIn("harvest_424_route(read_json(ctx.p.identity_harvest_status", src)


if __name__ == "__main__":
    unittest.main()
