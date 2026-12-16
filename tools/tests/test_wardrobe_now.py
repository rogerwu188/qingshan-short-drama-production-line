"""ROAN "Everyday finds" E02 (2026-12-16): every locked card of the lead wears the raincoat she took off in E01, and a
source block that names the file without its path left S3 with a reference row it refuses."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines/nalu/runtime/tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_episode_asset_requirements as bear  # noqa: E402
import screenplay_compile as spc  # noqa: E402


def test_the_written_outfit_replaces_the_card_in_every_shot():
    shots = [{"prompt_spec": {}}, {"prompt_spec": {"wardrobe_state_overrides": {"A": "wet shirt"}}}]
    cast = [{"id": "A", "wardrobe": "coat over shirt", "wardrobe_now": " shirt "}, {"id": "B", "wardrobe": "suit"}]
    assert spc.apply_wardrobe_now(shots, cast) == ["A"]
    assert [s["prompt_spec"]["wardrobe_state_overrides"] for s in shots] == [{"A": "shirt"}, {"A": "wet shirt"}]


def test_without_the_key_nothing_is_added():
    shots = [{"prompt_spec": {}}]
    assert spc.apply_wardrobe_now(shots, [{"id": "B", "wardrobe": "suit"}]) == [] and shots == [{"prompt_spec": {}}]


def test_the_episode_outfit_wins_over_the_last_episodes_text():
    row = {"wardrobe_garments": {"outer_layer": "cream T-shirt;", "footwear": "brown slip-ons"}}
    assert bear.screenplay_wardrobe({"writer_format": "SCREENPLAY_V1"}, row) == "cream T-shirt; brown slip-ons"
    assert bear.screenplay_wardrobe({}, row) == ""  # a legacy contract keeps the overlay / the library
    assert bear.screenplay_wardrobe({"writer_format": "SCREENPLAY_V1"},
                                    {"wardrobe_garments": {"outer_layer": "见生产简报"}}) == ""


def test_a_bare_source_name_binds_the_chapter_file(tmp_path):
    chapter = tmp_path / "ch0001.md"
    chapter.write_text("x")
    files = [{"chapter": 1, "path": str(chapter)}]
    out = spc._source_binding({"work": "W", "source_file": "script.txt", "files": files}, [1])
    assert (out["source_file"], out["source_sha256"]) == (str(chapter), hashlib.sha256(b"x").hexdigest())
    full = spc._source_binding({"source_file": str(chapter), "files": [{"path": "/none"}]}, [1])
    assert full["source_file"] == str(chapter)
    assert spc._source_binding({"source_file": "script.txt", "files": [{"path": "/none"}]}, [1])["source_file"] == "script.txt"
