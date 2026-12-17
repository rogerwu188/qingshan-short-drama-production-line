#!/usr/bin/env python3
"""Each speaker's accent, kept with the locked voice and said in every video prompt where they speak (owner 2026-12-17).

ROAN "Everyday finds" E03: with two or three women in one clip, H3 spoke a British woman's line in the American
neighbour's voice, three paid takes out of three, although every reference was sent right.  The prompts said each
voice's age and pitch but never its accent.

Where an accent comes from, first hit wins:
1. SCRIPT   the character's own ``accent_en`` / ``accent`` / ``dialect`` field, or an accent named in the voice persona;
2. CATALOG  the voice list's description of the cast voice ("... neutral American accent", "东北口音");
3. MEASURED one sound-only listening call per newly locked voice (S4, paid runs only, at most once per recording).
Any language: "Southern British English", "Northeastern Mandarin", "Mexican Spanish".  Series file
``voice_accents.json`` next to the voice cast table; a row counts only for the recording it was made from.

The ROAN host's own recording is never sent out for this; only an ``accent_en`` written by hand counts for the host.
Nothing here ever blocks: no accent means the prompt still tells H3 to keep each reference's accent.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable

SCHEMA = "nalu.voice_accents.v1"
FILE = "voice_accents.json"
FILE_ENV = "NALU_VOICE_ACCENTS_FILE"
SWITCH_ENV = "NALU_VOICE_ACCENT_LISTEN"      # "off": never listen, SCRIPT and CATALOG still count
FIELDS = ("accent_en", "voice_accent", "accent", "dialect")
MIN_CONFIDENCE = 70
MAX_PER_CALL = 8
LISTEN_SECONDS = 12.0

#: a Chinese accent word -> the English name H3 reads.  Standard Mandarin last: 「带东北味的普通话」 is Northeastern.
_ZH = (("东北", "Northeastern Mandarin"), ("四川|川普|成都|重庆", "Sichuan Mandarin"), ("陕西|关中|西安", "Shaanxi Mandarin"),
       ("河南", "Henan Mandarin"), ("山东", "Shandong Mandarin"), ("天津", "Tianjin Mandarin"),
       ("老?北京|京腔|京片子", "Beijing Mandarin"), ("湖南|长沙", "Hunan Mandarin"), ("湖北|武汉", "Hubei Mandarin"),
       ("广西", "Guangxi Mandarin"), ("云南", "Yunnan Mandarin"), ("上海|沪", "Shanghai Mandarin"),
       ("江浙|吴侬|苏州|杭州", "Jiangnan Mandarin"), ("福建|闽南", "Southern Fujian Mandarin"),
       ("台湾|台式|台普|台北", "Taiwanese Mandarin"), ("港普|香港", "Hong Kong Mandarin"),
       ("粤语|广东话", "Cantonese"), ("广东|粤", "Cantonese-influenced Mandarin"),
       ("英式|伦敦|英国", "British English"), ("美式|美国", "American English"), ("澳洲|澳大利亚", "Australian English"),
       ("苏格兰", "Scottish English"), ("爱尔兰", "Irish English"), ("印度", "Indian English"),
       ("墨西哥", "Mexican Spanish"), ("阿根廷", "Argentine Spanish"), ("卡斯蒂利亚|西班牙本土", "Castilian Spanish"),
       ("标准普通话|普通话标准|标准国语|字正腔圆|播音腔", "standard Mandarin"))
_ZH_CUE = re.compile(r"口音|方言|腔|味儿?的|普通话|国语|话|粤语|乡音")
_CJK = re.compile(r"[㐀-鿿]")
#: the region words an accent in running text must carry ("a thick accent" or "a cold accent" names none)
_REGION = (r"american|british|english|rp|received pronunciation|cockney|estuary|london|scottish|glaswegian|irish|welsh|"
           r"yorkshire|geordie|scouse|australian|new zealand|canadian|texan|new york|brooklyn|boston|midwestern|"
           r"south african|nigerian|kenyan|jamaican|caribbean|indian|pakistani|singaporean|filipino|chinese|mandarin|"
           r"cantonese|sichuan\w*|beijing|shanghai\w*|taiwanese|hong kong|japanese|osaka|kansai|tokyo|korean|seoul|busan|"
           r"spanish|castilian|andalusian|latin american|mexican|colombian|argentin\w+|chilean|peruvian|venezuelan|cuban|"
           r"puerto rican|french|quebec\w*|parisian|german|austrian|swiss|italian|sicilian|neapolitan|portuguese|brazilian|"
           r"russian|ukrainian|polish|czech|hungarian|romanian|serbian|greek|turkish|arabic|egyptian|lebanese|persian|"
           r"iranian|hebrew|israeli|dutch|swedish|norwegian|danish|finnish|thai|vietnamese|indonesian|malay\w*")
_WORDS = re.compile(rf"((?:(?:neutral|general|standard|refined|broad|near|north\w*|south\w*|east\w*|west\w*|upper|modern|"
                    rf"old|{_REGION})[ \-]+)*(?:{_REGION}))(?:[ \-]+(?:english|spanish|mandarin))?[ \-]+(?:regional )?accent"
                    rf"(?:ed|s)?\b|accent(?:ed)?[ :]+(?:is |from |of )?((?:{_REGION})\b)", re.I)
_NO_ACCENT = re.compile(r"^(?:no|without|any|some|same|own|unknown|unclear|unsure|none|n/?a|slight|strong|light|heavy|"
                        r"soft|thick|foreign|regional|local|neutral|standard|different|distinct)$", re.I)


def phrase(value: Any) -> str:
    """"Southern British English" from a dedicated accent field or a listener's answer; "" when it names none."""
    text = re.sub(r"\s+", " ", str(value or "")).strip(" .;,")
    if not text or re.search(r"[A-Z]{2,}-[A-Z0-9]{2,}-|\d", text):   # a machine id ("ACCENT-ZH-CN-STANDARD-V1")
        return ""
    if _CJK.search(text):
        return next((en for words, en in _ZH if re.search(words, text)), "")
    text = re.sub(r"\s*\(.*?\)", "", text)
    text = re.sub(r"[^A-Za-z0-9 ,'\-]", " ", text)
    text = re.sub(r"\s+", " ", re.sub(r"^(?:an?|the)\s+|\baccent(?:ed)?\b", " ", text, flags=re.I)).strip(" ,-")
    if len(text) > 60:
        text = text[:60].rsplit(" ", 1)[0].rstrip(" ,-")
    return "" if not text or _NO_ACCENT.match(text) else text


def stated(text: Any) -> str:
    """An accent named inside running text (voice persona, catalog description); "" when none is."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    for match in _WORDS.finditer(text):
        return phrase(re.sub(r"[ \-]+(?:regional )?accent.*$", "", match.group(0), flags=re.I) if match.group(1)
                      else match.group(2))
    for part in re.split(r"[，,。；;、\s]+", text):
        if _CJK.search(part) and _ZH_CUE.search(part) and not re.search(r"(?:没有|不带|无|毫无).{0,4}(?:口音|方言|腔)", part):
            found = phrase(part)
            if found:
                return found
    return ""


def script_accent(entity: dict[str, Any] | None, *, host: bool = False) -> str:
    """The accent the script or the cast sheet gives a character (the host: only the hand-written ``accent_en``)."""
    row = entity or {}
    for key in FIELDS[:1] if host else FIELDS:
        found = phrase(row.get(key))
        if found:
            return found
    return "" if host else next((a for a in (stated(row.get(k)) for k in ("voice_persona_en", "voice_persona")) if a), "")


def catalog_accent(row: dict[str, Any] | None) -> str:
    """The accent the voice list states for a cast voice (its own words; the default ``accent_id`` means nothing)."""
    row = row or {}
    labels = row.get("labels") if isinstance(row.get("labels"), dict) else {}
    return next((a for a in [*(phrase(x.get(k)) for x in (row, labels) for k in ("accent_en", "accent")),
                             *(stated(row.get(k)) for k in ("description", "style", "voice_name", "name"))] if a), "")


# ------------------------------------------------------------------------------------------------ the series file
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def file_path(runtime: Path | str | None = None) -> Path | None:
    if os.environ.get(FILE_ENV):
        return Path(os.environ[FILE_ENV])
    import voice_persona  # noqa: PLC0415 -- same directory, same place
    base = voice_persona.reference_file_path(runtime)
    return base.with_name(FILE) if base else None


def _characters() -> dict[str, Any]:
    path = file_path()
    try:
        mtime = path.stat().st_mtime  # type: ignore[union-attr]
        hit = _CACHE.get(str(path))
        if not hit or hit[0] != mtime:
            hit = (mtime, json.loads(path.read_text(encoding="utf-8")).get("characters") or {})  # type: ignore[union-attr]
            _CACHE[str(path)] = hit
        return hit[1]
    except Exception:  # noqa: BLE001 -- no file, half-written file: no accent
        return {}


def prompt_accent(unit: dict[str, Any], character_id: str) -> str:
    """The accent words for one speaker of a unit, "" when unknown.  Never raises."""
    try:
        import voice_persona  # noqa: PLC0415
        cid = str(character_id)
        entity = next((r for r in unit.get("character_entities") or [] if isinstance(r, dict)
                       and str(r.get("character_id") or r.get("entity_id") or "") == cid), None)
        own = script_accent(entity, host=cid in voice_persona.host_character_ids())
        if own:
            return own
        row = _characters().get(cid) or {}
        bound = next((str(b.get("voice_reference_sha256") or "") for b in
                      (unit.get("speaker_voice_contract") or {}).get("bindings") or []
                      if isinstance(b, dict) and str(b.get("character_id") or "") == cid), "")
        if bound and str(row.get("reference_sha256") or "") not in ("", bound):
            return ""
        return phrase(row.get("accent"))
    except Exception:  # noqa: BLE001
        return ""


def clause(accent: str) -> str:
    """"a Southern British English accent"."""
    if not accent:
        return ""
    return f"{'an' if accent[:1].lower() in 'aeiou' else 'a'} {accent} accent"


# ------------------------------------------------------------------------------------------------ S4: fill the file
def plan(entities: Iterable[dict[str, Any]], cast: dict[str, Any], catalog: dict[str, Any],
         existing: dict[str, Any] | None, *, registry: dict[str, Any] | None = None, hosts: Iterable[str] = (),
         provider_catalog: Iterable[dict[str, Any]] = ()) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(rows by character id, the locked voices nobody has described yet).  Pure."""
    import voice_gender as vg  # noqa: PLC0415
    cast = (cast or {}).get("characters") or {}
    rows = dict((existing or {}).get("characters") or {})
    recordings = {str(r.get("local_sha256")): str(r.get("local_reference") or "")
                  for r in (registry or {}).get("major_roles") or [] if isinstance(r, dict)}
    by_voice = {str(r.get("voice_id")): r for r in provider_catalog or [] if isinstance(r, dict) and r.get("voice_id")}
    host_keys = {k.lower() for h in hosts for k in vg.entity_keys(str(h))}
    unknown = []
    for entity in entities or []:
        cid = str((entity or {}).get("character_id") or "")
        keys = vg.entity_keys(cid) if cid else []
        locked = next((cast[k] for k in [cid, *keys] if isinstance(cast.get(k), dict)), None)
        if not locked:
            continue
        host = bool({k.lower() for k in keys} & host_keys)
        sha, voice_id = str(locked.get("reference_sha256") or ""), str(locked.get("voice_id") or "")
        base = {"reference_sha256": sha, "voice_id": voice_id}
        old = rows.get(cid) or {}
        own = script_accent(entity, host=host)
        if own:
            rows[cid] = {**base, "accent": own, "source": "SCRIPT"}
            continue
        if host:
            rows[cid] = {**base, "accent": "", "source": "HOST_OWN_VOICE"}
            continue
        listed = [by_voice.get(voice_id)] + [catalog[k] for k in keys if isinstance((catalog or {}).get(k), dict)
                                             and str(catalog[k].get("voice_id") or "") == voice_id]
        found = next((a for a in map(catalog_accent, listed) if a), "") if voice_id else ""
        if found:
            rows[cid] = {**base, "accent": found, "source": "CATALOG"}
        elif old.get("source") in ("MEASURED", "UNSURE") and old.get("reference_sha256") == sha:
            continue
        else:
            rows.pop(cid, None)
            if sha and recordings.get(sha) and Path(recordings[sha]).is_file():
                unknown.append({"character_id": cid, "path": recordings[sha], **base})
    return rows, unknown


LISTEN = ("You will hear {n} short voice recordings, numbered; each is one person. Judge each only by its own sound, not "
          "by what is said. Name the most specific regional accent you can justify in the language spoken, such as "
          "\"Southern British English\", \"General American English\", \"standard Mandarin\", \"Northeastern Mandarin\", "
          "\"Mexican Spanish\" or \"Castilian Spanish\", with your confidence from 0 to 100. Answer with one JSON object "
          "and nothing else: {{\"recordings\": [{{\"n\": 1, \"accent\": \"...\", \"confidence\": 0}}]}}")


def listen(unknown: list[dict[str, Any]], caller: Any) -> dict[str, Any]:
    """Rows for voices nobody described: one request per eight voices.  An unsure answer is kept, not asked again;
    an answer that never came leaves the voice for the next S4."""
    import final_direct_review as fdr  # noqa: PLC0415
    rows: dict[str, Any] = {}
    for first in range(0, len(unknown), MAX_PER_CALL):
        group = unknown[first:first + MAX_PER_CALL]
        parts = [fdr._text(LISTEN.format(n=len(group)))]
        with tempfile.TemporaryDirectory(prefix="nalu_accent_") as tmp:
            for i, row in enumerate(group, 1):
                out = Path(tmp) / f"{i}.mp3"
                subprocess.run([fdr._ffmpeg(), "-v", "error", "-y", "-i", row["path"], "-t", str(LISTEN_SECONDS), "-vn",
                                "-ac", "1", "-ar", "24000", "-b:a", "64k", str(out)], check=True, capture_output=True,
                               timeout=60)
                parts += [fdr._text(f"Recording {i}:"),
                          {"type": "input_audio", "audio_url": fdr._data_url(out, "audio/mpeg")}]
        answer = fdr.direct_llm.parse_json_object(caller.ask_again(parts, "accent", 4) or "") or {}
        for got in answer.get("recordings") or []:
            try:
                row, sure = group[int(got["n"]) - 1], float(got.get("confidence") or 0)
            except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                continue
            heard = phrase(got.get("accent"))
            known = bool(heard) and sure >= MIN_CONFIDENCE
            rows[row["character_id"]] = {"reference_sha256": row["reference_sha256"], "voice_id": row["voice_id"],
                                         "accent": heard if known else "", "source": "MEASURED" if known else "UNSURE",
                                         "heard": heard, "confidence": sure}
    return rows


def listener(episode: str, raw_dir: Path) -> Any | None:
    """The line's HopsAPI caller for :func:`listen`, or None (switched off, no key, a test run)."""
    if os.environ.get("PYTEST_CURRENT_TEST") or str(os.environ.get(SWITCH_ENV) or "").lower() in ("off", "0", "false"):
        return None
    import final_direct_review as fdr  # noqa: PLC0415
    import gemini_video_review as gvr  # noqa: PLC0415
    key, _source = gvr.resolve_key()
    if not key:
        return None
    return fdr.Caller(key=key, base_url=os.environ.get("HOPSAPI_BASE_URL") or gvr.DEFAULT_BASE_URL, model=fdr.MODELS[0],
                      episode=episode, raw_dir=raw_dir,
                      post=lambda url, body, headers, _t: fdr.http_post(url, body, headers, 180))


def update(path: Path, entities: Iterable[dict[str, Any]], cast: dict[str, Any], catalog: dict[str, Any], *,
           registry: dict[str, Any] | None = None, hosts: Iterable[str] = (),
           provider_catalog: Iterable[dict[str, Any]] = (), make_listener: Callable[[], Any | None] = lambda: None) -> dict[str, Any]:
    """Fill the series file; returns {counts, waiting, rows}."""
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existing = {}
    rows, unknown = plan(entities, cast, catalog, existing, registry=registry, hosts=hosts,
                         provider_catalog=provider_catalog)
    error = ""
    if unknown:
        try:
            caller = make_listener()
            rows.update(listen(unknown, caller) if caller else {})
        except Exception as exc:  # noqa: BLE001 -- what is known without listening is still written
            error = re.sub(r"sk-[A-Za-z0-9_-]+", "sk-***", f"{type(exc).__name__}:{str(exc)[:160]}")
    if rows != (existing.get("characters") or {}):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.part")
        tmp.write_text(json.dumps({"schema": SCHEMA, "characters": rows}, ensure_ascii=False, indent=1) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)
    counts: dict[str, int] = {}
    for row in rows.values():
        counts[row["source"]] = counts.get(row["source"], 0) + 1
    return {"counts": counts, "waiting": [u["character_id"] for u in unknown if u["character_id"] not in rows],
            "rows": rows, **({"error": error} if error else {})}
