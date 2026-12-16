#!/usr/bin/env python3
"""One start frame drawn with another image model, to compare its look before a series may fall back to it.

``image_model_trial.py --episode E02 --shot E02-S01-03 --model gpt-image-2.6-flare`` takes the shot's task from the
episode's keyframe manifest (same prompt, same references), makes ONE guarded create, records it in the episode's
durable transaction store (the budget ledger counts it) and saves the picture to
``<preproduction>/image_model_trials/``.  It never writes into ``keyframes/``: a trial is not a start frame.  The same
shot and model are never bought twice (``--again`` for a second sample)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(os.environ.get("NALU_ENGINE_ROOT") or Path(__file__).resolve().parents[1])
for _p in (ROOT, ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import submit_giggle_image_manifest as sub  # noqa: E402

client = sub.image_client


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("--episode", "--shot", "--model"):
        ap.add_argument(name, required=True)
    ap.add_argument("--manifest", default="")
    ap.add_argument("--again", action="store_true")
    ap.add_argument("--wait-seconds", type=int, default=900)
    a = ap.parse_args()
    pre = Path(os.environ.get("NALU_WORK_ROOT") or ROOT / "workflow/nalu") / a.episode / "preproduction"
    manifest = Path(a.manifest) if a.manifest else pre / f"{a.episode}_KEYFRAME_IMAGE_MANIFEST_V1.json"
    task = next(t for t in json.loads(manifest.read_text(encoding="utf-8"))["tasks"] if t.get("shot_id") == a.shot)
    prompt = str(task.get("prompt") or "") or sub.resolve(task["prompt_file"]).read_text(encoding="utf-8")
    store = ROOT / "workflow/tasks/giggle_submit_transactions" / a.episode
    key = f"{a.shot}-TRIAL-{a.model}"
    if not a.again and any(json.loads(p.read_text()).get("task_id") for p in store.glob(f"{key}__*.json")):
        print(json.dumps({"status": "ALREADY_TRIED", "task_key": key}))
        return 0
    references = [str(p) for p in task.get("reference_images") or []]
    with client.serving(a.model):
        prepared = client.prepare_request(prompt=prompt, reference_paths=references, task_key=key,
                                          aspect_ratio=task.get("aspect_ratio", "9:16"), resolution=task.get("resolution", "1K"),
                                          reference_long_sides=sub.reference_long_sides(task, references))
        path = store / f"{key}__{uuid.uuid4().hex[:16]}.json"
        row = {"schema": "qingshan.giggle_submit_transaction.v1", "task_key": key, "image_model_trial": True,
               "state": "INTENT_RECORDED", "intent_recorded_at": sub.utc_now(), "model": a.model,
               "retry_guard": "DO_NOT_RESUBMIT_UNTIL_LEDGER_RECONCILED", **client.intent_fields(prepared)}
        sub.atomic_json(path, row)
        try:
            with sub.durable_generation_context():
                response = client.create_image_task(prepared["payload"])
        except client.hops.HopsapiNotCharged as exc:
            row.update(state="NOT_CHARGED_RETRYABLE", credit_status="NOT_CHARGED_RETRYABLE", error=str(exc)[:500],
                       response_received_at=sub.utc_now(), retry_guard="RETRY_ALLOWED_NEW_ATTEMPT")
            sub.atomic_json(path, row)
            print(json.dumps({"status": "DECLINED", "error": str(exc)[:300]}))
            return 3
        except (Exception, SystemExit) as exc:
            row.update(state="RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION", response_lost_at=sub.utc_now(), error=str(exc)[:500])
            sub.atomic_json(path, row)
            raise
    task_id = str(response["task_id"])
    row.update(state="SUBMITTED_TASK_ID_BOUND", response_recorded_at=sub.utc_now(), task_id=task_id, provider_response=response)
    sub.atomic_json(path, row)
    end, status = time.time() + a.wait_seconds, {}
    while time.time() < end:
        try:
            status = client.query_task(task_id)
        except client.hops.HopsapiError as exc:
            status = {"remote_status": "unknown", "error": str(exc)[:200]}
        if status.get("remote_status") == "completed" or status.get("remote_status") in client.hops.TERMINAL_FAILED:
            client.record_settlement(path, task_id, status, now=sub.utc_now())
            break
        time.sleep(6)
    out = {"status": status.get("remote_status"), "model": a.model, "task_id": task_id, "cost": status.get("cost"),
           "error": status.get("error")}
    if status.get("remote_status") == "completed":
        dest = pre / "image_model_trials" / f"{a.shot}__{a.model}__{task_id[-8:]}.png"
        out.update(client.download_image(str((status.get("urls") or [""])[0]), dest))
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["status"] == "completed" else 4


if __name__ == "__main__":
    raise SystemExit(main())
