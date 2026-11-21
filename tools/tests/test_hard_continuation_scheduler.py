"""Hard continuations must never borrow admission from a stale independent frame."""
import json,hashlib,tempfile,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'lines/nalu/runtime/tools')]
import nalu_pipeline as npl

class HardContinuationScheduler(unittest.TestCase):
 def fixture(self,root):
  pre=root/'pre';reports=pre/'reports';kf=pre/'keyframes';kf.mkdir(parents=True)
  ctx=SimpleNamespace(episode='E01',p=SimpleNamespace(preprod=pre,preprod_reports=reports,keyframes=kf,contract=root/'contract.json'))
  stale=kf/'S2-keyframe-v1.png';stale.write_bytes(b'wrong independent start')
  tail=pre/'real_final_frames/U1.png';tail.parent.mkdir();tail.write_bytes(b'actual harvested tail')
  def write(p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d))
  write(ctx.p.contract,{})
  write(pre/'E01_VIDEO_UNIT_GROUPING_PLAN_V1.json',{'units':[{'unit_id':'U2','editorial_shot_ids':['S2']}]})
  write(pre/'E01_VIDEO_UNIT_ANCHOR_PLAN_V1.json',{'units':[{'unit_id':'U2','opening_anchor_contract':{'source':'PREVIOUS_UNIT_REAL_FINAL_FRAME','previous_unit_id':'U1'},'reference_image_paths':[str(tail)]}]})
  write(pre/'E01_EDITORIAL_SEEDANCE_MANIFEST_V1.json',{'shots':[{'shot_id':'S2','prompt_spec':{}}]})
  return ctx,stale,tail,write
 def test_derived_path_is_tail_and_materialisation_preserves_bytes(self):
  with tempfile.TemporaryDirectory() as tmp:
   ctx,stale,tail,_=self.fixture(Path(tmp));row=npl.continuity_derived_units(ctx)['U2']
   self.assertEqual(row['keyframe_path'],tail);self.assertEqual(row['first_shot_id'],'S2')
 def test_old_independent_admission_cannot_admit_tail(self):
  with tempfile.TemporaryDirectory() as tmp:
   ctx,stale,tail,write=self.fixture(Path(tmp))
   ar=ctx.p.preprod_reports/'qa/q1/U2/admission_result.json'
   write(ar,{'downstream_status':'ADMITTED_FOR_VIDEO_SUBMIT','asset_sha256':hashlib.sha256(stale.read_bytes()).hexdigest()})
   ready,waiting=npl.s6_start_frame_readiness(ctx)
   self.assertFalse(ready);self.assertEqual(waiting['U2'],'CURRENT_KEYFRAME_Q1_NOT_ADMITTED')
 def test_current_tail_admission_reaches_semantic_validation_and_missing_tail_blocks(self):
  with tempfile.TemporaryDirectory() as tmp:
   ctx,_,tail,write=self.fixture(Path(tmp))
   write(ctx.p.preprod_reports/'qa/q1/U2/admission_result.json',{'downstream_status':'ADMITTED_FOR_VIDEO_SUBMIT','asset_sha256':hashlib.sha256(tail.read_bytes()).hexdigest()})
   with patch('build_nalu_preproduction.build_start_frame_contracts',return_value=[{}]),patch('grouped_anchor_semantic_contract.validate_start_anchor_semantics') as validate,patch.object(npl,'s6_population_readiness',return_value=None):
    ready,waiting=npl.s6_start_frame_readiness(ctx)
    self.assertEqual(ready,{'U2'});self.assertFalse(waiting)
    self.assertEqual(validate.call_args.kwargs['first_reference']['path'],str(tail))
    tail.unlink();ready,waiting=npl.s6_start_frame_readiness(ctx)
    self.assertFalse(ready);self.assertEqual(waiting['U2'],'CURRENT_KEYFRAME_Q1_NOT_ADMITTED')
