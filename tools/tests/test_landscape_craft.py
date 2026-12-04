"""Landscape 16:9 P3: craft branch (owner 2026-12-02, docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md).

The director's 16:9 shot grammar (OTS shot / reverse shot default, side-by-side two-shots, >= 3 two-person units per
multi-character scene, CU+MCU <= 65 %), the H3 prompt framing words and the screen-side sentence, the Opus writer's
landscape system prompt, the craft standard's landscape overrides and the ROAN orientation mapping.  Portrait output
of every one of them is unchanged.  Offline, no paid call; no new blocking gate.
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import director_pass as dp  # noqa: E402
import nalu_craft_standard as craft  # noqa: E402
import opus_screenplay_writer as osw  # noqa: E402
from tools import camera_grammar_policy as cgp  # noqa: E402
from tools import frame_aspect as fa  # noqa: E402
from tools import minimax_h3_prompt_compiler as mhc  # noqa: E402
from tools.tests.test_e27_prompt_round import compiled, kinds, scene_contract  # noqa: E402


def cu_mcu(contract: dict) -> float:
    rows = kinds(contract)
    return sum(1 for s, _ in rows if s in ("CLOSE_UP", "MEDIUM_CLOSE_UP")) / len(rows)


class LandscapeGrammarTest(unittest.TestCase):
    def test_portrait_default_is_unchanged(self):
        contract = compiled()["contract"]
        a, ra = dp.direct(copy.deepcopy(contract), force=True)
        b, rb = dp.direct(copy.deepcopy(contract), force=True, aspect="9:16")
        self.assertEqual(a, b)
        self.assertEqual(ra.get("applied"), rb.get("applied"))

    def test_landscape_leans_on_two_person_coverage(self):
        contract = compiled()["contract"]
        portrait, _ = dp.direct(copy.deepcopy(contract), force=True)
        landscape, report = dp.direct(copy.deepcopy(contract), force=True, aspect="16:9")
        self.assertEqual(report["integrity_failures"], [])
        self.assertLessEqual(cu_mcu(landscape), dp.LANDSCAPE_CU_MCU_CEILING + 1e-9)
        ots = lambda c: sum(1 for _, k in kinds(c) if k == "OTS")  # noqa: E731
        # removable listeners: portrait defaults to MCU singles (its runs broken by the coverage mix's two-shots,
        # owner 2026-12-04), landscape to OTS shot / reverse shot
        flat_portrait, _ = dp.direct(scene_contract(8), force=True)
        flat_landscape, _ = dp.direct(scene_contract(8), force=True, aspect="16:9")
        self.assertGreater(ots(flat_landscape), ots(flat_portrait))
        reasons = [((s.get("prompt_spec") or {}).get("director") or {}).get("shot_grammar", {}).get("reason", "")
                   for s in landscape["shots"]]
        self.assertTrue(any("16:9" in r for r in reasons), reasons)
        self.assertFalse(any("on 9:16" in r for r in reasons), reasons)

    def test_scene_floor_is_three_in_landscape(self):
        out, _ = dp.direct(scene_contract(6), force=True, aspect="16:9")
        self.assertGreaterEqual(sum(1 for _, k in kinds(out) if k != "SINGLE"), 3)
        for a, b, c in zip(kinds(out), kinds(out)[1:], kinds(out)[2:]):
            self.assertFalse(a == b == c, kinds(out))

    def test_contract_aspect_resolution(self):
        self.assertEqual(dp.contract_aspect({}, None), "9:16")
        self.assertEqual(dp.contract_aspect({"episode": "E01"}, "16x9"), "16:9")
        self.assertEqual(dp.contract_aspect({}, "nonsense"), "9:16")


class LandscapePromptWordsTest(unittest.TestCase):
    def test_framing_phrase_and_unit_aspect(self):
        self.assertEqual(fa.framing_phrase("9:16"), "vertical 9:16")
        self.assertEqual(fa.framing_phrase("16:9"), "horizontal 16:9")
        self.assertEqual(fa.unit_aspect({"aspect_ratio": "16:9"}), "16:9")
        self.assertEqual(fa.unit_aspect({"machine_contract": {"aspect_ratio": "16x9"}}), "16:9")
        self.assertEqual(fa.unit_aspect({}), "9:16")
        self.assertEqual(fa.unit_aspect(None), "9:16")

    def test_legacy_compiler_words(self):
        self.assertEqual(mhc._ar_zh({}), "9:16")
        self.assertEqual(mhc._ar_zh({"aspect_ratio": "16:9"}), "16:9横屏")

    def test_screen_side_sentences_follow_the_pair_rule(self):
        side = cgp.speaker_gaze_side("A", "B")["side"]  # A sorts first: looks right
        self.assertEqual(side, "right")
        text = cgp.landscape_position_sentence("Ava", side, "Ben")
        self.assertIn("Ava is on the left side and Ben on the right side", text)
        reverse = cgp.landscape_position_sentence("Ben", cgp.speaker_gaze_side("B", "A")["side"], "Ava")
        self.assertIn("Ben is on the right side and Ava on the left side", reverse)  # same axis, reverse shot
        self.assertIn("在画面左侧", cgp.keyframe_landscape_position_line("阿瓦", "right", "阿本"))


class LandscapeWriterAndStandardTest(unittest.TestCase):
    def test_writer_system_prompt(self):
        portrait = osw.system_prompt(ROOT)
        landscape = osw.system_prompt(ROOT, aspect="16:9")
        self.assertIn("一部竖屏真人短剧", portrait)
        self.assertNotIn("LANDSCAPE_16x9_CRAFT_V1", portrait)
        self.assertIn("一部横屏（16:9）真人短剧", landscape)
        self.assertIn("横屏 16:9 手艺分支", landscape)
        self.assertEqual(portrait, osw.system_prompt(ROOT, aspect="9:16"))

    def test_codex_section_and_reviewer_request(self):
        bili = craft.codex_section(ROOT, craft_profile="BILI_V1")
        self.assertEqual(bili, craft.codex_section(ROOT, craft_profile="BILI_V1", aspect="9:16"))
        land = craft.codex_section(ROOT, craft_profile="BILI_V1", aspect="16:9")
        self.assertIn("镜头（竖屏 9:16）", bili)
        self.assertIn("镜头（横屏 16:9", land)
        self.assertEqual(craft.codex_section(ROOT), craft.codex_section(ROOT, aspect="16:9"))  # LEGACY unchanged
        measured = {}
        portrait = craft.reviewer_request(measured, ROOT, profile="BILI_V1")
        self.assertEqual(portrait, craft.reviewer_request(measured, ROOT, profile="BILI_V1", aspect="9:16"))
        landscape = craft.reviewer_request(measured, ROOT, profile="BILI_V1", aspect="16:9")
        c02 = {r["id"]: r for r in landscape["items"]}["C-02"]
        self.assertIn("越轴", c02["check"])
        self.assertEqual(c02["title"], "横屏构图、轴线与视线")


if __name__ == "__main__":
    unittest.main()


class LandscapeKeyframeAndLabTest(unittest.TestCase):
    def test_keyframe_eyeline_adds_sides_only_in_landscape(self):
        import build_keyframe_manifest as bkm
        role = {"dialogue_speaker_id": "A", "dialogue_listener_id": "B", "dialogue_speaker": "阿瓦",
                "dialogue_listener": "阿本"}
        spec = {"dialogue": "阿瓦：你来晚了。"}
        contract = {"character_entities": []}
        portrait = bkm.keyframe_eyeline({}, role, spec, ["A", "B"], contract)
        self.assertEqual(portrait, cgp.keyframe_eyeline_line("阿瓦", "right", "阿本", listener_in_frame=True))
        landscape = bkm.keyframe_eyeline({}, role, spec, ["A", "B"], contract, aspect="16:9")
        self.assertTrue(landscape.startswith(portrait))
        self.assertIn("站位（横屏 16:9）：阿瓦在画面左侧", landscape)

    def test_snippet_lab_aspect(self):
        import importlib.util
        import json
        import tempfile
        spec = importlib.util.spec_from_file_location("snippet_lab_ls", ROOT / "tools/lab/snippet_lab.py")
        lab = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lab)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(lab.lab_aspect(Path(d)), "9:16")
            (Path(d) / "LAB.json").write_text(json.dumps({"aspect_ratio": "16:9"}))
            self.assertEqual(lab.lab_aspect(Path(d)), "16:9")
        self.assertIn("vertical frame", lab._framing({"cast": []}, {}))
        self.assertIn("horizontal frame", lab._framing({"cast": []}, {}, "horizontal"))
