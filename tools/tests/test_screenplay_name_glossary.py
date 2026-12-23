"""NAME_ALIAS_GLOSSARY_V1 (ROAN order E01, 2026-12-23): the translator gets every Chinese label of a character."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RT = ROOT / "lines" / "nalu" / "runtime" / "tools"
if str(RT) not in sys.path:
    sys.path.insert(0, str(RT))

import screenplay_compile as sc  # noqa: E402


class NameGlossaryTest(unittest.TestCase):
    def test_english_series_maps_its_chinese_labels(self) -> None:
        # names already English (name == english_name) used to send no glossary: 布拉姆 came back as "Bulamu"
        cast = sc.Cast([
            {"id": "CHAR-LEAD", "name": "The Lead", "short_names": ["Lead", "领班"], "english_name": "The Lead"},
            {"id": "CHAR-BRAM", "name": "Bram", "short_names": ["Bram", "布拉姆"], "english_name": "Bram"},
            {"id": "CHAR-ELLE", "name": "Elle", "aliases": ["艾尔"], "english_name": "Elle"},
        ])
        self.assertEqual(sc._en_name_glossary(cast),
                         {"Lead": "The Lead", "领班": "The Lead", "布拉姆": "Bram", "艾尔": "Elle"})

    def test_chinese_series_keeps_its_names(self) -> None:
        cast = sc.Cast([{"id": "C-A", "name": "阿拾", "short_names": ["拾"], "english_name": "Ashi"}])
        self.assertEqual(sc._en_name_glossary(cast), {"阿拾": "Ashi", "拾": "Ashi"})


if __name__ == "__main__":
    unittest.main()
