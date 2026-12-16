"""HERO_PROP_PLATE_V1 (Mac line L02 E03, owner review 2026-12-09): the heroine's folding fan (玉骨扇) changed design
four times across the H3 units of one sword fight -- the signature weapons and masks had no reference picture, only
ROAN products (``video_reference_card``) and carded creatures did.

A *hero prop* is a prop card a series character holds in the hand or wears on the face, whose name is a weapon /
fighting tool / mask, used in at least :data:`MIN_SHOTS` shots of the episode; at most :data:`MAX_PER_OWNER` per
character (most-used first).  Cups, lamps, maps, letters, jewellery never qualify.  S3 makes one LOCKED people-free
product-style card for each (once per series: later episodes reuse the locked card), the H3 units where the prop is
prominent get it as a reference picture when a slot is free (faces, creature and room keep priority), and a failed
card is simply no card -- never a gate.  Pure functions, no I/O."""
from __future__ import annotations

import re
from typing import Any, Iterable

SPEC_FLAG = "hero_prop"
MIN_SHOTS = 2
MAX_PER_OWNER = 2

#: weapons / fighting tools / masks, Chinese
HERO_ZH = re.compile(r"剑|刀|枪|扇|鞭|棍|杖|戟|矛|斧|锤|锏|弓|弩|匕首|飞镖|镖|钩|叉|拂尘|铁尺|"
                     r"面具|鬼面|面甲|面罩|铁面|傩面")
#: weapons / fighting tools / masks, English
HERO_EN = re.compile(r"\b(?:sword|longsword|broadsword|blade|sabre|saber|katana|dagger|knife|machete|gun|handgun|"
                     r"pistol|revolver|rifle|shotgun|fan|whip|staff|spear|halberd|glaive|axe|hammer|mace|bow|"
                     r"crossbow|club|baton|cudgel|nunchaku|mask)s?\b", re.I)
_HELD_ZH = re.compile(r"手|脸|面部|面上")
_HELD_EN = re.compile(r"\b(?:hand|hands|face)\b", re.I)
_HEAD_SPLIT = re.compile(r",|;|\s+(?:with|whose|that|which|in|on|at|exposing|covering)\s+", re.I)


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _uses(card: dict[str, Any]) -> int:
    return len([s for s in card.get("used_in_shot_ids") or [] if _clean(s)])


def _creature(card: dict[str, Any]) -> bool:
    return _clean(card.get("kind")).upper() in {"CREATURE", "ANIMAL"} or isinstance(card.get("creature_card"), dict)


def _english_head(card: dict[str, Any]) -> str:
    """The noun phrase that opens the English description ("A closed folding fan with white jade ribs, ..." ->
    "A closed folding fan") plus the card name when it is ASCII (L03: "graz_gun" -> "graz gun")."""
    desc = _clean(card.get("description_en") or card.get("name_en"))
    head = _HEAD_SPLIT.split(desc, maxsplit=1)[0] if desc else ""
    name = _clean(card.get("name"))
    if name.isascii():
        head = f"{head} {re.sub(r'[_-]+', ' ', name)}"
    return head


def is_hero_prop_card(card: Any) -> bool:
    """A held-in-hand / worn-on-face weapon or mask of a series character (not a creature)."""
    if not isinstance(card, dict) or _creature(card):
        return False
    if not _clean(card.get("owner_id")).startswith("CHAR-"):
        return False
    hand = _clean(card.get("hand"))
    if not (_HELD_ZH.search(hand) or _HELD_EN.search(hand)):
        return False
    name = _clean(card.get("name"))
    return bool((name and not name.isascii() and HERO_ZH.search(name)) or HERO_EN.search(_english_head(card)))


def hero_prop_cards(contract: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The episode's hero prop cards from ``props.reference_cards``: used in >= MIN_SHOTS shots, at most
    MAX_PER_OWNER per owner (most-used first, writer order on ties), in writer order."""
    cards = ((contract or {}).get("props") or {}).get("reference_cards") if isinstance(
        (contract or {}).get("props"), dict) else []
    rows = [c for c in cards or [] if is_hero_prop_card(c) and _uses(c) >= MIN_SHOTS and _clean(c.get("entity_id"))]
    keep: set[str] = set()
    by_owner: dict[str, list[dict[str, Any]]] = {}
    for card in rows:
        by_owner.setdefault(_clean(card.get("owner_id")), []).append(card)
    for owned in by_owner.values():
        ranked = sorted(enumerate(owned), key=lambda pair: (-_uses(pair[1]), pair[0]))
        keep.update(_clean(c.get("entity_id")) for _, c in ranked[:MAX_PER_OWNER])
    return [c for c in rows if _clean(c.get("entity_id")) in keep]


#: a weapon's holder named beside it: the card drew both, and H3 then played a drawn sword with its scabbard on
_CARRIER = r"(?:scabbard|sheath|holster|quiver|case|stand|holder)"
_CARRIER_CLAUSE = re.compile(rf"\s*(?:,|;|\band\b|\bwith\b|\bin\b)\s*(?:(?:a|an|its|the|his|her)\s+)?(?:[\w-]+\s+){{0,4}}{_CARRIER}\b(?=[,;.]|\s*$)", re.I)
_CARRIER_ZH = re.compile(r"[，、；]?(?:配|带|连|附)?[^，、；。]{0,8}(?:剑鞘|刀鞘|枪套|箭囊|鞘)(?=[，、；。]|$)")


def card_description(card: dict[str, Any], *, one_object: bool = False) -> str:
    """The physical description the prop card is drawn from (English first: the image model reads it best).
    ``one_object`` (H3_SIX_SECTION_V1): the thing itself without its scabbard, holster or stand."""
    text = _clean(card.get("description_en")) or _clean(card.get("description")) or _clean(card.get("name"))
    if not one_object:
        return text
    alone = _clean(_CARRIER_ZH.sub("", _CARRIER_CLAUSE.sub("", text))) or text
    return alone + " (The card shows this one object only: no scabbard, sheath, holster, stand or second item.)"


#: the people-free product-style composition of a hero prop card
CARD_COMPOSITION = ("构图：产品图式道具参考卡：单件道具完整入画、居中、略带透视的四分之三角度，"
                    "纯净中性浅灰底，无人物、无手、无人体任何部位、无环境、无其他道具、无文字。"
                    "可折叠/可开合的道具（折扇、伞、盒）以合拢状态完整呈现；面具正面朝镜头。"
                    "同一道具后续每个视频镜头都按这张卡的形制、颜色、材质与尺寸绘制。")


def chunk_hero_props(shots: Iterable[dict[str, Any]], hero_ids: Iterable[str],
                     people: Iterable[str] = ()) -> list[str]:
    """The hero props of a chunk, most prominent first: a prop the shots' continuity names as held (``held`` rows
    count double) or worn; held / worn by one of ``people`` (the chunk's faces, the exchange's actor first) counts
    more, the actor's most; never a prop nobody holds or wears."""
    wanted = {str(h) for h in hero_ids if h}
    faces = [str(p) for p in people if p]
    score: dict[str, float] = {}
    order: list[str] = []
    for shot in shots:
        spec = (shot or {}).get("prompt_spec") if isinstance((shot or {}).get("prompt_spec"), dict) else (shot or {})
        cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        for key, weight in (("held", 2.0), ("props", 1.0)):
            for row in cont.get(key) or []:
                if not isinstance(row, dict):
                    continue
                pid = _clean(row.get("prop_id"))
                if pid not in wanted:
                    continue
                ends = [row.get("start") or {}, row.get("end") or {}]
                holders = {_clean(e.get("holder")) for e in ends if isinstance(e, dict)}
                places = " ".join(_clean(e.get("place")) + " " + _clean(e.get("place_en"))
                                  for e in ends if isinstance(e, dict))
                worn = bool(re.search(r"脸|面|face", places, re.I))
                if not (holders - {""}) and not worn and key != "held":
                    continue
                # the actor's weapon first, then anything a face of the chunk holds or wears
                bonus = (1.5 if faces and faces[0] in holders else
                         1.0 if (holders & set(faces)) or (worn and faces) else 0.0)
                if pid not in score:
                    order.append(pid)
                score[pid] = score.get(pid, 0.0) + weight + bonus
    return sorted(order, key=lambda pid: (-score[pid], order.index(pid)))

