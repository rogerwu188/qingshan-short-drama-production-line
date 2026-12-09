"""STILL_SET_PIECES_V1 (Mac line L02 E04, 2026-12-09): the location still shows every fixed set piece the episode's
script uses (asset_requirements key_fixed_elements); a reused still that lacks one is refreshed once per episode,
Img2Img from the old still, before any keyframe of the place exists."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT, Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import scene_location_still as sls  # noqa: E402
from test_location_still_first import FakeClient  # noqa: E402

LOC = "LOC-YIGUAN-WEST-WALL"
PIECES = ["西墙豁口", "墙根红木柱", "庭院石阶"]


def editorial() -> dict:
    spec = {"space": {"location": LOC}, "scene_state": {"time": "夜"}}
    return {"shots": [{"shot_id": "E04-S01-01", "scene_id": "E04-S01", "prompt_spec": spec},
                      {"shot_id": "E04-S01-02", "scene_id": "E04-S01", "prompt_spec": spec}]}


class SetPieces(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kf = self.root / "keyframes"
        self.kf.mkdir()
        req = self.root / "preproduction" / "E04" / "asset_requirements.json"
        req.parent.mkdir(parents=True)
        req.write_text(json.dumps({"assets": {"scenes": [
            {"label": "west wall", "specification": {"location_id": LOC, "key_fixed_elements": PIECES}},
            {"label": "other", "specification": {"location_id": "LOC-OTHER", "key_fixed_elements": ["井"]}}]}},
            ensure_ascii=False), encoding="utf-8")

    def _old_still(self, pieces=None):
        d = sls.stills_dir(self.root, "E03")
        d.mkdir(parents=True)
        still = d / "E03_LOC_STILL.png"
        still.write_bytes(b"old" * 300)
        row = {"status": sls.READY, "path": str(still), "sha256": sls.sha256_file(still)}
        if pieces is not None:
            row["set_pieces"] = pieces
        sls.atomic_json(sls.registry_path(self.root, "E03"), {"locations": {LOC: row}})
        return still

    def test_required_pieces_come_from_asset_requirements(self):
        self.assertEqual(sls.required_set_pieces(LOC, episode="E04", runtime_root=self.root), PIECES)
        self.assertEqual(sls.required_set_pieces("LOC-NONE", episode="E04", runtime_root=self.root), [])

    def test_placeholder_elements_are_no_set_pieces(self):
        # extend_global_space_map's stand-in for a place without authored pieces (Mac line L03 E04 2026-12-09)
        req = self.root / "preproduction" / "E05" / "asset_requirements.json"
        req.parent.mkdir(parents=True)
        req.write_text(json.dumps({"assets": {"scenes": [{"specification": {
            "location_id": "LOC-CLUB-CORRIDOR", "key_fixed_elements": ["LOC-CLUB-CORRIDOR｜固定参照物", "服务门"]}}]}},
            ensure_ascii=False), encoding="utf-8")
        self.assertEqual(sls.required_set_pieces("LOC-CLUB-CORRIDOR", episode="E05", runtime_root=self.root), ["服务门"])

    def test_first_still_prompt_names_every_piece(self):
        rows = sls.plan_first(editorial(), self.kf, episode="E04", runtime_root=self.root)
        self.assertEqual(rows[0]["set_pieces"], PIECES)
        text = sls.first_still_prompt(rows[0])
        for piece in PIECES:
            self.assertIn(piece, text)

    def test_reused_still_without_a_piece_is_refreshed_once(self):
        still = self._old_still(pieces=["庭院石阶"])
        self.assertEqual(sls.plan_first(editorial(), self.kf, episode="E04", runtime_root=self.root), [])
        rows = sls.refresh_rows(editorial(), self.kf, episode="E04", runtime_root=self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["missing_set_pieces"], ["西墙豁口", "墙根红木柱"])
        self.assertEqual(rows[0]["source_keyframe"], str(still))
        text = sls.refresh_prompt(rows[0])
        self.assertIn("same place", text)
        self.assertIn("墙根红木柱", text)
        registry: dict = {}
        out = sls.stills_dir(self.root, "E04")
        out.mkdir(parents=True)
        client = FakeClient()
        res = sls.generate_one(rows[0], registry, client=client, engine_root=self.root, out_dir=out, episode="E04",
                               prompt=text, sleep=lambda s: None,
                               save=lambda: sls.atomic_json(sls.registry_path(self.root, "E04"), registry))
        self.assertEqual(res["status"], sls.READY)
        self.assertEqual(client.prepared[0]["reference_paths"], [str(still)])  # Img2Img from the old room
        self.assertEqual(registry["locations"][LOC]["set_pieces"], PIECES)
        self.assertEqual(registry["locations"][LOC]["source"], sls.SOURCE_FEATURE_REFRESH)
        # the refreshed still is now the one in use, and nothing is planned again
        self.assertNotEqual(sls.registered_still(LOC, episode="E04", runtime_root=self.root), still)
        self.assertEqual(sls.refresh_rows(editorial(), self.kf, episode="E04", runtime_root=self.root), [])

    def test_a_failed_refresh_is_not_retried_and_the_old_still_stays(self):
        still = self._old_still(pieces=[])
        sls.atomic_json(sls.registry_path(self.root, "E04"), {"locations": {
            LOC: {"source": sls.SOURCE_FEATURE_REFRESH, "status": "FAILED"}}})
        self.assertEqual(sls.refresh_rows(editorial(), self.kf, episode="E04", runtime_root=self.root), [])
        self.assertEqual(sls.registered_still(LOC, episode="E04", runtime_root=self.root), still)

    def test_a_still_that_already_shows_every_piece_is_kept(self):
        self._old_still(pieces=PIECES)
        self.assertEqual(sls.refresh_rows(editorial(), self.kf, episode="E04", runtime_root=self.root), [])

    def test_an_old_still_with_unknown_pieces_is_refreshed(self):
        self._old_still(pieces=None)
        rows = sls.refresh_rows(editorial(), self.kf, episode="E04", runtime_root=self.root)
        self.assertEqual(rows[0]["missing_set_pieces"], PIECES)

    def test_no_refresh_once_keyframes_exist(self):
        self._old_still(pieces=[])
        (self.kf / "E04-S01-01-keyframe-v1.png").write_bytes(b"k" * 300)
        self.assertEqual(sls.refresh_rows(editorial(), self.kf, episode="E04", runtime_root=self.root), [])


if __name__ == "__main__":
    unittest.main()
