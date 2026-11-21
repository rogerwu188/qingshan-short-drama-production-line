"""Evidence-bound, deployment-local video estimates; never an authorization.

Absent configuration preserves legacy estimates. A present but corrupt policy
fails closed. Actual charges must still be reconciled from provider statements.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from pathlib import Path


def quote(task: dict, *, runtime_root: Path | None = None) -> dict:
    seconds = Decimal(str(task.get("duration_seconds", 6)))
    if not seconds.is_finite() or seconds <= 0:
        raise ValueError("VIDEO_PRICE_INVALID_DURATION")
    from tools import hopsapi_video_client as hopsapi
    if hopsapi.task_uses_hopsapi(task):
        return {"basis": "HOPSAPI_ROUTER_ESTIMATE", "reserved_credits": hopsapi.estimated_task_credits(
            int(seconds), len(task.get("reference_images") or []), resolution=task.get("resolution"))}
    model = task.get("model")
    legacy = seconds * (14 if model == "MiniMax-H3" else 20)
    if model == "MiniMax-H3":
        legacy += 6
    fallback = {"basis": "LEGACY_CONSERVATIVE_ESTIMATE",
                "reserved_credits": int(legacy.to_integral_value(rounding=ROUND_CEILING))}
    root = runtime_root or (Path(os.environ["NALU_RUNTIME_ROOT"])
                            if os.environ.get("NALU_RUNTIME_ROOT") else None)
    path = root / "runtime/video_pricing_policy.json" if root else None
    if path is None or not path.exists():
        return fallback
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or cfg.get("schema") != "qingshan.video_pricing_policy.v1":
        raise ValueError("VIDEO_PRICE_POLICY_INVALID")
    # A local policy must never alter another episode, model, or resolution.
    if (task.get("episode") not in cfg.get("episodes", [])
            or model != cfg.get("model") or task.get("resolution") != cfg.get("resolution")
            or (cfg.get("aspect_ratio") and task.get("aspect_ratio") != cfg["aspect_ratio"])):
        return fallback
    # Only the explicitly scoped image/audio route is supported by this estimate.
    if any(task.get(k) for k in ("reference_video_urls", "reference_video_asset_ids",
                                 "reference_videos", "videos")):
        raise ValueError("VIDEO_PRICE_REFERENCE_VIDEO_UNPRICED")
    images = task.get("reference_images") or []
    if not 1 <= len(images) <= int(cfg["max_reference_images"]):
        raise ValueError("VIDEO_PRICE_IMAGE_COUNT_OUTSIDE_SCOPE")
    if not Decimal(str(cfg["min_seconds"])) <= seconds <= Decimal(str(cfg["max_seconds"])):
        raise ValueError("VIDEO_PRICE_DURATION_OUTSIDE_SCOPE")
    expiry = datetime.fromisoformat(cfg["valid_until"].replace("Z", "+00:00"))
    if expiry <= datetime.now(timezone.utc):
        raise ValueError("VIDEO_PRICE_POLICY_EXPIRED")
    evidence = Path(cfg["evidence"]["path"])
    if not evidence.is_absolute():
        evidence = root / evidence
    raw = evidence.read_bytes()
    if hashlib.sha256(raw).hexdigest() != cfg["evidence"]["sha256"]:
        raise ValueError("VIDEO_PRICE_EVIDENCE_CHANGED")
    report = json.loads(raw)
    observed = Decimal(str(report["inference"]["credits_per_requested_second"]))
    reserve = Decimal(str(cfg["reserve_credits_per_second"]))
    if (not reserve.is_finite() or not observed.is_finite()
            or observed <= 0 or reserve < observed or len(report.get("samples", [])) < 3):
        raise ValueError("VIDEO_PRICE_RESERVE_NOT_SUPPORTED")
    return {"basis": "ACCOUNT_OBSERVATION_WITH_RESERVE_MARGIN",
            "policy_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "evidence_sha256": cfg["evidence"]["sha256"],
            "estimated_credits": str(seconds * observed),
            "reserve_credits_per_second": str(reserve),
            "reserved_credits": int((seconds * reserve).to_integral_value(rounding=ROUND_CEILING))}
