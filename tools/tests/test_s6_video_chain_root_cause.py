#!/usr/bin/env python3
"""VIDEO_CHAIN_ROOT_CAUSE_V1 (焚骨宴 E10, 2026-12-12): when the S6 video chain is not ready, the stage blockers carry the
first failing inner stage's own blocking_check and any H3 English-contract request, so the heartbeat's mechanical
llm_translate answer (codex_production.H3_EN_RE) fires instead of the producer guessing.  No network; no provider."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for sub in (("lines", "nalu", "runtime", "tools"), ("skills", "nalu-claude-code", "scripts")):
    d = str(REPO.joinpath(*sub))
    if d not in sys.path:
        sys.path.insert(0, d)

import nalu_pipeline as P  # noqa: E402

REQ = "/w/E10/preproduction/E10_H3_ENGLISH_CONTRACTS.REQUEST.json"


def report(*rows):
    return {"stages": [{"stage": "4.2_compile_video_unit_plan", "status": "PASS"}, *rows]}


class VideoChainRootCause(unittest.TestCase):
    def test_e10_shape_surfaces_the_44_english_request(self):
        rep = report(
            {"stage": "4.3_video_unit_anchor_plan", "status": "PASS"},
            {"stage": "4.4_compile_grouped_seedance_manifest", "status": "BLOCKED",
             "blocking_check": f"H3_ENGLISH_CONTRACT_REQUIRED:2_units:{REQ}"},
            {"stage": "5_video_preflight", "status": "BLOCKED",
             "blocking_check": "ValueError: Authoritative BacklotOS production gate failed: CURRENT_PROMPT_SHA_MISMATCH"},
            {"stage": "5b_submit_giggle_video_manifest_v2_precheck_only", "status": "BLOCKED",
             "blocking_check": "ValueError: same"})
        got = P.video_chain_blockers(rep)
        self.assertEqual(got[:3], ["VIDEO_CHAIN_NOT_READY:4.4_compile_grouped_seedance_manifest=BLOCKED",
                                   "VIDEO_CHAIN_NOT_READY:5_video_preflight=BLOCKED",
                                   "VIDEO_CHAIN_NOT_READY:5b_submit_giggle_video_manifest_v2_precheck_only=BLOCKED"])
        self.assertIn(f"H3_ENGLISH_CONTRACT_REQUIRED:2_units:{REQ}", got)
        self.assertNotIn("ValueError: same", got)   # only the root and English requests, not every cascade
        import codex_production as cp
        self.assertEqual([m.group(1) for m in map(cp.H3_EN_RE.search, got) if m], [REQ])

    def test_45_check_still_surfaced_once(self):
        check = f"H3_ENGLISH_CONTRACT_REQUIRED:1_units:{REQ}"
        rep = report({"stage": "4.5_h3_final_prompts_from_finalized_tasks", "status": "BLOCKED", "blocking_check": check},
                     {"stage": "5_video_preflight", "status": "BLOCKED", "blocking_check": "x"})
        got = P.video_chain_blockers(rep)
        self.assertEqual(got.count(check), 1)
        self.assertNotIn("x", got)

    def test_root_without_check_and_all_pass(self):
        self.assertEqual(P.video_chain_blockers(report({"stage": "5_video_preflight", "status": "BLOCKED"})),
                         ["VIDEO_CHAIN_NOT_READY:5_video_preflight=BLOCKED"])
        self.assertEqual(P.video_chain_blockers(report({"stage": "5_video_preflight", "status": "PASS"})), [])
        self.assertEqual(P.video_chain_blockers({}), [])


if __name__ == "__main__":
    unittest.main()
