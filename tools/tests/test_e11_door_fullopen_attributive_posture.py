"""焚骨宴 E11 S5 block (E11_CODE_BLOCKER_20261213, .11, 2026-12-13) on the real E11 script.

- SET_STATE_WORD_V1: 「门=正院堂门·全开」 compiled to set=closed ("fully open hall doors ... stays closed").
- ATTRIBUTIVE_POSTURE_V1: 「刘嬷嬷……转过头来看着跪在堂心的阿拾」 made 刘嬷嬷 kneel ("Matron Liu is kneeling, Standing to the
  right of the principal seat").
- STALE_WHERE_POSTURE_V1: 主母 stood up (入=主母正从主位上起身往前走了两步) and later shots kept "坐在主位上" with standing.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import continuity_plan as cp  # noqa: E402
import screenplay_compile as sc  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "fgy_e11_s02"


def test_degree_state_words():
    assert cp.split_set({"门": "正院堂门·全开"}) == ({"门": "正院堂门"}, {"门": "open"})
    assert cp.split_set({"门": "正院堂门·都开着"})[1] == {"门": "open"}
    assert cp.split_set({"门": "柴房木板门·紧闭"})[1] == {"门": "closed"}
    assert cp.split_set({"门": "屋内木门·半敞"})[1] == {"门": "half open"}
    assert cp.split_set({"门": "屋内木门·半开"})[1] == {"门": "half open"}
    assert cp.split_set({"门": "石阶顶上的木门·关"})[1] == {"门": "closed"}
    assert cp.split_set({"门": "石阶顶上的木门"})[1] == {"门": "closed"}       # default unchanged
    assert cp.split_set({"窗": "北窗·开着"})[1] == {"窗": "open"}


def test_attributive_posture_is_not_the_subjects():
    names = ["刘嬷嬷", "阿拾", "主母"]
    assert cp.own_posture_text("刘嬷嬷转过头来看着跪在堂心的阿拾", names) == "刘嬷嬷转过头来看着阿拾"
    assert cp.own_posture_text("眼睛落到坐在主位上的主母脸上", names) == "眼睛落到主母脸上"
    assert cp.own_posture_text("阿拾跪在堂心", names) == "阿拾跪在堂心"           # her own posture stays
    assert cp.own_posture_text("她坐到案后的椅子上", names) == "她坐到案后的椅子上"  # a place, not a person


def _shots():
    c = sc.compile_screenplay(sc.parse((FX / "E11_SCREENPLAY.md").read_text(encoding="utf-8")),
                              sc.read_light_yaml((FX / "E11_CAST_PROPS.yaml").read_text(encoding="utf-8")), {}, {},
                              episode="E11", en_fallback=True)
    return {s["shot_id"]: s["prompt_spec"]["continuity"] for s in c["contract"]["shots"]}


def test_e11_hall_doors_open_and_liu_standing():
    shots = _shots()
    s2 = [sid for sid in shots if sid.startswith("E11-S02-")]
    assert s2
    for sid in s2:
        st = shots[sid]["state"]
        assert st["start"]["set"].get("门") == "open" == st["end"]["set"].get("门"), sid
        liu = (shots[sid].get("people") or {}).get("CHAR-LIUMAMA")
        if liu:
            assert liu.get("posture") != "kneeling", (sid, liu)
        ashi = (shots[sid].get("people") or {}).get("CHAR-ASHI")
        if ashi:
            assert ashi.get("posture") == "kneeling", (sid, ashi)


def test_e11_mother_where_follows_her_standing_up():
    shots = _shots()
    for sid, cont in shots.items():
        zm = (cont.get("people") or {}).get("CHAR-ZHUMU")
        if zm and zm.get("posture") == "standing":
            assert cp.posture_of(zm.get("where", "")) in ("", "standing"), (sid, zm)
            assert "主位上" not in zm.get("where", ""), (sid, zm)   # she walked over to 阿拾
