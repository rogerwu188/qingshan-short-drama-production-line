"""OFFICIAL_CLAUSE_SENTENCE_CASE_V1: a lower-case label ("the lead") opens an official-prose sentence capitalised
(ROAN 声音的钥匙 E01-VU-006, 2027-01-02: S5 stopped on PARTIAL_CLAUSE_MISSING:BEAT.1:the lead)."""
import unittest
from unittest import mock

from tools import h3_director_prompt_v2 as v2
from tools import h3_provider_prompt_renderer as v1
from tools import h3_official_ref_prompt as official


class OfficialClauseSentenceCase(unittest.TestCase):
    def check(self, text, is_official):
        rows = [[{"label": "the lead", "entity_id": "CHAR-LEAD", "part": v1.OTS_PART}]]
        plan = {"beats": [{"start_seconds": 0, "end_seconds": 3}]}
        with mock.patch.object(v1, "beat_visibility_scopes", return_value=rows):
            return v2.director_v2_self_check(text, {}, plan, official=is_official)

    def test_official_prose_capitalised_label_passes(self):
        text = "[Shot 1] " + official._s(official._ots("the lead"))
        self.assertTrue(text.startswith("[Shot 1] The lead is seen from behind"))
        self.assertEqual([f for f in self.check(text, True) if f.startswith("PARTIAL")], [])

    def test_missing_clause_still_fails(self):
        self.assertIn("PARTIAL_CLAUSE_MISSING:BEAT.1:the lead",
                      self.check("[Shot 1] Someone else entirely.", True))

    def test_legacy_prompt_keeps_exact_windowed_clause(self):
        # the window-prefixed V2 line is never sentence-initial: no case tolerance there
        text = "0–3 s: " + v1.ots_clause("The lead")
        self.assertIn("PARTIAL_CLAUSE_MISSING:BEAT.1:the lead", self.check(text, False))


if __name__ == "__main__":
    unittest.main()
