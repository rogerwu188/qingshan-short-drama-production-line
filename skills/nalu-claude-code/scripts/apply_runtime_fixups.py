#!/usr/bin/env python3
"""Fix the bootstrap templates of a fresh nalu runtime root so S1-S8 can run (offline, idempotent).

Run AFTER lines/nalu/runtime/tools/bootstrap_runtime_root.py.  Each fix below was found on a real end-to-end run:
  1. runtime/nalu_entity_registry.json  template schema is wrong -> S2 crashes; rewritten with
     schema qingshan.entity_registry_extension.v1 and one [display_name, CHAR-ID] row per speaking character.
  2. runtime/asset_library.json         schema must be ai_drama.production_asset_library.v1 (identity lock) and
     project_id must equal the series id NALU-YEWUJIANG (S1 project_scope_check).
  3. runtime/series_scopes.json         child processes run CURRENT_PORTABLE and refuse to start without it.
  4. qingshan.json                      authorization block placeholder + episode budget cap (paid lock stays false).
  5. qingshan.json project.language     the series' spoken-dialogue language (--language zh|en|ja|ko|es).  The engine
     resolves it contract dialogue_language -> project.language -> zh (nalu_pipeline.resolve_dialogue_language),
     so an English / Japanese / Korean series must set it here or ASR, dialogue QA, subtitles and the H3
     language tag run as Chinese.

usage: apply_runtime_fixups.py --runtime-root $NALU_RUNTIME_ROOT --character <角色名>=CHAR-<ID>:<pinyin_slug> \
           [--character ... ] [--cap <credits>] [--language zh|en|ja|ko|es]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def dump(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("fixed", path)


def prefetch_japanese_whisper() -> None:
    """Japanese ASR uses faster-whisper "medium" (owner 2026-11-18; tools/portable_runtime.LANGUAGE_WHISPER_MODELS).
    Fetch it once in the background (free, ~1.5 GB) so this step never blocks; until it is complete every ASR
    pass falls back to "small"."""
    import subprocess
    import sys
    try:
        subprocess.Popen([sys.executable, "-c", "from faster_whisper import download_model; download_model('medium')"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        print("whisper medium (Japanese ASR): background download started")
    except OSError as exc:  # the engine still runs on "small"
        print(f"whisper medium (Japanese ASR): not prefetched ({exc})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime-root", required=True)
    ap.add_argument("--character", action="append", default=[],
                    help="<display name>=<CHAR-ID>:<pinyin_slug>, one per speaking character")
    ap.add_argument("--cap", type=int, default=2500)
    ap.add_argument("--language", choices=["zh", "en", "ja", "ko", "es"],
                    help="the series' dialogue language (= brief dialogue_language); omitted = leave as is (zh)")
    a = ap.parse_args()
    root = Path(a.runtime_root).expanduser().resolve()
    rt = root / "runtime"

    aliases = {}
    for spec in a.character:
        name, _, rest = spec.partition("=")
        cid, _, slug = rest.partition(":")
        if not (name and cid and slug):
            raise SystemExit(f"bad --character {spec}")
        aliases[slug] = [name, cid]
    if aliases:
        dump(rt / "nalu_entity_registry.json", {"schema": "qingshan.entity_registry_extension.v1", "line": "nalu",
                                                "entity_aliases": aliases})

    lib = load(rt / "asset_library.json")
    lib["schema"] = "ai_drama.production_asset_library.v1"
    lib["project_id"] = "NALU-YEWUJIANG"
    dump(rt / "asset_library.json", lib)

    if not (rt / "series_scopes.json").is_file():
        dump(rt / "series_scopes.json", {"schema": "nalu.series_scopes.v1", "default_scope": "NALU-YEWUJIANG",
                                         "scopes": {}, "episodes": {}})

    cfg = load(root / "qingshan.json")
    gen = cfg.setdefault("generation", {})
    gen.setdefault("paid_requests_enabled", False)
    gen["budget_cap_credits_per_episode"] = a.cap
    # line owner 2026-10-13: video is generated with MiniMax-H3, never seedance.  Each episode keeps the
    # model its first S2 build recorded (preproduction/<EP>/video_model.json), so this only affects
    # episodes that have not been built yet.
    gen["video_model"] = "MiniMax-H3"
    gen["video_profile"] = "MINIMAX_H3_768P_9X16"
    if a.language == "ja":
        prefetch_japanese_whisper()
    if a.language:
        cfg.setdefault("project", {})["language"] = {"zh": "zh-CN", "en": "en-US", "ja": "ja-JP",
                                                     "ko": "ko-KR", "es": "es-ES"}[a.language]
    cfg.setdefault("authorization", {"supervisor_orders_path": str(rt / "SUPERVISOR_ORDERS.json"),
                                     "paid_order_seq": 0, "latest_order_seq": 0, "line_owner_id": ""})
    dump(root / "qingshan.json", cfg)
    ledger = load(rt / "budget" / "ledger.json")
    if ledger:
        ledger["cap_credits_per_episode"] = a.cap
        dump(rt / "budget" / "ledger.json", ledger)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
