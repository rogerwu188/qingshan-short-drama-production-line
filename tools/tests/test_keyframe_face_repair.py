"""Start frames with the right face (焚骨宴 E14, 2026-12-16).  No network, no face model: embeddings are given."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _path in (str(ROOT), str(ROOT / "tools"), str(ROOT / "lines" / "nalu" / "runtime" / "tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

Image = pytest.importorskip("PIL.Image")
np = pytest.importorskip("numpy")
import keyframe_face_repair as kfr  # noqa: E402
from tools import cast_face_agreement as cfa  # noqa: E402
from tools import hopsapi_image_client as images  # noqa: E402

A, B = [1.0, 0.0, 0.0], [0.5, 0.866, 0.0]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def asset(tmp, odd=True):
    rows, vectors = [], {}
    for role, name, vec in (("FULL_BODY_STANDING", "E05_CHAR-X_tsk_1.png", A),
                            (cfa.HEADSHOT, "E05_CHAR-X__FRONT_NEUTRAL_HEADSHOT_tsk_2.png", B if odd else A),
                            (cfa.BUST, "E05_CHAR-X__THREE_QUARTER_BUST_tsk_3.png", A)):
        path = tmp / name
        path.write_bytes(name.encode())
        rows.append({"role": role, "path": str(path), "sha256": sha(path)})
        vectors[path] = vec
    sheet = tmp / "sheet.png"
    sheet.write_bytes(b"sheet")
    vectors[sheet] = A
    return {"artifacts": rows, "reference_sheets": {"DEFAULT": {"path": str(sheet), "sha256": sha(sheet)}}}, vectors


def test_odd_headshot_is_replaced_and_the_answer_is_cached(tmp_path):
    row, vectors = asset(tmp_path)
    cache = tmp_path / "c.json"
    got = cfa.agreeing_view(row, tmp_path, cache=cache, embed=lambda p: vectors[p])
    assert got["view"] == cfa.BUST and max(got["headshot_cosines"].values()) < 0.6

    def never(_):
        raise AssertionError("measured twice")
    assert cfa.agreeing_view(row, tmp_path, cache=cache, embed=never) == got


def test_threads_load_and_measure_once(tmp_path):
    """ROAN "Everyday finds" E02: every builder thread loaded its own face model and the build ran out of memory."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    row, vectors = asset(tmp_path)
    inside, most, calls, guard = [0], [0], [0], threading.Lock()

    def embed(path):
        with guard:
            inside[0] += 1
            calls[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.01)
        with guard:
            inside[0] -= 1
        return vectors[path]
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda _: cfa.agreeing_view(row, tmp_path, cache=tmp_path / "c.json", embed=embed), range(6)))
    assert (most[0], calls[0]) == (1, 4) and all(g["view"] == cfa.BUST for g in got)


def test_a_headshot_that_agrees_or_cannot_be_measured_stays(tmp_path):
    row, vectors = asset(tmp_path, odd=False)
    assert cfa.agreeing_view(row, tmp_path, embed=lambda p: vectors[p]) is None
    row, _ = asset(tmp_path)

    def broken(_):
        raise RuntimeError("INSIGHTFACE_RUNTIME_UNAVAILABLE")
    assert cfa.agreeing_view(row, tmp_path, embed=broken) is None


def test_clear_spectrum_is_not_overruled_by_a_side_face(monkeypatch):
    monkeypatch.setattr(images, "stretch_spectrum_margin", lambda *_: 0.262)
    assert images.stretched_square(None, "9:16", [(0, 0, 64, 100)])[0] is True
    monkeypatch.setattr(images, "stretch_spectrum_margin", lambda *_: 0.05)
    assert images.stretched_square(None, "9:16", [(0, 0, 64, 100)])[0] is False
    monkeypatch.setattr(images, "stretch_spectrum_margin", lambda *_: -0.306)
    assert images.stretched_square(None, "9:16", [(0, 0, 120, 100)])[0] is False


def test_crop_through_faces_keeps_the_uncut_square(tmp_path, monkeypatch):
    path = tmp_path / "x.png"
    Image.new("RGB", (1024, 1024), (90, 90, 90)).save(path)
    monkeypatch.setattr(images, "stretched_square", lambda *_: (False, {}))
    monkeypatch.setattr(images, "_detect_faces", lambda *_: [(20, 100, 150, 200), (850, 100, 150, 200)])
    note = images.normalise_to_aspect(path, "9:16", square_cover=True)
    assert note["faces_cut"] == 2 and Image.open(note["uncut_original"]).size == (1024, 1024)
    assert not list(tmp_path.glob("x?*.png"))  # nothing a harvest glob could take for the frame
    Image.new("RGB", (1024, 1024), (90, 90, 90)).save(path)
    monkeypatch.setattr(images, "_detect_faces", lambda *_: [(450, 100, 150, 200)])
    note = images.normalise_to_aspect(path, "9:16", square_cover=True)
    assert note["faces_cut"] == 0 and "uncut_original" not in note


def test_padding_round_trip_keeps_every_pixel_and_refuses_another_framing(tmp_path):
    rng = np.random.default_rng(1)
    frame = tmp_path / "f.png"
    Image.fromarray(rng.integers(0, 255, (256, 144, 3), dtype="uint8")).save(frame)
    padded, out = tmp_path / "p.png", tmp_path / "o.png"
    box = kfr.pad_to_square(frame, padded)
    assert kfr.cut_from_square(padded, box, 256, out)
    assert np.array_equal(np.asarray(Image.open(out)), np.asarray(Image.open(frame)))
    full = tmp_path / "full.png"
    Image.fromarray(rng.integers(0, 255, (256, 256, 3), dtype="uint8")).save(full)
    assert not kfr.cut_from_square(full, box, 256, tmp_path / "none.png")


def face(vec, x):
    return {"embedding": vec, "x": x, "width": 0.2, "upright": 0.75}


def test_only_one_clear_wrong_person_is_named():
    cast = {"CHAR-X": A, "CHAR-Y": [0.0, 0.0, 1.0]}
    right, wrong = face([0.0, 0.1, 1.0], 0.8), face(B, 0.3)
    got = kfr.wrong_face([wrong, right], cast)
    assert got["character_id"] == "CHAR-X" and got["face"] is wrong
    assert kfr.wrong_face([face(A, 0.3), right], cast) is None
    assert kfr.wrong_face([face(B, 0.3), face([0.0, 1.0, 0.4], 0.8)], cast) is None  # two doubtful: no guess


def setup_repair(tmp_path, code="CHARACTER-IDENTITY-ADMISSION"):
    preprod, frames = tmp_path / "pre", tmp_path / "kf"
    frames.mkdir()
    frame = frames / "S1-keyframe-v1.png"
    Image.new("RGB", (144, 256), (60, 70, 80)).save(frame)
    plate = tmp_path / "plate.png"
    plate.write_bytes(b"plate")
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"items": [{"item_id": "S1", "defects": [{"code": code}]}]}))
    manifest = {"tasks": [{"shot_id": "S1", "task_key": "S1-K", "reference_bindings": [
        {"role": "character", "entity_id": "CHAR-X", "path": str(plate)}]}]}
    index = {"review_file": str(review), "results": [{"item_id": "S1", "asset_sha256": sha(frame), "status": "FAIL"}]}
    plan = dict(episode="E1", preprod=preprod, manifest=manifest, harvest={}, index=index, keyframe_dir=frames)
    return frame, plan


def run_repair(tmp_path, plan, after):
    rows = kfr.plan(**plan)
    sent = {}

    def generate(job, registry, *, client, out_path, prompt, reference_paths, **_):
        sent.update(prompt=prompt, refs=reference_paths)
        answer = Image.open(reference_paths[0]).convert("RGB")
        answer.paste((61, 71, 81), (70, 70, 180, 180))
        answer.save(out_path)
        return {"status": "READY", "cost_credits": 1.33}

    def faces_of(path):
        return [face(after if "keyframe_face_repair" in str(path) else B, 0.5)]
    out = kfr.run(rows, episode="E1", preprod=plan["preprod"], manifest=plan["manifest"], library={},
                  engine_root=tmp_path, client=None, generate=generate, faces_of=faces_of, embed=lambda _p: A)
    return rows, out, sent


def test_identity_rejection_is_edited_once_and_waits_for_review(tmp_path):
    frame, plan = setup_repair(tmp_path)
    old = sha(frame)
    rows, out, sent = run_repair(tmp_path, plan, A)
    assert [r["kind"] for r in rows] == ["FACE"] and out["repaired"] == ["S1"] and sha(frame) != old
    assert len(sent["refs"]) == 2 and "second picture" in sent["prompt"]
    assert Image.open(frame).size == (144, 256)
    assert kfr.awaiting_review(plan["preprod"], "E1", "S1", {sha(frame)}, old)
    assert not kfr.awaiting_review(plan["preprod"], "E1", "S1", {sha(frame)}, sha(frame))
    plan["index"]["results"][0]["asset_sha256"] = sha(frame)  # rejected again: not a second time
    assert kfr.plan(**plan) == []


def test_an_edit_that_is_not_better_leaves_the_frame(tmp_path):
    frame, plan = setup_repair(tmp_path)
    old = sha(frame)
    _, out, _ = run_repair(tmp_path, plan, B)
    assert out["repairs"][0]["outcome"] == "NOT_BETTER_FRAME_KEPT" and sha(frame) == old


def test_other_rejections_are_not_its_business(tmp_path):
    _, plan = setup_repair(tmp_path, code="SCENE-AUTHORITY-LOCK")
    assert kfr.plan(**plan) == []
    plan["index"]["results"][0]["downstream_status"] = "ADMITTED_FOR_VIDEO_SUBMIT"
    assert kfr.plan(**plan) == []


def test_host_face_is_edited_toward_her_photo_once(tmp_path, monkeypatch):
    """HOST_FACE_V1 (ROAN job_da7519b5 E01 v2): the room host's face in a start frame is edited toward her photo when it
    measures below 0.40; kept only when nearer, one record per image."""
    frame, plan = setup_repair(tmp_path, code="SCENE-AUTHORITY-LOCK")  # no identity rejection
    runtime = tmp_path / "rt"
    photo = runtime / "runtime" / "character_sources" / "CHAR-X__SOURCE_PHOTO.png"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"photo")
    (photo.parent / "ROAN_CAST_MAP.json").write_text(json.dumps(
        {"female_lead": {"character_id": "CHAR-X", "photo": str(photo), "is_host": True}}))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    rows = kfr.plan(**plan)
    assert [r["kind"] for r in rows] == ["HOST_FACE"]
    P, near = [0.0, 0.0, 1.0], [0.0, 0.6, 0.8]   # photo vector, an edit nearer to it
    sent = {}

    def generate(job, registry, *, client, out_path, prompt, reference_paths, **_):
        sent.update(prompt=prompt, refs=reference_paths)
        Image.open(reference_paths[0]).convert("RGB").save(out_path)
        return {"status": "READY", "cost_credits": 2.22}

    def faces_of(path):
        return [face(near if "keyframe_face_repair" in str(path) else A, 0.5)]
    out = kfr.run(rows, episode="E1", preprod=plan["preprod"], manifest=plan["manifest"], library={},
                  engine_root=tmp_path, client=None, generate=generate, faces_of=faces_of,
                  embed=lambda p: P if "PHOTO" in str(p) else A)
    rep = out["repairs"][0]
    assert rep["outcome"] == "REPAIRED" and rep["cosine_vs_photo_before"] == 0.0 and rep["cosine_vs_photo_after"] == 0.8
    assert str(photo) in [str(r) for r in sent["refs"]] and "second and third pictures" in sent["prompt"]
    assert kfr.plan(**plan) == []   # the repaired bytes are recorded: not a second time


def test_host_face_already_near_costs_nothing(tmp_path, monkeypatch):
    frame, plan = setup_repair(tmp_path, code="SCENE-AUTHORITY-LOCK")
    runtime = tmp_path / "rt"
    photo = runtime / "runtime" / "character_sources" / "p.png"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"photo")
    (photo.parent / "ROAN_CAST_MAP.json").write_text(json.dumps(
        {"female_lead": {"character_id": "CHAR-X", "photo": str(photo), "is_host": True}}))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    rows = kfr.plan(**plan)
    out = kfr.run(rows, episode="E1", preprod=plan["preprod"], manifest=plan["manifest"], library={},
                  engine_root=tmp_path, client=None, generate=None, faces_of=lambda p: [face(A, 0.5)],
                  embed=lambda p: A)
    assert out["repairs"][0]["outcome"] == "HOST_FACE_ALREADY_NEAR" and out["credits"] == 0
    assert kfr.plan(**plan) == []


def test_a_sheet_face_try_does_not_close_the_host_edit(tmp_path, monkeypatch):
    frame, plan = setup_repair(tmp_path, code="SCENE-AUTHORITY-LOCK")
    runtime = tmp_path / "rt"
    photo = runtime / "runtime" / "character_sources" / "p.png"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"photo")
    (photo.parent / "ROAN_CAST_MAP.json").write_text(json.dumps(
        {"female_lead": {"character_id": "CHAR-X", "photo": str(photo), "is_host": True}}))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    kfr.write_json(kfr.record_path(plan["preprod"], "E1"), {"repairs": [
        {"shot_id": "S1", "kind": "FACE", "source_sha256": sha(frame), "outcome": "NOT_BETTER_FRAME_KEPT"}]})
    assert [r["kind"] for r in kfr.plan(**plan)] == ["HOST_FACE"]


def test_host_closer_follows_a_host_edit_that_stayed_under_the_target(tmp_path, monkeypatch):
    """HOST_CLOSER: after one host edit left her under 0.40, one closer recomposition, kept only when nearer."""
    frame, plan = setup_repair(tmp_path, code="SCENE-AUTHORITY-LOCK")
    runtime = tmp_path / "rt"
    photo = runtime / "runtime" / "character_sources" / "CHAR-X__SOURCE_PHOTO.png"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"photo")
    (photo.parent / "ROAN_CAST_MAP.json").write_text(json.dumps(
        {"female_lead": {"character_id": "CHAR-X", "photo": str(photo), "is_host": True}}))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    kfr.write_json(kfr.record_path(plan["preprod"], "E1"), {"repairs": [
        {"shot_id": "S1", "kind": "HOST_FACE", "source_sha256": sha(frame), "outcome": "NOT_BETTER_FRAME_KEPT",
         "cosine_vs_photo_before": 0.2}]})
    rows = kfr.plan(**plan)
    assert [r["kind"] for r in rows] == ["HOST_CLOSER"] and rows[0]["score_before"] == 0.2
    P, near = [0.0, 0.0, 1.0], [0.0, 0.6, 0.8]
    sent = {}

    def generate(job, registry, *, client, out_path, prompt, reference_paths, **_):
        sent.update(prompt=prompt, refs=reference_paths)
        answer = Image.open(reference_paths[0]).convert("RGB")
        answer.paste((10, 20, 30), (0, 0, 40, 40))
        answer.save(out_path)
        return {"status": "READY", "cost_credits": 2.22}
    out = kfr.run(rows, episode="E1", preprod=plan["preprod"], manifest=plan["manifest"], library={},
                  engine_root=tmp_path, client=None, generate=generate,
                  faces_of=lambda p: [face(near if "keyframe_face_repair" in str(p) else A, 0.5)],
                  embed=lambda p: P if "PHOTO" in str(p) else A)
    assert out["repairs"][0]["outcome"] == "REPAIRED" and out["repairs"][0]["cosine_vs_photo_after"] == 0.8
    assert "medium close-up" in sent["prompt"] and str(photo) == str(sent["refs"][-1])
    assert [r["kind"] for r in kfr.plan(**plan)] == ["HOST_FACE"]  # new bytes: measured again, never a second closer


def test_v1_portrait_is_redone_from_the_staged_frame_or_the_staged_frame_returns(tmp_path, monkeypatch):
    """HOST_CLOSER v2: a v1 closer portrait (eyes in the lens) is redone once from the staged frame it replaced; under
    0.38 the staged frame goes back."""
    frame, plan = setup_repair(tmp_path, code="SCENE-AUTHORITY-LOCK")
    runtime = tmp_path / "rt"
    photo = runtime / "runtime" / "character_sources" / "CHAR-X__SOURCE_PHOTO.png"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"photo")
    (photo.parent / "ROAN_CAST_MAP.json").write_text(json.dumps(
        {"female_lead": {"character_id": "CHAR-X", "photo": str(photo), "is_host": True}}))
    monkeypatch.setenv("NALU_RUNTIME_ROOT", str(runtime))
    staged_dir = plan["preprod"] / "keyframe_face_repair"
    staged_dir.mkdir(parents=True)
    staged = staged_dir / "S1__staged.png"
    Image.new("RGB", (144, 256), (1, 2, 3)).save(staged)
    kfr.write_json(kfr.record_path(plan["preprod"], "E1"), {"repairs": [
        {"shot_id": "S1", "kind": "HOST_FACE", "source_sha256": "x", "sha256": sha(staged), "outcome": "REPAIRED",
         "cosine_vs_photo_after": 0.31},
        {"shot_id": "S1", "kind": "HOST_CLOSER", "source_sha256": sha(staged), "sha256": sha(frame),
         "outcome": "REPAIRED", "cosine_vs_photo_before": 0.31, "cosine_vs_photo_after": 0.46}]})
    rows = kfr.plan(**plan)
    assert [r["kind"] for r in rows] == ["HOST_CLOSER"] and rows[0]["staged_frame"] == str(staged)
    sent = {}

    def generate(job, registry, *, client, out_path, prompt, reference_paths, **_):
        sent.update(prompt=prompt, refs=reference_paths)
        Image.open(reference_paths[0]).convert("RGB").save(out_path)
        return {"status": "READY", "cost_credits": 2.22}
    out = kfr.run(rows, episode="E1", preprod=plan["preprod"], manifest=plan["manifest"], library={},
                  engine_root=tmp_path, client=None, generate=generate,
                  faces_of=lambda p: [face(A, 0.5)], embed=lambda p: [0.0, 0.0, 1.0] if "PHOTO" in str(p) else A)
    rep = out["repairs"][0]
    assert rep["outcome"] == "STAGED_FRAME_RESTORED" and sha(frame) == sha(staged) and rep["version"] == 2
    assert str(sent["refs"][0]) == str(staged) and "never on the camera" in sent["prompt"]
    assert kfr.plan(**plan) == []
    assert kfr.awaiting_review(plan["preprod"], "E1", "S1", {sha(frame)}, "")  # restored frame goes to Q1, not a redraw


def test_host_role_comes_from_the_roan_job_when_the_cast_map_has_no_is_host(tmp_path):
    """HOST_ROLE_FROM_JOB_V1 (ROAN job_381041d8 E01): the writer's ROAN_CAST_MAP.json has no is_host; the job's
    cast_files name the host by role, and that row is the host.  Another role is never taken for her."""
    runtime = tmp_path / "rt"
    photo = runtime / "runtime" / "character_sources" / "CHAR-LEAD__SOURCE_PHOTO.webp"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"photo")
    other = photo.parent / "CHAR-B__SOURCE_PHOTO.webp"
    other.write_bytes(b"photo")
    (photo.parent / "ROAN_CAST_MAP.json").write_text(json.dumps(
        {"male_lead": {"character_id": "CHAR-B", "photo": str(other)},
         "female_lead": {"character_id": "CHAR-LEAD", "name": "The Lead", "photo": str(photo)}}))
    assert kfr.host_subject(runtime) is None   # no job: nobody is the host
    (runtime / "series").mkdir()
    (runtime / "series" / "ROAN_JOB.json").write_text(json.dumps(
        {"cast_files": [{"order": 1, "role": "female_lead", "is_host": True}, {"order": 2, "role": "male_lead"}]}))
    assert kfr.host_subject(runtime) == {"character_id": "CHAR-LEAD", "photo": str(photo)}
