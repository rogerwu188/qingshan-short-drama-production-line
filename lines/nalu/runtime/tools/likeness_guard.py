#!/usr/bin/env python3
"""LIKENESS_GUARD_V1: a character whose name is a famous role (or a celebrity) is drawn as that actor (Mac test line
L03 E01, owner review 2026-12-08: the gang member "Loki" -- long narrow face, high cheekbones, long hair tied back --
came out closely resembling the actor known for the Marvel role of that name).  A name that collides with a famous
IP / role pulls the image model to that actor's face: a legal and publishing risk.

* :func:`check` -- a small curated list (:data:`ROLE_NAMES`, :data:`CELEBRITY_NAMES`) matched on the canonical name /
  aliases as whole words, plus a heuristic on the description ("looks like <someone>", 酷似 / 神似 / 像某明星).
* :func:`guard_block` -- the identity-card paragraph for a NEW card at risk: an original character who must not
  resemble any real actor or public figure, anchored on its own short distinctive-features line (the face traits of
  its own description + one signature mark picked from its id) instead of the name.
* :func:`video_note` -- the H3 subject clause for the same character ("an original character who looks like no real
  actor or public figure").
* :func:`advisory` -- for identities that are ALREADY locked: a free list of names at risk for the owner to decide on
  recasting; a locked face is never recast automatically.

Cheap: regex on a few strings, no model call, no gate.  Pure, stdlib only.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable

POLICY_ID = "LIKENESS_GUARD_V1"

#: famous fictional roles a single actor's face is tied to (lower-case, whole-word match on the name / an alias)
ROLE_NAMES: dict[str, str] = {
    # Marvel / DC
    "loki": "Marvel's Loki", "thor": "Marvel's Thor", "tony stark": "Iron Man", "iron man": "Iron Man",
    "steve rogers": "Captain America", "captain america": "Captain America", "wolverine": "Wolverine",
    "deadpool": "Deadpool", "peter parker": "Spider-Man", "spider-man": "Spider-Man",
    "bruce banner": "the Hulk", "natasha romanoff": "Black Widow", "black widow": "Black Widow",
    "wanda maximoff": "Scarlet Witch", "doctor strange": "Doctor Strange", "thanos": "Thanos",
    "bruce wayne": "Batman", "batman": "Batman", "the joker": "the Joker", "joker": "the Joker",
    "harley quinn": "Harley Quinn", "clark kent": "Superman", "superman": "Superman", "wonder woman": "Wonder Woman",
    "diana prince": "Wonder Woman", "aquaman": "Aquaman",
    # film / TV
    "james bond": "James Bond", "harry potter": "Harry Potter", "hermione granger": "Hermione Granger",
    "hermione": "Hermione Granger", "ron weasley": "Ron Weasley", "severus snape": "Severus Snape",
    "snape": "Severus Snape", "voldemort": "Voldemort", "dumbledore": "Dumbledore", "gandalf": "Gandalf",
    "aragorn": "Aragorn", "legolas": "Legolas", "frodo": "Frodo", "jack sparrow": "Jack Sparrow",
    "john wick": "John Wick", "neo": "Neo (The Matrix)", "hannibal lecter": "Hannibal Lecter", "indiana jones": "Indiana Jones", "han solo": "Han Solo",
    "luke skywalker": "Luke Skywalker", "darth vader": "Darth Vader", "rambo": "Rambo", "rocky balboa": "Rocky",
    "terminator": "the Terminator", "ethan hunt": "Ethan Hunt", "jason bourne": "Jason Bourne",
    "forrest gump": "Forrest Gump", "walter white": "Walter White", "heisenberg": "Walter White",
    "jesse pinkman": "Jesse Pinkman", "tony soprano": "Tony Soprano", "vito corleone": "Vito Corleone",
    "michael corleone": "Michael Corleone", "don corleone": "Vito Corleone", "tony montana": "Tony Montana",
    "scarface": "Tony Montana", "tommy shelby": "Thomas Shelby", "thomas shelby": "Thomas Shelby",
    "daenerys": "Daenerys Targaryen", "jon snow": "Jon Snow", "tyrion": "Tyrion Lannister",
    "cersei": "Cersei Lannister", "arya stark": "Arya Stark", "katniss": "Katniss Everdeen",
    "bella swan": "Bella Swan", "edward cullen": "Edward Cullen", "wednesday addams": "Wednesday Addams",
    "lara croft": "Lara Croft", "sherlock": "Sherlock (BBC)", "mr bean": "Mr. Bean", "dexter morgan": "Dexter",
    "geralt": "Geralt of Rivia", "patrick bateman": "Patrick Bateman", "travis bickle": "Travis Bickle", "jack torrance": "Jack Torrance",
    # Chinese roles tied to one actor's face
    "洛基": "Marvel's Loki", "雷神索尔": "Marvel's Thor", "钢铁侠": "Iron Man", "蝙蝠侠": "Batman", "蜘蛛侠": "Spider-Man",
    "哈利波特": "Harry Potter", "哈利·波特": "Harry Potter", "詹姆斯·邦德": "James Bond",
    "甄嬛": "甄嬛（孙俪）", "小燕子": "小燕子（赵薇）", "紫薇格格": "紫薇（林心如）", "东方不败": "东方不败（林青霞）",
    "叶问": "叶问（甄子丹）", "黄飞鸿": "黄飞鸿（李连杰）", "陈真": "陈真（李小龙 / 甄子丹）", "林黛玉": "林黛玉（陈晓旭）",
    "至尊宝": "至尊宝（周星驰）", "紫霞仙子": "紫霞（朱茵）", "韦小宝": "韦小宝（周星驰 / 陈小春）",
    "许文强": "许文强（周润发）", "小马哥": "小马哥（周润发）", "高启强": "高启强（张颂文）", "如懿": "如懿（周迅）",
    "白浅": "白浅（杨幂）", "魏无羡": "魏无羡（肖战）", "蓝忘机": "蓝忘机（王一博）", "花千骨": "花千骨（赵丽颖）",
    "楚乔": "楚乔（赵丽颖）", "范闲": "范闲（张若昀）", "沈腾": "沈腾",
}

#: celebrities / public figures (names alone are a likeness request)
CELEBRITY_NAMES: tuple[str, ...] = (
    "taylor swift", "elon musk", "brad pitt", "tom cruise", "keanu reeves", "leonardo dicaprio", "johnny depp",
    "scarlett johansson", "angelina jolie", "tom hiddleston", "chris hemsworth", "robert downey", "zendaya",
    "margot robbie", "ryan gosling", "ryan reynolds", "henry cavill", "jason statham", "dwayne johnson",
    "the rock", "vin diesel", "al pacino", "robert de niro", "marlon brando", "cillian murphy", "pedro pascal",
    "timothee chalamet", "timothée chalamet", "jackie chan", "bruce lee", "jet li", "donald trump", "joe biden",
    "barack obama", "kim kardashian", "beyonce", "beyoncé", "rihanna", "lady gaga", "billie eilish",
    "成龙", "李小龙", "李连杰", "甄子丹", "周星驰", "周润发", "刘德华", "梁朝伟", "张国荣", "周杰伦", "王一博", "肖战",
    "杨幂", "赵丽颖", "范冰冰", "刘亦菲", "迪丽热巴", "吴京", "胡歌", "彭于晏", "易烊千玺", "王俊凯", "鹿晗", "黄晓明",
    "章子怡", "巩俐", "林青霞", "赵薇", "孙俪", "张颂文",
)

#: a description that asks for someone's face ("looks like Brad Pitt", 「酷似某明星」)
LOOKALIKE = re.compile(r"(?:酷似|神似|长得像|撞脸|像极了|翻版|明星脸|某明星|某演员|"
                       r"\b(?:looks? like|resembl\w*|lookalike|look-alike|spitting image|double of)\s+)"
                       r"([^，。；,.;]{0,24})", re.IGNORECASE)

#: one signature mark per character, picked from its id (a face anchored on its own traits, not the name)
SIGNATURE_ZH = ("左眉尾一道浅疤", "右颧骨上一颗小痣", "鼻梁一处微微的歪折", "下巴中间一道浅浅的沟", "左耳垂上一个旧耳洞",
                "眉心两道竖纹", "上唇一道细小的旧疤", "一侧嘴角略低")
SIGNATURE_EN = ("a thin pale scar at the tail of the left brow", "a small mole on the right cheekbone",
                "a slight kink in the bridge of the nose", "a shallow cleft in the chin",
                "an old empty piercing in the left earlobe", "two vertical lines between the brows",
                "a fine old scar on the upper lip", "one corner of the mouth set slightly lower")


def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


def _word_in(name: str, text: str) -> bool:
    if re.search(r"[一-鿿]", name):
        return name in text
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", text.lower()))


def check(name: Any, aliases: Iterable[Any] = (), description: Any = "") -> list[dict[str, str]]:
    """The likeness risks of one character: [{kind: ROLE|CELEBRITY|DESCRIPTION, matched, note}], [] when none.
    The canonical name / an alias equal to (or made of) a famous role or a celebrity name; a description asking
    for somebody's face."""
    out: list[dict[str, str]] = []
    names = [_clean(n) for n in [name, *aliases] if _clean(n)]
    for own in names:
        low = own.lower()
        for role, note in ROLE_NAMES.items():
            if (low == role or _word_in(role, own)) and not any(r["matched"] == role for r in out):
                out.append({"kind": "ROLE", "matched": role, "note": note, "name": own})
        for celeb in CELEBRITY_NAMES:
            if (low == celeb or _word_in(celeb, own)) and not any(r["matched"] == celeb for r in out):
                out.append({"kind": "CELEBRITY", "matched": celeb, "note": celeb, "name": own})
    desc = _clean(description)
    for celeb in CELEBRITY_NAMES:
        if desc and _word_in(celeb, desc) and not any(r["matched"] == celeb for r in out):
            out.append({"kind": "CELEBRITY", "matched": celeb, "note": f"description names {celeb}", "name": names[0]
                        if names else ""})
    hit = LOOKALIKE.search(desc)
    if hit:
        out.append({"kind": "DESCRIPTION", "matched": _clean(hit.group(0)), "note": "description asks for a "
                    "lookalike", "name": names[0] if names else ""})
    return out


def signature(subject_id: Any, language: str = "zh") -> str:
    table = SIGNATURE_ZH if language == "zh" else SIGNATURE_EN
    seed = int(hashlib.sha256(f"likeness|{subject_id}".encode()).hexdigest()[:8], 16)
    return table[seed % len(table)]


_FACE_WORDS = re.compile(r"[^、，,;；。]*(?:脸|颌|颧|眼|眉|鼻|唇|嘴|发|胡|须|疤|痣|face|jaw|cheek|eye|brow|nose|lip|"
                         r"hair|beard|stubble|scar|mole)[^、，,;；。]*", re.IGNORECASE)


def own_traits(description: Any, limit: int = 4) -> list[str]:
    """The face / hair phrases of the character's own description (its anchors), at most ``limit``."""
    found: list[str] = []
    for m in _FACE_WORDS.finditer(_clean(description)):
        phrase = m.group(0).strip(" 、，,;；。:：")
        phrase = re.sub(r"^外貌[^：:]*[：:]", "", phrase).strip()
        if phrase and phrase not in found:
            found.append(phrase)
        if len(found) >= limit:
            break
    return found


def guard_block(name: Any, subject_id: Any, risks: list[dict[str, str]], description: Any = "",
                language: str = "zh") -> str:
    """The identity-card paragraph of a NEW card whose name / description is a likeness risk; '' when no risk."""
    if not risks:
        return ""
    matched = "、".join(dict.fromkeys(r["note"] for r in risks)) if language == "zh" else \
        "; ".join(dict.fromkeys(r["note"] for r in risks))
    traits = own_traits(description)
    if language == "en":
        anchor = "; ".join(traits + [signature(subject_id, "en")])
        return (f"ORIGINAL CHARACTER (likeness guard): {name} is an original character of this drama; the name only "
                f"happens to match {matched}. The face must not resemble any real actor, any portrayal of that role, "
                f"or any public figure. Build the face only from its own distinctive features: {anchor}.")
    anchor = "、".join(traits + [signature(subject_id, "zh")])
    return (f"【原创人物·防撞脸】{name}是本剧原创人物，名字只是与{matched}重名，与该角色及其扮演者无关；"
            f"脸不得像任何真实演员、该角色的任何扮演者或任何公众人物。只按本人的标志特征塑造面孔：{anchor}。")


def video_note() -> str:
    return "an original character who looks like no real actor or public figure"


def advisory(characters: Iterable[dict[str, Any]], *, locked: Iterable[str] = ()) -> dict[str, Any]:
    """Free advisory over a cast: ``rows`` = every character at risk; ``locked_at_risk`` = those whose identity is
    already locked (the owner decides on recasting; nothing is regenerated automatically).  ``characters`` rows:
    {subject_id|character_id|asset_id, name|canonical_name, aliases, appearance|description}."""
    locked = {str(x) for x in locked}
    rows = []
    for row in characters or []:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("subject_id") or row.get("character_id") or row.get("asset_id") or row.get("entity_id")
                  or "")
        name = row.get("name") or row.get("canonical_name") or row.get("display_name") or cid
        risks = check(name, row.get("aliases") or [], row.get("appearance") or row.get("appearance_ch1")
                      or row.get("description") or "")
        if risks:
            rows.append({"character_id": cid, "name": _clean(name), "locked": cid in locked, "risks": risks})
    return {"policy": POLICY_ID, "rows": rows,
            "locked_at_risk": [r["name"] for r in rows if r["locked"]],
            "advice": ("Locked identities at likeness risk are not recast automatically: the owner decides (recast = "
                       "regenerate that one identity with the guard; or keep the character off-screen)."
                       if any(r["locked"] for r in rows) else "")}
