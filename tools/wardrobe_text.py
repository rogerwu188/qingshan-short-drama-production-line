#!/usr/bin/env python3
"""Costume text cleaners shared by the keyframe 服装锁 (zh) and the H3 subject definitions (en).

OPTIONAL_GARMENT_RESOLVED_V1 (US cartoon "Ransom of Red Chief" E01 2026-12-15, Sam's hat flickered on / off from
64.7 s to 78.7 s -- VU-015 none, 016 hat, 017 none, 018 hat -- and the keyframes alternated the same): the writer's
wardrobe "…，软边礼帽不常戴" reached every H3 subject as "a soft-brimmed fedora that he seldom wears" and every keyframe
服装锁 verbatim, so each render decided on its own.  A garment clause marked optional / occasional (不常戴 / 偶尔戴 /
有时 / 时戴时不戴 / seldom / sometimes / occasionally / rarely / now and then / only when …) is resolved to NOT worn:
the clause leaves the worn costume and a short "no <garment>" stands in its place -- unless the shot's own action
names that garment (it is put on / taken off in the shot), then the clause stays.

WARDROBE_NOT_LEDGER_PROP_V1 (El hombre de España E01 ~60-66 s: two pens at once): the wardrobe said
"胸前口袋插一支黑笔" / "a black pen in the chest pocket" while the prop ledger owns PROP-PEN (shirt pocket -> her
hand), so the costume kept a pen in the pocket while the ledger's pen was in her hand.  A costume clause naming a
ledger prop leaves the costume: the ledger states where that prop is.

Both are general rules over any garment / prop noun; nothing here is scene- or verb-specific.  Pure functions; empty
or missing inputs return the text unchanged.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

# --------------------------------------------------------------------------- OPTIONAL_GARMENT_RESOLVED_V1
#: zh: an occasional-wear marker bound to a wear verb (不常戴 / 很少穿 / 偶尔戴一顶 / 有时披 / 时戴时不戴 / 出门时才戴)
_OPT_ZH = re.compile(r"(?:不常|很少|偶尔|偶而|有时|有时候|时而|间或|少)[^，、；。,;]{0,3}?[戴穿披系挂围套]"
                     r"|[戴穿披系]时不?[戴穿披系]|时[戴穿披系]时不[戴穿披系]|[戴穿披系]不[戴穿披系]都(?:行|可)"
                     r"|时才[戴穿披系挂围套]|(?:不常|很少|偶尔)(?:用|带)")
_WEAR_ZH = "戴穿披系挂围套"
#: en: an occasional-wear marker
_OPT_EN = re.compile(r"\b(?:seldom|sometimes|occasionally|rarely|now and then|from time to time|on occasion|"
                     r"only (?:when|on|for)|at times|not always|hardly ever|once in a while)\b", re.I)
_WHEN_WEAR_EN = re.compile(r"\b(?:wears?|wearing|worn|dons?|puts? on)\b[^,;]*\bwhen\b|\bwhen\b[^,;]*\b(?:wears?|"
                           r"wearing|worn|dons?|puts? on)\b", re.I)
_WEAR_EN = re.compile(r"\b(?:wears?|wearing|worn|dons?|donned|puts? on|carr(?:y|ies))\b", re.I)
_GARMENT_EN = re.compile(r"\b(?:hats?|caps?|fedoras?|bowlers?|bonnets?|berets?|helmets?|hoods?|scarf|scarves|shawls?|"
                         r"cloaks?|capes?|coats?|overcoats?|jackets?|vests?|waistcoats?|gloves?|glasses|spectacles|"
                         r"sunglasses|goggles|ties?|bow ties?|neckties?|aprons?|veils?|masks?|earrings?|necklaces?|"
                         r"bracelets?|rings?|watch(?:es)?|boots?|shoes|sandals|belts?|sash(?:es)?|headbands?|"
                         r"bandanas?|turbans?|kerchiefs?|monocles?|pipes?)\b", re.I)
_CLAUSE_LEAD_EN = re.compile(r"^(?:and|with|plus)\s+", re.I)
_ART_EN = re.compile(r"^(?:a|an|the|his|her|their|its|one)\s+", re.I)
_TAIL_EN = re.compile(r"\s+(?:that|which|who|he|she|they|it|worn|wears?|only|seldom|sometimes|occasionally|rarely|"
                      r"now|from|on|at|not|hardly|once|when)\b.*$", re.I)


def _keep_by_action(noun: str, action_text: str) -> bool:
    """The shot's own action names this garment (it goes on / comes off in the shot): the clause stays."""
    noun = (noun or "").strip()
    if not noun or not action_text:
        return False
    if re.search(r"[一-鿿]", noun):
        key = noun[-2:] if len(noun) >= 2 else noun
        return key in action_text or (len(noun) >= 1 and noun[-1] in action_text and noun[-1] in "帽巾镜套衣袍")
    head = noun.split()[-1].lower().rstrip("s")
    return bool(head) and bool(re.search(rf"\b{re.escape(head)}s?\b", action_text, re.I))


def _garment_zh(clause: str) -> str:
    """'软边礼帽不常戴' -> '软边礼帽'; '偶尔戴一顶草帽' -> '草帽'."""
    match = _OPT_ZH.search(clause)
    if not match:
        return clause.strip()
    before = re.sub(r"^(?:他|她|它|其)?(?:平时|平日|通常|出门)?", "", clause[:match.start()].strip())
    before = re.sub(r"(?:平时|平日|通常|并|出门|外出)$", "", before).strip()
    if len(before) >= 2:
        return before
    after = clause[match.end():].strip()
    return re.sub(r"^(?:着|上)?(?:一)?(?:顶|条|件|副|双|块|根|只|个)?", "", after).strip()


def _garment_en(clause: str) -> str:
    """'and a soft-brimmed fedora that he seldom wears' -> 'soft-brimmed fedora'."""
    text = _CLAUSE_LEAD_EN.sub("", clause.strip())
    text = re.sub(r"^(?:sometimes|occasionally|seldom|rarely|now and then|at times)\s+(?:wears?|wearing|dons?)?\s*",
                  "", text, flags=re.I)
    text = _ART_EN.sub("", text)
    return _TAIL_EN.sub("", text).strip(" ,.;")


def optional_garment_en(clause: str) -> bool:
    """True for an English costume clause marked optional / occasional (and about wearing a garment)."""
    text = str(clause or "")
    if _OPT_EN.search(text):
        # "a hat he seldom wears" / "sometimes a scarf" -- never "a hat with a ribbon, sometimes tilted"
        lead = re.match(r"^\s*(?:and\s+|with\s+)?" + _OPT_EN.pattern, text, re.I)
        return bool(_WEAR_EN.search(text) or (lead and _GARMENT_EN.search(text)))
    return bool(_WHEN_WEAR_EN.search(text))


def optional_garment_zh(clause: str) -> bool:
    return bool(_OPT_ZH.search(str(clause or "")))


def resolve_optional_garments_zh(text: Any, action_text: str = "") -> str:
    """zh costume text with every optional-garment clause resolved to not worn ("不戴<garment>")."""
    raw = str(text or "")
    if not raw.strip() or not _OPT_ZH.search(raw):
        return raw
    pieces = re.split(r"([，、；。,;])", raw)
    out: list[str] = []
    absent: list[str] = []
    for index in range(0, len(pieces), 2):
        clause = pieces[index]
        sep = pieces[index + 1] if index + 1 < len(pieces) else ""
        if clause.strip() and optional_garment_zh(clause):
            noun = _garment_zh(clause)
            if not _keep_by_action(noun, action_text):
                if noun and len(noun) <= 12:
                    absent.append(noun)
                continue
        out.append(clause + sep)
    result = "".join(out).rstrip("，、；,; ")
    if absent:
        result = (result + "，" if result else "") + "，".join(f"不戴{n}" if n[-1] in "帽巾镜饰环链套" else f"不穿戴{n}"
                                                             for n in absent)
    return result


def resolve_optional_garments_en(text: Any, action_text: str = "") -> str:
    """en costume text with every optional-garment clause resolved to not worn ("no <garment>")."""
    raw = str(text or "")
    if not raw.strip() or not (_OPT_EN.search(raw) or _WHEN_WEAR_EN.search(raw)):
        return raw
    parts = [p for p in re.split(r"\s*;\s*", raw) if p.strip()]
    out_parts: list[str] = []
    absent: list[str] = []
    for part in parts:
        kept: list[str] = []
        for clause in [c for c in re.split(r"\s*,\s*", part) if c.strip()]:
            subs = re.split(r"\s+and\s+(?=(?:a|an|the|his|her)\s)", clause)
            keep_subs = []
            for sub in subs:
                if optional_garment_en(sub):
                    noun = _garment_en(sub)
                    if not _keep_by_action(noun, action_text):
                        if noun and len(noun.split()) <= 4:
                            absent.append(noun.split()[-1])
                        continue
                keep_subs.append(sub)
            if keep_subs:
                kept.append(" and ".join(keep_subs))
        if kept:
            out_parts.append(", ".join(kept))
    result = "; ".join(out_parts).rstrip(" ,.")
    result = re.sub(r",\s*and$", "", result)
    if absent:
        result = (result + ", " if result else "") + ", ".join(f"no {n}" for n in dict.fromkeys(absent))
    return result


# --------------------------------------------------------------------------- WARDROBE_NOT_LEDGER_PROP_V1
#: where a prop's English noun phrase ends: a preposition, participle, relative or possessive after the noun
_NOUN_CUT_EN = re.compile(r"\s+(?:with|titled|named|called|labell?ed|containing|that|which|whose|made|pulled|never|"
                          r"bound|marked|carved|tucked|stuck|clipped|wrapped|folded|of|on|in|inside|from|into|at|by|"
                          r"for|to|its|their|his|her|has|have|had|is|are|was|were|bears|shows|carries|lies|sits|reads|"
                          r"stays|remains|kept|left|showing|bearing)\b", re.I)
_NOUN_LEAD_EN = re.compile(r"^(?:(?:a|an|the|one|half|piece|pair|part)(?:\s+of)?\s+)+", re.I)
#: never a prop's head noun (a quantity / part word left by an unusual phrase)
_NOT_HEAD = {"half", "piece", "part", "pair", "side", "edge", "corner", "line", "lines", "end", "top", "bottom"}


def prop_heads_en(names: Iterable[Any]) -> list[str]:
    """English head nouns of ledger props ('black, thin barreled ballpoint pen with a metal clip' -> 'pen';
    'Half of a dark ebony tally, its broken edge worn shiny' -> 'tally'; 'thin yellow-paper register titled Qingya
    courtyard on its cover' -> 'register')."""
    heads: list[str] = []
    for name in names or []:
        text = str(name or "").strip()
        if not text or re.search(r"[\u4e00-\u9fff]", text):
            continue
        noun = _NOUN_CUT_EN.split(_NOUN_LEAD_EN.sub("", text), maxsplit=1)[0].strip(" ,.;")
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", noun)
        if words:
            head = words[-1].lower()
            if len(head) >= 3 and head not in _NOT_HEAD and head not in heads:
                heads.append(head)
    return heads


def prop_names_zh(names: Iterable[Any]) -> list[str]:
    """zh ledger prop names and their last-two-character nouns ('黑色钢笔' -> '黑色钢笔', '钢笔')."""
    out: list[str] = []
    for name in names or []:
        text = re.sub(r"[（(].*?[）)]", "", str(name or "")).strip()
        if not text or not re.search(r"[一-鿿]", text):
            continue
        for value in (text, text[-2:] if len(text) >= 3 else ""):
            if value and value not in out:
                out.append(value)
    return out


def _names_prop_zh(clause: str, names: list[str]) -> bool:
    body = clause.strip(" ，、；。")
    for name in names:
        if len(name) >= 2 and name in body:
            return True
        # a one-character name ("笔") only as the clause's object at its end ("胸前口袋插一支黑笔"), never inside a
        # word ("笔挺的西装")
        if len(name) == 1 and body.endswith(name):
            return True
    return False


def strip_ledger_props_zh(text: Any, names: Iterable[Any]) -> str:
    """zh costume text without any clause naming a ledger prop (the ledger states where that prop is)."""
    raw = str(text or "")
    keys = prop_names_zh(names)
    if not raw.strip() or not keys:
        return raw
    pieces = re.split(r"([，、；。,;])", raw)
    out: list[str] = []
    for index in range(0, len(pieces), 2):
        clause = pieces[index]
        sep = pieces[index + 1] if index + 1 < len(pieces) else ""
        if clause.strip() and _names_prop_zh(clause, keys):
            continue
        out.append(clause + sep)
    return "".join(out).rstrip("，、；,; ") or raw


def strip_ledger_props_en(text: Any, names: Iterable[Any]) -> str:
    """en costume text without any clause naming a ledger prop's head noun."""
    raw = str(text or "")
    heads = prop_heads_en(names)
    if not raw.strip() or not heads:
        return raw
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(h) for h in heads) + r")s?\b", re.I)
    if not pattern.search(raw):
        return raw
    out_parts: list[str] = []
    for part in [p for p in re.split(r"\s*;\s*", raw) if p.strip()]:
        kept: list[str] = []
        for clause in [c for c in re.split(r"\s*,\s*", part) if c.strip()]:
            subs = [s for s in re.split(r"\s+and\s+(?=(?:a|an|the|his|her)\s)", clause) if not pattern.search(s)]
            if subs:
                kept.append(" and ".join(subs))
        if kept:
            out_parts.append(", ".join(kept))
    result = "; ".join(out_parts).rstrip(" ,.")
    result = re.sub(r",\s*and$", "", result).strip()
    return result or raw


def clean_costume_en(text: Any, *, prop_names: Iterable[Any] = (), action_text: str = "") -> str:
    """Both rules on an English costume text (H3 subject definitions)."""
    return resolve_optional_garments_en(strip_ledger_props_en(text, prop_names), action_text)


def clean_costume_zh(text: Any, *, prop_names: Iterable[Any] = (), action_text: str = "") -> str:
    """Both rules on a zh costume text (keyframe 服装锁)."""
    return resolve_optional_garments_zh(strip_ledger_props_zh(text, prop_names), action_text)
