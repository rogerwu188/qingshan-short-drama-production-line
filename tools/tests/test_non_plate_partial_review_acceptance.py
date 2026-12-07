"""E06 焚骨宴 S3 (device …0301, 2026-12-07): the non-plate wardrobe lock read only the LATEST identity review.

The re-review after a plate redo covered 3 of 6 subjects, so wardrobe rows of the others went MISSING although an
earlier submitted review had PASS for them.  The same lock ignored the plate-bound line-owner acceptance (seq214)
under which identity_qa_lock had admitted the owner's honest REJECT, and the overlay language ``zh`` failed the
zh-CN voice / accent checks."""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))


def _lock():
    return importlib.import_module("library_lock_non_plate")


def wardrobe_row(owner: str) -> dict:
    return {"asset_id": f"WARDROBE-{owner}", "status": "PENDING",
            "specification": {"owner_character_id": owner, "description": "d"}}


class PartialReviewAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.reviews = root / "reviews"
        self.reviews.mkdir()
        self.plates = {}
        for cid in ("CHAR-A", "CHAR-B"):
            plate = root / f"{cid}.png"
            plate.write_bytes(cid.encode())
            self.plates[cid] = {"role": "FULL_BODY_STANDING", "media_type": "image/png", "path": str(plate),
                                "sha256": hashlib.sha256(cid.encode()).hexdigest()}

    def tearDown(self):
        self.tmp.cleanup()

    def write_review(self, stamp: str, items: list[dict]) -> None:
        (self.reviews / f"E06-identity-{stamp}_submitted.json").write_text(
            json.dumps({"kind": "identity", "reviewer": "vlm", "items": items}), encoding="utf-8")

    def item(self, cid: str, wardrobe: str, forbidden: str = "PASS") -> dict:
        return {"item_id": cid, "verdict": "PASS" if wardrobe == "PASS" else "REJECT",
                "answers": {"wardrobe_matches_bible": wardrobe, "no_forbidden_influence_visible": forbidden},
                "request_item": {"media": [{"sha256": self.plates[cid]["sha256"]}]}}

    def ctx(self, acceptance_for: str | None = None):
        lib = _lock()
        chars = {}
        for cid, plate in self.plates.items():
            qa = {"status": "PASS"}
            if cid == acceptance_for:
                qa["line_owner_acceptance"] = {"order_seq": 214, "media_sha256": plate["sha256"]}
            chars[cid] = {"status": "LOCKED", "qa": qa, "artifacts": [plate]}
        ctx = SimpleNamespace(library={"assets": {"characters": chars}}, runtime_library=None,
                              reviews_dir=self.reviews, episode="E06", rights_basis="LINE_OWNER")
        ctx.identity_reviews = lib.Ctx._identity_reviews(ctx)
        ctx.identity_review = ctx.identity_reviews[0] if ctx.identity_reviews else None
        ctx.review_item_with_source = lambda aid, sha=None: lib.Ctx.review_item_with_source(ctx, aid, sha)
        return ctx

    def test_partial_latest_review_falls_back_to_earlier_submitted_evidence(self):
        self.write_review("20261207T012540Z", [self.item("CHAR-A", "PASS"), self.item("CHAR-B", "FAIL")])
        self.write_review("20261207T013621Z", [self.item("CHAR-B", "PASS")])
        ctx = self.ctx()
        row_a = _lock().lock_wardrobe(ctx, wardrobe_row("CHAR-A"))
        self.assertEqual(row_a["status"], "LOCKED")
        self.assertIn("012540", row_a["provenance"][0]["path"])
        row_b = _lock().lock_wardrobe(ctx, wardrobe_row("CHAR-B"))
        self.assertEqual(row_b["status"], "LOCKED")
        self.assertIn("013621", row_b["provenance"][0]["path"])

    def test_plate_bound_acceptance_carries_to_wardrobe_with_answer_kept(self):
        self.write_review("20261207T013621Z", [self.item("CHAR-A", "FAIL", "FAIL"), self.item("CHAR-B", "FAIL")])
        ctx = self.ctx(acceptance_for="CHAR-A")
        row = _lock().lock_wardrobe(ctx, wardrobe_row("CHAR-A"))
        self.assertEqual(row["status"], "LOCKED")
        checks = {c["id"]: c for c in row["qa"]["checks"]}
        self.assertEqual(checks["identity_review_wardrobe_matches_bible"]["review_answer"], "FAIL")
        self.assertEqual(checks["identity_review_wardrobe_matches_bible"]["line_owner_acceptance_seq"], 214)
        # no acceptance on CHAR-B: its honest REJECT still fails the lock
        self.assertEqual(_lock().lock_wardrobe(ctx, wardrobe_row("CHAR-B"))["status"], "QA_FAILED_NOT_LOCKED")

    def test_acceptance_bound_to_another_plate_is_ignored(self):
        self.write_review("20261207T013621Z", [self.item("CHAR-A", "FAIL")])
        ctx = self.ctx(acceptance_for="CHAR-A")
        ctx.library["assets"]["characters"]["CHAR-A"]["qa"]["line_owner_acceptance"]["media_sha256"] = "f" * 64
        self.assertEqual(_lock().lock_wardrobe(ctx, wardrobe_row("CHAR-A"))["status"], "QA_FAILED_NOT_LOCKED")

    def test_zh_overlay_language_is_zh_cn(self):
        lib = _lock()
        for value in ("zh", "zh-CN", "zh_CN", "zh-Hans"):
            self.assertEqual(lib.normalize_locale(value), "zh-CN", value)
            self.assertEqual(lib.accent_locale({"language": value}), "zh-CN", value)
        self.assertEqual(lib.accent_locale({"language": "zh", "locale": "zh-CN"}), "zh-CN")
        self.assertIsNone(lib.accent_locale({"language": "en", "locale": "zh-CN"}))
        self.assertEqual(lib.normalize_locale("en-US"), "en-US")


if __name__ == "__main__":
    unittest.main()
