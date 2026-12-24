"""S5 waits that overlap (ROAN job_da7519b5, 2026-12-23):

PARALLEL_ANGLE_PLATES_V1 -- 6 angle plates one after another took 941 s; they are independent edits of their masters.
PARALLEL_PHYSICS_V1 -- the storyboard review's 8 one-frame physics calls ran one after another (14 of 20 min with the
board call); the re-check and the physics pass on the repaired frames ran one after the other too.

Same requests, same transactions, same answers; only the waiting overlaps.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import scene_location_still as sls  # noqa: E402
import storyboard_review as sbr  # noqa: E402


def png(path: Path, rgb) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (90, 160), rgb).save(path)


class AnglePlatesSideBySide(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dir = sls.stills_dir(self.root, "E01")
        self.dir.mkdir(parents=True)
        self.registry = {"locations": {}}
        for loc in ("LOC-LOBBY", "LOC-CORRIDOR", "LOC-BOOTH-DOOR"):
            master = self.dir / f"{loc}.png"
            master.write_bytes(loc.encode())
            self.registry["locations"][loc] = {"status": sls.READY, "path": str(master),
                                               "sha256": sls.sha256_file(master), "scene_ids": [loc[-4:]]}
        sls.atomic_json(sls.registry_path(self.root, "E01"), self.registry)
        self.rows = sls.angles_plan("E01", self.root, environ={})
        self.assertEqual(len(self.rows), 6)

    def tearDown(self):
        self.tmp.cleanup()

    def run_angles(self, workers, delay=0.3):
        live, peak, guard = [0], [0], []
        lock = threading.Lock()

        def fake_generate(row, reg, **kw):   # submit + poll of one plate, as generate_one does it
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            guard.append(os.environ.get("QINGSHAN_DURABLE_SUBMITTER_CONTEXT") if workers > 1 else "1")
            entry = reg.setdefault("locations", {}).setdefault(row["location_id"], {"attempts": []})
            entry["attempts"].append({"attempt": 1, "transaction": f"/tx/{kw['task_key']}.json"})
            kw["save"]()
            time.sleep(delay)
            Path(kw["out_path"]).write_bytes(kw["task_key"].encode())
            entry.update(status=sls.READY, path=str(kw["out_path"]))
            kw["save"]()
            with lock:
                live[0] -= 1
            return {"status": sls.READY, "task_id": "t-" + kw["task_key"], "cost_credits": 2.22}

        verdict = lambda m, p: {"status": "FAIL" if "BOOTH" in p.name and "CLOSE" in p.name else "PASS"}
        saves = []
        t0 = time.monotonic()
        with mock.patch.object(sls, "generate_one", fake_generate):
            out = sls.generate_angles(
                self.rows, self.registry, client=None, engine_root=self.root, out_dir=self.dir, episode="E01",
                save=lambda: saves.append(json.dumps(self.registry, sort_keys=True)), check=verdict, anime=False,
                workers=workers, sleep=lambda s: None)
        return out, time.monotonic() - t0, peak[0], guard

    def test_same_plates_in_the_same_order_in_a_fraction_of_the_time(self):
        rel = lambda obj, root: json.loads(json.dumps(obj).replace(str(root), "<root>"))
        serial, serial_s, serial_peak, _ = self.run_angles(1)
        serial, reg_serial = rel(serial, self.root), rel(self.registry, self.root)
        self.tearDown()
        self.setUp()
        parallel, parallel_s, peak, guard = self.run_angles(6)
        parallel = rel(parallel, self.root)
        self.registry = rel(self.registry, self.root)
        self.assertEqual(serial, parallel)
        self.assertEqual(reg_serial["angle_jobs"].keys(), self.registry["angle_jobs"].keys())
        self.assertEqual({k: v["angles"] for k, v in reg_serial["locations"].items()},
                         {k: v["angles"] for k, v in self.registry["locations"].items()})
        self.assertEqual((serial_peak, peak), (1, 6))
        self.assertLess(parallel_s, serial_s / 3)
        self.assertEqual(set(guard), {"1"})   # the POST guard holds for every job while the pool runs
        self.assertIsNone(os.environ.get("QINGSHAN_DURABLE_SUBMITTER_CONTEXT"))
        self.assertEqual([r["status"] for r in parallel].count("REJECTED"), 1)

    def test_workers_are_capped_at_the_keyframe_batch_concurrency(self):
        self.assertEqual(sls.angle_workers({}), 6)
        self.assertEqual(sls.angle_workers({sls.ANGLE_WORKERS_ENV: "20"}), 6)
        self.assertEqual(sls.angle_workers({sls.ANGLE_WORKERS_ENV: "1"}), 1)


class PhysicsSideBySide(unittest.TestCase):
    def test_parallel_pass_finds_what_the_serial_pass_finds(self):
        with tempfile.TemporaryDirectory() as tmp:
            shots = []
            for i in range(8):
                p = Path(tmp) / f"k{i}.png"
                png(p, (10 * i, 50, 50))
                shots.append({"shot_id": f"E01-S01-0{i}", "keyframe": str(p)})
            bad = {sbr.jpeg_bytes(Path(shots[i]["keyframe"]), side=sbr.PHYSICS_IMAGE_SIDE) for i in (2, 5)}
            calls, live, peak = [], [0], [0]
            lock = threading.Lock()

            def call(parts):
                import base64
                data = base64.b64decode(parts[1]["inline_data"]["data"]) if "inline_data" in parts[1] else \
                    base64.b64decode(parts[1]["inlineData"]["data"])
                with lock:
                    calls.append(data)
                    live[0] += 1
                    peak[0] = max(peak[0], live[0])
                time.sleep(0.2)
                with lock:
                    live[0] -= 1
                answer = ({"hands": [{"owner": "Elle", "path": "from behind her back", "natural": False}],
                           "impossible": True, "problem": "arm from behind her back"} if data in bad
                          else {"hands": [], "props": [], "impossible": False})
                return {"status": "OK", "text": json.dumps(answer), "credits": 0.25}

            t0 = time.monotonic()
            serial = sbr.physics_findings(shots, call, {})
            serial_s = time.monotonic() - t0
            t0 = time.monotonic()
            parallel = sbr.physics_findings(shots, call, {}, workers=4, sleep=lambda s: None)
            parallel_s = time.monotonic() - t0
        self.assertEqual(serial, parallel)
        self.assertEqual(sorted(parallel[0]), ["E01-S01-02", "E01-S01-05"])
        self.assertEqual(parallel[1], 2.0)
        self.assertEqual(len(calls), 16)            # 8 + 8: no frame asked twice, none skipped
        self.assertEqual(peak[0], 4)
        self.assertLess(parallel_s, serial_s / 2.5)

    def test_workers_default_and_cap(self):
        self.assertEqual(sbr.physics_workers({}), 4)
        self.assertEqual(sbr.physics_workers({sbr.PHYSICS_WORKERS_ENV: "9"}), 6)
        self.assertEqual(sbr.physics_workers({sbr.PHYSICS_WORKERS_ENV: "1"}), 1)


if __name__ == "__main__":
    unittest.main()
