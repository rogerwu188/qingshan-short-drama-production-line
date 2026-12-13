"""PROP_HOLDER_CONTINUITY_V1 on the real 焚骨宴 E11 script (the S1-PASS screenplay, .11, 2026-12-13).

S02 ends with 销账纸 folded into 刘嬷嬷's sleeve (「刘嬷嬷……把销账纸抽走，折成四折，塞进自己袖里」, 物=销账纸@刘嬷嬷.袖内);
S03's @站位 puts it back in 阿拾's cuff (销账纸@阿拾.袖口) and the scene has it slide out of her sleeve.  Each scene's
@站位 resets every prop, so the shot-to-shot hand-over check never saw it: four writer rounds and S1 passed it.

The check is free and advisory: the jump rides along with a revision request that is sent anyway (first-draft self
check or an S1 round) -- never a craft code (which would start a round), never a gate.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import opus_screenplay_writer as osw  # noqa: E402
import screenplay_compile as sc  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "fgy_e11_s02"


def _compile(screenplay: str) -> dict:
    return sc.compile_screenplay(sc.parse(screenplay),
                                 sc.read_light_yaml((FX / "E11_CAST_PROPS.yaml").read_text(encoding="utf-8")), {}, {},
                                 episode="E11", en_fallback=True)["report"]


def _script() -> str:
    return (FX / "E11_SCREENPLAY.md").read_text(encoding="utf-8")


def test_e11_xiaozhangzhi_jump_is_caught():
    report = _compile(_script())
    jumps = (report.get("prop_holder") or {}).get("jumps") or []
    hit = [j for j in jumps if j["prop"] == "销账纸"]
    assert hit == [{"scene": "S03", "prop": "销账纸", "prop_id": "PROP-XIAOZHANGZHI", "from": "刘嬷嬷",
                    "from_scene": "S02", "from_where": "刘嬷嬷.袖内", "to": "阿拾", "to_where": "阿拾.袖口"}]
    assert any(w.startswith("PROP_HOLDER_JUMP:S03:销账纸:刘嬷嬷>阿拾") for w in report["warnings"])


def test_jump_is_advisory_not_a_craft_code():
    report = _compile(_script())
    assert "PROP_HOLDER_JUMP" not in ",".join(report.get("craft_feedback") or [])
    assert "PROP_HOLDER_JUMP" not in ",".join((report.get("continuity") or {}).get("codes") or [])


def test_a_written_hand_over_is_not_a_jump():
    # the S03 opening passes the paper back (刘嬷嬷 returns it before the drag)
    text = _script().replace("@see 赌注=阿拾的鞋在廊砖上拖着，",
                             "@see 赌注=刘嬷嬷把销账纸塞还给阿拾，阿拾的鞋在廊砖上拖着，", 1)
    assert text != _script()
    jumps = (_compile(text).get("prop_holder") or {}).get("jumps") or []
    assert not [j for j in jumps if j["prop"] == "销账纸"]


def test_the_same_holder_across_scenes_is_not_a_jump():
    # S02's own fix (Codex, .11 07:28Z): 阿拾 gathers the paper back into her cuff before S02 ends
    text = _script().replace("| 物=对牌@主母.案角\n", "| 物=对牌@主母.案角;销账纸@阿拾.袖口\n", 1)
    assert text != _script()
    jumps = (_compile(text).get("prop_holder") or {}).get("jumps") or []
    assert not [j for j in jumps if j["prop"] == "销账纸"]


def test_writer_gets_it_with_a_round_that_is_sent_anyway():
    report = _compile(_script())
    rows = osw.prop_holder_feedback(report)
    assert rows[1] == osw.PROP_HOLDER_HEAD
    assert any("PROP_HOLDER_JUMP:S03:销账纸" in r and "刘嬷嬷" in r and "阿拾" in r for r in rows)
    # the rows ride along: the router / re-ask never read them as demands of the round
    feedback = "\n".join(["S1 阻塞项：", "- SCRIPT_CRAFT_REVISE:X", "编译：23 镜"] + rows + ["", "交付：..."])
    demands = osw.feedback_demands(feedback)
    assert demands == ["SCRIPT_CRAFT_REVISE:X"]


def test_no_jump_no_rows():
    assert osw.prop_holder_feedback({}) == []
    assert osw.prop_holder_feedback({"prop_holder": {"jumps": []}}) == []
