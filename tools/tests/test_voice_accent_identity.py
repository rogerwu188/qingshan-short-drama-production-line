"""VOICE_ACCENT_V1 / VOICE_IDENTITY_V1 (owner 2026-12-17): ROAN "Everyday finds" E03 gave a British woman's line to her
American neighbour in three takes out of three.  The accent goes into every prompt; the local voice check only reports."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "lines/nalu/runtime/tools", ROOT / "tools/maintainer"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import final_audience_review as far  # noqa: E402
import voice_accent as va  # noqa: E402
import voice_identity as vi  # noqa: E402
from tools import h3_scene_chunk as hc, h3_six_section as six  # noqa: E402


@pytest.mark.parametrize("text, accent", [
    ("Warm young woman, neutral American accent, bright", "neutral American"),
    ("磁性男声，带东北口音", "Northeastern Mandarin"), ("温柔台湾腔女声", "Taiwanese Mandarin"),
    ("Latin American Spanish accent, soft", "Latin American Spanish"), ("标准普通话女声", "standard Mandarin"),
    ("a thick regional accent", ""), ("没有口音的普通话", ""), ("语速慢，像在说笑话", ""), ("no accent", ""), ("", ""),
])
def test_accent_named_in_running_text(text, accent):
    assert va.stated(text) == accent


def test_dedicated_field_and_machine_id():
    assert va.phrase("四川话") == "Sichuan Mandarin"
    assert va.phrase("Mexican Spanish accent") == "Mexican Spanish"
    assert va.phrase("ACCENT-ZH-CN-STANDARD-V1") == ""   # the registry's default id describes nobody
    assert va.clause("Irish") == "an Irish accent" and va.clause("") == ""


CAST = {"characters": {c: {"reference_sha256": c * 8, "voice_id": f"v_{c}"} for c in ("jo", "miri", "len", "lead")}}


def _entities():
    return [{"character_id": "CHAR-JO", "gender": "女", "accent_en": "Southern British English"},
            {"character_id": "CHAR-MIRI", "gender": "女"}, {"character_id": "CHAR-LEN", "gender": "男"},
            {"character_id": "CHAR-LEAD", "gender": "女", "voice_persona_en": "soft Irish accent"}]


class _Listener:
    def __init__(self, answer):
        self.answer, self.asked = answer, 0

    def ask_again(self, parts, tag, tries):
        self.asked += 1
        return self.answer


def test_script_then_catalog_then_one_listen(tmp_path, monkeypatch):
    wav = tmp_path / "len.wav"
    wav.write_bytes(b"x")
    registry = {"major_roles": [{"local_sha256": "len" * 8, "local_reference": str(wav)}]}
    catalog = {"miri": {"voice_id": "v_miri", "description": "General American accent, dry"}}
    monkeypatch.setattr(va.subprocess, "run", lambda argv, **_k: Path(argv[-1]).write_bytes(b"mp3"))
    path, ear = tmp_path / va.FILE, _Listener('{"recordings":[{"n":1,"accent":"Scottish English","confidence":90}]}')
    import final_direct_review as fdr
    monkeypatch.setattr(fdr, "_ffmpeg", lambda: "ffmpeg")
    for _ in range(2):   # the second S4 asks nothing
        out = va.update(path, _entities(), CAST, catalog, registry=registry, hosts={"CHAR-LEAD"}, make_listener=lambda: ear)
    rows = json.loads(path.read_text())["characters"]
    assert {k: (r["accent"], r["source"]) for k, r in rows.items()} == {
        "CHAR-JO": ("Southern British English", "SCRIPT"), "CHAR-MIRI": ("General American", "CATALOG"),
        "CHAR-LEN": ("Scottish English", "MEASURED"), "CHAR-LEAD": ("", "HOST_OWN_VOICE")}
    assert ear.asked == 1 and out["waiting"] == []
    # a recast voice is a new recording: its old accent no longer counts
    recast = {"characters": {**CAST["characters"], "len": {"reference_sha256": "new", "voice_id": "v_new"}}}
    assert "CHAR-LEN" not in va.plan(_entities(), recast, catalog, {"characters": rows}, registry=registry)[0]


def test_no_paid_listening_means_waiting(tmp_path):
    wav = tmp_path / "len.wav"
    wav.write_bytes(b"x")
    out = va.update(tmp_path / va.FILE, _entities(), CAST, {},
                    registry={"major_roles": [{"local_sha256": "len" * 8, "local_reference": str(wav)}]})
    assert out["waiting"] == ["CHAR-LEN"] and out["counts"] == {"SCRIPT": 2}


def _unit():
    return {"character_entities": [
        {"character_id": "CHAR-JO", "gender": "女", "apparent_age_range": "35-40"},
        {"character_id": "CHAR-MIRI", "gender": "女", "apparent_age_range": "30-35", "voice_persona_en": "dry American accent"}],
        "speaker_voice_contract": {"bindings": [
            {"character_id": "CHAR-JO", "speaker": "Jo", "voice_reference_sha256": "a"},
            {"character_id": "CHAR-MIRI", "speaker": "Miri", "voice_reference_sha256": "b"}]}}


def test_prompt_words_carry_the_accent_of_this_recording(tmp_path, monkeypatch):
    path = tmp_path / va.FILE
    monkeypatch.setenv(va.FILE_ENV, str(path))
    path.write_text(json.dumps({"characters": {"CHAR-JO": {"accent": "Southern British English", "reference_sha256": "a"}}}))
    assert hc.voice_words(_unit(), "CHAR-JO").endswith("with a Southern British English accent")
    assert hc.voice_words(_unit(), "CHAR-MIRI").count("accent") == 1   # the persona already says it
    other = _unit()
    other["speaker_voice_contract"]["bindings"][0]["voice_reference_sha256"] = "recast"
    assert "accent" not in hc.voice_words(other, "CHAR-JO")


def test_two_women_are_told_apart():
    assert "S1 and S2 are different women" in hc.same_sex_voices_sentence(["S1", "S2"], "women")


def test_six_section_definition_always_names_the_accent():
    voices = [{"label": "<Audio 1>", "accent": "a Southern British English accent"}, {"label": "<Audio 2>", "accent": ""}]
    text = "subject_definitions:\n<Audio 1> is Jo's voice.\n<Audio 2> is Miri's voice.\nsummary:\nJo speaks."
    once = six.with_accents(text, voices)
    assert "<Audio 1> is Jo's voice, speaking with a Southern British English accent.\n<Audio 2> is Miri's voice.\nsummary" in once
    assert six.with_accents(once, voices) == once
    unit = _unit()
    ents = {e["character_id"]: e for e in unit["character_entities"]}
    note = six._alike_voices(unit["speaker_voice_contract"]["bindings"], ents, {"CHAR-JO": "Jo", "CHAR-MIRI": "Miri"})
    assert note.startswith("Jo and Miri are different women")
    ents["CHAR-MIRI"]["gender"] = "男"
    assert six._alike_voices(unit["speaker_voice_contract"]["bindings"], ents, {}) == ""


# ------------------------------------------------------------------------------------------------- voice check
def test_verdicts_on_the_measured_lines():
    assert vi.verdict(3.6, 0.23, 0.72, 0.7) == "OTHER_VOICE"       # E03 VU-008: pitch looked right, the voice was Miri's
    assert vi.verdict(4.5, 0.19, 0.25, -13.0) == "NOT_OWN_VOICE"   # a woman's line in a man's voice
    assert vi.verdict(4.7, 0.80, 0.37, -7.2) == "OWN_VOICE"        # pitch alone blamed this right line
    assert vi.verdict(4.4, 0.53, 0.52, -2.0) == "OWN_VOICE"
    assert vi.verdict(0.7, 0.32, 0.36, None) == "TOO_SHORT"


def test_windows_follow_the_words_not_the_plan():
    words = [{"word": w, "start": i, "end": i + 0.9} for i, w in enumerate("I had the kettle on . I did".split())]
    assert vi.line_windows(words, ["I had the kettle on.", "I did.", "Never said"])[:2] == [(0.0, 4.9, 1.0), (6.0, 7.9, 1.0)]


def test_judge_names_the_voice_it_resembles():
    tone = {k: np.full(vi.SR * 3, v, dtype=np.float32) for k, v in (("JO", 0.1), ("MIRI", 0.9))}
    embed = lambda x: np.array([1.0, 0.0]) if x.mean() < 0.5 else np.array([0.0, 1.0])  # noqa: E731
    voices = [{"cid": k, "name": k.title(), "sex": "female", "samples": v} for k, v in tone.items()]
    rows = vi.judge(np.concatenate([tone["MIRI"], tone["MIRI"]]), [
        {"speaker_id": "JO", "expected": "a", "heard_window": (0.1, 2.5, 1.0)},
        {"speaker_id": "MIRI", "expected": "b", "heard_window": (3.1, 5.5, 1.0)},
        {"speaker_id": "JO", "expected": "c", "heard_window": None}], voices, embed, pitch=lambda _x: 200.0)
    assert [r["verdict"] for r in rows] == ["OTHER_VOICE", "OWN_VOICE", "NOT_MEASURED"]
    assert rows[0]["nearest"] == "Miri" and rows[0]["own"] == 0 and rows[0]["other"] == 1


def test_runs_only_for_same_sex_voices_and_never_without_a_model(tmp_path, monkeypatch):
    monkeypatch.setenv("NALU_VOICE_ID_MODEL", str(tmp_path / "none.onnx"))
    lines = [{"speaker_id": "CHAR-JO", "heard_window": (0, 2, 1)}]
    unit = _unit()
    assert vi.check_clip(tmp_path / "x.mp4", unit, lines)["status"] == "NOT_MEASURED"
    unit["character_entities"][1]["gender"] = "男"
    assert vi.check_clip(tmp_path / "x.mp4", unit, lines) == {"status": "NOT_APPLICABLE"}
    monkeypatch.setattr(vi, "free_memory_mb", lambda: 200.0)
    assert vi.check_clip(tmp_path / "x.mp4", _unit(), lines)["reason"].startswith("LOW_MEMORY")


def test_filterbank_shape_and_short_audio():
    x = np.sin(np.arange(vi.SR) / 20).astype(np.float32)
    assert vi.fbank(x).shape == (98, 80) and abs(float(vi.fbank(x).mean())) < 1e-4
    assert vi.fbank(x[:100]).shape == (0, 80)


def test_pipeline_row_stays_out_of_every_decision(tmp_path, monkeypatch):
    import nalu_pipeline as npl
    clip = tmp_path / "E03-VU-008.mp4"
    clip.write_bytes(b"clip")
    said, calls = [], []

    class P:
        video_transaction = tmp_path / "E03_VIDEO_TRANSACTION_MANIFEST_V1.json"

    class Ctx:
        p, episode = P, "E03"
        say = staticmethod(said.append)

    line = {"verdict": "OTHER_VOICE", "speaker": "Jo", "nearest": "Miri", "own": 0.23, "other": 0.72, "text": "Who?"}
    monkeypatch.setattr(vi, "check_clip", lambda *_a, **_k: calls.append(1) or {"status": "MEASURED", "lines": [line]})
    report = {"status": "PASS", "redo": False, "findings": [], "advisory": [], "lines": [{}]}
    for _ in range(2):
        row = npl.s6_voice_identity(Ctx, "E03-VU-008", clip, {}, report)
    assert row["lines"] == [line] and len(calls) == 1 and "sounds like Miri" in said[0]
    assert report["redo"] is False and report["findings"] == [] and report["advisory"] == []
    kept = json.loads((tmp_path / "E03_VOICE_IDENTITY.json").read_text())
    notes = vi.reviewer_notes(kept)
    assert notes["lines"][0]["sounds_like"] == "Miri" and "only when you hear" in notes["note"]
    monkeypatch.setattr(far, "QaPaths", lambda _ep: type("Q", (), {"preprod": tmp_path}))
    assert far.voice_identity_hints("E03") == notes and far.voice_identity_hints("E04") == {}


def test_the_s6_line_report_says_where_each_line_is_heard():
    """2026-12-17: scene_chunk_qa's word rows say "text", the aligner read "word", so no filmed line was ever compared."""
    import scene_chunk_qa as scq
    block = {"lines": [{"shot_id": "S1", "speaker_id": "CHAR-A", "text": "I kept the key.", "start": 0.0, "end": 2.0},
                       {"shot_id": "S2", "speaker_id": "CHAR-B", "text": "Which one?", "start": 2.0, "end": 4.0}]}
    said = [(0.2, 0.4, "I"), (0.4, 0.7, "kept"), (0.7, 0.8, "the"), (0.8, 1.2, "key."), (2.5, 2.8, "Which"), (2.8, 3.1, "one?")]
    asr = [{"start": 0.2, "end": 3.1, "text": "", "words": [{"start": a, "end": b, "word": w} for a, b, w in said]}]
    report = scq.line_qa(Path("none.mp4"), block, language="en", asr=asr, cut_fn=lambda _clip: [2.0])
    assert [r["heard_window"] for r in report["lines"]] == [(0.2, 1.2, 1.0), (2.5, 3.1, 1.0)]


# ------------------------------------------------------------------------------------------- maintainer re-voicing
def test_revoice_changes_only_its_window():
    import revoice_line as rl
    rng = np.random.default_rng(1)
    music = np.repeat(np.sin(np.arange(rl.SR * 6) / 30)[:, None] * 0.05, 2, axis=1) + rng.normal(size=(rl.SR * 6, 2)) * 0.01
    film = music + rng.normal(size=music.shape) * 0.001
    film[rl.at(3):rl.at(4)] += 0.2 * np.sin(np.arange(rl.at(1)) / 9)[:, None]
    stem = np.concatenate([np.zeros((480, 2)), music * 0.5])
    take = 0.4 * np.sin(np.arange(rl.at(0.9)) / 12)
    out = rl.place_line(film, stem, take, start=3.05, window=(2.9, 4.1), tone=(2.4, 2.8), old_line=(3.0, 4.0),
                        music_only=(0.5, 2.0))
    assert np.array_equal(out[:rl.at(2.9)], film[:rl.at(2.9)]) and np.array_equal(out[rl.at(4.1):], film[rl.at(4.1):])
    new, old = out[rl.at(3):rl.at(4)], film[rl.at(3):rl.at(4)]
    assert abs(20 * np.log10(rl.rms(new) / rl.rms(old))) < 1.5 and rl.rms(new - old) > 0.1


# --------------------------------------------------------------- WRONG_VOICE_TWO_SIGNALS_V1 (owner 2026-12-17)
def _line_report(identity=None):
    return {"status": "FAIL", "redo": True, "findings": ["LINE_WRONG_VOICE:S1:CHAR-X"], "advisory": [],
            "lines": [{"shot_id": "S1", "speaker_id": "CHAR-JO", "expected": "Who?", "heard_window": (0.0, 2.5, 1.0)}],
            "voice_identity": identity or {"status": "NOT_APPLICABLE"}}


@pytest.mark.parametrize("verdict, buys", [("OTHER_VOICE", True), ("NOT_OWN_VOICE", True), ("OWN_VOICE", False),
                                           ("TOO_SHORT", False)])
@pytest.mark.parametrize("already_measured", [True, False])
def test_line_retake_needs_pitch_and_voice(monkeypatch, verdict, buys, already_measured):
    import nalu_pipeline as npl
    row, asked = {"shot_id": "S1", "verdict": verdict, "own": 0.2, "other": 0.7}, []
    monkeypatch.setattr(vi, "check_clip", lambda *_a, **k: asked.append(k["force"]) or {"status": "MEASURED", "lines": [row]})
    report = _line_report({"status": "MEASURED", "lines": [row]} if already_measured else None)
    out = npl.s6_wrong_voice_needs_both(type("C", (), {"say": staticmethod(lambda *_a: None)}), "U", Path("x"), {}, report)
    assert asked == ([] if already_measured else [True])
    assert out["redo"] is buys and bool(out["findings"]) is buys and out["status"] == ("FAIL" if buys else "PASS")
    assert out["advisory"] == ([] if buys else [f"VOICE_PITCH_ONLY:S1:CHAR-X:{verdict}"])


def test_line_retake_is_not_bought_when_nothing_can_compare(tmp_path, monkeypatch):
    import nalu_pipeline as npl
    monkeypatch.setenv("NALU_VOICE_ID_MODEL", str(tmp_path / "none.onnx"))
    say = type("C", (), {"say": staticmethod(lambda *_a: None)})
    report = _line_report()
    report["findings"].append("LINE_MISSING:S1")
    out = npl.s6_wrong_voice_needs_both(say, "U", tmp_path / "x.mp4", _unit(), report)
    assert out["findings"] == ["LINE_MISSING:S1"] and out["redo"] is True   # another finding keeps its own redo
    assert out["advisory"] == ["VOICE_PITCH_ONLY:S1:CHAR-X:NOT_MEASURED:NO_MODEL"]
    monkeypatch.setattr(vi, "second_opinion", lambda *_a, **_k: 1 / 0)
    assert npl.s6_wrong_voice_needs_both(say, "U", tmp_path / "x.mp4", {}, _line_report())["redo"] is False


def test_postgen_band_reject_needs_the_voice_too(monkeypatch):
    import unit_voice_consistency as uvc
    voice = {"status": "FAIL", "failures": ["VOICE_OUT_OF_BAND:CHAR-JO:281.0"], "unverified": [],
             "segments": [{"start": 0.0, "end": 2.4, "text": "Who?", "speaker": "CHAR-JO"},
                          {"start": 3.0, "end": 4.0, "text": "I did.", "speaker": "CHAR-MIRI"}]}
    said, seen = {"verdict": "OWN_VOICE"}, []
    monkeypatch.setattr(vi, "check_clip", lambda _c, _t, lines, **_k: seen.append(lines) or {
        "status": "MEASURED", "lines": [{"shot_id": x["shot_id"], **said} for x in lines]})
    out = uvc.confirm_failures(voice, Path("x"), {})
    assert [x["speaker_id"] for x in seen[0]] == ["CHAR-JO"]
    assert out["status"] == "UNVERIFIED" and out["failures"] == []
    assert out["unverified"] == ["PITCH_ONLY:VOICE_OUT_OF_BAND:CHAR-JO:281.0:OWN_VOICE"]
    said["verdict"] = "OTHER_VOICE"
    out = uvc.confirm_failures(voice, Path("x"), {})
    assert out["status"] == "FAIL" and out["failures"] == voice["failures"]
    assert uvc.confirm_failures(out, Path("x"), {}) is out   # a reused record is not asked again
    assert uvc.confirm_failures(None, Path("x"), {}) is None
