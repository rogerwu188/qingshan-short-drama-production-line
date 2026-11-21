"""Emit validated release manifests to the existing X2C queue; never upload."""
import contextlib,fcntl,hashlib,json,os,re,subprocess,tempfile
from pathlib import Path
from urllib.parse import urlparse

def read(p): return json.loads(Path(p).read_text())
def sha(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def require(ok,code):
 if not ok:raise ValueError(code)
def url(s,hosts=None):
 u=urlparse(str(s or ''));return u.scheme=='https' and bool(u.hostname) and (not hosts or any(u.hostname==h or u.hostname.endswith('.'+h) for h in hosts)) and not any(x in u.hostname for x in ('example','localhost'))
def atomic_new(p,d):
 content=json.dumps(d,ensure_ascii=False,sort_keys=True,indent=2)+'\n'
 if p.exists():
  require(read(p)==d,'EXISTING_MANIFEST_CONFLICT');return 'ALREADY_ENQUEUED'
 fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.'+p.name)
 try:
  with os.fdopen(fd,'w') as f:f.write(content);f.flush();os.fsync(f.fileno())
  os.replace(tmp,p)
 finally:
  with contextlib.suppress(FileNotFoundError):os.unlink(tmp)
 return 'ENQUEUED'
def validate(source,config,probe=None):
 work=source['work_id'];ep=source['episode'];require(work in config['works'] and type(ep)==int and ep>=67,'WORK_OR_EPISODE_INVALID')
 media=Path(source['media_path']);require(media.is_absolute() and media.is_file(),'MEDIA_MISSING');digest=sha(media)
 qa_path=Path(source['acceptance_receipt']);qa=read(qa_path)
 require(qa.get('status')=='PASS_FINAL_LOCK' and qa.get('final_sha256')==digest,'FINAL_ACCEPTANCE_MISMATCH')
 pub_path=Path(source['public_receipt']);pub=read(pub_path)
 if pub.get('status') in ('PUBLISHED_PUBLIC','PUBLISHED'):
  require(pub.get('work_id')==work and pub.get('episode')==ep and pub.get('media_sha256')==digest and pub.get('visibility')=='public','PUBLIC_RECEIPT_MISMATCH');public_url=pub.get('url')
 elif pub.get('status')=='PUBLIC':
  require(work=='qingshan' and pub.get('episode')==f'E{ep}' and pub.get('sha256')==digest,'LEGACY_PUBLIC_RECEIPT_MISMATCH')
  require(Path(pub.get('source_video','')).resolve()==media.resolve(),'PUBLIC_SOURCE_FILE_MISMATCH');public_url=pub.get('public_url')
 else:raise ValueError('NOT_PUBLIC')
 require(pub.get('platform') in ('youtube','douyin'),'PUBLIC_PLATFORM_INVALID')
 require(url(public_url,('youtube.com','youtu.be') if pub['platform']=='youtube' else ('douyin.com',)),'PUBLIC_URL_INVALID')
 require(url(source.get('cover_url')) and bool(str(source.get('title','')).strip()),'TITLE_OR_COVER_MISSING')
 if probe is None:
  probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','json',str(media)],text=True))
 duration=float(probe['format']['duration']);require(duration>0,'DURATION_INVALID')
 normalized={'work_id':work,'episode':ep,'media_sha256':digest,'visibility':'public','status':'PUBLISHED_PUBLIC','url':public_url,'platform':pub['platform'],'source_receipt':str(pub_path.resolve()),'source_receipt_sha256':sha(pub_path)}
 return {'work_id':work,'episode':ep,'title':source['title'],'media_path':str(media.resolve()),'media_sha256':digest,'file_size':media.stat().st_size,'duration_seconds':duration,'cover_url':source['cover_url'],'source_url':public_url,'acceptance_receipt':str(qa_path.resolve()),'acceptance_receipt_sha256':sha(qa_path)},normalized

def emit_runtime(runtime):
 runtime=Path(runtime);settings_path=runtime/'distribution/x2c_outbox_config.json'
 if not settings_path.is_file():return None
 settings=read(settings_path);config=read(settings['queue_config']);out=Path(config['accepted_manifest_dir']);out.mkdir(parents=True,exist_ok=True)
 receipts=runtime/'distribution/x2c_public_receipts';receipts.mkdir(parents=True,exist_ok=True)
 results=[]
 with (out/'.producer.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  sources=[]
  for p in (runtime/'distribution/release_sources').glob('*.json'):
   try:sources.append((read(p),p))
   except (ValueError,OSError):results.append({'source':str(p),'status':'BLOCKED','reason':'SOURCE_INVALID'})
  for source,p in sorted(sources,key=lambda x:(str(x[0].get('work_id')),x[0].get('episode',0))):
   try:
    row,pub=validate(source,config)
    state=read(config['state_path']);jobs=list(state.get('jobs',{}).values())
    later=[j for j in jobs if j.get('work_id')==row['work_id'] and j.get('original_episode',0)>row['episode']]
    existing=state.get('jobs',{}).get(f"{row['work_id']}:{row['episode']}")
    require(not later or bool(existing),'OUT_OF_ORDER_REQUIRES_COORDINATION')
    require(not existing or not existing.get('sha256') or existing['sha256']==row['media_sha256'],'QUEUE_MEDIA_CONFLICT')
    pr=receipts/f"{row['work_id']}-E{row['episode']:03}.json";atomic_new(pr,pub);row['public_receipt']=str(pr)
    status=atomic_new(out/f"{row['work_id']}-E{row['episode']:03}.json",row)
    results.append({'episode':row['episode'],'work_id':row['work_id'],'status':status})
   except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:results.append({'source':str(p),'status':'BLOCKED','reason':str(exc)[:180]})
 return {'status':'OUTBOX_CHECKED','results':results,'uploads':0}
if __name__=='__main__':
 import argparse
 ap=argparse.ArgumentParser();ap.add_argument('--runtime',required=True);a=ap.parse_args();print(json.dumps(emit_runtime(a.runtime),ensure_ascii=False))
