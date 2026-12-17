"""IMAGE_FALLBACK_V1: a series' checked second image model while gpt-image-2 refuses (ROAN E02, 2026-12-16)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "tools", Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("PIL.Image")
from tools import hopsapi_image_client as images  # noqa: E402
from tools import submit_giggle_image_manifest as submitter  # noqa: E402

FB = "gpt-image-2.6-sunburst"  # any priced model that is not the default
client = submitter.image_client


def utc(minutes: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60 * minutes))


def refused(store, n, minutes, model=images.MODEL, **extra):
    for i in range(n):
        (store / f"T{i}__0.terminal-{model}-{i}.json").write_text(json.dumps({
            "provider": "hopsapi", "provider_model": model, "task_key": f"T{i}", "task_id": f"t{i}",
            "state": "SUBMITTED_TASK_ID_BOUND", "intent_recorded_at": utc(minutes), "provider_remote_status": "failed",
            "remote_terminal_observed_at": utc(minutes), "provider_cost_credits": 0.0, "provider_failure_code": 424,
            "provider_failure": "Provider error", **extra}))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("QINGSHAN_CONFIG", str(tmp_path / "none.json"))
    monkeypatch.delenv("NALU_IMAGE_FALLBACK_MODEL", raising=False)
    (tmp_path / "s" / "E01").mkdir(parents=True)
    return tmp_path / "s" / "E01"


def run(store, monkeypatch, declined=()):
    """One pass over two held tasks; returns (report, models asked, results, failures, deferred)."""
    asked = []

    def submit_all(tasks, *_a, deferred=None, **_k):
        asked.extend((t["task_key"], client.serving_model()) for t in tasks)
        return [{"task_key": t["task_key"], "status": "submitted", "task_id": "x"} for t in tasks], []
    monkeypatch.setattr(submitter, "submit_all", submit_all)
    failures = [{"task_key": k, "error": "HTTP 403: Model not available"} for k in declined]
    deferred = [{"task_key": "A", "status": "NOT_POSTED_PROVIDER_OUTAGE"}]
    results = []
    tasks = [{"task_key": k} for k in ("A", "B", "C")]
    report = submitter.fallback_pass(tasks, results, failures, deferred, store, store, 2, "hopsapi")
    return report, asked, results, failures, deferred


def test_off_by_default_and_for_an_unknown_name(store, monkeypatch):
    refused(store, 3, -90)
    assert run(store, monkeypatch)[0] is None
    monkeypatch.setenv("NALU_IMAGE_FALLBACK_MODEL", "gpt-image-9")
    assert run(store, monkeypatch)[:2] == (None, [])


def test_used_only_after_an_hour_of_refusals(store, monkeypatch):
    monkeypatch.setenv("NALU_IMAGE_FALLBACK_MODEL", FB)
    refused(store, 3, -20)
    assert run(store, monkeypatch)[:2] == (None, [])
    refused(store, 3, -90)
    report, asked, results, failures, deferred = run(store, monkeypatch, declined=("B",))
    assert report["outcome"] == "USED" and asked == [("A", FB), ("B", FB)]  # C was not refused: the main model has it
    assert not failures and not deferred and {r["image_model"] for r in results} == {FB}
    assert client.serving_model() == images.MODEL


def test_a_success_of_the_main_model_ends_it(store, monkeypatch):
    monkeypatch.setenv("NALU_IMAGE_FALLBACK_MODEL", FB)
    refused(store, 3, -90)
    (store / "OK__1.json").write_text(json.dumps({"provider": "hopsapi", "provider_model": images.MODEL, "task_key": "OK",
                                                  "intent_recorded_at": utc(-5), "provider_remote_status": "completed"}))
    assert run(store, monkeypatch)[:2] == (None, [])


def test_both_down_stays_the_outage_it_was(store, monkeypatch):
    monkeypatch.setenv("NALU_IMAGE_FALLBACK_MODEL", FB)
    refused(store, 3, -90)
    refused(store, 3, -2, model=FB)
    report, asked, _r, _f, deferred = run(store, monkeypatch)
    assert report["outcome"] == "FALLBACK_MODEL_DOWN_TOO" and not asked and deferred


def test_an_error_never_stops_the_run(store, monkeypatch):
    monkeypatch.setenv("NALU_IMAGE_FALLBACK_MODEL", FB)
    refused(store, 3, -90)
    monkeypatch.setattr(client, "recent_provider_outage", lambda *_a, **_k: 1 / 0)
    assert run(store, monkeypatch)[0]["outcome"] == "ERROR" and client.serving_model() == images.MODEL


def test_a_trial_says_nothing_about_the_channel(store):
    refused(store, 3, -90, image_model_trial=True)
    assert images.refusing_minutes(store.parent) == 0 and images.recent_provider_outage(store.parent) is None


def test_request_shape_and_one_transaction_per_picture():
    main = images.build_image_request(prompt="x", image_urls=["https://a/b.png"], resolution="1152x2048", aspect_ratio="9:16")
    with images.serving(FB):
        other = images.build_image_request(prompt="x", image_urls=["https://a/b.png"], resolution="1152x2048", aspect_ratio="9:16")
        assert float(images.credits_per_image(references=9)) == images.FALLBACK_MODELS[FB]
    assert main["model"] == images.MODEL and "aspect_ratio" not in main["input"]
    with images.serving(images.ASPECT_MODEL):
        old = images.build_image_request(prompt="x", image_urls=[], resolution="1152x2048", aspect_ratio="9:16")
    assert old["input"]["aspect_ratio"] == "9:16" and old["input"]["resolution"] == "2048x2048"
    assert other["model"] == FB and "aspect_ratio" not in other["input"] and other["input"]["resolution"] == "1152x2048"
    task = {"task_key": "A", "prompt_sha256": "p", "reference_images": []}
    before = submitter.submission_fingerprint(task)
    with client.serving(FB):
        assert submitter.submission_fingerprint(task) == before
    with pytest.raises(ValueError):
        with images.serving("gpt-image-9"):
            pass


def test_a_series_may_draw_everything_with_its_checked_model(store, monkeypatch, tmp_path):
    cfg = tmp_path / "q.json"
    monkeypatch.setenv("QINGSHAN_CONFIG", str(cfg))
    cfg.write_text(json.dumps({"generation": {"image_fallback_model": FB}}))
    assert images.serving_model() == images.MODEL          # named only: waits for an hour of refusals as before
    cfg.write_text(json.dumps({"generation": {"image_fallback_model": FB, "image_fallback_after_minutes": 0}}))
    assert images.serving_model() == client.serving_model() == FB
    body = images.build_image_request(prompt="x", image_urls=[], resolution="1152x2048", aspect_ratio="9:16")
    assert body["model"] == FB and "aspect_ratio" not in body["input"]
    with images.serving(images.MODEL):
        assert images.serving_model() == images.MODEL
    refused(store, 3, -90)                                  # nothing left to fall back to: no second buy of a refusal
    assert run(store, monkeypatch)[:2] == (None, [])
    cfg.write_text(json.dumps({"generation": {"image_fallback_model": "gpt-image-9", "image_fallback_after_minutes": 0}}))
    assert images.serving_model() == images.MODEL


def test_the_default_model_is_one_setting():
    """Line owner 2026-12-17: gpt-image-2 was withdrawn, every line draws with 2.6."""
    registry = json.loads((ROOT / "configs/IMAGE_MODEL_CAPABILITY_REGISTRY_v1.json").read_text(encoding="utf-8"))["hopsapi_image"]
    assert images.MODEL == client.MODEL == registry["model"] == "gpt-image-2.6-flare"
    assert images.MODEL in images.FALLBACK_MODELS and images.estimated_task_credits(environ={}, references=9) == 2.22
    assert images.estimated_batch_credits(10, environ={}, references=[9] * 10) == 23
    for aspect, size in images.SIZE_BY_ASPECT.items():
        body = images.build_image_request(prompt="x", image_urls=[], resolution=size, aspect_ratio=aspect)
        assert body["input"]["resolution"] == size and "aspect_ratio" not in body["input"]
