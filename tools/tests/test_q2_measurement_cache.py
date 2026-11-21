import importlib.util
import json
from pathlib import Path
import pytest

SRC = Path(__file__).resolve().parents[2] / 'lines/nalu/runtime/tools/q2_measurement_cache.py'
spec = importlib.util.spec_from_file_location('q2_measurement_cache_under_test', SRC)
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

@pytest.fixture
def sample(tmp_path):
    media = tmp_path / 'clip.mp4'; media.write_bytes(b'video')
    frame = tmp_path / 'frame.png'; frame.write_bytes(b'frame')
    ocr = tmp_path / 'ocr.json'; ocr.write_text('{}')
    row = {'unit_id': 'U1', 'status': 'OK', 'media': str(media),
           'media_sha256': c.file_sha(media), 'frames': {'frames': [{'path': str(frame)}]},
           'ocr_reports': [str(ocr)], 'identity': {'status': 'FAIL', 'failures': ['wrong_face']}}
    (tmp_path / 'prepare.json').write_text(json.dumps(row))
    return tmp_path, row

def test_legacy_is_not_cache_and_failure_is_preserved(sample):
    p, row = sample
    assert c.load(p, 'k') is None
    c.save(p, 'k', row)
    assert c.load(p, 'k') == row
    assert c.load(p, 'k')['identity']['status'] == 'FAIL'
    assert c.load(p, 'changed_inputs') is None

@pytest.mark.parametrize('name', ['clip.mp4', 'frame.png', 'ocr.json', 'prepare.json'])
def test_any_evidence_mutation_invalidates(sample, name):
    p, row = sample; c.save(p, 'k', row)
    (p / name).write_text('changed')
    assert c.load(p, 'k') is None

def test_missing_evidence_and_new_asr_invalidate(sample):
    p, row = sample; c.save(p, 'k', row)
    (p / 'push_in_window_asr.json').write_text('{}')
    assert c.load(p, 'k') is None
    (p / 'push_in_window_asr.json').unlink()
    (p / 'frame.png').unlink()
    assert c.load(p, 'k') is None

def test_each_input_changes_key(sample):
    p, row = sample
    args = ['shared-code-config-references-models', {'expectations': 'a'}, {'shot': 1}, p / 'clip.mp4']
    baseline = c.key(*args)
    for i, replacement in enumerate(['new-code', {'expectations': 'b'}, {'shot': 2}]):
        altered = args.copy(); altered[i] = replacement
        assert c.key(*altered) != baseline
    (p / 'clip.mp4').write_bytes(b'new take')
    assert c.key(*args) != baseline

def test_missing_or_error_measurements_never_cached(sample):
    p, row = sample; row['status'] = 'MEDIA_MISSING'
    c.save(p, 'k', row)
    assert not (p / 'measurement_cache.json').exists()
