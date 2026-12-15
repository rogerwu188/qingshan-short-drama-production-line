#!/usr/bin/env python3
"""Manifest-only X2C queue. No generation or other-channel publishing.

Uncertain mutations are never retried. A single configured host owns the queue.
A future release needs a PASS_FINAL_LOCK receipt bound to the final SHA and a
public channel receipt; finding an MP4 is never sufficient.
"""
from __future__ import annotations
import argparse,contextlib,fcntl,hashlib,json,os,socket,time,urllib.request,urllib.error
from pathlib import Path
API='https://ukbyfmmerxhlghlhbxtz.supabase.co/functions/v1/open-api'

def sha(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()

def read(path,default=None):
 try:return json.loads(Path(path).read_text())
 except FileNotFoundError:return default

def atomic(path,obj):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 temp=path.with_suffix('.tmp');temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2));os.replace(temp,path)

def api(action,key,**data):
 req=urllib.request.Request(API,data=json.dumps(dict(action=action,**data),ensure_ascii=False).encode(),headers={'X-API-Key':key,'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=60) as f:result=json.load(f)
 if not result.get('success'):raise ValueError('PLATFORM_REJECTED')
 return result

def future_valid(row):
 try:
  qa=read(row['acceptance_receipt']);pub=read(row['public_receipt'])
  return (sha(row['acceptance_receipt'])==row['acceptance_receipt_sha256']
   and qa.get('status')=='PASS_FINAL_LOCK' and qa.get('final_sha256')==row['media_sha256']
   and sha(row['media_path'])==row['media_sha256']
   and pub.get('work_id')==row['work_id'] and pub.get('episode')==row['episode']
   and pub.get('media_sha256')==row['media_sha256'] and pub.get('visibility')=='public'
   and pub.get('status') in ('PUBLISHED_PUBLIC','PUBLISHED') and bool(pub.get('url')))
 except (KeyError,TypeError,OSError,ValueError):return False

def ingest(state,config):
 rows=read(config['historical_manifest'],{}).get('episodes',[])
 incoming=[]
 for r in rows:
  if r.get('selected_for_import') and r.get('source_visibility')=='公开':incoming.append(dict(r,origin='historical_public'))
 for path in sorted(Path(config['accepted_manifest_dir']).glob('*.json')):
  r=read(path,{})
  if future_valid(r):incoming.append(dict(r,origin='formal_acceptance'))
  else:state.setdefault('blocked_manifests',{})[str(path)]='FORMAL_ACCEPTANCE_OR_PUBLIC_RECEIPT_INVALID'
 for r in incoming:
  work=r.get('work_id');ep=r.get('episode')
  if work not in config['works'] or not isinstance(ep,int) or ep<1:continue
  key=f'{work}:{ep}'
  metadata=read(Path(config['media_root'])/work/f'E{ep:02d}.json',{})
  if metadata and str(metadata.get('source_video_id'))==str(r.get('source_video_id')):r.update(metadata)
  old=state['jobs'].get(key)
  if old:
   if old.get('sha256') and r.get('media_sha256') and old['sha256']!=r['media_sha256']:
    old['conflict']='DIFFERENT_MEDIA_SHA_FOR_SAME_EPISODE';continue
   if old['status']!='WAITING_MEDIA':continue
  target=r.get('target_episode_number')
  if not target:
   target=1+max([j['target'] for j in state['jobs'].values() if j['work_id']==work]+[0])
  media=r.get('media_path');digest=r.get('media_sha256')
  valid=bool(media and digest and Path(media).is_file() and sha(media)==digest)
  state['jobs'][key]={'work_id':work,'original_episode':ep,'target':target,'source_url':r.get('source_url'),'source_video_id':r.get('source_video_id'),'title':r.get('title'),'cover_url':r.get('cover_url'),'media_path':media,'sha256':digest,'duration_seconds':r.get('duration_seconds'),'file_size':r.get('file_size'),'origin':r['origin'],'status':'READY' if valid else 'WAITING_MEDIA','attempts':0}

def all_projects(call):
 out=[];page=1
 while True:
  data=call('distribution/list',page=page,page_size=100);batch=data.get('projects',[])
  out.extend(batch)
  if len(out)>=data.get('total',len(out)):return out
  if not batch:raise ValueError('INCOMPLETE_REMOTE_LIST')
  page+=1

def uploaded_file(call,path,file_type,job,save):
 path=Path(path);u=call('distribution/upload-url',files=[{'file_type':file_type,'file_name':path.name,'content_type':'video/mp4' if file_type=='video' else 'image/jpeg'}])
 upload=u['uploads'][0]
 job.setdefault('upload_intents',[]).append({'type':file_type,'public_url':upload['public_url'],'session_id':u.get('upload_session_id')});save()
 request=urllib.request.Request(upload['upload_url'],data=path.read_bytes(),headers={k:v for k,v in upload.get('upload_headers',{}).items() if k.lower()!='host'},method=upload.get('upload_method','PUT'))
 with urllib.request.urlopen(request,timeout=60) as response:
  if not 200<=response.status<300:raise ValueError('UPLOAD_REJECTED')
 job.setdefault('uploaded',{})[file_type]=upload['public_url'];save()
 return upload['public_url']

def reconcile(work_id,binding,state,call):
 remote=call('distribution/query',project_id=binding['project_id']);binding['remote']=remote;binding['last_query']=time.time()
 episodes=remote.get('episodes',[])+remote.get('pending_videos',[])
 for job in state['jobs'].values():
  if job['work_id']!=work_id:continue
  if job['status']=='SUBMITTING':job['status']='SUBMISSION_UNKNOWN'
  if job['status']=='SUBMISSION_UNKNOWN':
   expected_url=job.get('uploaded',{}).get('video')
   expected_prefix=expected_url.split('/originals/',1)[0] if expected_url else None
   by_media=[e for e in episodes if expected_prefix and e.get('video_url','').split('/originals/',1)[0]==expected_prefix]
   if len(by_media)==1:
    e=by_media[0]
    job.update(status='PLATFORM_NUMBER_COLLISION',conflict='REMOTE_EPISODE_MEDIA_ASSIGNED_TO_DIFFERENT_NUMBER',remote_episode=e,remote_episode_number=e.get('episode_number'),remote_media_url=e.get('video_url'))
   else:
    job['reconciliation']='REMOTE_QUERY_RECORDED_FINGERPRINT_CONFIRMATION_REQUIRED'
   continue
  if job['status'] not in ('SUBMITTED','PENDING_REVIEW','APPROVED','REJECTED'):continue
  matches=[e for e in episodes if e.get('episode_number')==job['target']]
  if len(matches)==1:
   e=matches[0];job.update(remote_episode=e,episode_id=e.get('episode_id') or e.get('id'),project_id=binding['project_id'])
   # The add-episodes API currently numbers from approved episodes and can
   # overwrite/re-route pending episodes.  A matching number is insufficient:
   # bind the remote object to the upload session (the URL prefix before
   # /originals/) before calling it approved.  Never try to repair this by
   # submitting again; preserve the evidence for platform-side correction.
   expected_url=job.get('uploaded',{}).get('video')
   actual_url=e.get('video_url')
   if expected_url and actual_url:
    expected_prefix=expected_url.split('/originals/',1)[0]
    actual_prefix=actual_url.split('/originals/',1)[0]
    if expected_prefix!=actual_prefix:
     job['status']='PLATFORM_NUMBER_COLLISION'
     job['conflict']='REMOTE_EPISODE_MEDIA_MISMATCH'
     job['remote_media_url']=actual_url
     continue
   status=e.get('status') or remote.get('status')
   job['remote_status']=status
   if status=='approved' and remote.get('status')=='approved':job['status']='APPROVED'
   elif status=='rejected':job['status']='REJECTED'
   elif status in ('pending_review','processing'):job['status']='PENDING_REVIEW'
  elif job['status'] in ('SUBMITTED','PENDING_REVIEW','APPROVED'):
   job['status']='PLATFORM_EPISODE_MISSING'
   job['conflict']='REMOTE_EPISODE_NOT_PRESENT'
 return remote

def append_batch(batch,binding,call,save,upload,now):
 urls=[]
 for job in batch:
  if sha(job['media_path'])!=job['sha256']:
   job['status']='MEDIA_CHANGED';save();return
  try:
   job['attempts']+=1;job['status']='UPLOADING';save()
   url=job.get('uploaded',{}).get('video') or upload(call,job['media_path'],'video',job,save)
   job.setdefault('uploaded',{})['video']=url;job['status']='READY';save();urls.append(url)
  except Exception as exc:
   job.update(status='UPLOAD_RETRY',last_error=type(exc).__name__,retry_after=now+min(3600,60*2**min(job['attempts'],5)));save();return
 payload={'project_id':binding['project_id'],'video_urls':urls}
 for job in batch:job.update(status='SUBMITTING',action='distribution/add-episodes',request=payload,submitted_at=time.time())
 save()
 try:receipt=call('distribution/add-episodes',**payload)
 except Exception as exc:
  for job in batch:job.update(status='SUBMISSION_UNKNOWN',last_error=type(exc).__name__)
  save();return
 numbers=[e.get('episode_number') for e in receipt.get('new_episodes',[])]
 expected=[j['target'] for j in batch]
 for job in batch:
  job.update(status='SUBMITTED' if numbers==expected else 'SUBMISSION_UNKNOWN',receipt=receipt,project_id=binding['project_id'])
  if numbers!=expected:job['conflict']='UNEXPECTED_REMOTE_EPISODE_NUMBER'
 save()

def process(state,config,call,save,upload=uploaded_file):
 now=time.time()
 for work_id,spec in config['works'].items():
  binding=state['bindings'].setdefault(work_id,{})
  if binding.get('release_blocked'):
   continue
  jobs=sorted([j for j in state['jobs'].values() if j['work_id']==work_id],key=lambda j:j['target'])
  for j in jobs:
   if j['status']=='SUBMITTING':j['status']='SUBMISSION_UNKNOWN'
   elif j['status']=='UPLOADING':j['status']='UPLOAD_RETRY'
  if any(j['status']=='SUBMISSION_UNKNOWN' for j in jobs) and not binding.get('project_id'):
   binding['reconciliation_candidates']=[p for p in all_projects(call) if p.get('title')==spec['title']];save();continue
  if binding.get('project_id'):
   remote=reconcile(work_id,binding,state,call);save()
   if any(j['work_id']==work_id and j.get('status') in ('PLATFORM_NUMBER_COLLISION','PLATFORM_EPISODE_MISSING') for j in jobs) and not binding.get('user_acknowledged_numbering_conflict'):
    binding['blocked']='PLATFORM_NUMBERING_CONFLICT_REQUIRES_MANUAL_RECONCILIATION'
    save();continue
   if remote.get('status') in ('rejected','archived'):continue
   if any(j['status']=='SUBMISSION_UNKNOWN' for j in jobs):continue
   remote_numbers=[e.get('episode_number') for e in remote.get('episodes',[])+remote.get('pending_videos',[])]
   expected=max([int(remote.get('total_episodes',0))]+[n for n in remote_numbers if isinstance(n,int)])+1
  else:
   existing=[p for p in all_projects(call) if p.get('title')==spec['title']]
   if existing:
    binding['conflict']='EXISTING_REMOTE_PROJECT_REQUIRES_VERSION_RECONCILIATION';binding['candidates']=existing;save();continue
   expected=1
  job=next((j for j in jobs if j['target']==expected),None)
  if not job or job['status'] not in ('READY','UPLOAD_RETRY') or job.get('conflict') or job.get('retry_after',0)>now:continue
  batch=[]
  if binding.get('project_id'):
   for target in range(expected,expected+min(10,max(1,int(config.get('batch_size',1))))):
    candidate=next((j for j in jobs if j['target']==target),None)
    if not candidate or candidate['status'] not in ('READY','UPLOAD_RETRY') or candidate.get('conflict') or candidate.get('retry_after',0)>now:break
    batch.append(candidate)
  if len(batch)>1:
   append_batch(batch,binding,call,save,upload,now);continue
  if sha(job['media_path'])!=job['sha256']:job['status']='MEDIA_CHANGED';save();continue
  try:
   job['attempts']+=1;job['status']='UPLOADING';save()
   video=job.get('uploaded',{}).get('video') or upload(call,job['media_path'],'video',job,save)
   if binding.get('project_id'):
    action='distribution/add-episodes';payload={'project_id':binding['project_id'],'video_urls':[video]}
   else:
    categories=call('distribution/categories',lang='zh')['categories']
    if not any(c['id']==spec['category_id'] and c.get('target_language')=='zh' for c in categories):raise ValueError('INVALID_CATEGORY')
    cover=job.get('uploaded',{}).get('cover') or upload(call,spec['cover_path'],'cover',job,save)
    action='distribution/publish';payload={'title':spec['title'],'description':spec['description'],'category_id':spec['category_id'],'cover_url':cover,'video_urls':[video],'enable_prediction':False}
  except Exception as exc:
   job.update(status='UPLOAD_RETRY',last_error=type(exc).__name__,retry_after=now+min(3600,60*2**min(job['attempts'],5)));save();continue
  job.update(status='SUBMITTING',action=action,request=payload,submitted_at=time.time());save()
  try:receipt=call(action,**payload)
  except Exception as exc:
   job.update(status='SUBMISSION_UNKNOWN',last_error=type(exc).__name__);save();continue
  binding['project_id']=receipt.get('project_id') or binding.get('project_id')
  returned=receipt.get('episodes') if action.endswith('/publish') else receipt.get('new_episodes')
  returned=returned or []
  job.update(status='SUBMITTED',receipt=receipt,project_id=binding['project_id'])
  if len(returned)!=1 or returned[0].get('episode_number')!=job['target']:
   job['status']='SUBMISSION_UNKNOWN';job['conflict']='UNEXPECTED_REMOTE_EPISODE_NUMBER'
  save()

def run_once(config_path):
 config=read(config_path);statepath=Path(config['state_path'])
 if socket.gethostname()!=config['submitter_host']:return {'status':'BLOCKED','reason':'NOT_DESIGNATED_SUBMITTER'}
 statepath.parent.mkdir(parents=True,exist_ok=True)
 with statepath.with_suffix('.lock').open('a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:return {'status':'BUSY'}
  state=read(statepath,{'schema':'x2c.release.queue.v1','jobs':{},'bindings':{}})
  save=lambda:atomic(statepath,state)
  ingest(state,config);save()
  key=Path(config['credential_path']).expanduser().read_text().strip()
  call=lambda action,**data:api(action,key,**data)
  try:process(state,config,call,save)
  except Exception as e:state['last_error']=type(e).__name__
  state['last_run']=time.time();save()
  counts={}
  for j in state['jobs'].values():counts[j['status']]=counts.get(j['status'],0)+1
  return {'status':'QUEUE_TICK','counts':counts}

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);a=p.parse_args();print(json.dumps(run_once(a.config),ensure_ascii=False))
