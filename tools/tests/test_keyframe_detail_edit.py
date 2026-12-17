"""KEYFRAME_FACE_REPAIR_V1 / DETAIL: a frame rejected again after a redraw is edited, not redrawn a second time."""
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "lines/nalu/runtime/tools")]
import keyframe_face_repair as kfr  # noqa: E402

SHOT = "E02-S01-01"


def _setup(tmp_path, *, rnd=2, defects=None, answers=None):
    frames = tmp_path / "keyframes"
    frames.mkdir()
    frame = frames / f"{SHOT}-keyframe-v1.png"
    Image.new("RGB", (768, 1344), (90, 60, 40)).save(frame)
    sha = kfr.sha256_file(frame)
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"items": [{"item_id": SHOT, "answers": answers or {}, "defects": defects if defects
                                             is not None else [{"code": "LENS", "severity": "P1",
                                                                "description": "两个人在看镜头。大姐看门口的人。"},
                                                               {"code": "X", "severity": "P2", "description": "小事"}]}]}))
    (tmp_path / "keyframe_redo_revisions.json").write_text(json.dumps({"shots": {SHOT: {"round": rnd}}}))
    index = {"review_file": str(review), "results": [{"item_id": SHOT, "status": "FAIL", "asset_sha256": sha}]}
    manifest = {"tasks": [{"shot_id": SHOT, "task_key": "K"}]}
    return frames, frame, index, manifest


def _plan(tmp_path, frames, index, manifest):
    return kfr.plan(episode="E02", preprod=tmp_path, manifest=manifest, harvest={}, index=index, keyframe_dir=frames)


def test_second_rejection_is_an_edit_with_the_findings(tmp_path):
    frames, _, index, manifest = _setup(tmp_path)
    rows = _plan(tmp_path, frames, index, manifest)
    assert [r["kind"] for r in rows] == ["DETAIL"]
    assert rows[0]["findings"] == ["两个人在看镜头。大姐看门口的人。"]


def test_first_rejection_is_redrawn_as_before(tmp_path):
    frames, _, index, manifest = _setup(tmp_path, rnd=1)
    assert _plan(tmp_path, frames, index, manifest) == []


def test_no_described_fault_or_identity_fault_is_not_a_detail(tmp_path):
    frames, _, index, manifest = _setup(tmp_path, defects=[])
    assert _plan(tmp_path, frames, index, manifest) == []


def test_identity_fault_stays_a_face_edit(tmp_path):
    frames, _, index, manifest = _setup(tmp_path, answers={"each_visible_character_identity_recognisable": "FAIL"})
    assert [r["kind"] for r in _plan(tmp_path, frames, index, manifest)] == ["FACE"]


def test_run_replaces_the_frame_once_per_shot(tmp_path):
    frames, frame, index, manifest = _setup(tmp_path)
    before, seen = kfr.sha256_file(frame), {}

    def generate(job, registry, *, client, prompt, out_path, reference_paths, **_):
        seen["prompt"] = prompt
        with Image.open(reference_paths[0]) as padded:
            picture = padded.copy()
        picture.paste((10, 200, 10), (700, 600, 760, 700))
        picture.save(out_path)
        return {"status": "READY", "cost_credits": 1.33}

    out = kfr.run(_plan(tmp_path, frames, index, manifest), episode="E02", preprod=tmp_path, manifest=manifest, library={},
                  engine_root=tmp_path, client=object(), generate=generate)
    assert out["repaired"] == [SHOT] and out["credits"] == 1.33
    after = kfr.sha256_file(frame)
    assert after != before and "大姐看门口的人" in seen["prompt"]
    with Image.open(frame) as image:
        assert image.size == (768, 1344)
    assert kfr.awaiting_review(tmp_path, "E02", SHOT, {after}, before)
    index["results"][0]["asset_sha256"] = after  # the edit is rejected too: a redraw, never a second edit
    assert _plan(tmp_path, frames, index, manifest) == []


def _answer(tmp_path, left, right):
    """A 2048 square with grey bands and a picture between ``left`` and ``right``."""
    import random
    rnd = random.Random(1)
    square = Image.new("RGB", (2048, 2048), (128, 128, 128))
    noise = Image.new("L", (64, 64))
    noise.putdata([rnd.randrange(256) for _ in range(64 * 64)])
    square.paste(noise.resize((right - left, 2048)).convert("RGB"), (left, 0))
    path = tmp_path / "answer.png"
    square.save(path)
    return path


def test_a_picture_a_little_too_wide_is_kept_and_other_framings_are_not(tmp_path):
    box, target = (448, 0, 1600, 2048), tmp_path / "cut.png"
    assert kfr.cut_from_square(_answer(tmp_path, 448, 1600), box, 2048, target)
    assert kfr.cut_from_square(_answer(tmp_path, 415, 1633), box, 2048, target)
    with Image.open(target) as image:
        assert image.size == (1152, 2048)
    assert not kfr.cut_from_square(_answer(tmp_path, 200, 1848), box, 2048, target)   # the model used the square
    assert not kfr.cut_from_square(_answer(tmp_path, 490, 1558), box, 2048, target)   # grey strips would be cut in
