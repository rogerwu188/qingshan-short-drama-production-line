"""IDENTITY_REFRESH_V1 (焚骨宴 oily-face root cause, owner 2026-12-11): an owner-ordered refresh of a LOCKED identity
image -- Img2Img from the current locked image with the current skin wording, an InsightFace similarity measurement
against the old image and past appearances, and an adopt step that swaps path + sha everywhere the lock binds them
(artifacts, lock.canonical_view_*, reference_sheets, registry) so the next episode reuses it through the normal lock.
Offline, fakes only."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(TOOLS), str(ROOT / "tools"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import identity_refresh as ir  # noqa: E402
import render_style as rs  # noqa: E402


def _png(path: Path, payload: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + payload)
    return path


class FakeBackend:
    """embed_all keyed by file content: b'A' faces ~ person A, b'B' ~ person B."""

    VECTORS = {b"A": [1.0, 0.0, 0.0], b"A2": [0.95, 0.31, 0.0], b"B": [0.0, 1.0, 0.0]}

    def embed_all(self, path: Path):
        data = Path(path).read_bytes()[8:]
        return [self.VECTORS[data]] if data in self.VECTORS else []


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        plates = self.tmp / "workflow/nalu/E05/identity/plates"
        self.head = _png(plates / "E05_CHAR-X__FRONT_NEUTRAL_HEADSHOT_tsk_a.png", b"A")
        self.base = _png(plates / "E05_CHAR-X_tsk_b.png", b"A")
        self.sheet = _png(plates / "E05_CHAR-X__MULTIVIEW_REFERENCE_SHEET_tsk_c.png", b"A")
        sha = ir.sha256_file
        self.row = {
            "status": "LOCKED", "qa": {"status": "PASS"}, "history": [],
            "artifacts": [{"role": "FULL_BODY_STANDING", "path": str(self.base), "sha256": sha(self.base)},
                          {"role": "FRONT_NEUTRAL_HEADSHOT", "path": str(self.head), "sha256": sha(self.head)}],
            "lock": {"identity_lock": {"canonical_view_paths": [str(self.head), str(self.base)],
                                       "canonical_view_sha256": {str(self.head): sha(self.head),
                                                                 str(self.base): sha(self.base)}}},
            "reference_sheets": {"DEFAULT": {"path": str(self.sheet), "sha256": sha(self.sheet), "status": "PASS"}},
        }
        self.library = self.tmp / "runtime/asset_library.json"
        self.library.parent.mkdir(parents=True)
        self.library.write_text(json.dumps({"assets": {"characters": {"CHAR-X": self.row}}}), encoding="utf-8")
        self.registry = self.tmp / "runtime/nalu_character_asset_registry.json"
        self.registry.write_text(json.dumps({"characters": {"R-X": {
            "generation_reference_image": str(self.head), "sha256": sha(self.head)}}}), encoding="utf-8")
        rff = self.tmp / "workflow/nalu/E06/preproduction/real_final_frames"
        _png(rff / "E06-VU-001.png", b"A")
        _png(rff / "E06-VU-001.raw.png", b"A")  # never an appearance
        _png(rff / "E06-VU-002.png", b"B")
        _png(self.tmp / "workflow/nalu/E06/preproduction/keyframes/E06-S01-01.png", b"A2")
        self.index = ir.FaceIndex(FakeBackend())


class Prompt(Fixture):
    def test_refresh_prompt_keeps_the_person_and_carries_the_matte_wording(self):
        text = ir.refresh_prompt(self.row, "FRONT_NEUTRAL_HEADSHOT")
        self.assertIn("同一个人", text)
        self.assertIn(rs.LIVE_SKIN_FINISH_ZH, text)
        self.assertIn(rs.LIVE_SKIN_POSITIVE_FULL_ZH, text)
        self.assertIn("镜面高光", text)
        self.assertNotIn("高光只在", text)
        sheet = ir.refresh_prompt(self.row, ir.SHEET_VIEW)
        self.assertIn("四个视图", sheet)
        with self.assertRaises(SystemExit):
            ir.refresh_prompt({"specification": {"render_style": "anime"}}, "FRONT_NEUTRAL_HEADSHOT")

    def test_current_image_needs_a_locked_row_and_a_matching_sha(self):
        lib = json.loads(self.library.read_text())
        self.assertEqual(ir.current_image(self.row, ir.SHEET_VIEW)["kind"], "reference_sheet")
        self.assertEqual(ir.current_image(self.row, "FRONT_NEUTRAL_HEADSHOT")["path"], str(self.head))
        lib["assets"]["characters"]["CHAR-X"]["status"] = "NEEDS_REVALIDATION"
        with self.assertRaises(SystemExit):
            ir.character_row(lib, "CHAR-X")
        self.head.write_bytes(b"changed")
        with self.assertRaises(SystemExit):
            ir.current_image(self.row, "FRONT_NEUTRAL_HEADSHOT")


class Measure(Fixture):
    def test_frames_skip_raw_copies(self):
        names = [p.name for p in ir.appearance_frames(self.tmp / "workflow/nalu")]
        self.assertEqual(names, ["E06-VU-001.png", "E06-VU-002.png", "E06-S01-01.png"])

    def test_same_person_passes_and_another_person_drifts(self):
        frames = ir.appearance_frames(self.tmp / "workflow/nalu")
        same = _png(self.tmp / "cand_same.png", b"A2")
        m = ir.measure(self.head, same, frames, self.index)
        self.assertEqual(m["decision"], "PASS", m)
        self.assertEqual(m["appearances"], 2)  # the B frame is not this character
        self.assertGreaterEqual(m["cosine_vs_old"], ir.MIN_COSINE_VS_OLD)
        other = _png(self.tmp / "cand_other.png", b"B")
        drift = ir.measure(self.head, other, frames, self.index)
        self.assertEqual(drift["decision"], "DRIFT")
        self.assertIn("DRIFT_VS_OLD", drift["reasons"])
        self.assertIn("DRIFT_VS_APPEARANCES", drift["reasons"])
        noface = _png(self.tmp / "cand_none.png", b"?")
        self.assertIn("NO_FACE", ir.measure(self.head, noface, frames, self.index)["reasons"])


class Adopt(Fixture):
    def _measured(self, payload: bytes) -> Path:
        cand = _png(self.tmp / "out" / f"cand_{payload.decode()}.png", payload)
        m = ir.measure(self.head, cand, ir.appearance_frames(self.tmp / "workflow/nalu"), self.index)
        ir.write_json(ir.measurement_path(cand), m)
        return cand

    def test_adopt_swaps_path_and_sha_everywhere_and_records_the_refresh(self):
        old_sha = ir.sha256_file(self.head)
        cand = self._measured(b"A2")
        rec = ir.adopt("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", cand, approval="owner 2026-12-11 都做",
                       library_path=self.library, registry_path=self.registry)
        row = json.loads(self.library.read_text())["assets"]["characters"]["CHAR-X"]
        new_path, new_sha = rec["new_path"], rec["new_sha256"]
        self.assertEqual(new_sha, ir.sha256_file(cand))
        self.assertTrue(Path(new_path).is_file())
        self.assertIn("/identity_refresh/", new_path)
        self.assertTrue(self.head.is_file())  # the old file is never overwritten
        self.assertTrue(Path(rec["backup_path"]).is_file())
        head = next(a for a in row["artifacts"] if a["role"] == "FRONT_NEUTRAL_HEADSHOT")
        self.assertEqual((head["path"], head["sha256"]), (new_path, new_sha))
        lock = row["lock"]["identity_lock"]
        self.assertIn(new_path, lock["canonical_view_paths"])
        self.assertEqual(lock["canonical_view_sha256"][new_path], new_sha)
        self.assertNotIn(str(self.head), json.dumps(row["artifacts"]))
        self.assertEqual((row["status"], row["qa"]["status"]), ("LOCKED", "PASS"))
        self.assertEqual(row["history"][-1]["event"], "IDENTITY_REFRESH")
        self.assertEqual(row["identity_refresh"][-1]["old_sha256"], old_sha)
        self.assertEqual(row["identity_refresh"][-1]["owner_approval"], "owner 2026-12-11 都做")
        self.assertIsNotNone(row["identity_refresh"][-1]["similarity"]["cosine_vs_old"])
        reg = json.loads(self.registry.read_text())["characters"]["R-X"]
        self.assertEqual((reg["generation_reference_image"], reg["sha256"]), (new_path, new_sha))
        # the base plate and the sheet are untouched
        self.assertEqual(row["reference_sheets"]["DEFAULT"]["path"], str(self.sheet))

    def test_adopt_refuses_without_approval_or_a_pass_of_these_bytes(self):
        cand = self._measured(b"B")
        with self.assertRaises(SystemExit):
            ir.adopt("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", cand, approval="owner", library_path=self.library,
                     registry_path=None)
        good = self._measured(b"A2")
        with self.assertRaises(SystemExit):
            ir.adopt("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", good, approval=" ", library_path=self.library,
                     registry_path=None)
        good.write_bytes(good.read_bytes() + b"x")  # bytes changed after the measurement
        with self.assertRaises(SystemExit):
            ir.adopt("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", good, approval="owner", library_path=self.library,
                     registry_path=None)

    def test_sheet_refresh_updates_the_reference_sheet_entry(self):
        cand = _png(self.tmp / "out/sheet.png", b"A2")
        m = ir.measure(self.sheet, cand, [], self.index)
        ir.write_json(ir.measurement_path(cand), m)
        rec = ir.adopt("CHAR-X", ir.SHEET_VIEW, cand, approval="owner", library_path=self.library,
                       registry_path=None)
        row = json.loads(self.library.read_text())["assets"]["characters"]["CHAR-X"]
        self.assertEqual(row["reference_sheets"]["DEFAULT"]["path"], rec["new_path"])
        self.assertEqual(row["reference_sheets"]["DEFAULT"]["status"], "PASS")
        head = next(a for a in row["artifacts"] if a["role"] == "FRONT_NEUTRAL_HEADSHOT")
        self.assertEqual(head["path"], str(self.head))


class Generate(Fixture):
    def test_one_img2img_from_the_locked_image_within_the_cap(self):
        test = self

        class Client:
            created = []

            @staticmethod
            def estimated_task_credits(references=None):
                return 1.0

            @staticmethod
            def prepare_request(*, prompt, reference_paths, aspect_ratio, task_key):
                test.assertEqual(reference_paths, [str(test.head)])
                test.assertIn("镜面高光", prompt)
                return {"payload": {"task": "Img2Img", "model": "gpt-image-2", "input": {"images": ["u"]}}}

            @staticmethod
            def create_image_task(payload):
                import os
                test.assertEqual(os.environ.get("QINGSHAN_DURABLE_SUBMITTER_CONTEXT"), "1")
                Client.created.append(payload)
                return {"task_id": "tsk_1"}

            @staticmethod
            def query_task(task_id):
                return {"remote_status": "completed", "cost": 0.97, "urls": ["https://x/y.png"]}

            @staticmethod
            def download_image(url, destination):
                _png(Path(destination), b"A2")

            @staticmethod
            def normalise_to_aspect(path, aspect):
                return {}

        out = self.tmp / "gen"
        res = ir.generate("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", out_dir=out, library_path=self.library, cap=2.0,
                          client=Client, poll_s=0)
        self.assertTrue(Path(res["candidate"]).is_file())
        self.assertEqual(len(Client.created), 1)
        self.assertAlmostEqual(ir.spent(out), 0.97)
        library_before = self.library.read_text()
        ir.generate("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", out_dir=out, library_path=self.library, cap=2.0,
                    client=Client, poll_s=0)
        self.assertEqual(self.library.read_text(), library_before)  # generate never touches the library
        with self.assertRaises(SystemExit):  # 1.94 spent + 1.0 > 2.0
            ir.generate("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", out_dir=out, library_path=self.library, cap=2.0,
                        client=Client, poll_s=0)


if __name__ == "__main__":
    unittest.main()
