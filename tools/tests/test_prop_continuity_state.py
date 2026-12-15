"""Prop / body state continuity, from the two 2026-12-15 test E01s (道具穿帮排查).

* PROP_LIFECYCLE_STATE_V1 -- El hombre de España E01: the note's whole lifecycle ("no handwriting at first; after Han
  Seongsil writes on it, the false name ... appear") reached every shot, so it was drawn already written at 39 s.
* PROP_NOUN_BEFORE_VERB_V1 -- the same description named the prop by its whole first clause ("holds the cream-colored
  hotel note has only ... in the left hand").
* START_NOTE_PLANNED_PROP_STATE_V1 -- VU-005 was told the measured tail fact "the note has multiple lines of
  handwriting written on it" before she wrote.
* CARRIED_BODY_MARKS_V1 -- Ransom of Red Chief E01: the brick hit Bill's left eye at 64.5 s; the next shots were clean.
* PROP_LOOK_IN_START_ZH_V1 -- 「地精在院内草丛」 drew a live goblin for the toppled gnome ornament.

The fixtures are the real writer files of both episodes (read-only copies from boxes .12 / .13).
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import continuity_plan as cp  # noqa: E402
import h3_director_prompt_v2 as v2  # noqa: E402
import h3_scene_chunk as hc  # noqa: E402
import screenplay_compile as sc  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "prop_continuity"
NOTE_ZH = ("一张米白色酒店便签，只有蓝色 HOTEL 1898 印刷抬头；起初无手写内容，Seongsil落笔后才出现假名 Lee Tae-ri、"
           "Hotel 1898 和房号315")
NOTE_EN = ("A cream-colored hotel note has only a blue printed HOTEL 1898 letterhead and no handwriting at first; after "
           "Han Seongsil writes on it, the false name Lee Tae-ri, Hotel 1898, and room number 315 appear.")


def compile_fixture(name: str) -> dict:
    d = FIX / name
    rd = lambda f: (d / f).read_text(encoding="utf-8")  # noqa: E731
    out = sc.compile_screenplay(sc.parse(rd("E01_SCREENPLAY.md")), sc.read_light_yaml(rd("E01_CAST_PROPS.yaml")) or {},
                                {}, sc.yaml_blocks_in_markdown(rd("E01_OUTLINE.md")) or {}, episode="E01",
                                translations=json.loads(rd("E01_SCREENPLAY_EN.json")), en_fallback=True)
    return {s["shot_id"]: s for s in out["contract"]["shots"]}


class NounTest(unittest.TestCase):
    def test_the_name_stops_at_the_verb(self):
        self.assertEqual(cp.noun_before_verb("cream-colored hotel note has only a blue printed HOTEL 1898 letterhead"),
                         "cream-colored hotel note")
        self.assertEqual(hc.short_prop_name(NOTE_EN), "cream-colored hotel note")
        self.assertEqual(hc._noun_only("old style metal key has a worn leather key tag attached"), "old style metal key")
        self.assertEqual(hc._noun_only("paper packet containing fine white powder"), "paper packet")  # unchanged


class LifecycleTest(unittest.TestCase):
    def test_the_note_description_splits_into_phases(self):
        life = cp.prop_lifecycle(NOTE_ZH, NOTE_EN)
        self.assertEqual(life["family"], "write")
        self.assertTrue(life["before_zh"].endswith("无手写内容"))
        self.assertIn("房号315", life["after_zh"])
        self.assertNotIn("Lee Tae-ri", life["before_en"])
        self.assertEqual(life["after_en"], "A cream-colored hotel note, now with the false name Lee Tae-ri, Hotel 1898, "
                                           "and room number 315")
        self.assertIsNone(cp.prop_lifecycle("黑色细杆圆珠笔，金属笔夹", "a thin black ballpoint pen"))

    def test_a_waited_for_or_noun_change_is_not_the_change(self):
        self.assertFalse(cp.change_done_in(["手收回方向盘上，等她落笔"], "write"))
        self.assertFalse(cp.change_done_in(["右手伸进衬衫口袋，摸出一张折过的酒店便签"], "write"))  # 便签's 签
        self.assertTrue(cp.change_done_in(["低头写下假名 Lee Tae-ri、Hotel 1898 和315"], "write"))

    def test_spanish_e01_note_is_blank_until_she_writes(self):
        shots = compile_fixture("es_e01")
        phases = {}
        for sid, shot in shots.items():
            for row in ((shot.get("prompt_spec") or {}).get("continuity") or {}).get("props") or []:
                if row.get("state_phase"):
                    phases[sid] = (row["state_phase"], row.get("what_en") or "", row.get("change_en") or "")
        self.assertEqual(phases["E01-S01-11"][0], "before")  # 39-43 s: drawn written in the cut
        self.assertEqual(phases["E01-S02-05"][0], "before")
        self.assertNotIn("Lee Tae-ri", phases["E01-S02-02"][1])
        self.assertEqual(phases["E01-S02-06"][0], "changing")
        self.assertIn("Han Seongsil writes on it", phases["E01-S02-06"][2])
        self.assertEqual(phases["E01-S02-07"][0], "after")
        self.assertIn("Lee Tae-ri", phases["E01-S02-07"][1])
        start = shots["E01-S02-03"]["prompt_spec"]["continuity"]["state"]["start_zh"]
        self.assertTrue(any("便签（米白色酒店便签" in x and "无手写内容" in x for x in start), start)

    def test_chunk_props_say_the_change_once(self):
        def spec(phase, change=""):
            return {"continuity": {"props": [{"prop_id": "PROP-NOTE", "what_en": "cream-colored hotel note, blank",
                                              "state_phase": phase, "change_en": change,
                                              "start": {"holder": "CHAR-M", "hand": "left"}}]}}
        text, _ = hc.chunk_props([spec("before"), spec("changing", "as Han Seongsil writes on it, a name appears")],
                                 lambda cid: "Choi Minsu")
        self.assertIn("cream-colored hotel note, blank", text)
        self.assertIn("(only later in this part, as Han Seongsil writes on it, a name appears)", text)


class BodyMarksTest(unittest.TestCase):
    PEOPLE = {"CHAR-BILL": ["比尔", "Bill Driscoll"]}

    def test_a_hit_marks_the_part_and_a_denial_does_not(self):
        marks = cp.body_marks_in(["半块砖从篱笆缝里飞出来，正中比尔左眼；甜甜圈盒翻在轿车内"], self.PEOPLE)
        self.assertEqual([(m["cid"], m["part"]) for m in marks], [("CHAR-BILL", "左眼")])
        self.assertEqual(cp.body_marks_in(["比尔的左眼尚未受伤"], self.PEOPLE), [])
        cut = cp.body_marks_in(["刀尖划破比尔手背"], self.PEOPLE)
        self.assertEqual(cut[0]["en_state"], "cut and bloodied")

    def test_red_chief_e01_eye_injury_carries_to_every_later_shot_he_is_in(self):
        shots = compile_fixture("cartoon_e01")
        cont = lambda sid: shots[sid]["prompt_spec"].get("continuity") or {}  # noqa: E731
        self.assertNotIn("marks_en", cont("E01-S02-04"))  # the hit itself plays in S02-04
        for sid in ("E01-S02-05", "E01-S02-07", "E01-S02-08"):
            self.assertEqual(cont(sid)["marks_en"], ["Bill Driscoll's left eye is bruised, red and swollen"], sid)
            self.assertTrue(any("左眼受伤红肿" in x for x in cont(sid)["state"]["start_zh"]), sid)
        gnome = [x for x in cont("E01-S02-02")["state"]["start_zh"] if x.startswith("地精")]
        self.assertEqual(gnome, ["地精（倒在草里的尖帽地精摆件）在院内草丛"])

    def test_both_renderers_state_the_mark(self):
        mark = "Bill Driscoll's left eye is bruised, red and swollen"
        unit = {"ordered_prompt_specs": [{"continuity": {"marks_en": [mark]}}]}
        self.assertEqual(v2.carried_marks_sentence(unit),
                         f"Kept from earlier: {mark} -- in every frame of this clip.")
        self.assertEqual(v2.carried_marks_sentence({"prompt_spec": {}}), "")


class VehicleWindowTest(unittest.TestCase):
    """VEHICLE_WINDOW_HOLD_V1: El hombre de España E01 43-74 s, the car's window view jumped by shot."""

    def test_inside_a_car_gets_one_window_view(self):
        import location_kind as lk
        self.assertTrue(lk.vehicle_interior_text("Inside Minsu's car, dusk"))
        self.assertTrue(lk.vehicle_interior_text("seated in the driver's seat, right hand on the steering wheel"))
        self.assertFalse(lk.vehicle_interior_text("standing by the front of the car on the cobbled parking spot"))
        specs = [{"continuity": {"people": {"M": {"where_en": "seated in the driver's seat"}}}}]
        self.assertTrue(hc.vehicle_interior(specs, {}))
        self.assertIn("same soft, out-of-focus outside", hc.VEHICLE_WINDOW_HOLD)


if __name__ == "__main__":
    unittest.main()
