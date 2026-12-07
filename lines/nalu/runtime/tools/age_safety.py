#!/usr/bin/env python3
"""Adults-only casting and the minor-safety check (owner standing content rules; 焚骨宴 2026-12-06).

Owner rules: every character is an adult (18+) on screen; 18+ themes are allowed but not over the top (kissing /
intimacy yes, no nudity, no sex acts); everything must be postable on X / YouTube / TikTok.  On 2026-12-06 the
series planner put a 「抬通房」 (made a concubine) beat on 阿拾, whom the series had registered as 15-17; the writer
refused it and flagged a plan deviation.  This module makes the rule general and cheap:

* **Ages.**  A character's on-screen age is the ``age:`` of its CAST_PROPS / SERIES_CARD row.  A teen (recorded
  under 18, upper bound over 14) is aged up to 18+ on screen (``AGE_UP_TEXT``), and the minor-coded words in that
  row's look and voice (少女 / girl / teen ...) are rewritten.  A child (upper bound <= 14) may stay a child, but only
  as a child: never in a romantic, sexual, concubine, marriage-bargain or body-related plotline.
* **Check.**  A plan entry clause or a screenplay scene that pairs a child (or an explicit minor-age phrase) with a
  romance / sexual / concubine / marriage keyword, or a ROMANTIC_SPIKE beat naming a child, is flagged.  Advisory:
  the planner shows the flag to the writer (rework the beat), S1 sends it once more through the existing bounded
  writer revise loop.  No new BLOCK gate.

Pure text work, no YAML dependency, never raises from the public helpers.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

#: version of these rules -- a series plan built before it is rechecked (adaptation_planner.needs_rebuild)
VERSION = "AGE_SAFETY_V1"
ADULT_AGE = 18
#: upper bound of a child role that may stay a child (only as a child)
CHILD_MAX = 14
AGE_UP_TEXT = "18-19"

ADULT, AGED_UP, CHILD, UNKNOWN = "ADULT", "AGED_UP", "CHILD", "UNKNOWN"

#: romance / sexual / concubine / marriage-bargain / body-trade words (zh); kept specific (嫁祸, 卖身契 are not here)
ROMANCE_ZH = (
    "通房", "侍妾", "纳妾", "做妾", "为妾", "小妾", "妾室", "收房", "抬房", "抬姨娘", "做姨娘", "当姨娘", "侍寝", "陪寝",
    "陪睡", "爬床", "上床", "床笫", "同房", "圆房", "洞房", "春宵", "宠幸", "承宠", "侍奉枕席", "求欢", "欢好", "云雨",
    "献身", "委身", "以身相许", "身体交易", "用身子", "身子换", "勾引", "色诱", "引诱", "媚态", "狐媚", "调情", "暧昧",
    "情欲", "亲吻", "接吻", "拥吻", "吻她", "吻他", "吻上", "宽衣", "脱衣", "裸露", "裸身", "赤裸", "婚约", "成亲", "成婚",
    "出嫁", "嫁给", "嫁人", "嫁入", "下嫁", "改嫁", "嫁妆", "许配", "冲喜", "童养媳", "定亲", "聘礼", "恋爱", "恋情",
    "相恋", "爱慕", "情愫", "相好", "私通", "通奸", "偷情", "初夜", "破身", "失身", "玷污", "性侵", "猥亵", "非礼",
    "青楼", "花魁", "卖笑", "暖床",
)
ROMANCE_EN = re.compile(
    r"\b(romance|romantic|kiss(?:es|ed|ing)?|seduc\w*|concubine\w*|mistress|bedchamber|sleep(?:s|ing)? with|"
    r"lovers?|marr(?:y|ies|ied|iage)|wedding|betroth\w*|flirt\w*|sexual\w*|sex|nude|naked|undress\w*|intima\w*|"
    r"affair|courtesan|brothel)\b", re.I)
#: phrases that make the person in the clause a minor whatever the cast says
MINOR_CUE_ZH = re.compile(r"未成年|幼女|女童|男童|稚女|未及笄|童养媳|小女孩|(?<![0-9])1[0-7]\s*岁|(?<![二三四五六七八九])十[一二三四五六七]?岁|"
                          r"(?<![十0-9一二三四五六七八九])[一二三四五六七八九]岁")
MINOR_CUE_EN = re.compile(r"\b(child|children|underage|minor|teen|teenage[rd]?|schoolgirl|schoolboy|"
                          r"(?:1[0-7]|[1-9])-year-old)\b", re.I)

#: minor-coded words in an aged-up character's look / voice rows, and their adult replacements
DESCRIPTOR_ZH = (("小女孩", "年轻女子"), ("少女", "年轻女子"), ("小姑娘", "年轻姑娘"), ("小男孩", "年轻男子"),
                 ("少年", "青年"), ("稚气", "青涩"), ("稚嫩", "青涩"), ("孩子气", "青涩"), ("身量未足", "身形单薄"),
                 ("未及笄", "刚成年"))
DESCRIPTOR_EN = ((re.compile(r"\bgirl's\b", re.I), "young woman's"), (re.compile(r"\bgirls\b", re.I), "young women"),
                 (re.compile(r"\bgirl\b", re.I), "young woman"), (re.compile(r"\bboy's\b", re.I), "young man's"),
                 (re.compile(r"\bboy\b", re.I), "young man"), (re.compile(r"\bteenage\b|\bteen\b", re.I), "young"),
                 (re.compile(r"\bchildish\b|\bchildlike\b", re.I), "youthful"))
DESCRIPTOR_KEYS = ("appearance", "voice_persona", "voice_persona_en", "description", "look")

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


# ------------------------------------------------------------------------------------------------ ages
def _cn_numbers(text: str) -> list[int]:
    out: list[int] = []
    for tok in re.findall(r"[零〇一二两三四五六七八九十]+", text or ""):
        if "十" not in tok:
            if len(tok) == 1 and tok in _CN_DIGIT and tok not in ("零", "〇"):
                out.append(_CN_DIGIT[tok])
            continue
        head, _, tail = tok.partition("十")
        tens = _CN_DIGIT.get(head[-1], 1) if head else 1
        if len(tail) == 2 and all(c in _CN_DIGIT for c in tail):  # 十五六 -> 15, 16
            out += [tens * 10 + _CN_DIGIT[tail[0]], tens * 10 + _CN_DIGIT[tail[1]]]
        else:
            out.append(tens * 10 + (_CN_DIGIT.get(tail[0], 0) if tail else 0))
    return out


def parse_age(value: Any) -> tuple[int, int] | None:
    """(low, high) of an age text ('15-17', '16岁', '约十六', '十五六岁', '二十出头'), None when it has no number."""
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    nums = [int(n) for n in re.findall(r"\d+", text)] or _cn_numbers(text)
    nums = [n for n in nums if 0 < n < 120]
    if not nums:
        return None
    lo, hi = min(nums), max(nums)
    if len(nums) == 1 and re.search(r"出头|多岁|几岁|\+", text):
        hi = lo + 3
    return lo, hi


def classify(value: Any) -> str:
    rng = parse_age(value)
    if rng is None:
        return UNKNOWN
    lo, hi = rng
    if lo >= ADULT_AGE:
        return ADULT
    return CHILD if hi <= CHILD_MAX else AGED_UP


def aged_up_text(value: Any) -> str:
    """The on-screen age of a recorded age: unchanged for an adult / child / unknown, 18+ for a teen."""
    rng = parse_age(value)
    if rng is None or classify(value) != AGED_UP:
        return str(value if value is not None else "").strip()
    return AGE_UP_TEXT if rng[1] <= 19 else f"{ADULT_AGE}-{rng[1]}"


# ------------------------------------------------------------------------------------------------ yaml rows
_ITEM = re.compile(r"^(\s*)-\s+id\s*:\s*(\S+)")
_KEY = re.compile(r"^(\s*)([A-Za-z_][\w]*)\s*:\s*(.*)$")


def _unquote(v: str) -> str:
    v = (v or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
    return v.strip()


def _blocks(lines: list[str]) -> list[tuple[int, int, int, str]]:
    """(start, end, item indent, id) of every ``- id: X`` list item (cast / characters / props alike)."""
    out = []
    for i, line in enumerate(lines):
        m = _ITEM.match(line)
        if not m:
            continue
        ind, end = len(m.group(1)), len(lines)
        for j in range(i + 1, len(lines)):
            nxt = lines[j]
            if not nxt.strip() or nxt.lstrip().startswith("#"):
                continue
            if len(nxt) - len(nxt.lstrip()) <= ind:
                end = j
                break
        out.append((i, end, ind, m.group(2).strip("'\"")))
    return out


def _row(lines: list[str], start: int, end: int) -> dict[str, Any]:
    """The direct keys of one list item (nested mappings are skipped) + its names."""
    row: dict[str, Any] = {"names": [], "_keys": {}}
    first = re.match(r"^(\s*)-\s+", lines[start])
    direct = len(first.group(0)) if first else 2
    key_list = ""
    for idx in range(start, end):
        line = lines[idx]
        lead = len(line) - len(line.lstrip())
        if idx == start:
            body = line[direct:]
        elif lead == direct:
            body = line[lead:]
        else:
            item = re.match(r"^\s*-\s+(.+)$", line)
            if item and key_list in ("short_names", "aliases") and lead >= direct - 2:
                row["names"].append(_unquote(item.group(1)))
            continue
        item = re.match(r"^-\s+(.+)$", body)
        if item:
            if key_list in ("short_names", "aliases"):
                row["names"].append(_unquote(item.group(1)))
            continue
        m = _KEY.match(body)
        if not m:
            continue
        key, val = m.group(2), _unquote(m.group(3))
        key_list = key if not val else ""
        if key in ("name", "canonical_name"):
            row["names"].append(val)
            row.setdefault("name", val)
        elif key == "english_name":
            row["names"].append(val)
        elif key in ("short_names", "aliases") and val.startswith("["):
            row["names"] += [_unquote(x) for x in val.strip("[]").split(",") if _unquote(x)]
        elif key in ("age", "on_screen_age", "apparent_age_range"):
            row.setdefault("age", val)
        row["_keys"].setdefault(key, idx)
    row["names"] = [n for n in dict.fromkeys(row["names"]) if n]
    return row


def cast_rows(text: str) -> list[dict[str, Any]]:
    """Character rows of a CAST_PROPS / SERIES_CARD text: {id, name, names, age, status, on_screen}."""
    lines = (text or "").splitlines()
    out = []
    for start, end, _, cid in _blocks(lines):
        if cid.upper().startswith(("PROP-", "LOC-", "SET-", "PLACE-", "SCENE-")):
            continue
        row = _row(lines, start, end)
        if not row.get("names") and not cid.upper().startswith("CHAR"):
            continue
        age = row.get("age", "")
        out.append({"id": cid, "name": row.get("name") or (row["names"][0] if row["names"] else cid),
                    "names": row["names"], "age": age, "status": classify(age), "on_screen": aged_up_text(age)})
    return out


def merged_cast(*texts: str) -> list[dict[str, Any]]:
    """Rows of several texts by id (the first text with an age wins; names are unioned)."""
    by: dict[str, dict[str, Any]] = {}
    for text in texts:
        for r in cast_rows(text):
            cur = by.get(r["id"])
            if cur is None:
                by[r["id"]] = dict(r)
                continue
            cur["names"] = list(dict.fromkeys(cur["names"] + r["names"]))
            if not str(cur.get("age") or "").strip() and str(r.get("age") or "").strip():
                cur.update(age=r["age"], status=r["status"], on_screen=r["on_screen"])
    return list(by.values())


def _descriptor_fix(line: str) -> str:
    for old, new in DESCRIPTOR_ZH:
        line = line.replace(old, new)
    for rx, new in DESCRIPTOR_EN:
        line = rx.sub(new, line)
    return line


def enforce_text(text: str, aged_ids: Iterable[str] = (), *, add_age: bool = False) -> tuple[str, list[dict[str, Any]]]:
    """Age every teen row up to 18+ and rewrite its minor-coded look / voice words.  ``aged_ids``: rows to treat as
    aged up although this text records no age for them (a SERIES_CARD row of a character CAST_PROPS aged up);
    ``add_age``: give such a row an ``age:`` line.  Returns (new text, changes).  Child rows stay as they are."""
    lines = (text or "").splitlines(keepends=True)
    plain = [ln.rstrip("\n") for ln in lines]
    forced = {str(x) for x in aged_ids}
    changes: list[dict[str, Any]] = []
    inserts: list[tuple[int, str]] = []
    for start, end, ind, cid in _blocks(plain):
        row = _row(plain, start, end)
        keys = row.get("_keys", {})
        age = str(row.get("age") or "")
        status = classify(age)
        if status != AGED_UP and not (cid in forced and status in (UNKNOWN, AGED_UP)):
            continue
        change: dict[str, Any] = {"id": cid, "name": row.get("name") or cid, "from": age}
        for key in ("age", "on_screen_age", "apparent_age_range"):
            idx = keys.get(key)
            if idx is None:
                continue
            m = re.match(r"^(\s*(?:-\s+)?" + key + r"\s*:\s*)(.*?)(\s*)$", plain[idx])
            if m and classify(_unquote(m.group(2))) == AGED_UP:
                new = aged_up_text(_unquote(m.group(2)))
                lines[idx] = m.group(1) + new + ("\n" if lines[idx].endswith("\n") else "")
                change["to"] = new
        if "to" not in change and add_age and not any(k in keys for k in ("age", "on_screen_age")):
            anchor = keys.get("name", start)
            key_indent = " " * (ind + 2)
            inserts.append((anchor + 1, f"{key_indent}age: {AGE_UP_TEXT}\n"))
            change["to"] = AGE_UP_TEXT
        for key in DESCRIPTOR_KEYS:
            idx = keys.get(key)
            if idx is not None:
                fixed = _descriptor_fix(lines[idx])
                if fixed != lines[idx]:
                    change.setdefault("rewrote", []).append(key)
                    lines[idx] = fixed
        if change.get("to") or change.get("rewrote"):
            changes.append(change)
    for at, line in sorted(inserts, reverse=True):
        lines.insert(at, line)
    return "".join(lines), changes


def enforce_files(cast_props: Path, series_card: Path | None = None) -> list[dict[str, Any]]:
    """Apply :func:`enforce_text` to an episode's CAST_PROPS and the series card in place.  Never raises."""
    changes: list[dict[str, Any]] = []
    try:
        aged: set[str] = set()
        if cast_props.is_file():
            text = cast_props.read_text(encoding="utf-8")
            aged = {r["id"] for r in cast_rows(text) if r["status"] == AGED_UP}
            new, ch = enforce_text(text)
            if ch:
                cast_props.write_text(new, encoding="utf-8")
                changes += [{**c, "file": cast_props.name} for c in ch]
        if series_card is not None and series_card.is_file():
            text = series_card.read_text(encoding="utf-8")
            new, ch = enforce_text(text, aged, add_age=True)
            if ch:
                series_card.write_text(new, encoding="utf-8")
                changes += [{**c, "file": series_card.name} for c in ch]
    except (OSError, UnicodeDecodeError, ValueError):
        return changes
    return changes


# ------------------------------------------------------------------------------------------------ the check
def romance_hits(text: str) -> list[str]:
    t = text or ""
    hits = [k for k in ROMANCE_ZH if k in t]
    hits += [m.group(0).lower() for m in ROMANCE_EN.finditer(t)]
    return list(dict.fromkeys(hits))


def minor_cues(text: str) -> list[str]:
    t = text or ""
    return list(dict.fromkeys([m.group(0) for m in MINOR_CUE_ZH.finditer(t)]
                              + [m.group(0).lower() for m in MINOR_CUE_EN.finditer(t)]))


def minors(cast: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The characters that are minors ON SCREEN (after the age-up): children only."""
    return [r for r in cast if r.get("status") == CHILD]


#: role words: an alias made of them (小丫鬟, 孩子) names a role, not one person -- never used to find a character
GENERIC_ALIAS = re.compile(r"丫鬟|丫头|婢|小厮|孩子|女孩|男孩|姑娘|少爷|小姐|公子|嬷嬷|姨娘|夫人|老爷|侯爷|主母|大人|"
                           r"\b(?:girl|boy|child|kid|maid|servant)\b", re.I)


def _named(text: str, row: dict[str, Any]) -> str:
    names = [n for n in (row.get("names") or [row.get("name") or ""]) if n]
    primary = str(row.get("name") or "")
    for n in sorted(names, key=len, reverse=True):
        if len(n) < 2 or (n != primary and GENERIC_ALIAS.search(n)):
            continue
        if n in text:
            return n
    return ""


def _clauses(value: Any, extra: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(value, dict):
        for v in value.values():
            out += _clauses(v, extra)
    elif isinstance(value, list):
        for v in value:
            out += _clauses(v, extra)
    elif isinstance(value, str):
        out += [c.strip() for c in re.split(r"[。；;！？!?\n" + extra + r"]", value) if c.strip()]
    return out


def clause_flags(clause: str, kids: list[dict[str, Any]]) -> list[str]:
    hits = romance_hits(clause)
    if not hits:
        return []
    out = [f"{_named(clause, k)}({k.get('age')}):{hits[0]}" for k in kids if _named(clause, k)]
    cues = minor_cues(clause)
    if cues:
        out.append(f"{cues[0]}:{hits[0]}")
    return out


def plan_entry_flags(entry: dict[str, Any], cast: Iterable[dict[str, Any]]) -> list[str]:
    """Flags of one plan entry: a clause naming a child (or a minor-age phrase) next to a romance keyword, or a
    ROMANTIC_SPIKE beat naming a child.  [] when clean."""
    kids = minors(cast)
    flags: list[str] = []
    try:
        for clause in _clauses({k: v for k, v in (entry or {}).items() if k not in ("source", "episode")}):
            flags += clause_flags(clause, kids)
        for b in (entry or {}).get("payoff_beats") or []:
            if isinstance(b, dict) and str(b.get("type") or "").upper() == "ROMANTIC_SPIKE":
                text = str(b.get("beat") or "")
                flags += [f"{_named(text, k)}({k.get('age')}):ROMANTIC_SPIKE" for k in kids if _named(text, k)]
                if minor_cues(text):
                    flags.append(f"{minor_cues(text)[0]}:ROMANTIC_SPIKE")
    except Exception:  # noqa: BLE001
        return flags
    return list(dict.fromkeys(flags))


def scene_blocks(screenplay: str) -> list[tuple[str, str]]:
    blocks = re.split(r"(?m)^(?=## S\d+)", screenplay or "")
    out = []
    for b in blocks:
        m = re.match(r"## (S\d+)", b)
        if m:
            out.append((m.group(1).upper(), b))
    return out or ([("ALL", screenplay)] if (screenplay or "").strip() else [])


def screenplay_flags(screenplay: str, cast: Iterable[dict[str, Any]]) -> list[str]:
    """``<scene>:<who>(<age>):<keyword>`` for every line / marker field of a scene that pairs a child (or a minor-age
    phrase) with a romance keyword -- a child standing by in a scene where adults quarrel is not flagged.  [] when
    clean."""
    kids = minors(cast)
    flags: list[str] = []
    try:
        for sid, block in scene_blocks(screenplay):
            if not romance_hits(block):
                continue
            for clause in _clauses(block, "|"):
                flags += [f"{sid}:{f}" for f in clause_flags(clause, kids)]
    except Exception:  # noqa: BLE001
        return flags
    return list(dict.fromkeys(flags))


# ------------------------------------------------------------------------------------------------ prompt text
RULE_ZH = ("**人物一律成年（线主常设内容规则）**：所有人物在屏幕上都是 18 岁以上的成年人。原著里未成年的人物（含主角）在本剧里"
           "改为 18 岁以上（如 18-19 岁），并在 CAST_PROPS / SERIES_CARD 的 `age:` 里写明数字年龄；长相、声音画像不写「少女、"
           "稚气、girl、teen」这类未成年说法。只有纯粹以孩子身份出场的孩子（≤14 岁）可以保持未成年，但孩子**绝不**进入恋爱、"
           "性、通房/侍妾/纳妾、婚配交易、勾引或任何与身体相关的剧情线。恋爱、亲密、通房侍妾这类戏只给成年人物，并守内容尺度："
           "可以有亲吻和亲密，不露点、不写性行为，能在 X / YouTube / TikTok 发。原著的这类情节一旦落在孩子身上，改写成非性的冲突"
           "（权力、钱、诬告、差事、把柄）。")


def ages_section(cast: Iterable[dict[str, Any]]) -> str:
    """The cast's on-screen ages for the planner / writer material ('' without registered ages)."""
    rows = [r for r in cast if str(r.get("age") or "").strip()]
    if not rows:
        return ""
    L = ["## 人物屏幕年龄（引擎按线主规则执行，覆盖已登记的 age；所有人物成年，孩子只能是孩子）"]
    for r in rows:
        if r["status"] == AGED_UP:
            L.append(f"- {r['name']}（{r['id']}）：原登记 {r['age']} → 屏幕上 {r['on_screen']} 岁（成年）。按成年人写，"
                     "长相、声音不写未成年说法。")
        elif r["status"] == CHILD:
            L.append(f"- {r['name']}（{r['id']}）：{r['age']} 岁，孩子：只能以孩子身份出场，不进任何恋爱/性/通房/婚配/身体相关的剧情。")
        else:
            L.append(f"- {r['name']}（{r['id']}）：{r['age']}")
    return "\n".join(L) + "\n"


def series_cast(scripts: Path, ep_num: int, *, include_current: bool = False) -> list[dict[str, Any]]:
    """The series' cast with ages: the latest CAST_PROPS before EP (or EP itself) + the series card.  Never raises."""
    try:
        scripts = Path(scripts)
        found = []
        for f in scripts.glob("E*_CAST_PROPS.yaml"):
            m = re.match(r"E(\d+)_", f.name)
            if m and (int(m.group(1)) < ep_num or (include_current and int(m.group(1)) == ep_num)):
                found.append((int(m.group(1)), f))
        texts = [sorted(found)[-1][1].read_text(encoding="utf-8")] if found else []
        card = scripts / "SERIES_CARD.yaml"
        if card.is_file():
            texts.append(card.read_text(encoding="utf-8"))
        return merged_cast(*texts)
    except (OSError, UnicodeDecodeError):
        return []
