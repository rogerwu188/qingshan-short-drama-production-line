"""INCREMENTAL_UNIT_REVIEW_V1 (Mac line L01 E01, 2026-12-08): one redone unit invalidated the whole video_q2 /
post_gen_plot review, so every S6 pass re-reviewed all 33 units."""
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
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402


def _review(path: Path, kind: str, items: dict[str, Path]) -> None:
    path.write_text(json.dumps({
        "kind": kind, "reviewer": npl.REVIEWER_ID, "validation": {"status": "PASS"},
        "items": [{"item_id": uid, "verdict": "PASS",
                   "request_item": {"media": [{"path": str(m), "sha256": hashlib.sha256(m.read_bytes()).hexdigest()}]}}
                  for uid, m in items.items()]}))


class IncrementalUnitReview(unittest.TestCase):
    def test_only_the_redone_unit_is_asked_again_and_answers_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            reviews = tmp / "reviews"
            (reviews / "E01").mkdir(parents=True)
            media = {u: tmp / f"{u}.mp4" for u in ("E01-VU-001", "E01-VU-002", "E01-VU-003")}
            for u, m in media.items():
                m.write_bytes(u.encode())
            _review(reviews / "E01" / "E01-video_q2-20261208T100000Z_submitted.json", "video_q2", media)
            media["E01-VU-002"].write_bytes(b"redone")  # one unit redone
            ctx = SimpleNamespace(episode="E01")
            units = {u: "S" for u in media}
            with mock.patch.object(npl, "REVIEWS_ROOT", reviews), \
                    mock.patch.object(npl, "_unit_first_shots", lambda _c: units):
                path, _payload, missing = npl.unit_review(ctx, "video_q2")
                self.assertIsNone(path)
                self.assertEqual(missing, ["E01-VU-002"])
                _review(reviews / "E01" / "E01-video_q2-20261208T110000Z_submitted.json", "video_q2",
                        {"E01-VU-002": media["E01-VU-002"]})
                path, payload, missing = npl.unit_review(ctx, "video_q2")
                self.assertEqual(missing, [])
                self.assertEqual(sorted(i["item_id"] for i in payload["items"]), sorted(media))
                self.assertIn("merged", path.name)


if __name__ == "__main__":
    unittest.main()
