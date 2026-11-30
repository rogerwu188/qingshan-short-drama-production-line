#!/usr/bin/env python3
"""LOCATION_SPECIFICITY_V1 -- a scene's place must be one concrete, unambiguous place (1205 E18, 2026-11-30).

Line owner: "男女主一会儿在车里，一会在公交车里，估计是剧本没写清吧？"  E18's S01 / S03 were declared as
``LOC-CAR`` "stationary passenger car" with four people inside.  "Passenger car" is a railway carriage as much as an
automobile, nothing said how many seats or which side of the doors the people were on, and S01-06 had Matilda "step
onto the roadside" inside the same interior scene.  The keyframes and H3 alternated a car, a minivan and a city-bus
interior across one scene; the cut shipped that way.

Pure text checks, shared by the S1 screenplay checks (``screenplay_checks``), the independent script review's
place list (``script_review``) and the pre-video storyboard review's leads (``storyboard_review``):

* :func:`ambiguity` -- a vehicle place without a concrete type, without interior / exterior, or (three or more people
  aboard) without a seat count; a known ambiguous phrase ("passenger car", "vehicle", 车厢 ...);
* :func:`leaves_place` -- an action line that takes a person OUT of an interior place (steps onto the roadside, gets
  out of the car, 下车, 走到车外 ...) while the scene never declared another place.

English and Chinese.  Nothing here blocks anything by itself: the callers decide the severity.
"""
from __future__ import annotations

import re
from typing import Any

SCHEMA = "nalu.location_specificity.v1"

#: words that make a place a vehicle (lower-case English, Chinese)
_VEHICLE_EN = re.compile(r"\b(cars?(?!\s*(?:park|parks|wash|lot|lots|port|dealership|showroom|show))|vehicle|"
                         r"automobile|sedan|suv|hatchback|coupe|minivan|van|pickup|truck|bus|minibus|taxi|cab|"
                         r"limo|limousine|jeep|convertible|rideshare)\b")
_VEHICLE_ZH = re.compile(r"(轿车|越野车|面包车|商务车|大巴|公交车|出租车|皮卡|卡车|马车|吉普|敞篷车|车厢|车里|车内|车上|"
                         r"汽车(?!站))")
#: a concrete vehicle TYPE (one of these makes the kind of vehicle unambiguous)
_TYPE_EN = re.compile(r"\b(sedan|suv|hatchback|coupe|minivan|people[- ]carrier|van|pickup|truck|bus|coach|minibus|"
                      r"taxi|cab|limo|limousine|jeep|convertible|station wagon|estate car|ute|"
                      r"train carriage|railway carriage|subway car|tram|horse[- ]drawn carriage)\b")
_TYPE_ZH = re.compile(r"(轿车|越野车|SUV|面包车|商务车|七座|五座|大巴|公交车|出租车|皮卡|卡车|马车|吉普|敞篷车|"
                      r"火车车厢|地铁车厢|跑车|两厢|三厢)")
_SIDE_EN = re.compile(r"\b(interior|inside|exterior|outside|roadside|kerbside|curbside|front seats?|back seats?|"
                      r"rear seats?|driver'?s seat|passenger seat|cabin)\b")
_SIDE_ZH = re.compile(r"(车内|车里|车外|车厢内|前排|后排|驾驶座|副驾|路边)")
_SEATS_EN = re.compile(r"\b(\d+|two|three|four|five|six|seven|eight|nine)[- ]?(seat|seater|seats|passenger)\b"
                       r"|\b\d+-seat")
_SEATS_ZH = re.compile(r"([二两三四五六七八九\d]+座|[二两三四五六七八九\d]+人座)")

#: a person leaving an interior: the scene has moved outside without a new place
_LEAVE_EN = re.compile(
    r"\b(steps?|stepping|gets?|getting|climbs?|climbing|walks?|walking|jumps?|jumping|stumbles?|stumbling|"
    r"spills?|spilling|tumbles?|tumbling|hops?|hopping)\s+(out\b|off\b|down\s+onto|onto\s+the\s+"
    r"(roadside|road|street|pavement|sidewalk|kerb|curb|verge|shoulder|grass|lawn|gravel))"
    r"|\bonto\s+the\s+(roadside|pavement|sidewalk|kerb|curb|verge|road\s+shoulder|hard\s+shoulder)\b"
    r"|\bout\s+of\s+the\s+(car|van|bus|vehicle|suv|cab|taxi|truck)\b"
    r"|\b(stands?|standing|waits?|waiting|kneels?|kneeling)\s+(outside|beside|next\s+to)\s+the\s+"
    r"(car|van|bus|vehicle|suv|cab|taxi|truck|open\s+door)\b"
    r"|\bthe\s+open\s+traffic\s+lane\b")
_LEAVE_ZH = re.compile(r"(下车|跳下车|走出车|钻出车|站到路边|站在路边|蹲在路边|车外|走下车|推门下)")


def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


def is_vehicle(words: str) -> bool:
    text = _clean(words)
    return bool(_VEHICLE_EN.search(text.lower()) or _VEHICLE_ZH.search(text))


def ambiguity(words: str, *, people: int = 0) -> list[str]:
    """Reasons the place ``words`` is not one concrete place ([] when it is, or when it is not a vehicle).

    ``VEHICLE_TYPE_UNSPECIFIED``  a vehicle with no concrete type ("passenger car", "the car", 车里)
    ``INTERIOR_EXTERIOR_UNSPECIFIED``  a vehicle place that does not say inside or outside
    ``SEATS_UNSPECIFIED``  three or more people aboard and no seat count (a "car" with four people became a bus)"""
    text = _clean(words)
    low = text.lower()
    if not text or not is_vehicle(text):
        return []
    out: list[str] = []
    if not (_TYPE_EN.search(low) or _TYPE_ZH.search(text)):
        out.append("VEHICLE_TYPE_UNSPECIFIED")
    if not (_SIDE_EN.search(low) or _SIDE_ZH.search(text)):
        out.append("INTERIOR_EXTERIOR_UNSPECIFIED")
    if people >= 3 and not (_SEATS_EN.search(low) or _SEATS_ZH.search(text)):
        out.append("SEATS_UNSPECIFIED")
    return out


def is_interior(words: str) -> bool:
    """A vehicle place (unless it says exterior / outside) or a place that says interior / inside / 内."""
    text = _clean(words)
    low = text.lower()
    if re.search(r"\b(exterior|outside|roadside|kerbside|curbside)\b", low) or re.search(r"(车外|路边|室外|户外)", text):
        return False
    return is_vehicle(text) or bool(re.search(r"\b(interior|inside)\b", low) or re.search(r"(室内|屋内|车内|殿内|房内)", text))


def leaves_place(action: str) -> str:
    """The phrase of ``action`` that takes a person out of an interior place, '' when there is none."""
    text = _clean(action)
    m = _LEAVE_EN.search(text.lower()) or _LEAVE_ZH.search(text)
    return m.group(0) if m else ""


def place_words(scene: dict[str, Any]) -> str:
    """The words a screenplay_v1 scene row gives its place: description, else name, else the heading's place part."""
    for key in ("location_description", "location_en", "location_name"):
        value = _clean(scene.get(key))
        if value:
            return value
    heading = _clean(scene.get("heading"))
    return _clean(re.split(r"\s*[·｜|]\s*", heading)[0]) if heading else ""


def scene_findings(scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per screenplay_v1 scene: ambiguous place reasons and the action lines that leave an interior place.

    [{scene_id, location_id, place, kind: AMBIGUOUS|LEAVES_PLACE, reasons | shot_id + phrase + text}]"""
    out: list[dict[str, Any]] = []
    seen_loc: set[tuple[str, tuple[str, ...]]] = set()
    for scene in scenes or []:
        if not isinstance(scene, dict):
            continue
        sid = _clean(scene.get("scene_id"))
        loc = _clean(scene.get("location_id"))
        place = place_words(scene)
        people = len([c for c in scene.get("present") or [] if c])
        reasons = ambiguity(place, people=people)
        if reasons and (loc, tuple(reasons)) not in seen_loc:
            seen_loc.add((loc, tuple(reasons)))
            out.append({"scene_id": sid, "location_id": loc, "place": place, "kind": "AMBIGUOUS", "reasons": reasons,
                        "people": people})
        if not is_interior(place):
            continue
        for line in scene.get("lines") or []:
            if not isinstance(line, dict) or line.get("kind") not in ("action", "reaction", "visual"):
                continue
            phrase = leaves_place(line.get("text") or "")
            if phrase:
                out.append({"scene_id": sid, "location_id": loc, "place": place, "kind": "LEAVES_PLACE",
                            "shot_id": _clean(line.get("shot_id")), "phrase": phrase,
                            "text": _clean(line.get("text"))[:200]})
    return out


__all__ = ["ambiguity", "is_vehicle", "is_interior", "leaves_place", "place_words", "scene_findings", "SCHEMA"]
