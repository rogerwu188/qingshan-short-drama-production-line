"""Whole-batch prompt preparation barrier, independent of remote media waits.

No generation, automatic QA approval, transaction mutation or model rewriting.
Planned prompt QA is distinct from final exact-reference/provider admission.
"""
import hashlib
import json
import os
from pathlib import Path

ARTIFACTS=('keyframe_prompt','video_prompt','prompt_qa')

def runtime_root(root=None):
    """The deployment's runtime root: NALU_RUNTIME_ROOT, else the engine's deployment pin
    (``<engine>/.nalu_deployment.json`` runtime_root, written once by ``nalu_paths.py pin``).

    The pipeline exports NALU_RUNTIME_ROOT, but an agent running an engine tool by hand does not:
    device 1101 E27 S6 (2026-11-24) — the keyframe finalization attach tool then read only the
    engine policy, where the runtime-registered E27 execution does not exist.  Every reader of the
    policy resolves the same root this way, whichever shell starts it.
    """
    runtime=os.environ.get('NALU_RUNTIME_ROOT','').strip()
    if runtime:
        return Path(runtime)
    if root is None or os.environ.get('NALU_IGNORE_DEPLOYMENT_PIN')=='1':
        return None
    try:
        value=(json.loads((Path(root)/'.nalu_deployment.json').read_text(encoding='utf-8')) or {}).get('runtime_root')
    except (OSError,ValueError,TypeError,AttributeError):
        return None
    return Path(str(value)).expanduser() if value else None

def _trusted_roots(root):
    roots=[Path(root).resolve()]
    runtime=runtime_root(root)
    if runtime: roots.append(runtime.resolve())
    return roots

def _trusted_path(root, value):
    raw=Path(str(value or ''))
    path=(raw if raw.is_absolute() else Path(root)/raw).resolve()
    if not any(path.is_relative_to(base) for base in _trusted_roots(root)):
        return None
    return path

POLICY_RELPATH = Path('workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json')


def policy_candidates(root):
    """Where the policy may live, in the order the gate trusts them.

    Prefer an isolated runtime policy when one is explicitly configured; this prevents a candidate
    episode batch from mutating or accidentally inheriting the shared engine's historical
    execution registration.  The engine copy and the shipped template are read-only fallbacks.
    """
    root=Path(root)
    candidates=[]
    runtime=runtime_root(root)
    if runtime:
        candidates.append(runtime/POLICY_RELPATH)
    candidates.extend([root/POLICY_RELPATH, root/'configs/EPISODE_PROMPT_BATCH_POLICY.json'])
    return candidates


def resolve_policy_path(root):
    """The policy the gate reads: the first candidate that exists, else the shipped template."""
    candidates=policy_candidates(root)
    return next((path for path in candidates if path.exists()), candidates[-1])


def registration_write_path(root):
    """Where a new registration is written.  A registration is per-episode runtime state, so with a
    runtime root configured it goes there — never into the engine clone, where it left a tracked
    file dirty after every pipeline run.  Without one, the engine path is the only place it can go."""
    return policy_candidates(root)[0]


def require_generation_batch(task, root, *, artifact_kind='video_prompt'):
    """Call after bound-transaction recovery, before uploads or new intent.

    Project policy is authoritative; omitting a manifest flag cannot opt out.
    Reusable character assets without an episode are outside episode batches.
    """
    root=Path(root)
    policy_path = resolve_policy_path(root)
    if not policy_path.exists():
        return {'status':'NOT_REQUIRED','failures':[]}
    policy=json.loads(policy_path.read_text())
    episode=str(task.get('episode') or '')
    if not episode and not str(task.get('task_key','')).startswith('E'):
        return {'status':'NOT_EPISODE_TASK','failures':[]}
    execution=str(task.get('execution_id') or '')
    if not execution:
        for prefix,value in policy.get('task_key_execution_prefixes',{}).items():
            if str(task.get('task_key','')).startswith(prefix):
                execution=value;break
    config=(policy.get('executions') or {}).get(execution)
    if not config:
        raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:EXECUTION_NOT_REGISTERED')
    uid=task.get('unit_id') or task.get('shot_id')
    uid=(config.get('unit_aliases') or {}).get(uid,uid)
    # A keyframe task's own (re-materialised) keyframe prompt is judged by the finalization-receipt check below,
    # not as batch staleness -- otherwise FINAL_PROMPT_NOT_BOUND_TO_BATCH could never be reached for it.
    own_shot=str(task.get('shot_id') or '') if artifact_kind=='keyframe_prompt' else ''
    result=evaluate(root,{**config,'required':True},execution_id=execution,unit_id=uid,own_keyframe_shot=own_shot)
    if result['status']!='PASS':
        raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:'+','.join(result['failures']))
    report=json.loads((root/config['manifest_ref']).read_text())
    row=next(r for r in report['rows'] if r['unit_id']==uid)
    if row.get('mode') == 'REUSE_EXISTING_MEDIA':
        raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:REUSE_ROW_CANNOT_GENERATE')
    planned=row[artifact_kind]['sha256']
    actual=task.get('prompt_sha256')
    if actual!=planned:
        # Only an explicitly reviewed late materialization may differ from
        # the batch-approved text (e.g. real-tail reference token binding).
        ref=task.get('prompt_batch_finalization') or {}
        path=_trusted_path(root,ref.get('path',''))
        if path is None or not path.is_file() or digest(path)!=ref.get('sha256'):
            raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:FINAL_PROMPT_NOT_BOUND_TO_BATCH')
        qa=json.loads(path.read_text())
        expected={'status':'PASS','execution_id':execution,'unit_id':uid,'artifact_kind':artifact_kind,
                  'planned_prompt_sha256':planned,'final_prompt_sha256':actual,
                  'scope':'INCREMENTAL_EXACT_MATERIALIZATION_QA'}
        if not actual or any(qa.get(k)!=v for k,v in expected.items()):
            raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:FINALIZATION_QA_MISMATCH')
    return result

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def _reuse_failures(root, row, execution_id):
    """Validate an existing asset, never grant it a new generation permission.

    Historical admission is retained, not re-labelled as a fresh visual review.
    Repair-context continuity must be reviewed separately against this exact asset.
    """
    uid = row['unit_id']
    parent = row.get('parent_unit_id') or uid
    refs = row.get('reuse_evidence') or {}
    found = {}
    failures = []
    for name in ('media', 'assembly_receipt', 'admission_result', 'continuity_review'):
        ref = refs.get(name) or {}
        path = _trusted_path(root, ref.get('path'))
        if path is None or not path.is_file() or digest(path) != ref.get('sha256'):
            failures.append(f'MISSING_OR_STALE_REUSE_EVIDENCE:{uid}:{name}')
        else:
            found[name] = path
    if not all(name in found for name in ('media', 'assembly_receipt', 'admission_result')):
        return failures
    media_sha = refs['media']['sha256']
    assembly = json.loads(found['assembly_receipt'].read_text())
    admission = json.loads(found['admission_result'].read_text())
    matching_tasks = [t for t in assembly.get('tasks', [])
                      if t.get('source_id') == parent and t.get('sha256') == media_sha
                      and _trusted_path(root, t.get('output_path')) == found['media']
                      and t.get('status') == 'qa_pass']
    if (assembly.get('unit_id') != parent
            or assembly.get('downstream_status') != 'ADMITTED_FOR_ASSEMBLY'
            or len(matching_tasks) != 1
            or _trusted_path(root, assembly.get('admission_result')) != found['admission_result']):
        failures.append(f'REUSE_ASSEMBLY_BINDING_INVALID:{uid}')
    if (admission.get('status') != 'ADMITTED'
            or admission.get('downstream_status') != 'ADMITTED_FOR_ASSEMBLY'
            or admission.get('asset_sha256') != media_sha
            or _trusted_path(root, admission.get('asset_path')) != found['media']
            or admission.get('failures')):
        failures.append(f'REUSE_PRIOR_ADMISSION_INVALID:{uid}')
    if 'continuity_review' not in found:
        return failures
    review = json.loads(found['continuity_review'].read_text())
    expected = {'status': 'PASS', 'execution_id': execution_id, 'unit_id': parent,
                'media_sha256': media_sha, 'scope': 'REPAIR_CONTEXT_CONTINUITY',
                'cross_unit_continuity_checked': True}
    if (any(review.get(k) != v for k, v in expected.items())
            or not review.get('reviewer') or not review.get('observation')):
        failures.append(f'REUSE_CONTEXT_REVIEW_MISSING:{uid}')
    # Bind the review to its actual context inputs, not only to historical media.
    context_refs = review.get('context_refs') or []
    if not context_refs:
        failures.append(f'REUSE_CONTEXT_INPUTS_MISSING:{uid}')
    for ref in context_refs:
        path = _trusted_path(root, ref.get('path'))
        if path is None or not path.is_file() or digest(path) != ref.get('sha256'):
            failures.append(f'REUSE_CONTEXT_INPUT_STALE:{uid}')
    return failures

#: INCREMENTAL_KEYFRAME_FINALIZATION (Mac line L03 E03, 2026-12-09): a registered keyframe prompt file is
#: re-materialised IN PLACE (Q1 redo revision, an own keyframe, the scene still binding), so one changed still
#: used to stale EVERY row of the batch (MISSING_OR_STALE_ARTIFACT x11) and blocked every image and video submit
#: until a whole prepare + 11-unit re-review Codex round (L03 E03: 4 such rounds, ~25 credits).  The batch keeps
#: the reviewed planned bytes in ``<batch dir>/keyframe_prompt_batch_planned/<sha256>.txt`` (prompt_batch_register)
#: and a changed keyframe prompt stays valid for the batch only when an INCREMENTAL_EXACT_MATERIALIZATION_QA receipt
#: (attach_keyframe_prompt_batch_finalization.py, a reviewer read the planned->final diff) binds exactly the
#: registered planned sha to the bytes now on disk.  An unreviewed change is still refused.
PLANNED_SNAPSHOT_DIR='keyframe_prompt_batch_planned'
FINALIZATION_RECEIPT_DIR='keyframe_prompt_batch_finalization'

def planned_snapshot_path(batch_manifest_path, sha256):
    return Path(batch_manifest_path).parent/PLANNED_SNAPSHOT_DIR/f'{sha256}.txt'

def reviewed_keyframe_change(root, config, *, execution_id, ref, current_sha):
    """The finalization receipt that reviewed this registered keyframe prompt's change to ``current_sha``, or None."""
    try:
        receipt_dir=_trusted_path(root, str(Path(config['manifest_ref']).parent/FINALIZATION_RECEIPT_DIR))
    except (KeyError,TypeError):
        return None
    if receipt_dir is None or not receipt_dir.is_dir() or not ref.get('sha256') or not current_sha:
        return None
    for path in sorted(receipt_dir.glob('*.json')):
        try:
            qa=json.loads(path.read_text())
        except (OSError,ValueError):
            continue
        if (isinstance(qa,dict) and qa.get('status')=='PASS' and qa.get('execution_id')==execution_id
                and qa.get('artifact_kind')=='keyframe_prompt'
                and qa.get('scope')=='INCREMENTAL_EXACT_MATERIALIZATION_QA'
                and qa.get('planned_prompt_sha256')==ref['sha256'] and qa.get('final_prompt_sha256')==current_sha
                and (not ref.get('shot_id') or qa.get('shot_id')==ref.get('shot_id'))):
            return path
    return None

def evaluate(root, config, *, execution_id, unit_id, own_keyframe_shot=''):
    if not config or not config.get('required'):
        return {'status':'NOT_REQUIRED','failures':[]}
    failures=[]
    scope=config.get('unit_ids') or []
    if not scope or len(scope)!=len(set(scope)):
        failures.append('INVALID_BATCH_SCOPE')
    if unit_id not in scope:
        failures.append('UNIT_OUTSIDE_APPROVED_BATCH_SCOPE')
    rows=[]
    try:
        report=json.loads((Path(root)/config['manifest_ref']).read_text())
        if report.get('execution_id')!=execution_id:failures.append('BATCH_EXECUTION_MISMATCH')
        rows=report['rows']
        ids=[r['unit_id'] for r in rows]
        if len(ids)!=len(set(ids)) or set(ids)!=set(scope):failures.append('INCOMPLETE_OR_DUPLICATE_BATCH')
        for row in rows:
            uid=row['unit_id'];found={}
            if row.get('mode') == 'REUSE_EXISTING_MEDIA':
                failures.extend(_reuse_failures(root, row, execution_id))
                continue
            if row.get('mode', 'GENERATE') != 'GENERATE':
                failures.append(f'UNKNOWN_BATCH_ROW_MODE:{uid}')
                continue
            for name in ARTIFACTS:
                ref=row.get(name) or {}
                path=_trusted_path(root, ref.get('path',''))
                if path is None:
                    failures.append(f'ARTIFACT_OUTSIDE_PROJECT:{uid}:{name}');continue
                if not path.is_file() or not ref.get('sha256'):
                    failures.append(f'MISSING_OR_STALE_ARTIFACT:{uid}:{name}');continue
                if digest(path)!=ref['sha256']:
                    # INCREMENTAL_KEYFRAME_FINALIZATION: a keyframe prompt changed in place is still this batch's
                    # reviewed text when the change itself was reviewed (receipt), or when it is the keyframe task
                    # being submitted (require_generation_batch then demands that receipt for its exact bytes)
                    changed_ok=(name=='keyframe_prompt' and (
                        (own_keyframe_shot and ref.get('shot_id')==own_keyframe_shot)
                        or reviewed_keyframe_change(root,config,execution_id=execution_id,ref=ref,
                                                    current_sha=digest(path)) is not None))
                    if not changed_ok:
                        failures.append(f'MISSING_OR_STALE_ARTIFACT:{uid}:{name}');continue
                found[name]=path
            if len(found)!=len(ARTIFACTS):continue
            qa=json.loads(found['prompt_qa'].read_text())
            if qa.get('status')!='PASS' or qa.get('unit_id')!=uid or qa.get('execution_id')!=execution_id:
                failures.append(f'PROMPT_QA_NOT_PASS:{uid}')
            for name in ('keyframe_prompt','video_prompt'):
                if qa.get(name+'_sha256')!=row[name]['sha256']:
                    failures.append(f'QA_INPUT_MISMATCH:{uid}:{name}')
            # A future real frame may be unresolved, but never represented as
            # observed. Its immutable identity is checked at exact submission.
            if qa.get('scope')!='PLANNED_PROMPTS_AND_CROSS_UNIT_CONTINUITY':
                failures.append(f'QA_SCOPE_MISSING:{uid}')
            if not qa.get('cross_unit_continuity_checked'):
                failures.append(f'CROSS_UNIT_QA_MISSING:{uid}')
    except (OSError,ValueError,KeyError,TypeError) as exc:
        failures.append('BATCH_EVIDENCE_UNAVAILABLE:'+type(exc).__name__)
    return {'status':'PASS' if not failures else 'HOLD','failures':failures,
            'prepared_scope_count':len(rows),'required_scope_count':len(scope),
            'preparation_allowed':True,'not_final_reference_admission':True}
