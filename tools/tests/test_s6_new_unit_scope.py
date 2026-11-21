import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'lines/nalu/runtime/tools'))
from nalu_pipeline import s6_new_unit_scope
class ScopeSafety(unittest.TestCase):
 def test_unset_preserves_normal_scheduling(self):self.assertIsNone(s6_new_unit_scope(None,['E01-VU-001']))
 def test_only_authorized_known_unit_identifiers(self):
  for value in ['', 'E02-VU-001','E01-VU-001,',' E01-VU-001','E01-VU-001,E01-VU-001','$(env)']:
   with self.subTest(value=value),self.assertRaises(ValueError):s6_new_unit_scope(value,['E01-VU-001'])
 def test_selection_cannot_make_unready_units_ready(self):
  scope=s6_new_unit_scope('E01-VU-001,E01-VU-003',['E01-VU-001','E01-VU-002','E01-VU-003'])
  actually_ready=['E01-VU-002','E01-VU-001']
  self.assertEqual([u for u in actually_ready if u in scope],['E01-VU-001'])
if __name__=='__main__':unittest.main()
