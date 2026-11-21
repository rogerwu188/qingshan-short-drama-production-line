"""A predecessor tail never supplies the successor's authored shot identity."""
import importlib,tempfile,unittest
from pathlib import Path
from tools.tests import test_nalu_scoped_qa_paths as fixtures
class TailEditorialMapping(unittest.TestCase):
 def test_qa_prefers_successor_grouping_to_predecessor_tail_key(self):
  with tempfile.TemporaryDirectory() as tmp:
   runtime,engine,_=fixtures.ScopedQaPaths()._fixture(Path(tmp))
   with fixtures._loaded(runtime,engine,'FOBENSHIDAO'):
    m=importlib.import_module('nalu_qa_common');e=m.Expectations.__new__(m.Expectations)
    e.grouping_units={'U11':{'editorial_shot_ids':['S11']}}
    self.assertEqual(e._unit_first_shot_id({'unit_id':'U11','reference_image_task_keys':['U10:REAL_FINAL_FRAME']}),'S11')
    self.assertEqual(e._unit_first_shot_id({'unit_id':'U11','editorial_shot_ids':['S11'],'reference_image_task_keys':['U10:REAL_FINAL_FRAME']}),'S11')
    e.grouping_units={}
    with self.assertRaisesRegex(ValueError,'START_FRAME_SOURCE_SHOT_UNRESOLVED'):e._unit_first_shot_id({'unit_id':'U11','reference_image_task_keys':['U10:REAL_FINAL_FRAME']})
 def test_compiler_refuses_first_episode_shot_fallback(self):
  with tempfile.TemporaryDirectory() as tmp:
   runtime,engine,_=fixtures.ScopedQaPaths()._fixture(Path(tmp))
   with fixtures._loaded(runtime,engine,'FOBENSHIDAO'):
    m=importlib.import_module('build_nalu_preproduction')
    with self.assertRaisesRegex(ValueError,'START_FRAME_SOURCE_SHOT_UNRESOLVED'):
     m.build_start_frame_contracts({'units':[{'unit_id':'U11','reference_image_task_keys':['U10:REAL_FINAL_FRAME']}]},{'shots':[{'shot_id':'S1'}]},Path(tmp))
 def test_hard_continuation_ignores_stale_independent_keyframe(self):
  import json
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);runtime,engine,_=fixtures.ScopedQaPaths()._fixture(root)
   with fixtures._loaded(runtime,engine,'FOBENSHIDAO'):
    m=importlib.import_module('nalu_qa_common');e=m.Expectations.__new__(m.Expectations)
    stale=root/'S11.png';stale.write_bytes(b'stale independent image')
    tail=root/'real-tail.png';anchor=root/'anchors.json'
    unit={'unit_id':'U11','reference_image_task_keys':['U10:REAL_FINAL_FRAME'],'opening_anchor_contract':{'source':'PREVIOUS_UNIT_REAL_FINAL_FRAME','previous_unit_id':'U10','materialized_path':''}}
    anchor.write_text(json.dumps({'units':[unit]}))
    e.episode,e.contract='E01',{};e.p=SimpleNamespace(anchor_plan=anchor,keyframe=lambda _:stale)
    e.units={'U11':unit};e.grouping_units={'U11':{'editorial_shot_ids':['S11']}}
    e.shots={'S11':{'shot_id':'S11','prompt_spec':{'props':[],'cast':[],'space':{},'action':{},'visual_design':{}}}}
    e.character_name_to_id=lambda:{}
    self.assertEqual(e.keyframe_items(),[])
    self.assertEqual(e.keyframe_items_skipped_continuity_derived[0]['shot_id'],'S11')
    tail.write_bytes(b'actual tail');unit['opening_anchor_contract']['materialized_path']=str(tail);anchor.write_text(json.dumps({'units':[unit]}))
    row=e.keyframe_items()[0];self.assertEqual(row['media_path'],str(tail));self.assertEqual(row['shot_id'],'S11')
if __name__=='__main__':unittest.main()
