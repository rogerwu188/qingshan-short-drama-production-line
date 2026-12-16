"""Prebuilt background-music library (owner 2026-12-15): a cue takes a library track; generation is the fallback.

Synthetic audio only.  No provider call, no network."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
for folder in (TOOLS, ROOT / "tools", ROOT / "skills/nalu-claude-code/scripts"):
    sys.path.insert(0, str(folder))

import bgm_library as lib  # noqa: E402
import nalu_bgm_default as bgm_default  # noqa: E402
import nalu_selective_bgm as sbgm  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")


def tone(seconds: float, hz: float = 220.0) -> "np.ndarray":
    """A steady tone that repeats exactly every second, then a 2 s decay: a seam or a wrong cut is measurable."""
    t = np.arange(int(seconds * lib.SR)) / lib.SR
    x = 0.2 * np.sin(2 * np.pi * hz * t)
    x[-2 * lib.SR:] *= np.linspace(1, 0, 2 * lib.SR)
    return np.stack([x, x], axis=1).astype("float32")


def track(tid: str, family: str, moods: dict[str, float], **kw) -> dict:
    return {"id": tid, "file": f"audio/{tid}.flac", "family": family, "moods": moods, "rank": 0.1, "title": tid,
            "author": "Someone", "license": "CC BY 4.0", "attribution_required": True, "loudness_lufs": -20.0,
            "true_peak_dbtp": -14.0, "duration_s": 30.0, "entries_s": [0.0, 5.0],
            "ending": {"natural": True, "last_attack_s": 28.0, "tail_s": 2.0},
            "loop": {"loop_start_s": 4.0, "loop_end_s": 24.0, "xfade_s": 0.4}, **kw}


TRACKS = [("scheme_a", "ancient_cn", {"scheming": 0.0}), ("scheme_b", "ancient_cn", {"scheming": 0.0}),
          ("tense_a", "ancient_cn", {"tension": 0.0, "oppressive": 0.4}), ("bed_a", "ancient_cn", {"episode_bed": 0.0}),
          ("city_tense", "modern_urban", {"tension": 0.0}), ("city_scheme", "modern_urban", {"scheming": 0.0})]


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "library"
    rows = [track(*row) for row in TRACKS]
    for i, row in enumerate(rows):
        lib.write_audio(root / row["file"], tone(30.0, 110.0 * (i + 2)))
        row.update(sha256=lib.sha256_file(root / row["file"]), bytes=(root / row["file"]).stat().st_size)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"library_id": "TEST", "tracks": rows}), encoding="utf-8")
    monkeypatch.setattr(lib, "MANIFEST_PATH", manifest)
    monkeypatch.setenv(lib.DIR_ENV, str(root))
    monkeypatch.delenv(lib.SWITCH_ENV, raising=False)
    return root


# ------------------------------------------------------------------------------------------ shipped manifest
def test_shipped_manifest_is_complete_and_carries_no_link():
    raw = lib.MANIFEST_PATH.read_text(encoding="utf-8")
    assert "http" not in raw and "www." not in raw
    manifest = json.loads(raw)
    tracks = manifest["tracks"]
    assert len({t["id"] for t in tracks}) == len(tracks) == 160
    palette = bgm_default.load_palette()
    known = set(palette["families"]) | set(lib.EXTRA_FAMILIES)
    for t in tracks:
        assert re.fullmatch(r"[0-9a-f]{64}", t["sha256"]) and t["family"] in known and t["license"], t["id"]
        assert set(t["moods"]) <= set(palette["moods"]) | {lib.BED}, t["id"]
        loop = t["loop"]
        assert loop["xfade_s"] <= loop["loop_start_s"] < loop["loop_end_s"] <= t["duration_s"] - loop["xfade_s"]
        assert loop["loop_end_s"] - loop["loop_start_s"] >= 15
        if t.get("attribution_required"):
            assert t.get("author") and t.get("title"), t["id"]
    # every setting answers every mood, whatever the last episodes used
    for family in known:
        for mood in [*palette["moods"], lib.BED]:
            first = lib.pick(manifest, family, mood)
            assert first and lib.pick(manifest, family, mood, used={first["id"]}), (family, mood)


def test_no_audio_file_is_tracked_in_the_repository():
    listed = subprocess.run(["git", "ls-files", "lines/nalu"], cwd=ROOT, capture_output=True, text=True, check=False)
    assert not [f for f in listed.stdout.splitlines() if f.endswith((".opus", ".flac"))]


# ------------------------------------------------------------------------------------------ fitting
def jumps(x) -> float:
    return float(np.abs(np.diff(x[:, 0])).max())


def test_fit_is_exact_and_seamless_for_short_and_looped_cues():
    x, row = tone(30.0), track("t", "ancient_cn", {})
    plain = jumps(x)
    for seconds in (12.0, 29.0, 70.0, 130.0):
        for closes in (False, True):
            y = lib.fit(x, row, seconds, closes=closes)
            assert len(y) == int(seconds * lib.SR)
            assert jumps(y) <= plain * 1.05
            level = np.sqrt((y[:int((seconds - 2.5) * lib.SR)] ** 2).reshape(-1, 2400, 2).mean(axis=(1, 2)))
            assert level.min() > 0.9 * level.max()           # no hole at a seam


def test_fit_closes_on_the_track_ending_or_cuts_inside_the_body():
    x, row = tone(30.0), track("t", "ancient_cn", {})
    for seconds in (12.0, 70.0):
        assert np.abs(lib.fit(x, row, seconds, closes=True)[-200:]).max() < 0.01
        assert np.abs(lib.fit(x, row, seconds)[-2400:]).max() > 0.15   # a hard stop never meets the decay
    faded = track("t", "ancient_cn", {}, ending={"natural": False})
    assert np.abs(lib.fit(x, faded, 12.0, closes=True)[-2400:]).max() > 0.15


def test_fit_enters_at_a_later_phrase_when_the_track_returns():
    x, row = np.cumsum(np.ones((30 * lib.SR, 2), "float32"), axis=0), track("t", "ancient_cn", {})
    assert lib.fit(x, row, 10.0, entry=1)[0, 0] == pytest.approx(5.0 * lib.SR, rel=1e-3)
    assert lib.fit(x, row, 10.0, entry=2)[0, 0] == pytest.approx(1.0)


# ------------------------------------------------------------------------------------------ choosing
def manifest_of(*rows):
    return {"tracks": [track(*r) if isinstance(r, tuple) else r for r in rows]}


def test_pick_rotates_across_episodes_and_never_repeats_within_one():
    m = manifest_of(*TRACKS)
    assert lib.pick(m, "ancient_cn", "scheming", recent={"scheme_a": 1})["id"] == "scheme_b"
    assert lib.pick(m, "ancient_cn", "scheming", recent={"scheme_b": 1, "scheme_a": 2})["id"] == "scheme_a"
    assert lib.pick(m, "ancient_cn", "scheming", used={"scheme_a", "scheme_b"}) is None   # never the city's piano
    assert lib.pick(m, "ancient_cn", "oppressive")["id"] == "tense_a"


def test_pick_prefers_the_better_heard_track_and_skips_dropped_ones():
    m = manifest_of(track("poor", "ancient_cn", {"tender": 0.0}, rank=1.6), track("good", "ancient_cn", {"tender": 0.4}),
                    track("broken", "ancient_cn", {"tender": 0.0}, rank=0.0, dropped="SPOKEN_WATERMARK"))
    assert lib.pick(m, "ancient_cn", "tender")["id"] == "good"


def test_a_light_episode_schemes_lightly():
    m = manifest_of(("crime", "western_en", {"mystery": 0.0, "scheming": 0.1}), ("caper", "western_en", {"comic_bounce": 0.0, "scheming": 0.3}))
    assert lib.pick(m, "western_en", "scheming", light=True)["id"] == "caper"
    assert lib.pick(m, "western_en", "scheming")["id"] == "crime"


@pytest.mark.parametrize("text, style, family", [
    ("民国军阀混战，少帅与名伶", "modern_urban", "republic_era"),
    ("A group of classmates at a high school", "modern_urban", "campus_youth"),
    ("婆婆和儿媳争夺老房子", "modern_urban", "family_life"),
    ("a starship crew meets an alien", "western_en", "sci_fi"),
    ("总裁的婆婆登场", "modern_urban", "modern_urban"),         # one passing word is not a setting
    ("末世重生的侯府嫡女，机甲", "ancient_cn", "ancient_cn"),     # a period series keeps its instruments
])
def test_extra_settings_are_routed_by_what_the_story_says(text, style, family):
    assert lib.library_family(text, style)[0] == family


def test_a_new_language_follows_its_setting():
    story = {"dialogue_language": "es-ES", "series_card": {"premise": "Un vaquero llega a un pueblo del oeste"}}
    assert bgm_default.detect_family(story) == ("western_en", "DIALOGUE_LANGUAGE:es")
    story["series_card"]["premise"] = "The CEO's secretary hides in his penthouse"
    assert bgm_default.detect_family(story)[0] == "modern_urban"
    assert bgm_default.detect_family({**story, "dialogue_language": "pt-BR"})[0] == "modern_urban"


def test_cue_mood_of_mood_default_and_authored_cues():
    def mood(**cue):
        return lib.cue_mood(cue, lambda t: bgm_default.map_mood(t))
    assert mood(mood="relief") == "relief"
    assert mood(narrative_function="MOOD_GRIEF_ANGER") == "grief_anger"
    assert mood(cue_id="DEFAULT_EPISODE_ENDING", narrative_function="EPISODE_ENDING_CLIFFHANGER", brief="tension") == lib.BED
    assert mood(narrative_function="FLASHBACK_DREAD", brief="low drone") == "oppressive"


# ------------------------------------------------------------------------------------------ S6 -> S7
class Episode:
    """One episode's work folders beside its siblings, driven through the real tool commands."""

    def __init__(self, root: Path, name: str, cues: list[dict], *, stops: list[str] = ()):
        self.name, base = name, root / "engine/workflow/nalu" / name
        self.assembly, self.work, self.tx = base / "assembly", base / "preproduction/bgm", root / f"tx/{name}"
        self.assembly.mkdir(parents=True, exist_ok=True); self.work.mkdir(parents=True, exist_ok=True)
        shots = [{"shot_id": f"S{i}", "scene_id": f"SC{i // 5}", "target_seconds": 4.0} for i in range(20)]
        self.contract = base / "contract.json"
        self.contract.write_text(json.dumps({"episode": name, "shots": shots, "craft_profile": "BILI_V1", "audio_contract": {
            "bgm": {"mode": "SELECTIVE_NARRATIVE_CUES", "mood_cues": True, "series_cache": True, "style_family": "ancient_cn",
                    "hard_stop_shots": list(stops), "cues": cues}}}), encoding="utf-8")
        self.grouping = base / "grouping.json"
        self.grouping.write_text(json.dumps({"units": [{"unit_id": f"U{n}", "editorial_shot_ids": [f"S{i}" for i in range(
            n * 5, n * 5 + 5)]} for n in range(4)]}), encoding="utf-8")
        (self.assembly / f"{name}_release_timeline.json").write_text(json.dumps({
            "content_runtime_seconds": 80.0, "segments": [{"unit_id": f"U{n}", "output_start": n * 20.0,
                                                           "output_end": n * 20.0 + 20.0} for n in range(4)]}))
        (self.assembly / f"{name}_unit_asr.json").write_text(json.dumps({"U0": [{"start": 2.0, "end": 6.0}]}))

    def args(self, **kw):
        return SimpleNamespace(episode=self.name, contract=self.contract, assembly=self.assembly, grouping=self.grouping,
                               project=None, work=self.work, bgm_transactions_dir=self.tx, candidate=[], **kw)

    def read(self, name: str) -> dict:
        folder = self.work if "SOURCE_PLAN" in name else self.assembly
        return json.loads((folder / f"{self.name}_{name}").read_text(encoding="utf-8"))

    def tracks(self) -> dict[str, str]:
        return {g["cue_ids"][0]: g["library"]["id"] for g in self.read("BGM_SOURCE_PLAN.json")["generations"] if g.get("library")}


def cue(cid: str, mood: str, shots: range) -> dict:
    return {"cue_id": cid, "mood": mood, "narrative_function": f"MOOD_{mood.upper()}", "brief": f"a {mood} cue, no vocals",
            "shots": [f"S{i}" for i in shots]}


CUES = [cue("C1", "scheming", range(0, 5)), cue("C2", "scheming", range(10, 14))]


@needs_ffmpeg
def test_episode_runs_on_library_music_for_free(tmp_path, library, capsys):
    ep = Episode(tmp_path, "E02", [*CUES, cue("C3", "tension", range(15, 20))], stops=["S5"])
    assert sbgm.cmd_source_plan(ep.args()) == 0
    plan = ep.read("BGM_SOURCE_PLAN.json")
    assert plan["planned_credits"] == 0 and plan["library"]["status"] == "BOUND"
    assert {ep.tracks()["C1"], ep.tracks()["C2"]} == {"scheme_a", "scheme_b"}   # the returning mood gets the other track
    capsys.readouterr()
    assert sbgm.cmd_pending(ep.args()) == 0
    assert json.loads(capsys.readouterr().out)["pending"] == []
    shutil.rmtree(library)                                  # S7 works from the episode's own copies
    assert sbgm.cmd_verify(ep.args()) == 0 and sbgm.cmd_plan(ep.args()) == 0 and sbgm.cmd_qa(ep.args()) == 0
    assert not ep.tx.exists() and sbgm._series_cache_only(sbgm.Paths("E02", work=ep.work, transactions=ep.tx))

    cues = {c["cue_id"]: c for c in ep.read("BGM_PLAN.json")["cues"]}
    assert cues["C1"]["hard_stop"] and cues["C1"]["timeline_start"] + cues["C1"]["duration"] == pytest.approx(20.0)
    sources = ep.read("BGM_SELECTION.json")["sources"]
    assert sources[cues["C3"]["source_key"]]["own_ending"] and not sources[cues["C1"]["source_key"]]["own_ending"]

    picture = tmp_path / "picture.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=80", "-f", "lavfi", "-i",
                    "sine=frequency=300:duration=80", "-shortest", "-c:v", "mpeg4", "-c:a", "aac", str(picture)], check=True)
    assert sbgm.cmd_mix(ep.args(source=str(picture), out=str(tmp_path / "mixed.mp4"))) == 0
    placed = lib.decode(ep.assembly / "E02_bgm_stem_timeline.wav")
    assert np.abs(placed[int(19.0 * lib.SR):int(19.8 * lib.SR)]).max() > 0.005
    assert np.abs(placed[int(20.05 * lib.SR):int(30 * lib.SR)]).max() < 1e-4      # silent from the story beat on
    contract = json.loads((ep.assembly / "E02_agentcut_project.json").read_text())["metadata"]["bgm_contract"]
    assert contract["source_type"] == "LIBRARY_PRIMARY" and contract["credits_charged"] == 0

    record = ep.read("MUSIC_CREDITS.json")
    assert [t["id"] for t in record["tracks"]] == [ep.tracks()[c] for c in ("C1", "C2", "C3")]
    assert record["short_line"].startswith('Music: "scheme_') and "by Someone (CC BY 4.0)" in record["short_line"]


@needs_ffmpeg
def test_next_episode_changes_track_and_reentry_keeps_it(tmp_path, library):
    first, second = (Episode(tmp_path, name, [CUES[0]]) for name in ("E01", "E02"))
    sbgm.cmd_source_plan(first.args()); sbgm.cmd_source_plan(second.args())
    chosen = second.tracks()["C1"]
    assert first.tracks()["C1"] != chosen
    sbgm.cmd_source_plan(first.args()); sbgm.cmd_source_plan(second.args())
    assert second.tracks()["C1"] == chosen


@needs_ffmpeg
def test_cues_share_the_tracks_in_the_best_order(tmp_path, library):
    ep = Episode(tmp_path, "E01", [cue("C1", "oppressive", range(0, 3)), cue("C2", "tension", range(5, 15))])
    sbgm.cmd_source_plan(ep.args())
    assert ep.tracks()["C2"] == "tense_a"        # the long tension cue is not robbed by the short one before it


def generated(ep: Episode) -> bool:
    plan = ep.read("BGM_SOURCE_PLAN.json")
    return plan["planned_credits"] == 8 * len(plan["generations"]) > 0 and not any(g.get("library") for g in plan["generations"])


@needs_ffmpeg
def test_missing_broken_or_switched_off_library_means_generation(tmp_path, library, monkeypatch):
    ep = Episode(tmp_path, "E01", [CUES[0]])
    monkeypatch.setenv(lib.SWITCH_ENV, "off")
    assert sbgm.cmd_source_plan(ep.args()) == 0 and generated(ep)
    monkeypatch.delenv(lib.SWITCH_ENV)
    monkeypatch.setattr(lib, "load_manifest", lambda path=None: {"broken": True})
    assert sbgm.cmd_source_plan(ep.args()) == 0 and generated(ep)
    monkeypatch.undo()
    monkeypatch.setenv(lib.DIR_ENV, str(tmp_path / "nowhere"))
    assert sbgm.cmd_source_plan(ep.args()) == 0 and generated(ep)


def test_switch_lives_in_qingshan_json(monkeypatch):
    monkeypatch.delenv(lib.SWITCH_ENV, raising=False)
    assert lib.enabled({"project": {}}) and not lib.enabled({"project": {"bgm_library": "off"}})


@needs_ffmpeg
def test_damaged_file_is_passed_over(tmp_path, library):
    for name in ("scheme_a", "scheme_b"):
        ep = Episode(tmp_path / name, "E01", [CUES[0]])
        path = library / f"audio/{name}.flac"
        good = path.read_bytes(); path.write_bytes(good[:1000])
        sbgm.cmd_source_plan(ep.args())
        assert ep.tracks()["C1"] in {"scheme_a", "scheme_b"} - {name}
        assert lib.verify()["damaged"] == [name]
        path.write_bytes(good)


@needs_ffmpeg
def test_music_this_episode_already_paid_for_is_kept(tmp_path, library):
    ep = Episode(tmp_path, "E01", [CUES[0]])
    key = sbgm.sha256_text(CUES[0]["brief"])[:16]
    ep.tx.mkdir(parents=True)
    (ep.tx / f"{key}.json").write_text(json.dumps({"state": "TASK_ID_BOUND_QUERY_PENDING"}))
    sbgm.cmd_source_plan(ep.args())
    assert ep.tracks() == {}
    (ep.tx / f"{key}.json").write_text(json.dumps({"state": "TERMINAL_FAILED"}))   # a failed task frees the cue
    sbgm.cmd_source_plan(ep.args())
    assert ep.tracks()


@needs_ffmpeg
def test_pad_loops_the_track_not_the_cue_render(tmp_path, library):
    import final_cut_audio_bed as bed
    ep = Episode(tmp_path, "E01", [CUES[0]])
    sbgm.cmd_source_plan(ep.args())
    row = ep.read("BGM_SOURCE_PLAN.json")["generations"][0]["library"]
    path, audio = bed.pad_audio({"selected": "gone.flac", "library": row}, 75.0)
    assert Path(path).name == Path(row["file"]).name and len(audio) == 75 * lib.SR
    assert np.abs(audio[-2400:]).max() > 0.15


@needs_ffmpeg
def test_install_verifies_and_repairs(tmp_path, library):
    target = tmp_path / "box"
    assert lib.install(library, target)["status"] == "PASS"
    (target / "audio/bed_a.flac").write_bytes(b"x")
    assert lib.verify(target)["damaged"] == ["bed_a"]
    tar = tmp_path / "library.tar"
    subprocess.run(["tar", "cf", str(tar), "-C", str(library), "audio"], check=True)
    assert lib.install(tar, target)["status"] == "PASS"


# ------------------------------------------------------------------------------------------ credits on the way out
def test_publish_description_carries_the_credit_within_the_limit(tmp_path, monkeypatch):
    import publish_x2creel as px
    monkeypatch.setattr(px, "runtime", lambda: tmp_path)
    assert px.with_music_credits(" plot ", "E01") == "plot"
    folder = tmp_path / "deliverables/E01"; folder.mkdir(parents=True)
    line = 'Music: "A" by B (CC BY 4.0)'
    (folder / "E01_MUSIC_CREDITS.json").write_text(json.dumps({"short_line": line}))
    assert px.with_music_credits("plot", "E01") == f"plot\n\n{line}"
    long = px.with_music_credits("x" * 3000, "E01")
    assert len(long) == 2000 and long.endswith(line)
    assert px.with_music_credits(long, "E01") == long
