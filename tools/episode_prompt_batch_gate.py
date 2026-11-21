"""Whole-batch prompt preparation barrier, independent of remote media waits.

No generation, automatic QA approval, transaction mutation or model rewriting.
Planned prompt QA is distinct from final exact-reference/provider admission.
"""
import hashlib
import json
import os
from pathlib import Path

ARTIFACTS=('keyframe_prompt','video_prompt','prompt_qa')
S5_REPAIR_SCOPE='S5_EXECUTION_REPAIR'

def context_digest(rows):
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()

def _trusted_roots(root):
    roots=[Path(root).resolve()]
    runtime=os.environ.get('NALU_RUNTIME_ROOT','').strip()
    if runtime: roots.append(Path(runtime).resolve())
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
    runtime_root=os.environ.get('NALU_RUNTIME_ROOT','').strip()
    if runtime_root:
        candidates.append(Path(runtime_root)/POLICY_RELPATH)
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
        if task.get('s5_execution_repair') is not None:
            raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:S5_REPAIR_EXECUTION_NOT_REGISTERED')
        return {'status':'NOT_REQUIRED','failures':[]}
    policy=json.loads(policy_path.read_text())
    episode=str(task.get('episode') or '')
    if not episode and not str(task.get('task_key','')).startswith('E'):
        return {'status':'NOT_EPISODE_TASK','failures':[]}
    execution=str(task.get('execution_id') or '')
    repair_marker=task.get('s5_execution_repair')
    if repair_marker is not None:
        mapped=(policy.get('s5_repair_plan_executions') or {}).get(
            repair_marker.get('sha256') if isinstance(repair_marker,dict) else None)
        if not mapped or (execution and execution!=mapped):
            raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:S5_REPAIR_EXECUTION_NOT_REGISTERED')
        execution=mapped
    if not execution:
        for prefix,value in policy.get('task_key_execution_prefixes',{}).items():
            if str(task.get('task_key','')).startswith(prefix):
                execution=value;break
    config=(policy.get('executions') or {}).get(execution)
    if not config:
        raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:EXECUTION_NOT_REGISTERED')
    scoped=(config.get('execution_scope') or {}).get('kind')==S5_REPAIR_SCOPE
    if scoped or repair_marker is not None:
        scope=config.get('execution_scope') or {}
        if (not scoped or artifact_kind!='keyframe_prompt'
                or task.get('tool_type')!='image_generation' or task.get('image_purpose')!='SHOT_KEYFRAME'
                or episode!=scope.get('episode') or not isinstance(repair_marker,dict)
                or {k:repair_marker.get(k) for k in ('path','sha256')}!=scope.get('repair_plan_ref')
                or task.get('task_key') not in scope.get('selected_task_keys',[])):
            raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:S5_REPAIR_TASK_OUTSIDE_SCOPE')
        # Re-read real failed QA, source/old/new SHAs and durable history at the
        # new-POST boundary. A registration or context row is not permission.
        try:
            from tools.s5_keyframe_repair import validate_execution_task
        except ModuleNotFoundError:  # Direct tools/*.py CLI without repository PYTHONPATH.
            from s5_keyframe_repair import validate_execution_task
        validate_execution_task(task,root)
    uid=task.get('unit_id') or task.get('shot_id')
    uid=(config.get('unit_aliases') or {}).get(uid,uid)
    result=evaluate(root,{**config,'required':True},execution_id=execution,unit_id=uid)
    if result['status']!='PASS':
        raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:'+','.join(result['failures']))
    report=json.loads((root/config['manifest_ref']).read_text())
    row=next(r for r in report['rows'] if r['unit_id']==uid)
    if row.get('mode') == 'REUSE_EXISTING_MEDIA':
        raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:REUSE_ROW_CANNOT_GENERATE')
    planned=row[artifact_kind]['sha256']
    actual=task.get('prompt_sha256')
    if scoped and (row.get('task_key')!=task.get('task_key') or actual!=planned):
        raise ValueError('WHOLE_BATCH_PROMPT_QA_REQUIRED:S5_REPAIR_EXACT_TASK_MISMATCH')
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

def _s5_repair_external_path(root, scope, ref, *, kind):
    """Exact author files already bound by the trusted execution manifest.

    Never add the author's workspace directory as a trusted root. QA, contract,
    grouping and video context keep the original project-path restriction.
    """
    manifest_ref=scope.get('execution_manifest_ref') or {}
    manifest_path=_trusted_path(root,manifest_ref.get('path'))
    if manifest_path is None or not manifest_path.is_file() or digest(manifest_path)!=manifest_ref.get('sha256'):
        return None
    marker=json.loads(manifest_path.read_text()).get('s5_execution_repair') or {}
    plan_ref=scope.get('repair_plan_ref') or {}
    if {k:marker.get(k) for k in ('path','sha256')}!=plan_ref:
        return None
    plan_path=Path(str(plan_ref.get('path') or ''))
    if not plan_path.is_absolute() or not plan_path.is_file() or digest(plan_path)!=plan_ref.get('sha256'):
        return None
    plan=json.loads(plan_path.read_text())
    if (plan.get('schema')!='qingshan.s5_execution_repair_plan.v1'
            or plan.get('episode')!=scope.get('episode')
            or plan.get('contract_sha256')!=(scope.get('contract_ref') or {}).get('sha256')):
        return None
    allowed=([plan_ref] if kind=='repair_plan_ref' else
             [r.get('new_prompt') for r in plan.get('repairs',[])] if kind=='keyframe_prompt' else [])
    if kind=='keyframe_context':
        # A later repair retains earlier external author prompts as neighbors.
        # Bind only unchanged tasks in the SHA-bound base snapshot, never a
        # directory and never a QA/video artifact or executable selected row.
        base_ref=plan.get('base_manifest') or {}
        base_path=Path(str(base_ref.get('path') or ''))
        if not base_path.is_absolute() or not base_path.is_file() or digest(base_path)!=base_ref.get('sha256'):
            return None
        base=json.loads(base_path.read_text())
        selected={r.get('task_key') for r in plan.get('repairs',[])}
        current=json.loads(manifest_path.read_text())
        old={t.get('task_key'):t for t in base.get('tasks',[])}
        allowed=[{'path':t.get('prompt_file'),'sha256':t.get('prompt_sha256')}
                 for t in current.get('tasks',[]) if t.get('task_key') not in selected
                 and t==old.get(t.get('task_key'))]
    path=Path(str(ref.get('path') or ''))
    exact=any(isinstance(candidate,dict) and candidate.get('sha256')==ref.get('sha256')
              and Path(str(candidate.get('path') or '')).is_absolute()
              and Path(candidate['path']).resolve()==path.resolve() for candidate in allowed)
    return path.resolve() if exact and path.is_absolute() else None

def s5_repair_context_failures(root, config, report):
    """Full ordered context stays evidence, not generation or old-media PASS.

    The registered subset is fixed by a previously validated repair plan. All
    neighboring prompt bytes remain bound even though their old QA may fail.
    """
    scope=config.get('execution_scope') or {}
    if not scope and not report.get('execution_scope'):
        return []
    failures=[]
    def check(ok, code):
        if not ok: failures.append('S5_REPAIR_'+code)
    check(scope.get('kind')==S5_REPAIR_SCOPE and report.get('execution_scope')==scope,
          'SCOPE_MISMATCH')
    check(scope.get('episode')==config.get('episode')==report.get('episode'), 'EPISODE_MISMATCH')
    found={}
    for name in ('repair_plan_ref','contract_ref','execution_manifest_ref','grouping_plan_ref','planned_index_ref'):
        ref=scope.get(name) or {}
        path=_trusted_path(root,ref.get('path')) or _s5_repair_external_path(root,scope,ref,kind=name)
        if path is None or not path.is_file() or digest(path)!=ref.get('sha256'):
            failures.append('S5_REPAIR_STALE_CONTEXT_SOURCE:'+name)
        else:
            found[name]=json.loads(path.read_text())
    if len(found)!=5:
        return failures
    plan=found['repair_plan_ref']; manifest=found['execution_manifest_ref']
    check(plan.get('schema')=='qingshan.s5_execution_repair_plan.v1'
          and plan.get('episode')==scope.get('episode')==manifest.get('episode')
          and plan.get('contract_sha256')==scope['contract_ref']['sha256'], 'PLAN_BINDING_MISMATCH')
    marker=manifest.get('s5_execution_repair') or {}
    check({k:marker.get(k) for k in ('path','sha256')}==scope['repair_plan_ref']
          and marker.get('contract_path')==scope['contract_ref']['path']
          and marker.get('manifest_path')==scope['execution_manifest_ref']['path'], 'MANIFEST_BINDING_MISMATCH')
    repairs=plan.get('repairs') or []; selected=[r.get('task_key') for r in repairs]
    check(bool(selected) and len(selected)==len(set(selected))
          and selected==scope.get('selected_task_keys'), 'SELECTED_TASKS_MISMATCH')
    context=report.get('context_rows') or []
    check(bool(context) and context_digest(context)==scope.get('context_sha256'), 'CONTEXT_SHA_MISMATCH')
    units=found['grouping_plan_ref'].get('units') or []
    unit_ids=[u['unit_id'] for u in units]
    by_unit={u['unit_id']:u for u in units}
    main_ids=[r.get('unit_id') for r in context if r.get('row_kind')!='SECOND_KEYFRAME_OF_UNIT']
    check(bool(units) and len(unit_ids)==len(set(unit_ids)) and main_ids==unit_ids,
          'INCOMPLETE_OR_UNORDERED_NEIGHBOR_CONTEXT')
    tasks=manifest.get('tasks') or []; by_task={t.get('task_key'):t for t in tasks}
    check(len(tasks)==len(by_task), 'DUPLICATE_MANIFEST_TASK')
    task_shots={t.get('shot_id') for t in tasks}
    expected_context_ids=[]
    for unit in units:
        expected_context_ids.append(unit['unit_id'])
        expected_context_ids.extend(sid for sid in unit.get('editorial_shot_ids',[])[1:] if sid in task_shots)
    planned_rows=found['planned_index_ref'].get('rows') or []
    planned={r['unit_id']:r for r in planned_rows}
    check(len(planned_rows)==len(planned) and set(planned)==set(unit_ids), 'PLANNED_CONTEXT_SCOPE_MISMATCH')
    context_ids=[r.get('unit_id') for r in context]
    check(len(context_ids)==len(set(context_ids)), 'DUPLICATE_CONTEXT_ROW')
    check(context_ids==expected_context_ids, 'UNKNOWN_OR_MISSING_CONTEXT_ROW')
    for row in context:
        uid=row.get('unit_id'); parent=row.get('parent_unit_id') or uid
        unit=by_unit.get(parent) or {}; task=by_task.get(row.get('task_key')) or {}
        check(row.get('mode')=='CONTEXT_ONLY' and 'prompt_qa' not in row, 'CONTEXT_CANNOT_AUTHORIZE:'+str(uid))
        check(bool(unit) and row.get('editorial_shot_ids')==unit.get('editorial_shot_ids'), 'NEIGHBOR_SHOTS_MISMATCH:'+str(uid))
        if row.get('row_kind')=='SECOND_KEYFRAME_OF_UNIT':
            check(uid==task.get('shot_id') and uid in unit.get('editorial_shot_ids',[])[1:],
                  'SECOND_KEYFRAME_CONTEXT_MISMATCH:'+str(uid))
        elif not row.get('keyframe_prompt',{}).get('derivation'):
            check(bool(unit.get('editorial_shot_ids')) and task.get('shot_id')==unit['editorial_shot_ids'][0],
                  'PRIMARY_KEYFRAME_CONTEXT_MISMATCH:'+str(uid))
        vp=planned.get(parent) or {}
        for kind, expected in (
                ('keyframe_prompt',{'path':task.get('prompt_file'),'sha256':task.get('prompt_sha256')}),
                ('video_prompt',{'path':vp.get('path'),'sha256':vp.get('sha256')})):
            ref=row.get(kind) or {}
            path=_trusted_path(root,ref.get('path')) or _s5_repair_external_path(root,scope,ref,kind=kind)
            if path is None and kind=='keyframe_prompt' and row.get('mode')=='CONTEXT_ONLY':
                path=_s5_repair_external_path(root,scope,ref,kind='keyframe_context')
            expected_path=Path(str(expected.get('path') or ''))
            expected_path=(expected_path if expected_path.is_absolute() else Path(root)/expected_path).resolve()
            check(path is not None and path.is_file() and digest(path)==ref.get('sha256')
                  and ref.get('sha256')==expected.get('sha256')
                  and path==expected_path, 'CONTEXT_PROMPT_MISMATCH:'+str(uid)+':'+kind)
        check(row.get('keyframe_prompt',{}).get('shot_id')==task.get('shot_id'), 'CONTEXT_KEYFRAME_SHOT_MISMATCH:'+str(uid))
    rows=report.get('rows') or []
    check(len(rows)==len(selected) and {r.get('task_key') for r in rows}==set(selected), 'EXECUTION_TASKS_MISMATCH')
    for repair in repairs:
        matches=[r for r in rows if r.get('task_key')==repair.get('task_key')]
        if len(matches)!=1:
            continue
        row=matches[0]; task=by_task.get(repair['task_key']) or {}
        parents=[r for r in context if r.get('unit_id')==row.get('unit_id')]
        check(len(parents)==1 and all(row.get(k)==parents[0].get(k) for k in
              ('task_key','editorial_shot_ids','keyframe_prompt','video_prompt','parent_unit_id','row_kind')),
              'EXECUTION_ROW_NOT_IN_CONTEXT:'+str(row.get('unit_id')))
        check(row.get('mode','GENERATE')=='GENERATE'
              and row['keyframe_prompt'].get('shot_id')==repair.get('shot_id')==task.get('shot_id')
              and (row.get('parent_unit_id') or row.get('unit_id'))==repair.get('video_unit_id')==task.get('video_unit_id')
              and row['keyframe_prompt'].get('sha256')==repair.get('new_prompt',{}).get('sha256')
              and (Path(root)/row['keyframe_prompt']['path']).resolve()==Path(repair['new_prompt']['path']).resolve(),
              'EXECUTION_PLAN_TASK_MISMATCH:'+str(row.get('unit_id')))
    return failures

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

def evaluate(root, config, *, execution_id, unit_id):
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
        failures.extend(s5_repair_context_failures(root,config,report))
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
                if path is None and name=='keyframe_prompt' and config.get('execution_scope'):
                    path=_s5_repair_external_path(root,config['execution_scope'],ref,kind=name)
                if path is None:
                    failures.append(f'ARTIFACT_OUTSIDE_PROJECT:{uid}:{name}');continue
                if not path.is_file() or not ref.get('sha256') or digest(path)!=ref['sha256']:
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
            if config.get('execution_scope') and qa.get('context_sha256')!=(config['execution_scope'].get('context_sha256')):
                failures.append(f'S5_REPAIR_QA_CONTEXT_MISMATCH:{uid}')
    except (OSError,ValueError,KeyError,TypeError) as exc:
        failures.append('BATCH_EVIDENCE_UNAVAILABLE:'+type(exc).__name__)
    return {'status':'PASS' if not failures else 'HOLD','failures':failures,
            'prepared_scope_count':len(rows),'required_scope_count':len(scope),
            'preparation_allowed':True,'not_final_reference_admission':True}
