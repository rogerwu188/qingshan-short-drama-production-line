#!/usr/bin/env python3
"""Low-frequency Chinese characters in dialogue -- an ADVISORY check, never a gate (owner review 2026-12-05).

焚骨宴 E03 (cluster-2 test line): H3 renders and speaks low-frequency characters badly.  「都来看哪——从她被褥里滚出来的」
(VU-006) was spoken as 「…被入离滚出来的」 (ASR); the burned captions of VU-008 / VU-009 drew 「褥子」 as 「补子」 and
「礼子」.  0899 E24 burned 「赊」 as 「险」.  A rare character in a spoken line is mis-burned and mis-pronounced.

This module:
  * classifies a character with the bundled ``configs/ZH_CHAR_FREQUENCY_V1.json``: level 1 of the state standard
    《通用规范汉字表》 (3500 characters) and a frequency rank (derived from jieba's MIT dictionary).  Common = level 1
    AND rank <= COMMON_RANK (3500, env ``NALU_RARE_CHAR_COMMON_RANK``); level 1 / 2 otherwise = UNCOMMON; anything
    else (level 3, outside the standard) = RARE (生僻).  Measured on 焚骨宴 E01-E03 + 0899 E24: neither list alone
    catches the known failures -- 「褥」 is level 1 but rank 4036, 「婢」「赊」「嬷」 are level 2;
  * scans dialogue lines (compile time, :func:`scan_lines`): every flagged character with its rank / tier, and
    whether it sits inside a cast name (names are never rewritten -- only noted);
  * renders the writer note (:func:`writer_note`): rewrite the line with a common synonym, same meaning and voice.

The S7 burn check reads :func:`line_rare_set` on the cue text itself (subtitle_text_match.rare_only_misburn), so a
burned line that differs from ours only on a flagged character is a wrong burn and our subtitle stays.

Stdlib only, pure, never raises on bad input.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "nalu.dialogue_rare_chars.v1"
CONFIG = Path(__file__).resolve().parents[1] / "configs" / "ZH_CHAR_FREQUENCY_V1.json"
COMMON_RANK = 3500
ENV_COMMON_RANK = "NALU_RARE_CHAR_COMMON_RANK"
UNCOMMON = "UNCOMMON"
RARE = "RARE"
WARNING = "DIALOGUE_RARE_CHARS"


def _is_han(ch: str) -> bool:
    o = ord(ch)
    return 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0x20000 <= o <= 0x3134F or 0xF900 <= o <= 0xFAFF


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=1)
def ranks() -> dict[str, int]:
    """{character: frequency rank} of the bundled list (rank 1 = most frequent); {} when it cannot be read."""
    return {ch: i + 1 for i, ch in enumerate(str(_data().get("frequency_chars") or ""))}


@lru_cache(maxsize=1)
def levels() -> dict[str, int]:
    """{character: level 1 | 2} of 《通用规范汉字表》 (level 3 is not bundled: it is RARE like anything outside)."""
    out = {ch: 2 for ch in str(_data().get("level2") or "")}
    out.update({ch: 1 for ch in str(_data().get("level1") or "")})
    return out


def common_rank(environ: dict[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    try:
        value = int(str(env.get(ENV_COMMON_RANK) or COMMON_RANK))
    except ValueError:
        return COMMON_RANK
    return value if value > 0 else COMMON_RANK


def _t2s(ch: str) -> str:
    try:
        import zh_t2s  # noqa: PLC0415 -- same directory
        return zh_t2s.t2s(ch)
    except Exception:  # noqa: BLE001
        return ch


def _simplified(ch: str) -> str:
    if ch in levels() or ch in ranks():
        return ch
    return _t2s(ch)


def char_rank(ch: str) -> int | None:
    """The character's frequency rank (a Traditional form is ranked as its Simplified one); None when unlisted."""
    return ranks().get(_simplified(ch))


def char_level(ch: str) -> int | None:
    """1 / 2 (《通用规范汉字表》 level, Traditional read as Simplified); None for level 3 or outside the standard."""
    return levels().get(_simplified(ch))


def char_tier(ch: str, threshold: int | None = None) -> str | None:
    """None (common, or not a Han character), UNCOMMON (level 1 but rank > threshold, or level 2) or RARE."""
    if not ch or not _is_han(ch) or not levels():
        return None
    level, rank = char_level(ch), char_rank(ch)
    if level == 1 and rank is not None and rank <= (threshold or common_rank()):
        return None
    return UNCOMMON if level in (1, 2) else RARE


def _name_spans(text: str, names: Iterable[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for name in sorted({str(n) for n in names or [] if str(n or "").strip()}, key=len, reverse=True):
        start = text.find(name)
        while start >= 0:
            spans.append((start, start + len(name)))
            start = text.find(name, start + 1)
    return spans


def line_rare_chars(text: Any, names: Iterable[str] = (), threshold: int | None = None) -> list[dict[str, Any]]:
    """[{char, rank, tier, pos, in_name}] of the flagged characters of one line, in order."""
    text = str(text or "")
    spans = _name_spans(text, names)
    out = []
    for i, ch in enumerate(text):
        tier = char_tier(ch, threshold)
        if tier:
            out.append({"char": ch, "rank": char_rank(ch), "level": char_level(ch), "tier": tier, "pos": i,
                        "in_name": any(a <= i < b for a, b in spans)})
    return out


def line_rare_set(text: Any, threshold: int | None = None) -> set[str]:
    """The flagged characters of a line (names included: a name renders as badly as any other word)."""
    return {row["char"] for row in line_rare_chars(text, (), threshold)}


def scan_lines(lines: Iterable[dict[str, Any]], names: Iterable[str] = (), *, language: str = "zh",
               threshold: int | None = None) -> dict[str, Any]:
    """The advisory report over dialogue rows ``[{shot_id, text, speaker_id?}]``.

    {schema, status FLAGGED|PASS|NOT_APPLICABLE, common_rank, lines, flagged_lines, rewrite_lines, name_only_lines,
    chars: {char: {rank, tier, count, in_name}}, rows: [{shot_id, text, chars: [...], name_only}]}"""
    limit = threshold or common_rank()
    base = {"schema": SCHEMA, "common_rank": limit, "common_level": 1}
    if not str(language or "zh").lower().startswith("zh") or not levels():
        return {**base, "status": "NOT_APPLICABLE", "lines": 0, "flagged_lines": 0, "rows": [], "chars": {}}
    names = [str(n) for n in names or [] if str(n or "").strip()]
    rows, chars, total = [], {}, 0
    for line in lines or []:
        if not isinstance(line, dict):
            continue
        text = str(line.get("text") or "")
        if not text.strip():
            continue
        total += 1
        hits = line_rare_chars(text, names, limit)
        if not hits:
            continue
        name_only = all(h["in_name"] for h in hits)
        rows.append({"shot_id": line.get("shot_id"), "text": text,
                     **({"speaker_id": line["speaker_id"]} if line.get("speaker_id") else {}),
                     "chars": [{k: h[k] for k in ("char", "rank", "level", "tier", "in_name")} for h in hits],
                     "name_only": name_only})
        for h in hits:
            c = chars.setdefault(h["char"], {"rank": h["rank"], "level": h["level"], "tier": h["tier"], "count": 0,
                                             "in_name": False})
            c["count"] += 1
            c["in_name"] = c["in_name"] or h["in_name"]
    return {**base, "status": "FLAGGED" if rows else "PASS", "lines": total, "flagged_lines": len(rows),
            "rewrite_lines": sum(1 for r in rows if not r["name_only"]),
            "name_only_lines": sum(1 for r in rows if r["name_only"]), "chars": chars, "rows": rows}


def warning(report: dict[str, Any]) -> str:
    """``DIALOGUE_RARE_CHARS:<lines>:<chars>`` for the compile warnings; '' when nothing is flagged."""
    if not isinstance(report, dict) or report.get("status") != "FLAGGED":
        return ""
    return f"{WARNING}:{report.get('flagged_lines')}:" + "".join(sorted(report.get("chars") or {}))


def writer_note(report: dict[str, Any], *, faithful: bool = False, limit: int = 12) -> list[str]:
    """The writer's revision note (Chinese, one line per flagged line).  ``faithful`` (a ROAN customer script): the
    customer's dialogue is never rewritten -- nothing is asked of the writer ([])."""
    if faithful or not isinstance(report, dict) or report.get("status") != "FLAGGED":
        return []
    rewrite = [r for r in report.get("rows") or [] if not r.get("name_only")]
    names = [r for r in report.get("rows") or [] if r.get("name_only")]
    out: list[str] = []
    if rewrite:
        out.append("生僻字（建议，不是门；H3 会把生僻字念错、烧成错字，如「被褥」念成「被入离」、烧成「补子」「礼子」）："
                   "下面这些台词换成常用字的同义说法，意思和人物口气不变（被褥→被子/铺盖；名字不改）；"
                   "只改这几句的字，不加句、不加镜：")
        for r in rewrite[:limit]:
            flagged = "、".join(f"{c['char']}" for c in r.get("chars") or [] if not c.get("in_name"))
            out.append(f"- {r.get('shot_id') or ''}「{r.get('text')}」：{flagged}")
    if names:
        out.append("（人名里的生僻字不改，只记录：" + "、".join(sorted({c["char"] for r in names
                                                              for c in r.get("chars") or []})) + "）")
    return out


def main(argv: list[str] | None = None) -> int:
    """``rare_chars.py <line> ...`` -> the report as JSON (a quick look on a device)."""
    import sys  # noqa: PLC0415
    args = list(sys.argv[1:] if argv is None else argv)
    rep = scan_lines([{"shot_id": f"L{i + 1}", "text": t} for i, t in enumerate(args)])
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
