#!/usr/bin/env python3
"""OPEN_LOCATION_WORDING_V1: is a location an open place (outdoors / a vehicle) rather than a room?

Shared by the H3 scene-chunk renderer (tools/h3_scene_chunk.py) and the keyframe builder
(lines/nalu/runtime/tools/build_keyframe_manifest.py) so the video and the image prompts agree.  Conservative: a
location reads as open only when its text names an outdoor place or a vehicle and no room -- or says explicitly that
the scene is outside / in front of a building (El hombre de España E01 VU-007, 2026-12-15: "outside the hotel
entrance" is the street, not the hotel).  Every other location keeps the room wording byte for byte.
"""
from __future__ import annotations

import re
from typing import Any

INDOOR_CUE = re.compile(
    r"\b(?:rooms?|halls?|office|chambers?|study|bedroom|kitchen|corridor|hallway|ward|"
    r"library|lobby|suite|apartment|flat|house|mansion|palace|bar|restaurant|caf[eé]|shop|store|studio|attic|"
    r"basement|cellar|warehouse|church|temple|courtroom|classroom|cabin|tent|hotel|parlou?r|salon|saloon|"
    r"dining|living|bathroom|cell|prison|ballroom|gallery)\b", re.I)
OUTDOOR_CUE = re.compile(
    r"\b(?:street|road|avenue|boulevard|alley|lane|parking|car park|outside|outdoors?|exterior|garden|courtyard|"
    r"yard|park|beach|port|harbou?r|pier|dock|field|forest|woods|hill|hillside|mountain|river|lake|sea|plaza|"
    r"square|market|rooftop|bridge|cobbled|sidewalk|pavement|ramblas|path|trail|meadow|desert|cliff|shore|"
    r"riverbank|camp|ranch|farmyard|orchard|graveyard|cemetery|highway|crossroads|station platform|"
    # a vehicle is no room either ("Inside Minsu's car": no side wall, no furnishings)
    r"cars?|vehicles?|cab|taxi|carriages?|wagons?|coach|bus|van|truck|train|boat|ship|yacht)\b", re.I)
#: an explicit "outside / in front of" a building: the street wins over the building's own name
OUTSIDE_OF = re.compile(r"\b(?:outside(?: of)?|in front of|out front of|before the (?:door|gate|entrance)|"
                        r"(?:the |an? )?(?:entrance|front door|front gate|fa[cç]ade|front steps) of (?:the |an? )?"
                        r"(?:old |grand |small |little |\w+ ){0,2}(?:hotel|house|mansion|palace|building|inn|"
                        r"restaurant|bar|shop|store|church|temple|station|school|hospital|saloon|tavern)|"
                        r"on the (?:front )?(?:steps|doorstep|kerb|curb|sidewalk|pavement)|at the (?:kerb|curb))\b"
                        r"(?! (?:the |his |her |its |their )?windows?\b)", re.I)


#: VEHICLE_WINDOW_HOLD_V1 (El hombre de España E01 43-74 s: inside Minsu's car the windows showed a sunset, a stone
#: wall, an open road and an orange wall by turns, one swap mid-shot): a chunk set inside a vehicle
VEHICLE_INSIDE = re.compile(r"\b(?:inside|in)\s+(?:the |a |an |his |her |their |\w+'s ){0,2}(?:\w+[- ]){0,2}"
                            r"(?:car|cab|taxi|carriage|wagon|coach|bus|van|truck|sedan|limousine)\b|"
                            r"\b(?:driver'?s|passenger|back|rear|front) seats?\b|\bwindshield\b|\bsteering wheel\b",
                            re.I)


def vehicle_interior_text(text: Any) -> bool:
    return bool(VEHICLE_INSIDE.search(str(text or "")))


def open_location_text(text: Any) -> bool:
    value = str(text or "")
    if not value.strip():
        return False
    if OUTSIDE_OF.search(value):
        return True
    return bool(OUTDOOR_CUE.search(value)) and not INDOOR_CUE.search(value)
