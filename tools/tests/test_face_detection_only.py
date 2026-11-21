"""Geometry optimisation must not remove models from identity admission."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from tools.character_identity_admission_gate import InsightFaceBackend
from tools import push_in_compensation as pic

def test_identity_default_still_loads_full_models(monkeypatch):
    factory = Mock(return_value=SimpleNamespace(prepare=Mock()))
    monkeypatch.setitem(sys.modules, 'cv2', SimpleNamespace())
    monkeypatch.setitem(sys.modules, 'insightface.app', SimpleNamespace(FaceAnalysis=factory))
    InsightFaceBackend('buffalo_l')
    factory.assert_called_once_with(name='buffalo_l', providers=['CPUExecutionProvider'])
    factory.return_value.prepare.assert_called_once_with(ctx_id=-1, det_size=(640, 640))

def test_push_in_uses_identical_detector_settings_only(monkeypatch):
    factory = Mock(return_value=SimpleNamespace(prepare=Mock()))
    monkeypatch.setitem(sys.modules, 'cv2', SimpleNamespace())
    monkeypatch.setitem(sys.modules, 'insightface.app', SimpleNamespace(FaceAnalysis=factory))
    app = pic.face_backend()
    factory.assert_called_once_with(name='buffalo_l', providers=['CPUExecutionProvider'], allowed_modules=['detection'])
    app.prepare.assert_called_once_with(ctx_id=-1, det_size=(640, 640))
