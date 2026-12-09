"""Mac line L02 E03 (2026-12-08, the E02 duel re-run on MOVEMENT_EXCHANGE_V1): S6 findings.

- The S6 final-prompt contract checked a single-exchange prompt against the director-V2 section headings.
- The MASK_WORN sheet was face-measured against the bare headshot (cosine 0.07 -> FAIL_FACE_MISMATCH) and never used.
- "Setting: ... in the foreground is LOC-YIGUAN-WEST-WALL｜center" leaked a registry id.
- "in black night-travel clothing with tied" (a cut prepositional tail).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import character_reference_sheet as crs  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402
from tools import video_prompt_compiler as vpc  # noqa: E402

EXCHANGE = (
    "Su Changjin plants one foot against Lu Jingye's chest, and they separate.\n"
    "One continuous 4-second shot starting on <Picture 1>, handheld camera at medium close-up.\n"
    "Su Changjin (face from <Picture 2>) in black night-travel clothing.\n"
    "Setting: Yiguan west wall, the same place and light as <Picture 1>.\n"
    "Sound: impact sound effects synced to each contact; no music, no speech.")


class ExchangeFinalContractTest(unittest.TestCase):
    def test_exchange_text_needs_its_own_parts_not_director_headings(self):
        self.assertTrue(vpc.is_exchange_text(EXCHANGE))
        out = vpc.validate_model_prompt_for_model(EXCHANGE, model="MiniMax-H3", source_id="E03-VU-007")
        missing = [f for f in out["failures"] if f.startswith("PROVIDER_PROMPT_REQUIRED_SECTION_MISSING")]
        self.assertEqual(missing, [])

    def test_a_broken_exchange_still_fails(self):
        broken = EXCHANGE.replace("\nSound: ", "\nAudio: ")
        out = vpc.validate_model_prompt_for_model(broken, model="MiniMax-H3", source_id="E03-VU-007")
        self.assertIn("PROVIDER_PROMPT_REQUIRED_SECTION_MISSING:E03-VU-007:\nSound: ", out["failures"])

    def test_other_text_is_not_an_exchange(self):
        self.assertFalse(vpc.is_exchange_text("subject_definitions:\n<Subject 1> is ..."))


class MaskedSheetTest(unittest.TestCase):
    def _library(self, d: Path, status: str | None):
        sheet = d / "E03_CHAR-A__MULTIVIEW_REFERENCE_SHEET__MASK_WORN_tsk_mxfgjvpm_681d30.png"
        sheet.write_bytes(b"png")
        row = {"status": "LOCKED", "artifacts": []}
        if status:
            row["reference_sheets"] = {"MASK_WORN": {"path": str(sheet), "sha256": crs.sha256_file(sheet),
                                                     "status": status}}
        return sheet, row

    def test_existing_fail_record_of_a_masked_sheet_is_usable(self):
        with tempfile.TemporaryDirectory() as d:
            sheet, row = self._library(Path(d), "FAIL_FACE_MISMATCH")
            self.assertEqual(crs.registered_sheet(row, hc.MASK_WORN_STATE), sheet)
            row["reference_sheets"]["DEFAULT"] = dict(row["reference_sheets"]["MASK_WORN"])
            self.assertIsNone(crs.registered_sheet(row, None))  # a bare-face sheet still needs its cosine

    def test_register_does_not_face_measure_a_masked_sheet(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            plates = d / "plates"; plates.mkdir()
            sheet = plates / "E03_CHAR-A__MULTIVIEW_REFERENCE_SHEET__MASK_WORN_tsk_mxfgjvpm_681d30.png"
            sheet.write_bytes(b"png")
            lib = d / "asset_library.json"
            lib.write_text(json.dumps({"assets": {"characters": {"CHAR-A": {"status": "LOCKED", "artifacts": []}}}}))
            calls = []
            rows = crs.register(lib, plates, "E03", measure=lambda s, h: calls.append(s) or 0.07)
            self.assertEqual(calls, [])
            self.assertEqual([r["status"] for r in rows], ["NOT_MEASURED"])


class SettingAndWardrobeTest(unittest.TestCase):
    def test_registry_id_clause_dropped(self):
        out = hc._setting_line("Yiguan west wall, in the foreground is LOC-YIGUAN-WEST-WALL｜center, a red pillar")
        self.assertEqual(out, "Yiguan west wall, a red pillar")

    def test_wardrobe_cut_drops_the_prepositional_tail(self):
        out = hc._wardrobe_short("black night-travel clothing with tied sleeves and trousers", [], 45)
        self.assertEqual(out, "black night-travel clothing")


class ChunkRoomScrubTest(unittest.TestCase):
    """L02 E03 VU-011 (a dialogue chunk): the room subject carried LOC- / ZONE- / SUBSPACE- ids."""

    def test_ids_leave_the_room_and_light_lines(self):
        from tools import provider_contract_boundary as pcb
        setting = ("Yiguan west wall; in the foreground is the fixed reference object at LOC-YIGUAN-WEST-WALL, inside "
                   "ZONE-YIGUAN-WEST-WALL-1; in the background is the depth of the south approach to LOC-YIGUAN-WEST-WALL")
        light = "Night. Within the same SUBSPACE-E03-S01-15; time: night; weather: clear."
        self.assertEqual(hc.scrub_machine_ids(setting), "Yiguan west wall")
        out = hc.scrub_machine_ids(light)
        self.assertNotIn("SUBSPACE", out)
        self.assertIn("weather: clear", out)
        self.assertEqual(pcb.validate_provider_prompt_boundary(hc.scrub_machine_ids(setting) + " " + out,
                                                               source_id="x", model_family="MINIMAX_H3")["status"],
                         "PASS")

    def test_clean_text_unchanged(self):
        self.assertEqual(hc.scrub_machine_ids("The club conference room, night."), "The club conference room, night.")


if __name__ == "__main__":
    unittest.main()
