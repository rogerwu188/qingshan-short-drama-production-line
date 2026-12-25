"""A passed S6 whose clips were parked runs again (ROAN job_da7519b5 E01 v2, 2026-12-25)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "lines" / "nalu" / "runtime" / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import nalu_pipeline as npl  # noqa: E402


def test_missing_clips_are_listed(tmp_path):
    reports, media = tmp_path / "reports", tmp_path / "video"
    reports.mkdir()
    media.mkdir()
    (reports / "E01_UNIT_TIMING_MAP_S2.json").write_text(json.dumps(
        {"units": [{"unit_id": "E01-VU-001"}, {"unit_id": "E01-VU-002"}]}))
    (media / "E01-VU-002.mp4").write_bytes(b"x")
    ctx = SimpleNamespace(episode="E01", p=SimpleNamespace(preprod_reports=reports, video_media=media))
    assert npl.s6_clips_missing(ctx) == ["E01-VU-001"]
    (media / "E01-VU-001.mp4").write_bytes(b"x")
    assert npl.s6_clips_missing(ctx) == []
    assert npl.s6_clips_missing(SimpleNamespace()) == []
