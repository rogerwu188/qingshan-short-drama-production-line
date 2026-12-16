"""Device 0430 E01 (ROAN order, 2026-12-16): H3 spoke our delivery notes after the line, and opened close-ups wide."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO / "tools", REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import push_in_compensation as pic  # noqa: E402
from tools.h3_provider_prompt_renderer import voice_manner  # noqa: E402


class VoiceManner(unittest.TestCase):
    def test_no_word_of_the_line_and_no_instruction_survives(self):
        for line, note, want in (
                ("Where does Miri sit?", "Quietly tentative, lift Miri slightly and leave sit hanging as a real question.",
                 "Quietly tentative"),
                ("That's yours.", "Say that's gently, land yours with surprising certainty and let the breath settle.", ""),
                ("You wrote?", "A broken upward question, stress wrote sharply as certainty drains from the voice.",
                 "A broken upward question"),
                ("We put it out every year.", "Plain low statement, slow down through every year with a small catch "
                 "before year.", "Plain low statement"),
                ("", "", "")):
            self.assertEqual(voice_manner(note, line), want, line)


class Reframe(unittest.TestCase):
    def samples(self, width: float, n: int = 9) -> list[dict]:
        return [{"t": i / 4, "width": width, "cx": 0.48, "cy": 0.25} for i in range(n)]

    def test_crops_only_a_clip_that_opened_wider_and_never_above_the_cap(self):
        window = (0.0, 2.0)
        self.assertIsNone(pic.reframe_plan(self.samples(0.30), window, 0.32))      # framed as drawn
        self.assertIsNone(pic.reframe_plan(self.samples(0.16), window, None))      # no keyframe face
        self.assertIsNone(pic.reframe_plan(self.samples(0.16, 3), window, 0.4))    # too few faces
        plan = pic.reframe_plan(self.samples(0.16), window, 0.40)
        self.assertEqual((plan["max_crop"], plan["cap_hit"]), (pic.MAX_CROP, True))
        crop, x0, y0 = pic.crop_window(1.0, plan, 768, 1344)
        self.assertAlmostEqual(crop, pic.MAX_CROP)
        self.assertTrue(0 <= x0 <= 768 - 768 / crop and 0 <= y0 <= 1344 - 1344 / crop)
        self.assertEqual(pic.crop_window(0.0, plan, 768, 1344), pic.crop_window(2.0, plan, 768, 1344))  # no movement

    def test_report_names_the_reframed_unit_and_leaves_the_rest(self):
        units = [{"unit_id": u, "camera_plan": {"motion_family": "LOCKED"}} for u in ("A", "B")]
        done: list[str] = []

        def render(clip, out, plan):
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"x")
            done.append(clip.stem)
            return {}
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            clips = {u: Path(tmp) / f"{u}.mp4" for u in ("A", "B")}
            for path in clips.values():
                path.write_bytes(b"clip")
            report = pic.build_report("E01", {"units": units}, clips, {u: (0.0, 2.0) for u in clips}, Path(tmp) / "out",
                                      measure_fn=lambda *_a: self.samples(0.16), render_fn=render, key_widths={"A": 0.4})
        self.assertEqual((report["reframed_units"], done), (["A"], ["A"]))
        self.assertEqual(report["units"]["B"]["status"], "NO_PUSH_IN")


if __name__ == "__main__":
    unittest.main()
