"""PASSIVE_BURST_NOT_FIGHT_V1 (ROAN 「好物种草」 E01, S5 CODE_BLOCKER 2026-12-29).

A quiet dinner scene ended on 「隔壁前门被人从外面撞开，门板磕在墙上响了一声」.  撞开 matched the fight lexicon, the compiler
marked the shot a one-beat writer fight beat, h3_scene_chunk made the whole scene a fight and three silent business
shots (setting a fork, gripping the table edge) MOVEMENT_EXCHANGE_V1 units: "each contact visibly shakes the body",
"Screen direction for the whole fight", impact sound.  A door burst open by somebody off screen is not a move; the
active 「用左肩撞开会议室的门」 (L03 E02 gunfight opening beat) still is.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import action_beats as ab  # noqa: E402
import h3_scene_chunk as hc  # noqa: E402

BURST = "角色B的手还压在椅背上。隔壁前门被人从外面撞开，门板磕在墙上响了一声，冷风灌进门厅；角色A的肩膀一抖，转脸看向门口。"


def _shot(shot_id: str, role: str, action: str, beat: dict | None = None) -> dict:
    return {"shot_id": shot_id,
            "prompt_spec": {"beat_role": role, "action": {"primary_action": action, "action_kind": "NON_COMBAT",
                                                          "action_beat": beat}}}


def test_passive_door_burst_is_no_fight_move():
    assert not ab.is_combat(BURST)
    for text in ("门被撞开", "那扇门被人一脚撞开", "窗户被风撞开"):
        assert not ab.is_combat(text), text
    # the active move is a fight move; inside a fight scene the passive one still counts (loose)
    for text in ("角色A用左肩撞开会议室的门，门板拍到墙上又弹回来", "他一肩把对手撞开"):
        assert ab.is_combat(text), text
    assert ab.is_combat("门被撞开", loose=True)
    # 被 in an earlier clause does not shield a later active move
    assert ab.is_combat("他被推了一把，转身撞开对手")


def test_dinner_scene_with_a_door_burst_is_no_fight_scene():
    shots = [
        _shot("E01-S03-01", "ACTION", "角色A绕过桌角停下，右手扶上椅背；角色B把一把叉子放到盘子边，挪半寸又挪回原位。"),
        _shot("E01-S03-02", "LINE", "角色A对角色B说出「坐哪儿？」"),
        _shot("E01-S03-05", "ACTION", "角色B的两只手从围裙上放下来，握上桌沿，眼睛抬起来落到她脸上。"),
        _shot("E01-S03-14", "ENDING", BURST,
              {"index": 1, "of": 1, "seconds": 3.0, "source": "writer", "line_no": 117}),
    ]
    assert not any(hc.is_fight_shot(s) for s in shots)
    fights = hc.fight_scene_ids(shots)
    assert fights == set()
    assert not any(hc.is_movement_shot(s, fights) for s in shots)


if __name__ == "__main__":
    test_passive_door_burst_is_no_fight_move()
    test_dinner_scene_with_a_door_burst_is_no_fight_scene()
    print("ok")
