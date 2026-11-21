import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tools.episode_prompt_batch_gate import (evaluate,digest,require_generation_batch,
                                             resolve_policy_path,registration_write_path)

class BatchGateTests(unittest.TestCase):
    def test_external_prompt_archive_preserves_reviewed_bytes_and_rejects_drift(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'lines/nalu/runtime/tools'))
        import prompt_batch_register as register
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory); engine = base/'engine'; runtime = base/'runtime'
            source = base/'authored.txt'; source.write_text('Exact reviewed prompt 原文')
            expected = digest(source)
            with patch.object(register, 'ENGINE', engine), patch.object(register, 'RUNTIME', runtime):
                target = register.archive_external_prompt(source, expected, runtime/'pre')
                self.assertTrue(target.is_relative_to(runtime))
                self.assertEqual(target.read_bytes(), source.read_bytes())
                self.assertEqual(register.archive_external_prompt(source, expected, runtime/'pre'), target)
                target.write_text('tampered')
                with self.assertRaisesRegex(ValueError, 'ARCHIVE_SHA_MISMATCH'):
                    register.archive_external_prompt(source, expected, runtime/'pre')
                source.write_text('changed')
                with self.assertRaisesRegex(ValueError, 'SOURCE_SHA_MISMATCH'):
                    register.archive_external_prompt(source, expected, runtime/'pre')

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.config={'required':True,'unit_ids':['U1','U2'],'manifest_ref':'batch.json'}
        self.rows=[]
        for uid in self.config['unit_ids']:
            row={'unit_id':uid}
            for name in ('keyframe_prompt','video_prompt'):
                p=self.root/f'{uid}_{name}.txt';p.write_text(uid+name)
                row[name]={'path':p.name,'sha256':digest(p)}
            qa={'execution_id':'RUN','unit_id':uid,'status':'PASS','scope':'PLANNED_PROMPTS_AND_CROSS_UNIT_CONTINUITY','cross_unit_continuity_checked':True}
            qa.update({n+'_sha256':row[n]['sha256'] for n in ('keyframe_prompt','video_prompt')})
            p=self.root/f'{uid}_qa.json';p.write_text(json.dumps(qa))
            row['prompt_qa']={'path':p.name,'sha256':digest(p)};self.rows.append(row)
        self.save()
    def save(self):
        (self.root/'batch.json').write_text(json.dumps({'execution_id':'RUN','rows':self.rows}))
    def check(self):return evaluate(self.root,self.config,execution_id='RUN',unit_id='U1')
    def test_complete_batch_passes_without_any_media(self):self.assertEqual(self.check()['status'],'PASS')
    def test_missing_other_unit_blocks_first(self):
        self.rows.pop();self.save();self.assertEqual(self.check()['status'],'HOLD')
    def test_changed_prompt_invalidates_batch(self):
        (self.root/'U2_video_prompt.txt').write_text('changed');self.assertEqual(self.check()['status'],'HOLD')
    def test_duplicate_unit_rejected(self):
        self.rows.append(self.rows[0]);self.save();self.assertEqual(self.check()['status'],'HOLD')
    def test_unverified_cross_unit_qa_blocks(self):
        p=self.root/'U2_qa.json';q=json.loads(p.read_text());q['cross_unit_continuity_checked']=False;p.write_text(json.dumps(q))
        self.rows[1]['prompt_qa']['sha256']=digest(p);self.save();self.assertEqual(self.check()['status'],'HOLD')
    def test_off_is_compatible(self):self.assertEqual(evaluate(self.root,None,execution_id='RUN',unit_id='U1')['status'],'NOT_REQUIRED')
    def test_missing_evidence_is_not_approval(self):
        (self.root/'batch.json').unlink();self.assertEqual(self.check()['status'],'HOLD')
    def paid_task(self):
        p=self.root/'workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json';p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps({'executions':{'RUN':self.config}}))
        return {'episode':'E56','execution_id':'RUN','unit_id':'U1','prompt_sha256':self.rows[0]['video_prompt']['sha256']}
    def test_paid_exact_prompt_binding(self):
        self.assertEqual(require_generation_batch(self.paid_task(),self.root)['status'],'PASS')
    def test_paid_changed_text_requires_incremental_review(self):
        t=self.paid_task();t['prompt_sha256']='changed'
        with self.assertRaisesRegex(ValueError,'FINAL_PROMPT_NOT_BOUND'):require_generation_batch(t,self.root)
    def test_incremental_binding_checks_final_hash(self):
        t=self.paid_task();t['prompt_sha256']='new-final'
        q={'status':'PASS','execution_id':'RUN','unit_id':'U1','artifact_kind':'video_prompt',
           'planned_prompt_sha256':self.rows[0]['video_prompt']['sha256'],'final_prompt_sha256':'new-final',
           'scope':'INCREMENTAL_EXACT_MATERIALIZATION_QA'}
        p=self.root/'incremental.json';p.write_text(json.dumps(q));t['prompt_batch_finalization']={'path':p.name,'sha256':digest(p)}
        self.assertEqual(require_generation_batch(t,self.root)['status'],'PASS')
        t['prompt_sha256']='another-final'
        with self.assertRaisesRegex(ValueError,'FINALIZATION_QA_MISMATCH'):require_generation_batch(t,self.root)

class RuntimePolicyPrecedenceTests(unittest.TestCase):
    """A registration is per-episode runtime state, so it is written under the runtime root.  The
    engine clone used to be the destination, which left a tracked file dirty after every pipeline
    run — exactly what the line-upgrade preflight reports as an uncommitted engine change.

    The gate and prompt_batch_register.py share one resolver, so it is tested directly.
    """

    def resolve(self, engine, runtime_env):
        with patch.dict(os.environ, {'NALU_RUNTIME_ROOT': runtime_env}):
            return resolve_policy_path(engine), registration_write_path(engine)

    def test_runtime_registration_wins_over_the_engine_copy(self):
        with tempfile.TemporaryDirectory() as engine_tmp, tempfile.TemporaryDirectory() as runtime_tmp:
            engine, runtime = Path(engine_tmp), Path(runtime_tmp)
            (engine/'workflow/production_line').mkdir(parents=True)
            (engine/'workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json').write_text(
                json.dumps({'executions':{'ENGINE-ONLY':{}}}))
            (runtime/'workflow/production_line').mkdir(parents=True)
            (runtime/'workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json').write_text(
                json.dumps({'executions':{'RUNTIME-ONLY':{}}}))
            chosen, write = self.resolve(engine, str(runtime))
            self.assertEqual(json.loads(chosen.read_text())['executions'], {'RUNTIME-ONLY':{}})
            self.assertEqual(write, chosen)

    def test_without_a_runtime_copy_the_engine_copy_still_decides(self):
        with tempfile.TemporaryDirectory() as engine_tmp, tempfile.TemporaryDirectory() as runtime_tmp:
            engine = Path(engine_tmp)
            (engine/'workflow/production_line').mkdir(parents=True)
            (engine/'workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json').write_text(
                json.dumps({'executions':{'ENGINE-ONLY':{}}}))
            chosen, write = self.resolve(engine, str(runtime_tmp))
            self.assertEqual(json.loads(chosen.read_text())['executions'], {'ENGINE-ONLY':{}})
            # the next registration still goes to the runtime root, never into the engine clone
            self.assertEqual(write, Path(runtime_tmp)/'workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json')

if __name__=='__main__':unittest.main()
