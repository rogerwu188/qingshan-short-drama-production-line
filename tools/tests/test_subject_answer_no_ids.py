"""SUBJECT_ANSWER_NO_IDS_V1: internal character ids in the English contract's subjects answers never reach the
H3 prompt (ROAN 声音的钥匙 on 0205, E01-VU-001, 2027-01-02: S5 stopped on INTERNAL_ID_IN_PROMPT:CHAR-LEAD/CHAR-NILA)."""
import inspect
import unittest

from tools import h3_director_prompt_v2 as v2


class SubjectAnswerNoIds(unittest.TestCase):
    labels = {"CHAR-NILA": "Nila", "CHAR-LEAD": "the lead"}

    def test_known_id_becomes_display_name(self):
        out = v2.subject_answer_text("Wears the same grey coat as CHAR-NILA, standing beside CHAR-LEAD", self.labels)
        self.assertEqual(out, "Wears the same grey coat as Nila, standing beside the lead")
        self.assertIsNone(v2.INTERNAL_ID.search(out))

    def test_unknown_char_id_is_made_readable(self):
        out = v2.subject_answer_text("Taller than CHAR-BRAM", self.labels)
        self.assertEqual(out, "Taller than Bram")

    def test_other_ids_are_scrubbed(self):
        out = v2.subject_answer_text("A long black coat; stands within SUBSPACE-HALL-A", self.labels)
        self.assertIsNone(v2.INTERNAL_ID.search(out))
        self.assertTrue(out.startswith("A long black coat"))

    def test_text_without_ids_is_unchanged(self):
        text = "A long black wool coat over a white shirt."
        self.assertEqual(v2.subject_answer_text(text, self.labels), v2._en(text))
        self.assertEqual(v2.subject_answer_text("黑色长外套", self.labels), "")

    def test_label_never_an_id(self):
        unit = {"character_entities": [{"character_id": "CHAR-LEAD", "english_name": "CHAR-LEAD"}]}
        self.assertEqual(v2.subject_label(unit, {}, "CHAR-LEAD"), "Lead")

    def test_look_of_uses_the_id_mapper(self):
        src = inspect.getsource(v2)
        body = src[src.index("def look_of("):src.index("def who_block(")]
        self.assertNotIn('_en(answer.get(', body)
        self.assertIn("subject_answer_text(answer.get(", body)


if __name__ == "__main__":
    unittest.main()
