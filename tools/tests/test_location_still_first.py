"""LOCATION_STILL_FIRST + EXCHANGE_START_FRAMING (owner 2026-12-09, Mac line L03 E02, "trade a little cost for
readability").

* On a first S5 run the keyframes of one batch cannot see each other, so each re-invented the room.  The people-free
  still of a place with no plate and no keyframe is now made from text BEFORE the keyframe batch; every keyframe
  binds it as its scene slot.  The keyframe prompt bytes reviewed in the unpaid prompt-batch run (still not made yet)
  are the bytes the paid run submits (still bound): the scene slot is worded and tokened as the room in both.
* A crowded movement keyframe (L03 E02 S01-01 showed six people) frames the exchange pair (+ at most one) and puts
  the rest in the background.

Real fixture: ``fixtures/h3_movement_l03_e02/E02_EDITORIAL.json``.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402
from tools import image_model_adapter as ima  # noqa: E402
import scene_location_still as sls  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "h3_movement_l03_e02"


def editorial() -> dict:
    return json.loads((FIX / "E02_EDITORIAL.json").read_text(encoding="utf-8"))


class FakeClient:
    MODEL = "gpt-image-2"
    hops = types.SimpleNamespace(HopsapiNotCharged=type("HopsapiNotCharged", (Exception,), {}))

    def __init__(self):
        self.prepared: list[dict] = []

    def prepare_request(self, **kw):
        self.prepared.append(kw)
        return {"payload": {"task": "txt2img" if not kw["reference_paths"] else "img2img", "model": self.MODEL},
                "resolution": "1152x2048"}

    def intent_fields(self, prepared):
        return {"provider": "hopsapi"}

    def create_image_task(self, payload):
        return {"task_id": "tsk_first"}

    def query_task(self, task_id):
        return {"remote_status": "completed", "urls": ["https://x/room.png"], "cost": 1.7}

    def record_settlement(self, tx, task_id, status, now):
        row = json.loads(Path(tx).read_text())
        row["provider_cost_credits"] = status["cost"]
        Path(tx).write_text(json.dumps(row))

    def download_image(self, url, dest):
        Path(dest).write_bytes(b"room" * 400)
        return {"path": str(dest)}

    def normalise_portrait_9_16(self, path, **_kw):
        return {"status": "UNCHANGED"}


class StillBeforeKeyframes(unittest.TestCase):
    def test_plan_first_rows_only_for_places_without_keyframe_or_still(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, kf = Path(tmp), Path(tmp) / "keyframes"
            kf.mkdir()
            rows = sls.plan_first(editorial(), kf, episode="E02", runtime_root=root)
            self.assertEqual([r["location_id"] for r in rows], ["LOC-CLUB-CONFERENCE"])
            row = rows[0]
            self.assertEqual((row["source"], row["source_keyframe"]), (sls.SOURCE_TEXT, ""))
            self.assertIn("place_zh", row)  # the scene's own words: light, palette, first-frame state (when written)
            self.assertIn("光线：冷白", sls._place_zh([{"scene_state": {"lighting": "冷白", "time": "night"}}]))
            prompt = sls.first_still_prompt(row)
            self.assertIn("No people", prompt)
            self.assertIn("not a map, floor plan, diagram", prompt)
            self.assertIn("Photographic live-action", prompt)
            self.assertIn("2D", sls.first_still_prompt(row, anime=True))
            # a place that already has a keyframe goes the image-to-image path (plan), not this one
            (kf / "E02-S01-01-keyframe-v1.png").write_bytes(b"k" * 100)
            self.assertEqual(sls.plan_first(editorial(), kf, episode="E02", runtime_root=root), [])

    def test_text_still_is_txt2img_durable_and_registered_for_the_series(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keyframes").mkdir()
            row = sls.plan_first(editorial(), root / "keyframes", episode="E02", runtime_root=root)[0]
            registry: dict = {}
            out = sls.stills_dir(root, "E02")
            out.mkdir(parents=True)
            client = FakeClient()
            result = sls.generate_one(row, registry, client=client, engine_root=root, out_dir=out, episode="E02",
                                      sleep=lambda s: None, prompt=sls.first_still_prompt(row))
            self.assertEqual(result["status"], "READY")
            self.assertEqual(client.prepared[0]["reference_paths"], [])  # Txt2Img: no keyframe exists yet
            entry = registry["locations"]["LOC-CLUB-CONFERENCE"]
            self.assertEqual((entry["status"], entry["source"]), ("READY", sls.SOURCE_TEXT))
            tx = json.loads(Path(entry["attempts"][0]["transaction"]).read_text())
            self.assertEqual(tx["reference_image_sha256s"], [])
            sls.atomic_json(sls.registry_path(root, "E02"), registry)
            # the next episode of the series reuses it (one still per place per series)
            self.assertIsNotNone(sls.registered_still("LOC-CLUB-CONFERENCE", episode="E03", runtime_root=root))
            self.assertEqual(sls.plan_first(editorial(), root / "keyframes", episode="E03", runtime_root=root), [])


class ReviewedBytesAreSubmittedBytes(unittest.TestCase):
    """The unpaid run (topology bound, still pending) and the paid run (still bound) give the same prompt bytes."""

    def bindings(self, scene: dict) -> list[dict]:
        face = {"role": "character", "entity_id": "CHAR-A", "entity_name": "A", "path": "/a.png", "sha256": "a" * 64}
        layout = {"role": "subspace_layout", "entity_id": "SUB-1", "path": "/sub.png", "sha256": "b" * 64}
        return [layout, face, scene]

    def compile(self, scene: dict) -> str:
        rows = self.bindings(scene)
        lines = bkm.reference_use_lines(rows, {"entity_presence": {}})
        _, _, prompt = ima.compile_labeled_flat_identity_transport("E03-S01-01-KEYFRAME-V1", rows,
                                                                   "\n".join(lines))
        return prompt

    def test_pending_topology_and_still_compile_to_the_same_prompt(self):
        shot = {"shot_id": "E03-S01-01"}
        with tempfile.TemporaryDirectory() as tmp:
            inputs = types.SimpleNamespace(dir=Path(tmp))
            topology = {"role": "scene", "entity_id": "LOC-X", "path": "/gsm.png", "sha256": "c" * 64,
                        "kind": "SCENE_ESTABLISHING_PLATE"}
            with mock.patch.dict(os.environ, {"NALU_LOCATION_STILL_FIRST": "1"}):
                pending = bkm.mark_room_still_pending(inputs, shot, dict(topology), "LOC-X")
            still = {"role": "scene", "entity_id": "LOC-X", "path": "/still.png", "sha256": "d" * 64,
                     "kind": bkm.ROOM_STILL_KIND, "authority_token_sha256": bkm.room_still_token("LOC-X")}
            self.assertEqual(self.compile(pending), self.compile(still))
            self.assertIn("同一房间的无人空景", self.compile(still))
            self.assertTrue(bkm.scene_is_room_picture([pending]))
            # without the switch (or with a keyframe on disk) nothing changes: today's bytes
            with mock.patch.dict(os.environ, {"NALU_LOCATION_STILL_FIRST": "0"}):
                plain = bkm.mark_room_still_pending(inputs, shot, dict(topology), "LOC-X")
            self.assertEqual(plain, topology)
            self.assertNotEqual(self.compile(plain), self.compile(still))
            (Path(tmp) / "keyframes").mkdir()
            (Path(tmp) / "keyframes" / "E03-S01-01-keyframe-v1.png").write_bytes(b"k")
            with mock.patch.dict(os.environ, {"NALU_LOCATION_STILL_FIRST": "1"}):
                self.assertEqual(bkm.mark_room_still_pending(inputs, shot, dict(topology), "LOC-X"), topology)

    def test_token_of_other_bindings_is_unchanged(self):
        rows = self.bindings({"role": "scene", "entity_id": "LOC-X", "path": "/gsm.png", "sha256": "c" * 64})
        _, transport, _ = ima.compile_labeled_flat_identity_transport("K", rows, "x")
        moved = [dict(r, sha256="e" * 64) if r["role"] == "scene" else r for r in rows]
        _, other, _ = ima.compile_labeled_flat_identity_transport("K", moved, "x")
        # a binding without a token identity still seeds its file sha (every existing prompt keeps its bytes)
        self.assertNotEqual(transport["authority_prompt_token"], other["authority_prompt_token"])


class UnpaidRunResolvesTheFleetKey(unittest.TestCase):
    """PROMPT_BATCH_STILL_STALE (Mac lines L03 E03 / L02 E04, 2026-12-09): the unpaid prompt-batch run had no
    HOPSAPI_API_KEY in its shell and its fleet-key fallback could not import fleet_sync, so it resolved giggle, worded
    the scene slot as the topology plate, and the paid run's still staled the whole reviewed batch (one Codex round)."""

    def test_fleet_key_is_loaded_from_the_engine_env_without_the_scripts_dir_on_the_path(self):
        import nalu_pipeline as npl  # noqa: PLC0415
        scripts = str(_ROOT / "skills" / "nalu-claude-code" / "scripts")
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp) / "engine"
            engine.mkdir()
            (engine / ".env").write_text("HOPSAPI_API_KEY=sk-test-fleet\n", encoding="utf-8")
            (engine / "skills" / "nalu-claude-code").mkdir(parents=True)
            (engine / "skills" / "nalu-claude-code" / "scripts").symlink_to(scripts)
            saved_path, saved_mod = list(sys.path), sys.modules.pop("fleet_sync", None)
            sys.path[:] = [x for x in sys.path if x != scripts]
            try:
                env = {k: v for k, v in os.environ.items() if k != "HOPSAPI_API_KEY"}
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(npl, "ENGINE", engine), mock.patch.object(npl, "RUNTIME", Path(tmp) / "rt"):
                    npl._load_fleet_hopsapi_key()
                    self.assertEqual(os.environ.get("HOPSAPI_API_KEY"), "sk-test-fleet")
                    # the unpaid run now resolves the provider the paid run will use
                    with mock.patch.object(npl, "CONFIG_PATH", Path(tmp) / "no_qingshan.json"):
                        self.assertEqual(npl.image_provider_info()["provider"], "hopsapi")
            finally:
                sys.path[:] = saved_path
                sys.modules.pop("fleet_sync", None)
                if saved_mod is not None:
                    sys.modules["fleet_sync"] = saved_mod

    def test_an_existing_key_is_kept(self):
        import nalu_pipeline as npl  # noqa: PLC0415
        with mock.patch.dict(os.environ, {"HOPSAPI_API_KEY": "sk-already"}):
            npl._load_fleet_hopsapi_key()
            self.assertEqual(os.environ["HOPSAPI_API_KEY"], "sk-already")


class CrowdedExchangeKeyframe(unittest.TestCase):
    def test_six_people_keyframe_frames_the_pair(self):
        ed = editorial()
        shot = copy.deepcopy(ed["shots"][0])  # E02-S01-01: Crusher throws the gun to Gunnar, six people in the room
        spec = shot["prompt_spec"]
        inputs = types.SimpleNamespace(seedance=ed)
        blocking = [{"character_id": r["character_id"], "character": r.get("character")} for r in spec["cast"]]
        self.assertEqual(len(blocking), 6)
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            line = bkm.keyframe_exchange_framing_line(inputs, shot, spec, blocking)
        self.assertTrue(line.startswith("构图（交手起始帧）：Crusher与Gunnar是画面主体"), line)
        self.assertIn("其余在场的人（", line)
        self.assertIn("在后景或画面边缘", line)
        for word in bkm.FORBIDDEN_EXTEND_WORDS:
            self.assertNotIn(word, line)
        # two people: nothing to add
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            self.assertEqual(bkm.keyframe_exchange_framing_line(inputs, shot, spec, blocking[:2]), "")


if __name__ == "__main__":
    unittest.main()
