"""Audit requests/answers survive nonstandard names and explicit output aliases."""
from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'lines/nalu/runtime/tools'))
from vlm_review_protocol import review_output_path

@pytest.mark.parametrize('name', ['review_request.json', 'review-request.json', 'custom.json'])
@pytest.mark.parametrize('suffix', ['_submitted', '_answers_TEMPLATE'])
def test_default_output_never_replaces_request(tmp_path, name, suffix):
    request = tmp_path / name; request.write_text('original request')
    target = review_output_path(request, suffix)
    target.write_text('output')
    assert request.read_text() == 'original request'
    assert target.name.endswith(suffix + '.json')

def test_explicit_aliases_are_rejected(tmp_path):
    request = tmp_path / 'request.json'; request.write_text('request')
    answers = tmp_path / 'answers.json'; answers.write_text('answers')
    link = tmp_path / 'link.json'; link.symlink_to(request)
    hard = tmp_path / 'hard.json'; hard.hardlink_to(answers)
    for path in (request, answers, link, hard):
        with pytest.raises(ValueError, match='OVERWRITE_INPUT'):
            review_output_path(request, '_submitted', path, (answers,))
    assert request.read_text() == 'request'
    assert answers.read_text() == 'answers'
