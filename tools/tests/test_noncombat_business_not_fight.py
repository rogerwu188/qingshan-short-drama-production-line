"""NONCOMBAT_BUSINESS_V1 (焚骨宴 E10 attempt 2, S5 block 2026-12-12) on the real E10 data.

「阿拾把残签收进袖口，侧身朝屋门让出半步；沈彻伸出的手仍横在她身前。」 -- 侧身 matched the fight lexicon, the compiler marked
the shot a one-beat writer fight beat, h3_scene_chunk made E10-S01 a fight scene and every silent action shot in it a
MOVEMENT_EXCHANGE_V1 unit: VU-001 (opening a gate, dropping a paper) and VU-003 got "each contact visibly shakes the
body", "Screen direction for the whole fight" and fight sound in a quiet negotiation.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import action_beats as ab  # noqa: E402
import h3_scene_chunk as hc  # noqa: E402
import screenplay_compile as sc  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "noncombat_e10"
LINE = "阿拾把残签收进袖口，侧身朝屋门让出半步；沈彻伸出的手仍横在她身前。"


def test_business_words_are_no_fight_move_alone():
    assert not ab.is_combat(LINE)
    for text in ("她侧身让开门口", "秋雁攥住袖口", "他抬手挡住门", "眼里闪过一丝慌", "肩膀撞上门框", "雨点打在窗纸上"):
        assert not ab.is_combat(text), text
    # inside a fight they are moves; strike / weapon words are always moves
    assert ab.is_combat("苏长今侧身闪过", loose=True)
    for text in ("陆惊野抽剑直刺苏长今咽喉", "扇骨敲在他腕上", "她跃上墙头"):
        assert ab.is_combat(text), text


def test_e10_compile_marks_no_fight_beat():
    out = sc.compile_screenplay(sc.parse((FX / "E10_SCREENPLAY.md").read_text(encoding="utf-8")),
                                sc.read_light_yaml((FX / "E10_CAST_PROPS.yaml").read_text(encoding="utf-8")), {}, {},
                                episode="E10", en_fallback=True)
    beats = [s["shot_id"] for s in out["contract"]["shots"]
             if (s["prompt_spec"].get("action") or {}).get("action_beat")]
    assert beats == []
    assert out["report"]["action_share"]["beat_split"]["writer_beats"] == 0


def test_e10_editorial_s01_has_no_movement_exchange():
    """The S2 editorial shots as compiled before the fix (S01-05 still carries the one-beat writer mark)."""
    m = json.loads((FX / "E10_S01_EDITORIAL_SHOTS.json").read_text(encoding="utf-8"))
    s05 = next(s for s in m["shots"] if s["shot_id"] == "E10-S01-05")
    assert (s05["prompt_spec"]["action"].get("action_beat") or {}).get("source") == "writer"
    assert not hc._fight_beat(s05["prompt_spec"]["action"])
    assert hc.fight_scene_ids(m["shots"]) == set()
    rows = hc.plan_chunks(m["shots"], language="zh")
    assert not any(r.get(hc.EXCHANGE_FIELD) or r.get(hc.LONG_TAKE_FIELD) for r in rows)


def test_engine_split_and_real_writer_fight_beats_still_fight():
    assert hc._fight_beat({"action_beat": {"index": 1, "of": 3, "source": "engine_split"}})
    assert hc._fight_beat({"action_beat": {"index": 1, "of": 1, "source": "writer"},
                           "primary_action": "陆惊野抽剑直刺苏长今咽喉"})
