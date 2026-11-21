"""Explicit content-bound authoring snapshots for resuming already-paid episodes.

New compiler/QA checks still run. Only the previously authorized editorial
partition and timing are preserved; changed source contracts fail closed.
"""
import copy
import hashlib
import json
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()


def load_frozen_authoring(path, fresh):
    path = Path(path)
    if not path.exists():
        return fresh, None
    lock = json.loads(path.read_text(encoding="utf-8"))
    payload = lock["payload"]
    if digest(payload) != lock.get("payload_sha256"):
        raise ValueError("FROZEN_AUTHORING_HASH_MISMATCH")
    editorial, spec = payload["editorial"], payload["grouping_spec"]
    for key in ("episode", "source_generation_contract_sha256",
                "source_episode_global_space_map_sha256"):
        if not editorial.get(key) or editorial[key] != fresh.get(key):
            raise ValueError("FROZEN_AUTHORING_SOURCE_CHANGED:" + key)
    ids = [s["shot_id"] for s in editorial["shots"]]
    if ids != [s["shot_id"] for s in fresh["shots"]]:
        raise ValueError("FROZEN_AUTHORING_SHOT_ORDER_CHANGED")
    groups = spec["groups"]
    if (spec.get("episode") != fresh["episode"] or
        [s for g in groups for s in g["editorial_shot_ids"]] != ids or
        len({g["unit_id"] for g in groups}) != len(groups)):
        raise ValueError("FROZEN_AUTHORING_PARTITION_INVALID")
    # Source paths may acquire a new home-volume alias after migration.
    result = copy.deepcopy(editorial)
    for key in ("source_generation_contract", "source_episode_global_space_map"):
        result[key] = fresh.get(key)
    return result, copy.deepcopy(spec)
