import importlib.util,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
SCRIPTS=Path(__file__).resolve().parents[2]/'skills/nalu-claude-code/scripts'
sys.path.insert(0,str(SCRIPTS))
import x2c_release_queue as q
class QueueTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.media=self.root/'test.bin';self.media.write_bytes(b'offline-test-only')
  self.config={'works':{'a':{'title':'A','category_id':'cat','description':'A','cover_path':str(self.media)}}}
  self.state={'jobs':{'a:1':self.job('a',1)},'bindings':{}}
  self.calls=[];self.uploads=[];self.remote={'success':True,'project_id':'pid','status':'approved','total_episodes':0,'episodes':[],'pending_videos':[]}
 def tearDown(self):self.tmp.cleanup()
 def job(self,work,ep):return {'work_id':work,'original_episode':ep,'target':ep,'media_path':str(self.media),'sha256':q.sha(self.media),'status':'READY','attempts':0}
 def call(self,action,**kw):
  self.calls.append((action,kw))
  if action=='distribution/list':return {'projects':[],'total':0}
  if action=='distribution/categories':return {'categories':[{'id':'cat','target_language':'zh'}]}
  if action=='distribution/query':return self.remote
  if action in ('distribution/publish','distribution/add-episodes'):
   n=1+self.remote['total_episodes'];self.remote['total_episodes']=n;self.remote['episodes'].append({'episode_number':n,'status':'approved'})
   return {'project_id':'pid','episodes':[{'episode_number':n}],'new_episodes':[{'episode_number':n}]}
  raise AssertionError(action)
 def upload(self,call,path,kind,job,save):self.uploads.append(kind);return 'https://example.invalid/'+kind
 def runq(self):q.process(self.state,self.config,self.call,lambda:None,self.upload)
 def test_repeat_does_not_upload_or_submit_twice(self):
  self.runq();self.runq();self.assertEqual(self.uploads,['video','cover']);self.assertEqual(self.state['jobs']['a:1']['status'],'APPROVED')
 def test_append_reuses_project(self):
  self.state['bindings']['a']={'project_id':'pid'};self.remote['total_episodes']=1;self.state['jobs']={'a:2':self.job('a',2)};self.runq()
  self.assertIn(('distribution/add-episodes',{'project_id':'pid','video_urls':['https://example.invalid/video']}),self.calls);self.assertNotIn('cover',self.uploads)
 def test_missing_earlier_episode_blocks_later(self):
  self.state['jobs']['a:1']['status']='WAITING_MEDIA';self.state['jobs']['a:2']=self.job('a',2);self.runq();self.assertFalse(self.uploads)
 def test_pending_videos_allow_next_number_without_waiting(self):
  self.state['bindings']['a']={'project_id':'pid'};self.remote.update(total_episodes=1,status='approved',episodes=[{'episode_number':1,'status':'approved'}],pending_videos=[{'episode_number':2,'status':'pending_review'}]);self.state['jobs']={'a:3':self.job('a',3)}
  def append(action,**kw):
   if action=='distribution/add-episodes':
    self.calls.append((action,kw));return {'project_id':'pid','new_episodes':[{'episode_number':3}]}
   return self.call(action,**kw)
  q.process(self.state,self.config,append,lambda:None,self.upload)
  self.assertEqual(self.state['jobs']['a:3']['status'],'SUBMITTED');self.assertEqual(self.uploads,['video'])
 def test_timeout_and_restart_reconcile_without_resend(self):
  original=self.call
  def lost(action,**kw):
   result=original(action,**kw)
   if action=='distribution/publish':raise TimeoutError()
   return result
  q.process(self.state,self.config,lost,lambda:None,self.upload);self.assertEqual(self.state['jobs']['a:1']['status'],'SUBMISSION_UNKNOWN')
  before=len(self.uploads);self.runq();self.assertEqual(before,len(self.uploads));self.assertEqual(sum(a=='distribution/publish' for a,k in self.calls),1)
 def test_crash_during_submit_never_resends(self):
  self.state['jobs']['a:1']['status']='SUBMITTING';self.runq();self.assertEqual(self.state['jobs']['a:1']['status'],'SUBMISSION_UNKNOWN');self.assertFalse(self.uploads)
 def test_upload_failure_has_backoff(self):
  def bad(*a):raise TimeoutError()
  q.process(self.state,self.config,self.call,lambda:None,bad);self.assertEqual(self.state['jobs']['a:1']['status'],'UPLOAD_RETRY');self.runq();self.assertFalse(self.uploads)
 def test_different_works_same_episode_are_separate(self):
  self.config['works']['b']=dict(self.config['works']['a'],title='B');self.state['jobs']['b:1']=self.job('b',1)
  self.state['jobs']['a:1']['status']='WAITING_MEDIA';self.runq();self.assertEqual(self.state['jobs']['a:1']['status'],'WAITING_MEDIA');self.assertEqual(self.state['jobs']['b:1']['status'],'SUBMITTED')
 def test_existing_project_no_duplicate_creation(self):
  def existing(action,**kw):
   self.calls.append((action,kw));return {'projects':[{'title':'A','project_id':'existing'}],'total':1}
  q.process(self.state,self.config,existing,lambda:None,self.upload);self.assertFalse(self.uploads);self.assertEqual(self.state['bindings']['a']['candidates'][0]['project_id'],'existing')
 def test_unaccepted_media_not_enqueued(self):
  self.assertFalse(q.future_valid({'media_path':str(self.media),'media_sha256':q.sha(self.media)}))
 def test_rejected_and_pending_truthfully_recorded(self):
  self.state['bindings']['a']={'project_id':'pid'};self.state['jobs']['a:1']['status']='SUBMITTED';self.remote.update(total_episodes=1,status='pending_review',episodes=[{'episode_number':1,'status':'pending_review'}]);self.runq();self.assertEqual(self.state['jobs']['a:1']['status'],'PENDING_REVIEW')
  self.remote.update(status='rejected',episodes=[{'episode_number':1,'status':'rejected'}]);self.runq();self.assertEqual(self.state['jobs']['a:1']['status'],'REJECTED')
 def test_same_number_with_different_upload_is_number_collision(self):
  self.state['bindings']['a']={'project_id':'pid'};self.state['jobs']['a:1']['status']='SUBMITTED';self.state['jobs']['a:1']['uploaded']={'video':'https://v.example/session-a/originals/1.mp4'}
  self.remote.update(total_episodes=1,status='approved',episodes=[{'episode_number':1,'status':'approved','video_url':'https://v.example/session-b/originals/pid_1.mp4'}])
  self.runq();self.assertEqual(self.state['jobs']['a:1']['status'],'PLATFORM_NUMBER_COLLISION');self.assertEqual(self.state['jobs']['a:1']['conflict'],'REMOTE_EPISODE_MEDIA_MISMATCH')
 def test_actual_production_entry_calls_queue(self):
  import codex_production as cp
  with patch.dict('os.environ',{'X2C_RELEASE_CONFIG':'test-config'}),patch.object(q,'run_once',return_value={'status':'QUEUE_TICK'}) as run:
   self.assertEqual(cp.publish_next()['status'],'QUEUE_TICK');run.assert_called_once_with('test-config')
 def test_batch_order_and_limit(self):
  self.config['batch_size']=20;self.state['bindings']['a']={'project_id':'pid'}
  self.state['jobs']={f'a:{i}':self.job('a',i) for i in range(1,13)}
  def batchcall(action,**kw):
   if action=='distribution/add-episodes':
    self.calls.append((action,kw));return {'new_episodes':[{'episode_number':i} for i in range(1,len(kw['video_urls'])+1)]}
   return self.call(action,**kw)
  q.process(self.state,self.config,batchcall,lambda:None,self.upload)
  self.assertEqual(len(self.uploads),10);self.assertEqual(self.state['jobs']['a:10']['status'],'SUBMITTED');self.assertEqual(self.state['jobs']['a:11']['status'],'READY')
 def test_batch_lost_response_not_resent(self):
  self.config['batch_size']=10;self.state['bindings']['a']={'project_id':'pid'};self.state['jobs']['a:2']=self.job('a',2)
  def lost(action,**kw):
   if action=='distribution/add-episodes':self.calls.append((action,kw));raise TimeoutError()
   return self.call(action,**kw)
  q.process(self.state,self.config,lost,lambda:None,self.upload);self.runq()
  self.assertEqual(sum(a=='distribution/add-episodes' for a,k in self.calls),1)
  self.assertTrue(all(j['status']=='SUBMISSION_UNKNOWN' for j in self.state['jobs'].values()))
if __name__=='__main__':unittest.main()
