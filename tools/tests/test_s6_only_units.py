"""S6_ONLY_UNITS_V1: one named clip may be filmed and looked at before the rest is bought; off unless asked for."""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "tools", ROOT / "lines/nalu/runtime/tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as pipeline  # noqa: E402


def test_off_by_default_and_read_from_the_environment():
    assert pipeline.s6_only_units({}) == set() == pipeline.s6_only_units({pipeline.S6_ONLY_UNITS_ENV: " , "})
    assert pipeline.s6_only_units({pipeline.S6_ONLY_UNITS_ENV: "E03-VU-003, E03-VU-004"}) == {"E03-VU-003", "E03-VU-004"}


def test_it_only_narrows_the_ready_list():
    source = inspect.getsource(pipeline.stage_s6)
    at = source.index("only = s6_only_units()")
    assert source.index("new_ready = [uid for uid, prev, needs in deps") < at < source.index("waves.append({")
    assert "if only:" in source[at:at + 160] and "S6_ONLY_UNITS_DONE" in source
