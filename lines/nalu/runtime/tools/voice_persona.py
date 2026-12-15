#!/usr/bin/env python3
"""Character voice persona: what a character SOUNDS like, carried from the series bible into casting and the H3 prompt.

Line owner 2026-12-04 (cluster-2 焚骨宴 E01): 「人物说话还有提升空间，更突出角色的特点，比如E01这个老嬷嬷的心狠手辣声音要再
狠毒一些，小女孩一开始带着哭腔这样的，会更好」.  Measured on that cut: the vicious matron was cast 「坚毅英姿」 (a brisk,
reliable heroine's voice, F0 ~230 Hz, ~4 chars/s -- not slow, not rough), the frightened 12-year-old 「元气少女」 (bright,
bubbly; HNR 11 dB, clean, no catch in the voice), and no prompt said anything about either character's voice beyond
gender + age.  The series card's ``voice`` is the character's *diction* (words, sentence length); nothing described the
*sound*.

A ``voice_persona`` (SERIES_CARD ``characters[]`` row, or the episode's CAST_PROPS ``cast[]`` row) is one line: timbre,
age, texture and typical attitude (「低哑粗粝的中年妇人嗓，说话慢，字字带冷笑，狠毒」); ``voice_persona_en`` is its English
twin (written by the writer, else the screenplay translator, else :func:`fallback_en`).  It is used three ways:

* **casting** (:func:`rank_voices`, :func:`plan_persona_casting`, run free at the start of S4): the provider catalog's
  name / style / description are matched against the persona's traits (hoarse, low, shrill, cold, vicious, old,
  child-like, tearful, gentle, bright ...).  A character whose cast voice CONTRADICTS the persona (a venomous matron on a
  bright heroine voice) is recast to the best-fitting unused voice of the same gender -- only while the character has
  no locked voice and no reference was generated for it yet, so it never costs a credit and never changes a voice the
  audience has already heard;
* **distinct same-gender voices** (:func:`plan_distinct_casting`, owner 2026-12-07, run free right after the persona
  check): a NEW character's voice must sound clearly apart from every same-gender scene partner (age band, median
  F0 >= 4 semitones, texture; resemblyzer cosine of measured references < 0.75) -- H3 blends near voices in a
  multi-speaker chunk.  Locked voices never move; locked pairs that are too close are only reported;
* **the H3 prompt** (h3_scene_chunk / h3_director_prompt_v2): every chunk names the voice in the same words, gender +
  age + persona ("a 45-to-52-year-old woman's voice, low, hoarse and rasping, slow and venomous, a sneer under every
  word") -- the drift fix of #405 keeps holding because the words are identical in every chunk;
* **the ROAN host** keeps his / her own voice: :func:`host_character_ids` names the host character of an active ROAN
  job; the persona never reaches that character's casting or timbre words (the per-line Delivery still does).

Pure helpers + one optional runtime lookup (the ROAN host); no network, no credits.  Never a gate.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "nalu.voice_persona_check.v1"
HERE = Path(__file__).resolve().parent

# trait -> (zh / catalog words, English words).  Matched on the persona (zh + en) and on a catalog voice's
# name + style + description.  Short and concrete: the words casting directors and the Giggle catalog actually use.
TRAITS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "hoarse": (("沙哑", "嘶哑", "粗粝", "粗哑", "低哑", "哑嗓", "破锣", "烟嗓", "沧桑", "颗粒感", "粗嗓"),
               ("hoarse", "rasp", "gravel", "husky", "rough", "croak", "smoky")),
    "low": (("低沉", "低哑", "中低频", "浑厚", "醇厚", "深沉", "沉嗓", "低音", "厚重"),
            ("low", "deep", "bass", "heavy")),
    "shrill": (("尖厉", "尖细", "尖利", "尖声", "尖嗓", "尖亮", "拔高", "高亢", "偏高", "尖刻"),
               ("shrill", "piercing", "high-pitched", "sharp-voiced", "screech")),
    "cold": (("冷", "阴冷", "冷厉", "冷硬", "冷峻", "冷艳", "冰冷", "清冷", "冷淡", "冷漠", "冷笑", "冷意"),
             ("cold", "icy", "chill", "frosty")),
    "vicious": (("狠毒", "阴狠", "狠辣", "狠厉", "心狠", "恶毒", "毒辣", "老辣", "泼辣", "泼劲", "刻薄", "尖酸", "凶狠",
                 "暴戾", "阴毒", "狠劲", "阴险", "歹毒", "嚣张", "挑衅", "心机", "反派"),
                ("venom", "vicious", "cruel", "menac", "sneer", "spite", "malic", "nasty", "sinister", "villain",
                 "wicked", "poison")),
    "commanding": (("威严", "压迫", "霸气", "掌控", "强势", "号令", "威而", "严厉"),
                   ("command", "authorit", "imperious", "domineer", "stern", "overbearing")),
    "old": (("苍老", "年长", "老年", "老妇", "老妪", "老太", "婆子", "嬷嬷", "老嬷嬷", "老爷子", "奶奶", "老者", "老头", "老翁"),
            ("old", "elderly", "aged", "crone", "grandmother", "grandfather")),
    "child": (("稚气", "稚嫩", "童声", "奶气", "孩童", "小女孩", "小姑娘", "小丫头", "小丫鬟", "女童", "男童", "幼", "萌",
               "未足", "小孩", "少女音", "少年音"),
              ("child", "childlike", "little girl", "little boy", "small and young", "young girl", "young boy",
               "thin and young", "kid")),
    "fragile": (("哭腔", "哽咽", "发颤", "颤抖", "怯", "柔弱", "隐忍", "哀怨", "忧郁", "委屈", "惊恐", "抽噎", "带哭",
                 "可怜", "胆小", "微颤", "含泪", "泪"),
                ("tearful", "sob", "trembl", "tremul", "frighten", "fearful", "timid", "fragile", "weep", "whimper",
                 "quaver", "shaky", "plaintive")),
    "gentle": (("温柔", "温和", "温暖", "温润", "亲切", "慈爱", "慈祥", "和蔼", "柔和", "治愈", "安抚", "暖心", "宠溺"),
               ("gentle", "warm", "kind", "tender", "soothing", "caring", "motherly")),
    "bright": (("明亮", "元气", "活泼", "俏皮", "甜美", "阳光", "灵动", "笑意", "轻快", "活力", "开朗", "爽朗", "清脆",
                "天真", "甜妹", "可爱"),
               ("bright", "cheerful", "sweet", "bubbly", "playful", "perky", "sunny", "upbeat", "lively", "chirpy")),
    "brisk": (("干练", "利落", "果断", "坚定", "坚毅", "英气", "正气", "飒"),
              ("brisk", "crisp", "decisive", "resolute", "no-nonsense", "heroic")),
    "slow": (("慢条斯理", "说话慢", "语速慢", "偏慢", "缓慢", "拖长", "越狠越慢", "一字一顿", "慢慢"),
             ("slow", "drawl", "unhurried", "measured")),
    "breathy": (("气声", "气息感", "虚弱", "气若游丝", "有气无力", "病弱", "气音"),
                ("breathy", "whisper", "faint", "weak", "feeble")),
}
#: a persona trait the voice must NOT have (a venomous matron on a bright, gentle voice).  Symmetric pairs.
OPPOSITE: dict[str, tuple[str, ...]] = {
    "vicious": ("gentle", "bright"),
    "cold": ("gentle", "bright"),
    "fragile": ("bright", "commanding", "brisk"),
    "child": ("old", "low"),
    "old": ("child",),
    "hoarse": (),
    "low": ("child",),
    "shrill": ("low",),
    "commanding": ("fragile",),
    "gentle": ("vicious", "cold"),
    "bright": ("vicious", "cold", "fragile"),
    "brisk": ("fragile",),
    "slow": (),
    "breathy": ("commanding",),
}
#: catalog styles that are announcer / ad voices, not actors (CLAUDE_CODE_PRODUCTION.md 选角规则): never a persona pick
_ANNOUNCER = re.compile(r"口播|播报|主播|解说|带货|旁白|主持|电台|DJ|赛评|广告|新闻|百科|咨询", re.I)
#: dialect / regional voices: only when the persona itself asks for an accent
_DIALECT = re.compile(r"地方特色|粤语|港普|方言|东北|陕西|河南|广西|台湾腔|台式")
_NEGATION = re.compile(r"(?:不|没有|并不|毫无|无)$")


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def persona_text(value: Any) -> str:
    """A persona given as a string, or as a mapping ({timbre, age, texture, attitude, ...}) -> one line."""
    if isinstance(value, dict):
        return "；".join(_clean(v) for k, v in value.items() if _clean(v) and not (str(k) == "en" or str(k).endswith("_en")))
    if isinstance(value, (list, tuple)):
        return "；".join(_clean(v) for v in value if _clean(v))
    return _clean(value)


def persona_text_en(value: Any) -> str:
    if isinstance(value, dict):
        return "; ".join(_clean(v) for k, v in value.items() if _clean(v))
    if isinstance(value, (list, tuple)):
        return "; ".join(_clean(v) for v in value if _clean(v))
    return _clean(value)


#: EXCITED_TREMBLE_V1 (The Ransom of Red Chief E01, 2026-12-15): "trembling with excitement" is not a fragile voice --
#: a tremble / quaver word whose own clause names excitement, joy or rage never makes the persona "tearful and
#: frightened" (it was injected into the Delivery of an adult man's war-cry).  Other fragile words are unaffected.
_TREMBLE_ZH = ("发颤", "颤抖", "微颤")
_TREMBLE_EN = ("trembl", "tremul", "quaver", "shaky")
_AROUSED = re.compile(r"兴奋|激动|狂喜|亢奋|欣喜|雀跃|愤怒|暴怒|狂怒|excite|thrill|glee|joy|delight|eager|elat|euphor|"
                      r"rage|fury|furious|anger|angry|wrath|exhilar", re.I)
_CLAUSE = re.compile(r"[^,;.!?，；。！？、]+")


def _aroused_tremble(joined: str, start: int) -> bool:
    for m in _CLAUSE.finditer(joined):
        if m.start() <= start < m.end():
            return bool(_AROUSED.search(m.group(0)))
    return False


def traits(*texts: Any) -> set[str]:
    """Trait tags found in the texts (zh words, English stems).  A zh word right after a negation (不温柔) is ignored."""
    found: set[str] = set()
    joined = " ".join(_clean(t) for t in texts if _clean(t))
    low = joined.lower()
    for tag, (zh_words, en_words) in TRAITS.items():
        for w in zh_words:
            for m in re.finditer(re.escape(w), joined):
                if tag == "fragile" and w in _TREMBLE_ZH and _aroused_tremble(joined, m.start()):
                    continue
                if not _NEGATION.search(joined[max(0, m.start() - 2):m.start()]):
                    found.add(tag)
                    break
            if tag in found:
                break
        if tag not in found:
            for w in en_words:
                hit = next((m for m in re.finditer(r"\b" + re.escape(w), low)
                            if not (tag == "fragile" and w in _TREMBLE_EN and _aroused_tremble(low, m.start()))), None)
                if hit:
                    found.add(tag)
                    break
    return found


# ------------------------------------------------------------------------------------------- English fallback
_EN_FALLBACK_ORDER = (("hoarse", "hoarse and rasping"), ("low", "low"), ("shrill", "shrill and sharp"),
                      ("old", "old"), ("child", "small and young"), ("breathy", "breathy and weak"),
                      ("slow", "slow"), ("cold", "cold"), ("vicious", "venomous, a sneer under the words"),
                      ("commanding", "commanding"), ("fragile", "frightened and tearful, the voice trembling"),
                      ("gentle", "gentle and warm"), ("bright", "bright and lively"), ("brisk", "brisk and crisp"))


def fallback_en(zh: str) -> str:
    """English persona words from the zh persona's traits (when neither the writer nor the translator gave one):
    "hoarse and rasping, low, old, cold, venomous, a sneer under the words".  "" when no trait is recognised."""
    tags = traits(zh)
    return ", ".join(words for tag, words in _EN_FALLBACK_ORDER if tag in tags)


def entity_persona(entity: dict[str, Any] | None, *, raw: bool = False) -> tuple[str, str]:
    """(zh persona, English persona) of a contract character entity ('' when absent).  Unless ``raw``, a persona whose
    acoustic words contradict the character's locked voice reference comes back with those words rewritten to the
    reference's measured timbre (:func:`reference_rewrite`, written at S4 by :func:`plan_reference_agreement`)."""
    e = entity or {}
    zh = persona_text(e.get("voice_persona"))
    en = persona_text_en(e.get("voice_persona_en"))
    if zh and not en and not re.search(r"[㐀-鿿]", zh):
        en = zh  # an English series writes the persona in English
    if not raw and (zh or en) and e.get("character_id"):
        hit = reference_rewrite(str(e["character_id"]), zh, en)
        if hit:
            zh, en = hit
        return _with_nudge(str(e["character_id"]), zh, en)
    return zh, en


_PROMPT_SAFE = re.compile(r"[^A-Za-z0-9 ,;:'()\-]")


def prompt_words(entity: dict[str, Any] | None, *, limit: int = 160) -> str:
    """The persona's English words for an H3 voice definition: no CJK, no quotes, at most ``limit`` chars cut on a
    word boundary.  "" when the entity has no English persona."""
    _zh, en = entity_persona(entity)
    if not en or re.search(r"[㐀-鿿]", en):
        return ""
    text = _PROMPT_SAFE.sub(" ", en)
    text = re.sub(r"\s+", " ", text).strip(" ,;.:")
    # it follows "a 45-to-52-year-old woman's voice, ": a leading article would read "..., a low voice"
    text = re.sub(r"^(?:an?|the)\s+", "", text, flags=re.I)
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")
    return text


# ------------------------------------------------------------------------------------------- per-line delivery
#: the persona's ATTITUDE (not its timbre) leads every line's Delivery, unless the line's own direction already says
#: it: (trait, words, the words that mean it is already said).  Lab 2026-12-04 (焚骨宴 E01 VU-003): persona in the voice
#: definition + this lead.
ATTITUDE_EN = (("vicious", "venomous, a sneer in the voice", ("venom", "sneer", "spite", "cruel", "vicious", "malic")),
               ("fragile", "tearful and frightened, the voice trembling and catching",
                ("tear", "sob", "cry", "weep", "trembl", "quaver", "catch")),
               ("cold", "cold", ("cold", "icy", "chill")),
               ("commanding", "commanding", ("command", "authorit", "stern", "imperious")))


def attitude_words(entity: dict[str, Any] | None) -> str:
    """"venomous, a sneer in the voice" / "tearful and frightened, ..." from the persona's attitude traits ('')."""
    zh, en = entity_persona(entity)
    if not (zh or en):
        return ""
    tags = traits(zh, en)
    return ", ".join(words for tag, words, _said in ATTITUDE_EN if tag in tags)


def with_attitude(delivery: str, entity: dict[str, Any] | None) -> str:
    """``Delivery: <persona attitude>; <the line's own direction>.`` -- the attitude words the line's direction does
    not already carry; the delivery unchanged when there is nothing to add.  An empty delivery gets the attitude
    alone (a line the writer gave no vocal note still sounds like the character)."""
    zh, en = entity_persona(entity)
    if not (zh or en):
        return delivery
    tags = traits(zh, en)
    body = re.sub(r"^Delivery:\s*", "", delivery or "").strip().rstrip(".")
    low = body.lower()
    lead = [words for tag, words, said in ATTITUDE_EN if tag in tags and not any(w in low for w in said)]
    if not lead:
        return delivery
    head = ", ".join(lead)
    text = f"{head}; {body[:1].lower() + body[1:]}" if body and not re.match(r"I\b|[A-Z]{2}", body) else \
        (f"{head}; {body}" if body else head)
    return f"Delivery: {text[0].upper()}{text[1:]}."


# ------------------------------------------------------------------------------------------- casting
def _age_class(value: Any) -> str:
    """child / youth / adult / senior from an apparent age range or a catalog age label."""
    text = str(value or "").lower()
    nums = [int(n) for n in re.findall(r"\d{1,3}", text)]
    if nums:
        age = sum(nums[:2]) / len(nums[:2])
        return "child" if age < 11 else "youth" if age <= 25 else "senior" if age >= 55 else "adult"
    if "child" in text or "kid" in text:
        return "child"
    if "elder" in text or "senior" in text or "old" in text:
        return "senior"
    if "youth" in text or "young" in text or "teen" in text:
        return "youth"
    if "middle" in text or "adult" in text:
        return "adult"
    return ""


_AGE_DISTANCE = {("child", "youth"): 1, ("youth", "adult"): 1, ("adult", "senior"): 1, ("child", "adult"): 3,
                 ("youth", "senior"): 2, ("child", "senior"): 4}


def _age_gap(a: str, b: str) -> int:
    if not a or not b or a == b:
        return 0
    return _AGE_DISTANCE.get((a, b)) or _AGE_DISTANCE.get((b, a)) or 2


def voice_text(row: dict[str, Any]) -> str:
    return " ".join(_clean(row.get(k)) for k in ("voice_name", "name", "style", "description", "prompt")
                    if _clean(row.get(k)))


def score_voice(persona_tags: set[str], row: dict[str, Any], *, age: Any = None, persona_hint: str = "") -> dict[str, Any]:
    """How well one catalog voice fits a persona: +2 per shared trait, -3 per contradicted trait, -1 per age class of
    distance (a 12-year-old on an elderly voice), -4 for an announcer / ad voice, -4 for a dialect voice the persona
    does not ask for.  Pure."""
    vt = traits(voice_text(row))
    shared = sorted(persona_tags & vt)
    against = sorted({t for p in persona_tags for t in OPPOSITE.get(p, ()) if t in vt})
    want_age = _age_class(age)
    have_age = _age_class(row.get("age"))
    if want_age == "child" and have_age == "youth":
        gap = 0  # a 12-year-old is cast on a young (youth) voice: CLAUDE_CODE_PRODUCTION.md 选角规则
    else:
        gap = _age_gap(want_age, have_age)
    announcer = bool(_ANNOUNCER.search(_clean(row.get("style")) + " " + _clean(row.get("voice_name") or row.get("name"))))
    dialect = bool(_DIALECT.search(voice_text(row))) and not _DIALECT.search(persona_hint)
    score = 2 * len(shared) - 3 * len(against) - gap - (4 if announcer else 0) - (4 if dialect else 0)
    return {"score": score, "shared": shared, "against": against, "age_gap": gap, "announcer": announcer,
            "dialect": dialect,
            "voice_traits": sorted(vt)}


def rank_voices(persona_tags: set[str], catalog: Iterable[dict[str, Any]], *, gender: str | None, language: str,
                age: Any = None, used: Iterable[str] = (), limit: int = 5, persona_hint: str = "") -> list[dict[str, Any]]:
    """Catalog voices of the character's gender and language, best persona fit first (ties: catalog order)."""
    taken = {str(v) for v in used if v}
    lang = str(language or "").lower()[:2]
    out = []
    for index, row in enumerate(catalog or []):
        if not isinstance(row, dict) or not row.get("voice_id") or str(row["voice_id"]) in taken:
            continue
        g = str(row.get("gender") or "").lower()
        if gender and g and g != gender:
            continue
        if gender and not g:
            continue
        rl = str(row.get("language") or "").lower()[:2]
        if lang and rl and rl != lang:
            continue
        if lang in ("ja", "ko", "es") and rl != lang:
            continue  # a language the free catalog does not carry: never an untagged (zh / en) catalog voice
        s = score_voice(persona_tags, row, age=age, persona_hint=persona_hint)
        out.append({"voice_id": str(row["voice_id"]), "voice_name": _clean(row.get("voice_name") or row.get("name")),
                    "gender": g, "age": row.get("age"), "style": row.get("style"), **s, "_i": index})
    out.sort(key=lambda r: (-r["score"], r["_i"]))
    for r in out:
        r.pop("_i", None)
    return out[:limit]


#: a recast happens only when the cast voice contradicts the persona or shares none of its traits, AND the best
#: candidate shares at least one trait, contradicts none and scores this much higher
RECAST_MARGIN = 4


def plan_persona_casting(character_entities: Iterable[dict[str, Any]], catalog_voices: dict[str, dict[str, Any]], *,
                         provider_catalog: Iterable[dict[str, Any]], language: str = "zh",
                         locked_keys: Iterable[str] = (), generated_keys: Iterable[str] = (),
                         host_ids: Iterable[str] = ()) -> dict[str, Any]:
    """One row per character that has a persona and a catalog voice: the cast voice's fit and, when it contradicts the
    persona (and the character is not locked, has no generated reference this episode, and is not the ROAN host), the
    better-fitting unused voice of the same gender.  Pure."""
    import voice_gender as _vg  # noqa: PLC0415 -- same directory
    provider = [r for r in provider_catalog or [] if isinstance(r, dict)]
    by_id = {str(r.get("voice_id")): r for r in provider if r.get("voice_id")}
    locked = {str(k).lower() for k in locked_keys}
    generated = {str(k).lower() for k in generated_keys}
    hosts = {str(k).lower() for h in host_ids for k in _vg.entity_keys(str(h))}
    used = {str((row or {}).get("voice_id") or "") for row in (catalog_voices or {}).values() if isinstance(row, dict)}
    rows, recasts = [], []
    for entity in character_entities or []:
        if not isinstance(entity, dict) or not entity.get("character_id"):
            continue
        cid = str(entity["character_id"])
        zh, en = entity_persona(entity, raw=True)
        if not (zh or en):
            continue
        keys = _vg.entity_keys(cid)
        key = next((k for k in keys if isinstance((catalog_voices or {}).get(k), dict)
                    and catalog_voices[k].get("voice_id")), None)
        if not key:
            continue
        cat = catalog_voices[key]
        tags = traits(zh, en)
        voice_id = str(cat.get("voice_id"))
        current_row = {**(by_id.get(voice_id) or {}), **{k: cat.get(k) for k in ("voice_name", "style", "description")
                                                         if cat.get(k)}, "voice_id": voice_id}
        fit = score_voice(tags, current_row, age=entity.get("apparent_age_range"), persona_hint=f"{zh} {en}")
        row = {"character_id": cid, "catalog_key": key, "name": entity.get("canonical_name"), "persona": zh or en,
               "persona_traits": sorted(tags), "voice_id": voice_id,
               "voice_name": cat.get("voice_name") or current_row.get("voice_name"), "fit": fit}
        status = ("CONTRADICTS" if fit["against"] else "NO_SHARED_TRAIT" if tags and not fit["shared"] else "OK")
        skip = ("ROAN_HOST" if {k.lower() for k in keys} & hosts else
                "LOCKED" if {k.lower() for k in keys} & locked else
                "REFERENCE_ALREADY_GENERATED" if {k.lower() for k in keys} & generated else "")
        gender = _vg.norm_gender(cat.get("voice_gender")) or _vg.character_gender(entity).get("gender")
        ranked = rank_voices(tags, provider, gender=gender, language=language,
                             age=entity.get("apparent_age_range"), used=used - {voice_id}, limit=3,
                             persona_hint=f"{zh} {en}") if tags else []
        row["suggestions"] = [{k: r[k] for k in ("voice_id", "voice_name", "style", "score", "shared", "against")}
                              for r in ranked]
        best = next((r for r in ranked if r["voice_id"] != voice_id), None)
        if status != "OK" and best and best["score"] >= fit["score"] + RECAST_MARGIN and best["shared"] \
                and not best["against"]:
            if skip:
                status = f"CONTRADICTS_KEPT_{skip}"
            else:
                status = "RECAST"
                used.add(best["voice_id"])
                row["recast"] = {"from_voice_id": voice_id, "to_voice_id": best["voice_id"],
                                 "to_voice_name": best["voice_name"], "to_gender": best["gender"] or gender,
                                 "to_style": best.get("style"), "score": best["score"], "from_score": fit["score"]}
                recasts.append(row["recast"] | {"character_id": cid, "catalog_key": key})
        row["status"] = status
        rows.append(row)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"schema": SCHEMA, "language": language, "counts": counts, "rows": rows, "recasts": recasts}


# ------------------------------------------------------------------------------------------- persona vs locked reference
# Owner 2026-12-07 (cluster-2 焚骨宴 E04-E07, PR #463 findings): 阿拾's persona asked H3 for "low, husky, more breath than
# sound" while her locked reference is a soft, fairly high 257 Hz voice; 主母 "soft, light" on an imperious reference,
# 春杏 "small, weak" on a bright one, 刘嬷嬷 "thick, chesty, heavy in the throat" on a crisp 236 Hz heroine voice.  Every
# chunk pulled H3 two ways (reference vs words) and the timbre drifted from line to line.  Rule: the persona's ACOUSTIC
# words (pitch, timbre, texture) must agree with the character's locked reference; when they contradict, those words
# are rewritten to describe the reference (measured F0 + the reference voice's catalog description).  Attitude and
# emotion words stay; the per-line Delivery and vocal-texture tags (#433) still apply line by line.  A character is
# never recast here: its reference is locked (or was generated this episode), and the audience keeps its voice.
REFERENCE_SCHEMA = "nalu.voice_persona_reference.v1"
REFERENCE_FILE = "voice_persona_reference.json"
REFERENCE_ENV = "NALU_VOICE_PERSONA_REFERENCE"

#: persona acoustic claim -> (zh pattern, English pattern).  Matched per clause of the persona.
ACOUSTIC_CLAIMS: dict[str, tuple[str, str]] = {
    "low": (r"低|沉|厚|浑|中低", r"\blow\b|\blower\b|\bdeep\b|\bchesty\b|\bthick\b|\bbass\b|\bbaritone\b"),
    "high": (r"尖|高亢|拔高|偏高|高音", r"shrill|high-pitched|piercing|squeak|\bhigh\b"),
    "rough": (r"沙|哑|粗|烟嗓|颗粒|喉音|鼻音|破锣|嘶",
              r"husk|hoarse|rasp|gravel|rough|croak|smoky|nasal|throat|grating"),
    "breathy": (r"气多声少|气声|气音|气若游丝|有气无力|气息感|^虚$",
                r"breathy|more breath than|mostly breath|whisper|airy|breath-starved|breathless"),
    "soft": (r"柔|软|细弱|虚弱|^轻$|轻柔|轻声|声轻|薄", r"\bsoft\b|\blight\b|\bsmall\b|\bfaint\b|\bweak\b|\bthin\b|\bfeeble\b"),
}
#: gender -> (low ceiling Hz, high floor Hz, very-high floor Hz) of a reference's measured median F0
PITCH_BANDS = {"female": (215.0, 245.0, 300.0), "male": (135.0, 160.0, 195.0)}
_PITCH_WORDS = {"low": ("low-pitched", "偏低"), "mid": ("mid-pitched", "中音"),
                "high": ("fairly high-pitched", "偏高"), "very_high": ("high and light", "高而轻")}
#: reference catalog trait -> (English, zh) timbre words, in this order
_REF_TEXTURE = (("hoarse", "husky", "沙哑"), ("breathy", "breathy", "带气声"), ("gentle", "soft and warm", "柔和温暖"),
                ("fragile", "soft and restrained", "柔软克制"), ("bright", "bright and clear", "明亮清脆"),
                ("brisk", "firm and crisp", "干脆有力"), ("commanding", "steady, with weight", "沉稳有分量"),
                ("cold", "cool-toned", "偏冷"))


def _clauses(text: str, zh: bool) -> list[str]:
    parts = re.split(r"[，,；;。、]" if zh else r"[,;]", text or "")
    return [p.strip(" .") for p in parts if p.strip(" .")]


def _claims_in(text: str, zh: bool) -> set[str]:
    return {k for k, (zp, ep) in ACOUSTIC_CLAIMS.items() if re.search(zp if zh else ep, text, 0 if zh else re.I)}


def acoustic_claims(zh: str, en: str) -> set[str]:
    """The persona's acoustic claims (low / high / rough / breathy / soft) from its zh and English words."""
    return _claims_in(zh or "", True) | _claims_in(en or "", False)


def pitch_class(f0_hz: Any, gender: Any) -> str:
    """low / mid / high / very_high of a reference's median F0 for its gender ('' when unknown)."""
    try:
        f0 = float(f0_hz)
    except (TypeError, ValueError):
        return ""
    bands = PITCH_BANDS.get(str(gender or "").lower())
    if not bands or f0 <= 0:
        return ""
    low, high, very = bands
    return "low" if f0 <= low else "very_high" if f0 >= very else "high" if f0 >= high else "mid"


def reference_profile(f0_hz: Any, gender: Any, voice_row: dict[str, Any] | None) -> dict[str, Any]:
    """What the locked reference sounds like: its pitch class (measured F0) and its catalog timbre traits."""
    return {"f0_hz": f0_hz, "gender": gender, "pitch_class": pitch_class(f0_hz, gender),
            "traits": sorted(traits(voice_text(voice_row or {}))),
            "voice_name": _clean((voice_row or {}).get("voice_name") or (voice_row or {}).get("name"))}


def reference_conflicts(claims: set[str], profile: dict[str, Any]) -> list[str]:
    """Persona acoustic claims the reference contradicts (pure).  Pitch from the measured F0 (a catalog that itself
    calls the voice low / shrill agrees too); texture from the reference voice's catalog description."""
    pc = profile.get("pitch_class") or ""
    rt = set(profile.get("traits") or [])
    out = []
    if "low" in claims and pc in ("mid", "high", "very_high") and "low" not in rt:
        out.append(f"LOW_VS_{pc.upper()}_REFERENCE")
    if "high" in claims and pc == "low" and "shrill" not in rt:
        out.append("HIGH_VS_LOW_REFERENCE")
    if "rough" in claims and "hoarse" not in rt:
        out.append("ROUGH_VS_CLEAN_REFERENCE")
    if "breathy" in claims and "breathy" not in rt:
        out.append("BREATHY_VS_FULL_REFERENCE")
    if "soft" in claims and rt & {"commanding", "brisk", "bright"} and not rt & {"fragile", "breathy"}:
        out.append("SOFT_VS_" + "_".join(sorted(t.upper() for t in rt & {"commanding", "brisk", "bright"}))
                   + "_REFERENCE")
    return out


_VOICE_NOUN_EN = re.compile(r"\s*\b(?:(?:young|middle-aged|old|elderly|aged)\s+)?(?:woman|man|girl|boy|matron|lady)'s "
                            r"voice$|\s*\bvoice$", re.I)
_VOICE_NOUN_ZH = re.compile(r"的?(?:年轻|中年|老年|老)?(?:女子|妇人|少妇|女|男|小女孩|少女|少年)?(?:嗓|声)$")


def _strip_voice_noun(clause: str, zh: bool) -> str:
    """"unhurried middle-aged woman's voice" -> "unhurried" (the H3 definition already names gender and age)."""
    return (_VOICE_NOUN_ZH if zh else _VOICE_NOUN_EN).sub("", clause).strip(" ,，")


def _keep(text: str, zh: bool) -> list[str]:
    """The clauses of a persona that make no acoustic claim (attitude, pace, emotion); a clause mixing both keeps its
    non-acoustic ``and`` / 而 parts."""
    kept = []
    for clause in _clauses(text, zh):
        if not _claims_in(clause, zh):
            if _strip_voice_noun(clause, zh):
                kept.append(_strip_voice_noun(clause, zh))
            continue
        parts = re.split(r"而|又" if zh else r"\s+and\s+", clause)
        kept.extend(p.strip() for p in parts if p.strip() and not _claims_in(p, zh) and len(parts) > 1
                    and not re.search(r"(?:嗓|声)$" if zh else r"voice$", p.strip()))
    return kept


def reference_words(profile: dict[str, Any], conflicts: list[str]) -> tuple[str, str]:
    """(English, zh) words for the reference's own timbre: pitch class + catalog texture (+ "clean-toned, not husky"
    / "full-voiced, not breathy" when the persona asked for the opposite)."""
    pc = profile.get("pitch_class") or ""
    rt = set(profile.get("traits") or [])
    en, zh = [], []
    if pc:
        en.append(_PITCH_WORDS[pc][0])
        zh.append(_PITCH_WORDS[pc][1])
    for tag, e, z in _REF_TEXTURE:
        if tag == "gentle" and "fragile" in rt:
            continue  # "soft and restrained" already says it
        if tag in rt and len(en) < 3:
            en.append(e)
            zh.append(z)
    if "ROUGH_VS_CLEAN_REFERENCE" in conflicts:
        en.append("a clean, clear tone")
        zh.append("声音干净")
    if "BREATHY_VS_FULL_REFERENCE" in conflicts:
        en.append("full-voiced")
        zh.append("声音实")
    return ", ".join(en), "，".join(zh)


def reconcile_persona(entity: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """One character: AGREES, or REWRITTEN with the persona's acoustic clauses replaced by the reference's timbre
    words (attitude / emotion / pace clauses kept verbatim).  Pure."""
    zh, en = entity_persona(entity, raw=True)
    claims = acoustic_claims(zh, en)
    conflicts = reference_conflicts(claims, profile)
    row: dict[str, Any] = {"character_id": entity.get("character_id"), "name": entity.get("canonical_name"),
                           "persona_claims": sorted(claims), "reference": profile, "conflicts": conflicts,
                           "source_zh": zh, "source_en": en}
    if not profile.get("pitch_class") and not profile.get("traits"):
        row["status"] = "REFERENCE_NOT_MEASURED"
        return row
    if not conflicts:
        row["status"] = "AGREES"
        return row
    ref_en, ref_zh = reference_words(profile, conflicts)
    kept_en = _keep(en, False) if en else []
    kept_zh = _keep(zh, True) if zh else []
    row.update(status="REWRITTEN", zh="，".join([ref_zh, *kept_zh]).strip("，") if zh else "",
               en=", ".join([ref_en, *kept_en]).strip(", ") if en else "",
               dropped_en=[c for c in _clauses(en, False) if c not in kept_en],
               dropped_zh=[c for c in _clauses(zh, True) if c not in kept_zh])
    return row


def plan_reference_agreement(character_entities: Iterable[dict[str, Any]], voice_cast: dict[str, Any],
                             catalog_voices: dict[str, dict[str, Any]], *, host_ids: Iterable[str] = (),
                             provider_catalog: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """Every persona character with a measured reference in ``voice_cast`` (runtime/voice_cast.json): does the
    persona's acoustic description agree with the reference?  REWRITTEN rows carry the persona to use (``zh`` /
    ``en``).  The ROAN host is skipped (the host's own voice is the timbre).  Pure."""
    import voice_gender as _vg  # noqa: PLC0415 -- same directory
    cast = (voice_cast or {}).get("characters") or {}
    hosts = {str(k).lower() for h in host_ids for k in _vg.entity_keys(str(h))}
    by_id = {str(r.get("voice_id")): r for r in provider_catalog or [] if isinstance(r, dict) and r.get("voice_id")}
    rows = []
    for entity in character_entities or []:
        if not isinstance(entity, dict) or not entity.get("character_id"):
            continue
        cid = str(entity["character_id"])
        zh, en = entity_persona(entity, raw=True)
        keys = _vg.entity_keys(cid)
        crow = next((cast[k] for k in [cid, *keys] if isinstance(cast.get(k), dict)), None)
        if not (zh or en) or not crow:
            continue
        if {k.lower() for k in keys} & hosts:
            rows.append({"character_id": cid, "status": "ROAN_HOST_SKIPPED"})
            continue
        voice_id = str(crow.get("voice_id") or "")
        cat = next((catalog_voices[k] for k in keys if isinstance((catalog_voices or {}).get(k), dict)
                    and str(catalog_voices[k].get("voice_id") or "") == voice_id), None) or {}
        # the provider's own description of the voice (as the casting check reads it), the cast row's words over it
        cat = {**(by_id.get(voice_id) or {}), **{k: cat.get(k) for k in ("voice_name", "style", "description")
                                                if cat.get(k)}}
        gender = _vg.norm_gender(crow.get("voice_gender") or crow.get("gender")) or ""
        profile = reference_profile(crow.get("reference_f0_hz"), gender, cat)
        row = reconcile_persona(entity, profile)
        row.update(reference_sha256=crow.get("reference_sha256"), voice_id=crow.get("voice_id"),
                   episode_first_locked=crow.get("episode_first_locked"))
        rows.append(row)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"schema": REFERENCE_SCHEMA, "counts": counts, "rows": rows}


def merge_reference_file(existing: dict[str, Any] | None, plan: dict[str, Any], *, episode: str, at: str
                         ) -> dict[str, Any]:
    """The series-level file: one row per character (the latest check wins), with the episode that wrote it and the
    rows it replaced (``history``, last 5)."""
    out = dict(existing or {})
    out["schema"] = REFERENCE_SCHEMA
    chars = dict(out.get("characters") or {})
    for row in plan.get("rows") or []:
        cid = str(row.get("character_id") or "")
        if not cid or row.get("status") == "ROAN_HOST_SKIPPED":
            continue
        prev = chars.get(cid)
        new = {**row, "episode": episode, "checked_at": at}
        if prev and prev.get("status") == "REWRITTEN" and (prev.get("en"), prev.get("zh")) != (new.get("en"),
                                                                                                new.get("zh")):
            new["history"] = ([*(prev.get("history") or []),
                               {k: prev.get(k) for k in ("episode", "status", "zh", "en", "reference_sha256")}])[-5:]
        elif prev and prev.get("history"):
            new["history"] = prev["history"]
        chars[cid] = new
    out["characters"] = chars
    out["updated_at"] = at
    return out


_REF_CACHE: dict[str, tuple[float, float, dict[str, Any]]] = {}


def reference_file_path(runtime: Path | str | None = None) -> Path | None:
    env = os.environ.get(REFERENCE_ENV)
    if env:
        return Path(env)
    root = Path(runtime) if runtime else None
    if root is None and os.environ.get("NALU_RUNTIME_ROOT"):
        root = Path(os.environ["NALU_RUNTIME_ROOT"])
    if root is None:
        try:
            import nalu_paths  # noqa: PLC0415
            root = Path(nalu_paths.RUNTIME_ROOT)
        except Exception:  # noqa: BLE001
            return None
    return root / "runtime" / REFERENCE_FILE


def reference_rewrite(character_id: str, zh: str, en: str) -> tuple[str, str] | None:
    """(zh, en) persona to use for ``character_id`` when the S4 check REWROTE exactly this source persona; else None
    (no file, another persona text, or the persona agrees).  Re-read when the file changes (mtime)."""
    path = reference_file_path()
    if path is None:
        return None
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    key = str(path)
    hit = _REF_CACHE.get(key)
    if not hit or hit[0] != mtime:
        try:
            import json  # noqa: PLC0415
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 -- never blocks a prompt
            data = {}
        _REF_CACHE[key] = (mtime, 0.0, data if isinstance(data, dict) else {})
        hit = _REF_CACHE[key]
    row = ((hit[2].get("characters") or {}).get(str(character_id))) or {}
    if row.get("status") != "REWRITTEN" or row.get("source_zh", "") != (zh or "") \
            or row.get("source_en", "") != (en or ""):
        return None
    return (row.get("zh") or zh), (row.get("en") or en)


# ------------------------------------------------------------------------------------------- distinct same-gender voices
# Owner 2026-12-07 (「我同意」; cluster-2 焚骨宴, G023175726600301 E06/E07): in multi-speaker scene chunks H3 blends women of
# similar voice -- 柳姨娘's lines came out nearer 阿拾, 阿拾's nearer 主母 -- and persona-text fixes (#464) left the
# speaker similarity where it was (~0.6-0.7).  The fix is upstream, at casting: a NEW character's voice must sound
# clearly apart from every same-gender voice it can share a scene with.  Measured on the locked references
# (resemblyzer cosine / median F0, voice_acoustics_measured.json):
#   柳姨娘 ~ 阿拾  cos 0.759, 318 vs 257 Hz = 3.70 st  (confused)
#   阿拾 ~ 主母    cos 0.684, 257 vs 268 Hz = 0.74 st  (confused)
# so: cos >= 0.75 is too close (the 0.684 pair is explained by pitch -- a 0.68 cut would flag nearly every same-gender
# pair of this cast); a pitch apart needs >= 4 st (3.7 st was still confused); two measured voices within 1.5 st are
# the same pitch whatever their descriptors say.  A pair must differ clearly on at least two of age band / pitch /
# texture.  Advisory and free: no gate, no paid sampling; locked voices are never recast.
DISTINCT_SCHEMA = "nalu.voice_distinct_check.v1"
#: resemblyzer cosine of two references at or above which two same-gender voices are "too close"
DISTINCT_COS_MAX = 0.75
#: median-F0 distance (semitones) that counts as a clearly different pitch
DISTINCT_PITCH_ST = 4.0
#: two MEASURED voices this close in median F0 are the same pitch (too close whatever else differs)
SAME_PITCH_ST = 1.5
#: a distinct alternative may fit the persona this much worse than the best fit (score_voice points)
DISTINCT_SCORE_SLACK = 3
ACOUSTICS_FILE = "voice_acoustics_measured.json"
RUNTIME_ACOUSTICS_FILE = "voice_acoustics.json"

#: texture label -> (zh words, English words, (English nudge, zh nudge)) read from a voice's name / style / description
TEXTURES: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, str]]] = {
    "husky": (("沙哑", "嘶哑", "烟嗓", "粗粝", "粗哑", "低哑", "颗粒", "破锣", "沧桑", "喉音"),
              ("husky", "hoarse", "rasp", "gravel", "smoky", "croak", "vocal fry", "weathered"), ("husky", "沙哑")),
    "bright": (("明亮", "清脆", "清亮", "清澈", "清透", "透彻", "通透", "元气", "甜美", "笑意", "灵动"),
               ("bright", "sparkl", "chirpy", "bubbly", "sweet", "smile-tone", "smile-tinged"),
               ("bright and clear", "明亮清脆")),
    "breathy": (("气声", "气音", "气息感", "带气", "虚弱", "气若游丝", "空灵", "气韵"),
                ("breathy", "airy", "whisper", "feeble", "ethereal"), ("breathy", "带气声")),
    "nasal": (("鼻音", "鼻腔"), ("nasal", "twang"), ("nasal", "鼻音重")),
    "warm": (("温暖", "温柔", "柔和", "醇厚", "圆润", "温润", "慈爱", "慈祥", "磁性", "柔软", "轻柔", "温和", "厚实"),
             ("warm", "mellow", "velvet", "gentle", "soothing", "silky", "smooth", "soft"),
             ("warm and mellow", "温暖圆润")),
    "hard": (("冷硬", "冷厉", "干练", "利落", "坚定", "威严", "严厉", "冷峻", "冷感", "清冷", "霸气", "铿锵", "压迫"),
             ("hard-edged", "stern", "clipped", "steely", "authoritative", "commanding", "imposing", "firm"),
             ("firm, hard-edged", "冷硬干脆")),
}
#: a voice description's pitch words -> low / mid / high (zh, English)
_PITCH_DESC = {"low": (r"低沉|中低频|低频|浑厚|低音|深沉|厚重|偏低|低哑|低缓|低稳",
                       r"\blow\b|\bdeep\b|\bbass\b|baritone|contralto|mid-low|\blows\b"),
               "mid": (r"中音|中频|中性", r"mezzo|mid-range|\bmid\b"),
               "high": (r"偏高|尖|高亢|声线略高|高音|稚嫩|童声|中高频|高频|头腔",
                        r"high-pitched|shrill|treble|squeak|piping|soprano|tenor|upper-mid")}
#: a clause that denies a quality ("没有任何刺耳、沙哑或鼻音", "minimal breath noise") says nothing about it
_DENIAL_ZH = re.compile(r"(?:没有|不属于|并非|毫无|不带|无任何)[^，。；,.;]*")
_DENIAL_EN = re.compile(r"\b(?:no|not|without|minimal|never)\b[^,.;]*", re.I)
#: persona trait -> voice textures that contradict it (a shrill concubine is not cast on a warm, mellow voice)
TEXTURE_AGAINST: dict[str, set[str]] = {"shrill": {"warm"}, "low": {"bright"}, "gentle": {"hard", "husky"},
                                        "vicious": {"warm"}, "cold": {"warm"}, "fragile": {"hard"},
                                        "bright": {"husky"}, "child": {"husky"}, "breathy": {"hard"},
                                        "commanding": {"breathy"}, "hoarse": {"bright"}}
_PITCH_ORDER = ("low", "mid", "high", "very_high")
_PITCH_NUDGE = {"lower": ("lower-pitched", "音调偏低"), "higher": ("higher-pitched", "音调偏高")}


def _affirmed_text(row: dict[str, Any] | None) -> str:
    return _DENIAL_EN.sub(" ", _DENIAL_ZH.sub("，", voice_text(row or {})))


def voice_textures(row: dict[str, Any] | None) -> set[str]:
    """Texture labels (husky / bright / breathy / nasal / warm / hard) of a catalog voice from its own words."""
    text = _affirmed_text(row)
    low = text.lower()
    out = set()
    for tag, (zh_words, en_words, _n) in TEXTURES.items():
        if any(w in text for w in zh_words) or any(re.search(r"\b" + re.escape(w), low) for w in en_words):
            out.add(tag)
    return out


def described_pitch(row: dict[str, Any] | None) -> str:
    """low / mid / high from the catalog's own words ('' when it says none, or both low and high)."""
    text = _affirmed_text(row)
    hits = {k for k, (zp, ep) in _PITCH_DESC.items() if re.search(zp, text) or re.search(ep, text, re.I)}
    if len(hits) > 1:
        hits.discard("mid")  # "mid-low register", "中高频": the extreme word decides
    return next(iter(hits)) if len(hits) == 1 else ""


def _semitones(a: Any, b: Any) -> float | None:
    import math  # noqa: PLC0415
    try:
        fa, fb = float(a), float(b)
    except (TypeError, ValueError):
        return None
    if fa <= 0 or fb <= 0:
        return None
    return 12 * math.log2(fa / fb)


def cosine(a: Any, b: Any) -> float | None:
    """Cosine of two speaker embeddings (plain lists); None when either is missing or the sizes differ."""
    if not a or not b or len(a) != len(b):
        return None
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    na = sum(float(x) ** 2 for x in a) ** 0.5
    nb = sum(float(y) ** 2 for y in b) ** 0.5
    return dot / (na * nb) if na and nb else None


def load_acoustics(runtime_dir: Path | str | None = None) -> dict[str, dict[str, Any]]:
    """voice_id -> {f0_hz, embedding} measured on earlier references: the shipped table, then the runtime's own
    ``voice_acoustics.json`` (same schema; ``runtime_dir`` = the folder of voice_cast.json) over it.  Missing or
    unreadable files are skipped (never blocks)."""
    import json  # noqa: PLC0415
    out: dict[str, dict[str, Any]] = {}
    paths = [HERE / ACOUSTICS_FILE]
    if runtime_dir is None:
        ref = reference_file_path()
        runtime_dir = ref.parent if ref is not None else None
    if runtime_dir is not None:
        paths.append(Path(runtime_dir) / RUNTIME_ACOUSTICS_FILE)
    for path in paths:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for vid, row in ((data or {}).get("voices") or {}).items():
            if isinstance(row, dict):
                out[str(vid)] = {**out.get(str(vid), {}), **row}
    return out


def voice_profile(voice_id: str, row: dict[str, Any] | None, *, gender: Any = None, f0_hz: Any = None,
                  acoustics: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """What a voice sounds like for the distance check: age band, pitch (measured F0 when known, else the catalog's
    words), textures, embedding (measured references only).  Pure."""
    row = row or {}
    meas = (acoustics or {}).get(str(voice_id)) or {}
    g = str(gender or row.get("gender") or row.get("voice_gender") or meas.get("gender") or "").lower()
    f0 = f0_hz if f0_hz not in (None, "", 0) else meas.get("f0_hz")
    try:
        f0 = round(float(f0), 1) if f0 else None
    except (TypeError, ValueError):
        f0 = None
    pc = pitch_class(f0, g) if f0 else ""
    if not pc:
        d = described_pitch(row)
        pc = d or ""
    return {"voice_id": str(voice_id), "voice_name": _clean(row.get("voice_name") or row.get("name")
                                                              or meas.get("voice_name")),
            "gender": g, "age_band": _age_class(row.get("age")), "f0_hz": f0, "f0_basis": "MEASURED" if f0 else
            ("CATALOG_WORDS" if pc else ""), "pitch_class": pc, "textures": sorted(voice_textures(row)),
            "embedding": meas.get("embedding") or None}


def voice_distance(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """How far apart two same-gender voice profiles are (pure).  Axes that count as clearly different: age band,
    pitch (>= DISTINCT_PITCH_ST measured, else two pitch classes apart), texture (both known, Jaccard overlap < 0.5).
    ``distinct``: at least two axes and not too close.  ``too_close``: embedding cosine >= DISTINCT_COS_MAX, or
    measured F0 within SAME_PITCH_ST, or no axis at all, or both pitches measured, under DISTINCT_PITCH_ST apart and
    only one other axis (a pitch we KNOW is near leaves a single difference).  Unknown pitch is not held against a
    voice: an unmeasured catalog voice needs two clear axes to be ``distinct`` but one keeps it from ``too_close``."""
    axes = []
    if a.get("age_band") and b.get("age_band") and a["age_band"] != b["age_band"]:
        axes.append("age")
    st = _semitones(a.get("f0_hz"), b.get("f0_hz"))
    if st is not None:
        if abs(st) >= DISTINCT_PITCH_ST:
            axes.append("pitch")
    elif a.get("pitch_class") in _PITCH_ORDER and b.get("pitch_class") in _PITCH_ORDER and abs(
            _PITCH_ORDER.index(a["pitch_class"]) - _PITCH_ORDER.index(b["pitch_class"])) >= 2:
        axes.append("pitch")
    ta, tb = set(a.get("textures") or []), set(b.get("textures") or [])
    if ta and tb and len(ta & tb) / len(ta | tb) < 0.5:  # mostly different textures (Jaccard < 0.5)
        axes.append("texture")
    cos = cosine(a.get("embedding"), b.get("embedding"))
    reasons = []
    if cos is not None and cos >= DISTINCT_COS_MAX:
        reasons.append(f"EMBEDDING_COS_{cos:.3f}")
    if st is not None and abs(st) < SAME_PITCH_ST:
        reasons.append(f"SAME_PITCH_{abs(st):.2f}ST")
    if not axes:
        reasons.append("DIFFERS_ON_0_OF_3")
    elif len(axes) < 2 and st is not None and "pitch" not in axes:
        reasons.append(f"NEAR_PITCH_{abs(st):.2f}ST_AND_ONLY_{axes[0].upper()}")
    return {"cosine": round(cos, 3) if cos is not None else None,
            "semitones": round(abs(st), 2) if st is not None else None,
            "f0_hz": [a.get("f0_hz"), b.get("f0_hz")], "age_band": [a.get("age_band"), b.get("age_band")],
            "pitch_class": [a.get("pitch_class"), b.get("pitch_class")],
            "textures": [sorted(ta), sorted(tb)], "distinct_axes": axes, "too_close": bool(reasons),
            "distinct": not reasons and len(axes) >= 2, "reasons": reasons}


def distinct_nudge(chosen: dict[str, Any], neighbour: dict[str, Any] | None) -> dict[str, str]:
    """Persona words for what sets ``chosen`` apart from its nearest same-gender neighbour: its own textures the
    neighbour lacks, and lower / higher when the pitch differs.  {} when nothing sets it apart in words."""
    en, zh = [], []
    nb = neighbour or {}
    for tag in sorted(set(chosen.get("textures") or []) - set(nb.get("textures") or [])):
        en.append(TEXTURES[tag][2][0])
        zh.append(TEXTURES[tag][2][1])
    st = _semitones(chosen.get("f0_hz"), nb.get("f0_hz"))
    if st is None and chosen.get("pitch_class") in _PITCH_ORDER and nb.get("pitch_class") in _PITCH_ORDER:
        diff = _PITCH_ORDER.index(chosen["pitch_class"]) - _PITCH_ORDER.index(nb["pitch_class"])
        st = DISTINCT_PITCH_ST * diff if abs(diff) >= 2 else None
    if st is not None and abs(st) >= DISTINCT_PITCH_ST:
        e, z = _PITCH_NUDGE["lower" if st < 0 else "higher"]
        en.insert(0, e)
        zh.insert(0, z)
    if not en:
        return {}
    return {"en": ", ".join(en[:2]), "zh": "，".join(zh[:2])}


def _voice_age_ok(age: Any, band: str, current_band: str) -> bool:
    """May a voice of age ``band`` play a character of apparent age ``age``?  Without a numeric age only the current
    voice's band is safe (a distinct recast never moves a character into another age band by guesswork)."""
    nums = [int(n) for n in re.findall(r"\d{1,3}", str(age or ""))][:2]
    if not nums:
        return not band or band == current_band
    a = sum(nums) / len(nums)
    allowed = ({"child", "youth"} if a < 11 else {"youth"} if a < 18 else {"youth", "adult"} if a < 35
               else {"adult"} if a < 55 else {"adult", "senior"})
    return not band or band in allowed


def _cast_gender(cat: dict[str, Any], provider_row: dict[str, Any], entity: dict[str, Any]) -> str:
    import voice_gender as _vg  # noqa: PLC0415 -- same directory
    return (_vg.norm_gender(cat.get("voice_gender") or cat.get("gender")) or _vg.norm_gender(provider_row.get("gender"))
            or _vg.character_gender(entity).get("gender") or "")


def scene_partners(contract: dict[str, Any] | None) -> dict[str, set[str]] | None:
    """character id -> the characters it shares a scene with in this contract (a character named in any shot of a
    scene is in that scene); the protagonists share a scene with everyone (they meet everybody sooner or later).
    None when the shots name no character (then everyone in the episode is a scene partner).  Pure."""
    import json  # noqa: PLC0415
    ids = [str(e.get("character_id")) for e in (contract or {}).get("character_entities") or []
           if isinstance(e, dict) and e.get("character_id")]
    if not ids:
        return None
    pattern = re.compile("|".join(re.escape(c) for c in sorted(ids, key=len, reverse=True)))
    scenes: dict[str, set[str]] = {}
    for shot in (contract or {}).get("shots") or []:
        if isinstance(shot, dict):
            scenes.setdefault(str(shot.get("scene_id") or shot.get("shot_id") or ""), set()).update(
                pattern.findall(json.dumps(shot, ensure_ascii=False)))
    if not any(scenes.values()):
        return None
    out: dict[str, set[str]] = {c: set() for c in ids}
    for members in scenes.values():
        for c in members:
            out.setdefault(c, set()).update(members - {c})
    for hero in (contract or {}).get("protagonist_ids") or []:
        hero = str(hero)
        for c in ids:
            if c != hero:
                out.setdefault(c, set()).add(hero)
                out.setdefault(hero, set()).add(c)
    return out


def plan_distinct_casting(character_entities: Iterable[dict[str, Any]], catalog_voices: dict[str, dict[str, Any]], *,
                          provider_catalog: Iterable[dict[str, Any]], language: str = "zh",
                          locked_keys: Iterable[str] = (), generated_keys: Iterable[str] = (),
                          host_ids: Iterable[str] = (), voice_cast: dict[str, Any] | None = None,
                          acoustics: dict[str, dict[str, Any]] | None = None,
                          partners: dict[str, set[str]] | None = None) -> dict[str, Any]:
    """Distinct same-gender voices for NEW characters (pure, free).

    Scene partners come from ``partners`` (:func:`scene_partners`); without it every character of the episode
    with a catalog voice is a scene partner of every other.  Fixed voices (LOCKED,
    reference generated this episode, the ROAN host) are measured first; then each new character in contract order:
    its cast voice is compared with every same-gender partner voice already placed (:func:`voice_distance`).  When
    it is too close to one, the unused catalog voices of its gender / language that fit the persona at most
    DISTINCT_SCORE_SLACK worse (contradicting nothing -- traits or TEXTURE_AGAINST --, matching at least one persona
    trait and every one the cast voice matched, right age band, not too close to any LOCKED partner) are
    ranked by (partners too close, partners not clearly distinct) and the best one that improves on the cast voice
    replaces it -- ``RECAST`` when it is clearly distinct from all of them, else ``RECAST_LESS_CLOSE`` -- with persona
    words for the trait that sets it apart (``nudges``).  No improvement -> the voice is kept
    (``TOO_CLOSE_KEPT``).  Locked pairs that are too close are only listed (``locked_pairs_too_close``)."""
    import voice_gender as _vg  # noqa: PLC0415 -- same directory

    def _partners(a: str, b: str) -> bool:
        return partners is None or b in (partners.get(a) or ()) or a in (partners.get(b) or ())

    provider = [r for r in provider_catalog or [] if isinstance(r, dict)]
    by_id = {str(r.get("voice_id")): r for r in provider if r.get("voice_id")}
    locked = {str(k).lower() for k in locked_keys}
    generated = {str(k).lower() for k in generated_keys}
    hosts = {str(k).lower() for h in host_ids for k in _vg.entity_keys(str(h))}
    cast_chars = (voice_cast or {}).get("characters") or {}
    f0_by_voice = {str(r.get("voice_id")): r.get("reference_f0_hz") for r in cast_chars.values()
                   if isinstance(r, dict) and r.get("voice_id") and r.get("reference_f0_hz")}
    used = {str((row or {}).get("voice_id") or "") for row in (catalog_voices or {}).values() if isinstance(row, dict)}
    people = []
    for entity in character_entities or []:
        if not isinstance(entity, dict) or not entity.get("character_id"):
            continue
        cid = str(entity["character_id"])
        keys = _vg.entity_keys(cid)
        key = next((k for k in keys if isinstance((catalog_voices or {}).get(k), dict)
                    and catalog_voices[k].get("voice_id")), None)
        if not key:
            continue
        cat = catalog_voices[key]
        vid = str(cat.get("voice_id"))
        # the provider's row describes THIS voice id; a catalog row can carry stale words of an earlier voice
        prow = {**{k: cat.get(k) for k in ("voice_name", "style", "description", "age") if cat.get(k)},
                **(by_id.get(vid) or {})}
        lk = {k.lower() for k in keys}
        fixed = ("ROAN_HOST" if lk & hosts else "LOCKED" if lk & locked else
                 "REFERENCE_ALREADY_GENERATED" if lk & generated else "")
        crow = next((cast_chars[k] for k in [cid, *keys] if isinstance(cast_chars.get(k), dict)
                     and str(cast_chars[k].get("voice_id") or "") == vid), None) or {}
        gender = _cast_gender(cat, prow, entity)
        prof = voice_profile(vid, prow, gender=gender, f0_hz=crow.get("reference_f0_hz") or f0_by_voice.get(vid),
                             acoustics=acoustics)
        people.append({"entity": entity, "cid": cid, "key": key, "fixed": fixed, "gender": gender, "profile": prof})
    placed: list[dict[str, Any]] = [p for p in people if p["fixed"]]
    rows, recasts, nudges, advisory = [], [], {}, []
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            if a["gender"] and a["gender"] == b["gender"] and a["profile"]["voice_id"] != b["profile"]["voice_id"] \
                    and _partners(a["cid"], b["cid"]):
                d = voice_distance(a["profile"], b["profile"])
                if d["too_close"]:
                    advisory.append({"pair": [a["cid"], b["cid"]], **d})

    def _neighbours(prof: dict[str, Any], gender: str, me: str) -> list[dict[str, Any]]:
        out = []
        for other in placed:
            if other["cid"] == me or not gender or other["gender"] != gender or not _partners(me, other["cid"]):
                continue
            out.append({"character_id": other["cid"], "voice_id": other["profile"]["voice_id"],
                        "voice_name": other["profile"]["voice_name"], "locked": bool(other["fixed"]),
                        **voice_distance(prof, other["profile"])})
        return out

    for person in people:
        if person["fixed"]:
            continue
        entity, prof, gender = person["entity"], person["profile"], person["gender"]
        near = _neighbours(prof, gender, person["cid"])
        close = [n for n in near if n["too_close"]]
        row: dict[str, Any] = {"character_id": person["cid"], "catalog_key": person["key"],
                               "name": entity.get("canonical_name"), "gender": gender,
                               "voice_id": prof["voice_id"], "voice_name": prof["voice_name"],
                               "profile": {k: v for k, v in prof.items() if k != "embedding"}, "distances": near}
        if not close:
            row["status"] = "DISTINCT"
            row["similar_to"] = [n["character_id"] for n in near if not n["distinct"]]
        else:
            zh, en = entity_persona(entity, raw=True)
            tags = traits(zh, en)
            age = entity.get("apparent_age_range")
            cur_row = {**(by_id.get(prof["voice_id"]) or {}), "voice_id": prof["voice_id"]}
            cur_score = score_voice(tags, cur_row, age=age, persona_hint=f"{zh} {en}")
            cur_fit, cur_shared = cur_score["score"], cur_score["shared"]
            ranked = rank_voices(tags, provider, gender=gender, language=language, age=age,
                                 used=used - {prof["voice_id"]}, limit=1000, persona_hint=f"{zh} {en}")
            floor = max([cur_fit] + [r["score"] for r in ranked[:1]]) - DISTINCT_SCORE_SLACK

            def _rank(near_: list[dict[str, Any]]) -> tuple[int, int]:
                return (sum(1 for n in near_ if n["too_close"]), sum(1 for n in near_ if not n["distinct"]))

            current_rank = _rank(near)
            against_tex = {x for t in tags for x in TEXTURE_AGAINST.get(t, ())}
            pick, options = None, []
            for cand in ranked:
                if cand["voice_id"] == prof["voice_id"] or cand["against"] or cand.get("announcer") \
                        or cand.get("dialect"):
                    continue
                cprof = voice_profile(cand["voice_id"], by_id.get(cand["voice_id"]), gender=gender,
                                      f0_hz=f0_by_voice.get(cand["voice_id"]), acoustics=acoustics)
                if not _voice_age_ok(age, cprof["age_band"], prof["age_band"]) or set(cprof["textures"]) & against_tex:
                    continue
                cnear = _neighbours(cprof, gender, person["cid"])
                r = _rank(cnear)
                why_not = [w for w, bad in (
                    ("PERSONA_FIT_BELOW_FLOOR", cand["score"] < floor),
                    # a persona with traits needs a voice that matches one, and every one the cast voice matched
                    ("NO_SHARED_PERSONA_TRAIT", bool(tags) and not cand["shared"]),
                    ("LOSES_PERSONA_TRAIT", not set(cur_shared) <= set(cand["shared"])),
                    # never trade a new voice for one too close to a LOCKED partner (they will not move)
                    ("TOO_CLOSE_TO_LOCKED", any(n["too_close"] and n["locked"] for n in cnear)),
                    ("NOT_CLOSER_THAN_NOW", not r < current_rank)) if bad]
                options.append({"voice_id": cand["voice_id"], "voice_name": cand["voice_name"],
                                "score": cand["score"], "shared": cand["shared"], "too_close": r[0],
                                "not_distinct": r[1], "eligible": not why_not, "why_not": why_not})
                if not why_not and (pick is None or r < pick[3]):
                    pick = (cand, cprof, cnear, r)  # ranked is best persona fit first: ties keep the better fit
            options.sort(key=lambda o: (not o["eligible"], o["too_close"], o["not_distinct"], -o["score"]))
            row["options"] = options[:5]
            status = "RECAST" if pick and pick[3] == (0, 0) else "RECAST_LESS_CLOSE"
            if not pick:
                row["status"] = "TOO_CLOSE_KEPT"
                row["too_close_to"] = [n["character_id"] for n in close]
            else:
                cand, cprof, cnear, _r = pick
                nearest = max(cnear, key=lambda n: (n["cosine"] or 0, -(n["semitones"] or 99), -len(n["distinct_axes"])),
                              default=None)
                nb = next((o["profile"] for o in placed if nearest and o["cid"] == nearest["character_id"]), None)
                nudge = distinct_nudge(cprof, nb)
                row.update(status=status, too_close_to=[n["character_id"] for n in close],
                           recast={"from_voice_id": prof["voice_id"], "to_voice_id": cand["voice_id"],
                                   "to_voice_name": cand["voice_name"], "to_gender": cand.get("gender") or gender,
                                   "to_style": cand.get("style"), "score": cand["score"], "from_score": cur_fit,
                                   "to_profile": {k: v for k, v in cprof.items() if k != "embedding"},
                                   "to_distances": cnear, "nudge": nudge})
                used.add(cand["voice_id"])
                recasts.append(row["recast"] | {"character_id": person["cid"], "catalog_key": person["key"]})
                if nudge:
                    nudges[person["cid"]] = {**nudge, "voice_id": cand["voice_id"],
                                             "apart_from": [n["character_id"] for n in close]}
                person["profile"] = cprof
        placed.append(person)
        rows.append(row)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"schema": DISTINCT_SCHEMA, "language": language, "counts": counts, "rows": rows, "recasts": recasts,
            "nudges": nudges, "locked_pairs_too_close": advisory,
            "thresholds": {"cos_max": DISTINCT_COS_MAX, "pitch_st": DISTINCT_PITCH_ST, "same_pitch_st": SAME_PITCH_ST,
                           "score_slack": DISTINCT_SCORE_SLACK}}


def merge_distinct_nudges(existing: dict[str, Any] | None, plan: dict[str, Any], current_voice_ids: dict[str, str],
                          *, episode: str, at: str) -> dict[str, Any]:
    """The series reference file with its ``distinct`` section updated: this plan's nudges added, and any nudge whose
    character no longer has the voice it was written for dropped (``current_voice_ids``: cid -> voice_id)."""
    out = dict(existing or {})
    out.setdefault("schema", REFERENCE_SCHEMA)
    dist = {cid: row for cid, row in dict(out.get("distinct") or {}).items()
            if cid not in current_voice_ids or current_voice_ids[cid] == row.get("voice_id")}
    for cid, row in (plan.get("nudges") or {}).items():
        dist[cid] = {**row, "episode": episode, "at": at}
    out["distinct"] = dist
    return out


def _with_nudge(character_id: str, zh: str, en: str) -> tuple[str, str]:
    """The persona plus the distinct-casting words for ``character_id`` (those it does not already say)."""
    path = reference_file_path()
    if path is None:
        return zh, en
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return zh, en
    key = str(path)
    hit = _REF_CACHE.get(key)
    if not hit or hit[0] != mtime:
        reference_rewrite(character_id, zh, en)  # (re)loads the cache
        hit = _REF_CACHE.get(key)
    row = ((hit[2] if hit else {}).get("distinct") or {}).get(str(character_id)) or {}
    nz, ne = str(row.get("zh") or ""), str(row.get("en") or "")
    if zh and nz and not all(w in zh for w in nz.split("，")):
        zh = f"{zh}，{'，'.join(w for w in nz.split('，') if w not in zh)}"
    if en and ne and not all(w.lower() in en.lower() for w in ne.split(", ")):
        en = f"{en}, {', '.join(w for w in ne.split(', ') if w.lower() not in en.lower())}"
    return zh, en


def _cli(argv: list[str] | None = None) -> int:
    """``voice_persona.py reference-check --contract C --voice-cast V --catalog K [--out O] [--episode E]``: the S4
    persona / reference agreement check by hand (free; e.g. for an episode whose S4 ran before this check)."""
    import argparse  # noqa: PLC0415
    import json  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="voice_persona.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rc = sub.add_parser("reference-check")
    rc.add_argument("--contract", required=True)
    rc.add_argument("--voice-cast", required=True)
    rc.add_argument("--catalog", required=True)
    rc.add_argument("--out", default=None, help="series file (default: beside the voice cast)")
    rc.add_argument("--provider-catalog", default=None,
                    help="provider voice list with descriptions (default: voices_available.json beside --catalog)")
    rc.add_argument("--episode", default="")
    rc.add_argument("--dry-run", action="store_true")
    dc = sub.add_parser("distinct-check", help="same-gender voice distances for the new characters (read-only)")
    dc.add_argument("--contract", required=True)
    dc.add_argument("--catalog", required=True)
    dc.add_argument("--voice-cast", default=None, help="default: voice_cast.json beside --catalog")
    dc.add_argument("--registry", default=None, help="voice registry (LOCKED rows); default: beside --catalog")
    dc.add_argument("--provider-catalog", default=None)
    dc.add_argument("--language", default="zh")
    args = ap.parse_args(argv)
    if args.cmd == "distinct-check":
        return _distinct_cli(args)
    contract = json.loads(Path(args.contract).read_text(encoding="utf-8"))
    cast = json.loads(Path(args.voice_cast).read_text(encoding="utf-8"))
    catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8"))
    voices = catalog.get("voices") if isinstance(catalog.get("voices"), dict) else {}
    prov_path = Path(args.provider_catalog) if args.provider_catalog else Path(args.catalog).with_name(
        "voices_available.json")
    provider = json.loads(prov_path.read_text(encoding="utf-8")) if prov_path.is_file() else {}
    provider = provider.get("voices") if isinstance(provider, dict) else provider
    plan = plan_reference_agreement(contract.get("character_entities") or [], cast, voices,
                                    host_ids=host_character_ids(),
                                    provider_catalog=[r for r in provider or [] if isinstance(r, dict)])
    out = Path(args.out) if args.out else Path(args.voice_cast).with_name(REFERENCE_FILE)
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not args.dry_run:
        existing = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
        out.write_text(json.dumps(merge_reference_file(existing, plan, episode=args.episode, at=at),
                                  ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out), "dry_run": args.dry_run, "counts": plan["counts"],
                      "rewritten": [{k: r.get(k) for k in ("character_id", "conflicts", "en", "zh")}
                                    for r in plan["rows"] if r.get("status") == "REWRITTEN"]},
                     ensure_ascii=False, indent=1))
    return 0


def _distinct_cli(args: Any) -> int:
    """Print the distinct-casting plan for the contract's characters (nothing is written): the casting agent reads it
    before filling a NEW character's voice_catalog row."""
    import json  # noqa: PLC0415

    def _load(path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    catalog_path = Path(args.catalog)
    contract = _load(Path(args.contract))
    voices = (_load(catalog_path) or {}).get("voices") or {}
    cast = _load(Path(args.voice_cast) if args.voice_cast else catalog_path.with_name("voice_cast.json"))
    registry = _load(Path(args.registry) if args.registry else catalog_path.with_name("voice_registry.json"))
    rows = (registry or {}).get("major_roles") if isinstance(registry, dict) else registry
    rows = [dict(r, entity_id=r.get("entity_id", k)) for k, r in rows.items() if isinstance(r, dict)] \
        if isinstance(rows, dict) else rows or []
    locked = {str(k) for r in rows if isinstance(r, dict) and r.get("status") == "LOCKED_PRODUCTION_READY"
              for k in (r.get("entity_id"), r.get("character_id")) if k}
    prov_path = Path(args.provider_catalog) if args.provider_catalog else catalog_path.with_name("voices_available.json")
    provider = _load(prov_path)
    provider = provider.get("voices") if isinstance(provider, dict) else provider
    plan = plan_distinct_casting(contract.get("character_entities") or [], voices,
                                 provider_catalog=[r for r in provider or [] if isinstance(r, dict)],
                                 language=args.language, locked_keys=locked, host_ids=host_character_ids(),
                                 voice_cast=cast, acoustics=load_acoustics(catalog_path.parent),
                                 partners=scene_partners(contract))
    brief = [{"character_id": r["character_id"], "voice_name": r.get("voice_name"), "status": r["status"],
              "too_close": [{k: n.get(k) for k in ("character_id", "voice_name", "cosine", "semitones",
                                                     "distinct_axes", "reasons")}
                            for n in r.get("distances") or [] if n.get("too_close")],
              "recast_to": (r.get("recast") or {}).get("to_voice_name"), "options": r.get("options")}
             for r in plan["rows"]]
    print(json.dumps({"thresholds": plan["thresholds"], "new_characters": brief,
                      "locked_pairs_too_close": [{k: a.get(k) for k in ("pair", "cosine", "semitones", "reasons")}
                                                 for a in plan["locked_pairs_too_close"]]},
                     ensure_ascii=False, indent=1))
    return 0


# ------------------------------------------------------------------------------------------- ROAN host
_HOST_CACHE: dict[str, tuple[float, frozenset[str]]] = {}


def host_character_ids(runtime: Path | str | None = None) -> set[str]:
    """Character ids of the active ROAN job's host (their timbre is their own: no persona timbre, no persona recast).
    Empty when no ROAN job is active or the lookup is unavailable.  Cached for 60 s (called once per prompt line)."""
    import time  # noqa: PLC0415
    key = str(runtime or os.environ.get("NALU_RUNTIME_ROOT") or "")
    hit = _HOST_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < 60:
        return set(hit[1])
    ids = _host_character_ids(runtime)
    _HOST_CACHE[key] = (time.monotonic(), frozenset(ids))
    return ids


def _host_character_ids(runtime: Path | str | None = None) -> set[str]:
    try:
        root = Path(runtime) if runtime else None
        if root is None:
            env = os.environ.get("NALU_RUNTIME_ROOT")
            if env:
                root = Path(env)
            else:
                try:
                    import nalu_paths  # noqa: PLC0415
                    root = Path(nalu_paths.RUNTIME_ROOT)
                except Exception:  # noqa: BLE001
                    root = None
        if root is None or not (root / "series").is_dir():
            return set()
        scripts = HERE.parents[3] / "skills" / "nalu-claude-code" / "scripts"
        if str(scripts) not in sys.path:
            sys.path.append(str(scripts))
        import roan_voice  # noqa: PLC0415
        cid = roan_voice.host_character(root)
        return {cid} if cid else set()
    except Exception:  # noqa: BLE001 -- never blocks a prompt
        return set()


if __name__ == "__main__":
    sys.exit(_cli())
