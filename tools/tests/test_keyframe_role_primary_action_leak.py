"""Compiler-derived role state equal to primary_action is repaired to the entry state (0899 E22 S5)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'lines/nalu/runtime/tools'))
from build_keyframe_manifest import normalize_keyframe_role_semantics


class PrimaryActionLeak(unittest.TestCase):
    def norm(self, role, visible):
        return normalize_keyframe_role_semantics(
            role, shot_id='E22-S01-01', entry_state='A kneels by the brazier',
            visible_contract_ids=visible, completion_state='A stands holding the bone',
            primary_action='A rises and lifts the bone')

    def test_visible_subject_state_equal_to_action_uses_entry_state(self):
        out = self.norm({'entity_states': {'A': 'A rises and lifts the bone'}}, ['A'])
        self.assertEqual(out['entity_states']['A'], 'A kneels by the brazier')

    def test_state_quoting_action_is_repaired(self):
        out = self.norm({'entity_states': {'A': 'A rises and lifts the bone.', 'B': 'B watches'}}, ['A', 'B'])
        self.assertEqual(out['entity_states']['A'], 'A kneels by the brazier')
        self.assertEqual(out['entity_states']['B'], 'B watches')

    def test_authored_entry_state_untouched(self):
        out = self.norm({'entity_entry_states': {'A': 'A crouches'}}, ['A'])
        self.assertEqual(out['entity_states']['A'], 'A crouches')

    def test_no_primary_action_keeps_old_behaviour(self):
        out = normalize_keyframe_role_semantics(
            {'entity_states': {'A': 'A rises'}}, shot_id='S', entry_state='A kneels',
            visible_contract_ids=['A'])
        self.assertEqual(out['entity_states']['A'], 'A rises')


if __name__ == '__main__':
    unittest.main()
