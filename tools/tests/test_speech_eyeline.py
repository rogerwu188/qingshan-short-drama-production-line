"""SPEECH_EYELINE_V1 (Mac line L03 E03 VU-011, 2026-12-09): the last line of the episode was delivered straight into
the camera.  Every on-screen speaker of a SCENE_CHUNK dialogue unit now carries "addressing <listener> with eyes on
<listener>, never into the lens" inside the line's own sentence; a deliberate look into the lens (gaze kind ``lens``)
is left alone; over the rune budget the clause is compacted before any motion row is dropped."""
from __future__ import annotations

import copy
import re
import unittest
from unittest import mock

from tools import h3_scene_chunk as hc
from tools.tests import test_h3_scene_chunk as base

SAYS = re.compile(r"<Subject \d+> \(S\d\), ([^<]*?)in the voice referenced from <Audio \d+>, says, <d>")


def rendered(mutate=None):
    out = base.compiled()
    eng = out["eng"]
    cfg = base.sl.arm_config(base.FIXTURE, base.FIXTURE / "none")
    texts = []
    for row in base.hc.plan_chunks(out["contract"]["shots"]):
        unit, plan, _ = base.sl.lab_chunk_unit(out["contract"], row, cfg, eng["english_schema"])
        unit = copy.deepcopy(unit)
        if mutate:
            mutate(unit)
        texts.append(eng["renderer"].render_h3_prompt(unit, plan)[0])
    return texts


class SpeechEyelineTest(unittest.TestCase):
    def test_clause(self) -> None:
        self.assertEqual(hc.speech_eyeline("Crusher"), "addressing Crusher with eyes on Crusher, never into the lens")
        self.assertEqual(hc.speech_eyeline("LENS"), "")
        self.assertEqual(hc.speech_eyeline(""), "never looking into the lens")
        self.assertEqual(hc.speech_eyeline("the knife"), "never looking into the lens")
        self.assertEqual(hc.short_speech_eyeline(hc.speech_eyeline("Ashi")), "eyes on Ashi, not the lens")

    def test_every_on_screen_line_names_its_listener_and_never_the_lens(self) -> None:
        clauses = [m.group(1) for text in rendered() for m in SAYS.finditer(text)]
        self.assertTrue(clauses)
        for clause in clauses:
            self.assertRegex(clause, r"^addressing (.+) with eyes on \1, never into the lens, $")

    def test_deliberate_direct_address_is_left_alone(self) -> None:
        def to_lens(unit):
            for spec in unit.get("ordered_prompt_specs") or []:
                people = (((spec.get("continuity") or {}).get("state") or {}).get("start") or {}).get("people") or {}
                for row in people.values():
                    if isinstance(row, dict):
                        row["gaze"] = {"kind": "lens"}
        texts = rendered(to_lens)
        self.assertTrue(any(SAYS.search(t) for t in texts))
        for text in texts:
            for m in SAYS.finditer(text):
                self.assertEqual(m.group(1), "")
            self.assertNotIn("never into the lens", text)

    def test_over_budget_compacts_the_clause_and_keeps_every_line(self) -> None:
        with mock.patch.object(hc, "LOCK_RUNE_BUDGET", 1000):
            texts = rendered()
        for text in texts:
            self.assertNotIn("never into the lens", text)
            for m in SAYS.finditer(text):
                self.assertRegex(m.group(1), r"^eyes on .+, not the lens, $")


if __name__ == "__main__":
    unittest.main()
