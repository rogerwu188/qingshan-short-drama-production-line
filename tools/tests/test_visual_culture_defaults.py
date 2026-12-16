"""A new series' writer card with an incomplete visual_culture_contract (2026-12-08, Mac lines L02 wuxia / L03 English
mafia: S2 ``KeyError: 'palette_system'``).  The compile fills the blanks from the world's defaults and records them;
the S2 builder tolerates a contract compiled before that; authored values are never changed."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(ROOT), str(NALU_TOOLS), str(ROOT / "tools")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import build_episode_asset_requirements as bear  # noqa: E402
import screenplay_compile as sc  # noqa: E402
import visual_culture_defaults as vcd  # noqa: E402
from tools import visual_culture_contract as vcc_mod  # noqa: E402

FIXTURES = ROOT / "tools/tests/fixtures/vcc_new_series"
S2_FIELDS = ("profile_id", "story_world", "production_design", "armor_tradition", "lighting_language", "image_texture",
             "decision_basis")


def card(name: str) -> dict:
    return sc.read_light_yaml((FIXTURES / f"{name}_SERIES_CARD.yaml").read_text(encoding="utf-8"))


class NewSeriesCardTests(unittest.TestCase):
    def _complete(self, contract: dict) -> None:
        for field in S2_FIELDS:
            self.assertTrue(str(contract.get(field) or "").strip(), field)
        for key in ("base", "accent", "skin"):
            self.assertTrue(str(contract["palette_system"].get(key) or "").strip(), key)
        self.assertIsInstance(contract["forbidden_influences"], list)
        self.assertGreaterEqual(len(contract["forbidden_influences"]), 6)
        # the S2 prompt block and the submitter's structural validator both accept it
        block = bear.style_block(contract)
        self.assertIn("【严格禁止】", block)
        failures = vcc_mod.validate_visual_culture_contract({"episode": "E01", "visual_culture_contract": contract})
        self.assertEqual([f for f in failures["failures"] if "MISSING" in f or "INCOMPLETE" in f
                          or "NOT_A_LIST" in f], [])

    def test_l02_wuxia_card(self):
        series = card("L02_wuda")
        self.assertNotIn("palette_system", series["visual_culture_contract"])
        warnings: list[str] = []
        contract = sc._visual_culture(series, {}, "zh", warnings)
        self._complete(contract)
        self.assertEqual(contract["engine_defaults"]["world_kind"], "period_east_asian")
        self.assertEqual(contract["engine_defaults"]["language"], "zh")
        self.assertIn("东亚", contract["palette_system"]["skin"])
        self.assertTrue(any("现代" in f for f in contract["forbidden_influences"]))
        self.assertIn("palette_system.base", contract["engine_defaults"]["filled"])
        self.assertTrue(any(w.startswith("VISUAL_CULTURE_DEFAULTS_FILLED:") for w in warnings))
        # authored text kept verbatim
        authored = series["visual_culture_contract"]
        for key in ("profile_id", "story_world", "production_design", "image_texture", "era_lock"):
            self.assertEqual(contract[key], authored[key])

    def test_l03_english_mafia_card(self):
        series = card("L03_en_mafia")
        warnings: list[str] = []
        contract = sc._visual_culture(series, {}, "en", warnings)
        self._complete(contract)
        self.assertTrue(contract["engine_defaults"]["world_kind"].startswith("contemporary"))
        # the writer authored the block in Chinese -> Chinese defaults (the S2 prompt is Chinese)
        self.assertEqual(contract["engine_defaults"]["language"], "zh")
        self.assertFalse(any("现代建筑" in f for f in contract["forbidden_influences"]))
        self.assertTrue(any("古装" in f for f in contract["forbidden_influences"]))
        self.assertEqual(contract["era_lock"], "CONTEMPORARY")

    def test_builder_tolerates_contract_compiled_before_the_fix(self):
        raw = {"schema": vcd.SCHEMA, "status": "LOCKED", **card("L03_en_mafia")["visual_culture_contract"]}
        contract, filled = vcd.normalise(raw, dialogue_language="en")
        self.assertIn("lighting_language", filled)
        self.assertIn("forbidden_influences", filled)
        bear.style_block(contract)  # no KeyError

    def test_complete_card_is_untouched(self):
        full = {"schema": vcd.SCHEMA, "status": "LOCKED", "profile_id": "P", "decision_owner": "WRITER_DIRECTOR",
                "decision_basis": "b", "source_ref": "SERIES_CARD.yaml", "story_world": "w", "production_design": "d",
                "armor_tradition": "a", "lighting_language": "l", "image_texture": "t",
                "palette_system": {"base": "b", "accent": "a", "skin": "s"}, "forbidden_influences": ["x"]}
        contract, filled = vcd.normalise(full, dialogue_language="zh")
        self.assertEqual(filled, [])
        self.assertEqual(contract, full)
        self.assertEqual(sc._visual_culture({"visual_culture_contract": full}, {}, "zh", []), full)

    def test_partial_palette_and_string_forbidden(self):
        contract, filled = vcd.normalise({"story_world": "Victorian London", "palette_system": {"base": "soot grey"},
                                          "forbidden_influences": "neon; phones"}, dialogue_language="en")
        self.assertEqual(contract["palette_system"]["base"], "soot grey")
        self.assertEqual(contract["forbidden_influences"], ["neon", "phones"])
        self.assertEqual(contract["engine_defaults"]["world_kind"], "neutral")
        self.assertEqual(contract["engine_defaults"]["language"], "en")
        self.assertIn("palette_system.accent", filled)
        self.assertNotIn("palette_system.base", filled)

    def test_no_contract_at_all(self):
        contract = sc._visual_culture({"premise": "现代都市复仇"}, {}, "zh", [])
        self._complete(contract)


class SourceBindingTests(unittest.TestCase):
    def test_missing_source_sha_is_hashed_from_the_file(self):
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            chapter = Path(tmp) / "ch0002.md"
            chapter.write_text("chapter two", encoding="utf-8")
            out = sc._source_binding({"work": "W", "source_file": str(chapter)}, ["2"])
            self.assertEqual(out["source_sha256"], hashlib.sha256(b"chapter two").hexdigest())
            self.assertNotIn("source_sha256", sc._source_binding({"source_file": str(Path(tmp) / "gone.md")}, []))


class WriterPromptTests(unittest.TestCase):
    def test_the_brief_names_the_full_block(self):
        import opus_screenplay_writer as ow
        text = ow.system_prompt(ROOT)
        for key in ("palette_system", "lighting_language", "forbidden_influences", "armor_tradition", "era_lock"):
            self.assertIn(key, text)

    def test_roan_bible_asks_for_and_renders_the_look(self):
        import roan_series_source as rs
        self.assertIn('"look"', rs.BIBLE_SYSTEM)
        md = rs.bible_markdown({"title": "T", "look": {"era_lock": "CONTEMPORARY", "palette": "灰黑", "lighting": "霓虹",
                                                       "texture": "写实", "avoid": ["古装", "魔法"]}}, {})
        self.assertIn("visual_culture_contract", md)
        self.assertIn("古装；魔法", md)


if __name__ == "__main__":
    unittest.main()
