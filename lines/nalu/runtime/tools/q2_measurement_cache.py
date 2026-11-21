"""Opt-in, content-bound reuse of objective measurements; never grants admission.

Legacy prepare.json files alone are deliberately not cache entries. Both failed
and successful measurements are preserved verbatim. Any uncertainty is a miss.
"""
from __future__ import annotations
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import platform
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def file_sha(path):
    p = Path(path)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def tree_files(root, suffixes=None):
    root = Path(root)
    return {str(p.resolve()): file_sha(p) for p in sorted(root.rglob('*'))
            if p.is_file() and (suffixes is None or p.suffix in suffixes)
            and '__pycache__' not in p.parts}


def context(episode, exp, frames, anime, face_count_on):
    """Conservative shared input fingerprint. No credentials are read or stored."""
    from nalu_qa_common import ENGINE, QaPaths, require_ffmpeg, require_ffprobe
    from tools.original_identity_authority import measurement_paths
    p = QaPaths(episode)
    registry = json.loads(p.character_registry.read_text())
    refs = {}
    for row in registry.get('characters', {}).values():
        for value in measurement_paths(row):
            refs[str(Path(value).resolve())] = file_sha(value)
    code = {}
    for relative in ('tools', 'lines/nalu/runtime/tools', 'src', 'qingshan_engine'):
        code.update(tree_files(ENGINE / relative, {'.py'}))
    configs = tree_files(ENGINE / 'configs', {'.json', '.yaml', '.yml'})
    configs = {k: v for k, v in configs.items() if not k.endswith('/DEPLOYMENT_CODE_SHA256.json')}
    packages = sorted((d.metadata.get('Name', ''), d.version) for d in importlib.metadata.distributions())
    models = tree_files(Path.home() / '.insightface/models', {'.onnx'})
    models.update(tree_files(Path.home() / '.cache/huggingface/hub/models--Systran--faster-whisper-small'))
    # OCR embeds model files in its installed package.
    spec = importlib.util.find_spec('rapidocr_onnxruntime')
    if spec and spec.origin:
        models.update(tree_files(Path(spec.origin).parent, {'.onnx', '.yaml', '.yml'}))
    return digest({'schema': 1, 'episode': episode, 'contract': exp.contract,
                   'forbidden': exp.forbidden_terms(), 'registry': registry, 'references': refs,
                   'frames': frames, 'anime': anime, 'face_count_on': face_count_on,
                   'code': code, 'configs': configs, 'packages': packages, 'models': models,
                   'python': platform.python_version(), 'platform': platform.platform(),
                   'ffmpeg': file_sha(require_ffmpeg()), 'ffprobe': file_sha(require_ffprobe()),
                   'letterbox': os.environ.get('NALU_LETTERBOX_CHECK', '')})


def key(shared, item, unit_plan, media):
    return digest({'shared': shared, 'item': item, 'unit_plan': unit_plan,
                   'media_sha256': file_sha(media)})


def evidence_files(row, out_dir):
    """Bind the measurements' external evidence, not mutable admission verdicts."""
    paths = {str(Path(row['media']).resolve())}
    paths.update(str(Path(f['path']).resolve()) for f in row.get('frames', {}).get('frames', []))
    paths.update(str(Path(p).resolve()) for p in row.get('ocr_reports', []))
    asr = Path(out_dir) / 'push_in_window_asr.json'
    if asr.is_file():
        paths.add(str(asr.resolve()))
    return {p: file_sha(p) for p in sorted(paths)}


def save(out_dir, input_key, row, *, provenance='MEASURED_THIS_RUN'):
    if row.get('status') != 'OK' or not row.get('media_sha256'):
        return
    files = evidence_files(row, out_dir)
    if not files or any(v is None for v in files.values()):
        return
    receipt = {'schema': 'nalu.q2_measurement_cache.v1', 'input_key': input_key,
               'row_sha256': digest(row), 'files': files, 'provenance': provenance}
    target = Path(out_dir) / 'measurement_cache.json'
    temp = target.with_suffix('.tmp')
    temp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    temp.replace(target)


def load(out_dir, input_key):
    try:
        out_dir = Path(out_dir)
        receipt = json.loads((out_dir / 'measurement_cache.json').read_text())
        row = json.loads((out_dir / 'prepare.json').read_text())
        if (receipt.get('schema') != 'nalu.q2_measurement_cache.v1'
                or receipt.get('input_key') != input_key
                or receipt.get('row_sha256') != digest(row)
                or row.get('status') != 'OK'):
            return None
        files = receipt.get('files')
        if not files or any(not sha or file_sha(path) != sha for path, sha in files.items()):
            return None
        if evidence_files(row, out_dir) != files:
            return None
        return row
    except (OSError, ValueError, KeyError, TypeError):
        return None
