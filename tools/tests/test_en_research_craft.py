"""English short-drama research report (intern's breakdown of 6 ReelShort EP01s + top-50 genre tally, 2026-12-07).

English lines only (``dialogue_language: en``; zh unchanged): reaction-share target 30-45 %, listener two-shots and
reaction cuts after any line, the ``重=`` stressed word carried into the H3 Delivery, the dead-gap advisory sent to the
writer once; all languages: scene card ``cost`` / ``result_shot`` (the scene's last shot ends on the result image).
Writer / planner guidance.  Nothing here is a gate.  Offline, no paid call."""
from __future__ import annotations

import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (RT_TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import adaptation_planner as ap  # noqa: E402
import bili_carry as bc  # noqa: E402
import director_pass as dp  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import performance_timeline as ptl  # noqa: E402
import screenplay_compile as spc  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

FIXTURE = ROOT / "tools" / "tests" / "fixtures" / "screenplay_en_e25"
CARD_OLD = "| mirror_of=- | mood=comic_bounce"
CARD_NEW = ("| cost=Mara stakes her standing with the Lord | result_shot=the brass token back in Mara's belt, her hand "
            "resting on it | mirror_of=- | mood=comic_bounce")
KNEEL_PERF = ("@演 要=make him kneel | 压=doubt | 漏=the token trembles a little | 裂=none | 做=holds his gaze | 收=waits"
              " | 听=Rhys looks at the token")


def _sample(tmp: str, *, card: bool = True, stress: str = "Kneel") -> Path:
    scripts = Path(tmp) / "scripts"
    shutil.copytree(FIXTURE, scripts)
    p = scripts / "E25_SCREENPLAY.md"
    text = p.read_text(encoding="utf-8")
    if card:
        assert CARD_OLD in text
        text = text.replace(CARD_OLD, CARD_NEW)
    if stress:
        assert KNEEL_PERF in text
        text = text.replace(KNEEL_PERF, KNEEL_PERF + f" | 重={stress}")
    p.write_text(text, encoding="utf-8")
    return scripts


def _compile(scripts: Path) -> dict:
    return spc.compile_files(scripts, "E25", brief={"series_dialogue_language": "en"})


def _shot_of(contract: dict, needle: str) -> dict:
    return next(s for s in contract["shots"] if needle in (s.get("dialogue") or ""))


class StressWordTest(unittest.TestCase):
    def test_marked_stress_is_a_whole_word(self):
        self.assertEqual(ptl.marked_stress("never", "I will NEVER sign it."), ("NEVER", 7))
        self.assertEqual(ptl.marked_stress("ever", "I will never sign it."), ("", 0))
        self.assertEqual(ptl.marked_stress("\"in person\"", "I will kneel in person."), ("in person", 13))
        self.assertEqual(ptl.marked_stress("救他", "先救他再说"), ("救他", 1))
        self.assertEqual(ptl.parse_authored("要=x | 重=never")["stress"], "never")

    def test_stress_reaches_the_english_delivery_and_the_timeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = _compile(_sample(tmp))
        shot = _shot_of(out["contract"], "Kneel, or be destroyed")
        perf = shot["prompt_spec"]["action"]["performance"]
        self.assertEqual(perf["stress"]["word"], "Kneel")
        self.assertIn('landing the stress on "Kneel"', perf["delivery_en"])
        self.assertEqual(perf["timeline"]["trigger_word"], "Kneel")
        # the clause survives the H3 Delivery filters (the scene-chunk renderer)
        self.assertIn('landing the stress on "Kneel"', hc.delivery_sentence(perf))
        self.assertEqual(out["report"]["stress"]["marked"], 1)
        self.assertTrue(any(x.startswith("STRESS_WORD_MISSING:") for x in out["report"]["warnings"]))

    def test_a_word_not_in_the_line_is_ignored_with_a_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = _compile(_sample(tmp, stress="surrender"))
        shot = _shot_of(out["contract"], "Kneel, or be destroyed")
        perf = shot["prompt_spec"]["action"]["performance"]
        self.assertNotIn("stress", perf)
        self.assertNotIn("landing the stress", perf.get("delivery_en", ""))
        self.assertIn(f"STRESS_WORD_NOT_IN_LINE:{shot['shot_id']}", out["report"]["warnings"])

    def test_delivery_helper(self):
        self.assertEqual(spc.stress_delivery_en("low and tight", "never"), 'low and tight, landing the stress on "never"')
        self.assertEqual(spc.stress_delivery_en("", "never"), 'landing the stress on "never"')
        long = "x" * 230
        self.assertTrue(spc.stress_delivery_en(long, "never").startswith('landing the stress on "never", '))


class SceneCardTest(unittest.TestCase):
    def test_cost_and_result_shot_reach_the_plan_and_the_last_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = _compile(_sample(tmp))
        contract = out["contract"]
        row = contract["pacing"]["scene_plan"][0]
        self.assertEqual(row["cost"], "Mara stakes her standing with the Lord")
        self.assertTrue(row["result_shot_en"].startswith("the brass token back in Mara's belt"))
        last = [s for s in contract["shots"] if s["scene_id"] == row["scene_id"]][-1]
        self.assertEqual(last["prompt_spec"]["scene_result"]["source"], "scene_card.result_shot")
        rows = dict(bc.visual_sentences(last["prompt_spec"], []))
        self.assertTrue(rows["RESULT"].startswith("The shot ends on this image: the brass token"))
        self.assertIn("代价=", out["directing_md"])
        self.assertIn("结果镜=", out["directing_md"])
        directed, report = dp.direct(contract, force=True, aspect="9:16")
        self.assertEqual(report["metrics"]["research_craft"]["result_shots"], [last["shot_id"]])
        d_last = next(s for s in directed["shots"] if s["shot_id"] == last["shot_id"])
        self.assertIn("result_shot", d_last["prompt_spec"]["director"])

    def test_a_card_without_them_compiles_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = _compile(_sample(tmp, card=False, stress=""))
        row = out["contract"]["pacing"]["scene_plan"][0]
        self.assertNotIn("cost", row)
        self.assertNotIn("result_shot", row)
        self.assertFalse(any(s["prompt_spec"].get("scene_result") for s in out["contract"]["shots"]))


class DeadGapTest(unittest.TestCase):
    def _shots(self, roles: dict[int, str], n: int = 14) -> list[dict]:
        return [{"shot_id": f"E01-S01-{i:02d}", "scene_id": "E01-S01", "target_seconds": 4.0,
                 "prompt_spec": {"beat_role": roles.get(i, "LINE")}} for i in range(1, n + 1)]

    def test_gaps_on_the_cut_clock(self):
        gaps = spc.beat_gaps(self._shots({2: "ATTACK", 12: "TURN"}))
        self.assertEqual([b["shot_id"] for b in gaps["beats"]], ["E01-S01-02", "E01-S01-12"])
        self.assertEqual(gaps["longest"]["from"], "E01-S01-02")
        self.assertEqual(gaps["longest"]["to"], "E01-S01-12")
        self.assertGreater(gaps["longest"]["seconds"], 0)

    def test_english_long_gap_goes_to_the_writer_once_zh_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            scripts = _sample(tmp)
            orig = spc.DEAD_GAP_MAX_SECONDS_EN
            try:
                spc.DEAD_GAP_MAX_SECONDS_EN = 5.0  # the fixture's beats are ~6-12 s apart
                out = _compile(scripts)
            finally:
                spc.DEAD_GAP_MAX_SECONDS_EN = orig
        craft = [c for c in out["report"]["craft_feedback"] if ":DEAD_GAP:" in c]
        self.assertEqual(len(craft), 1)
        self.assertIn("DEAD_GAP", out["report"]["craft_feedback_fix"])
        self.assertTrue(any(x.startswith("BEAT_GAP_LONG:") for x in out["report"]["warnings"]))
        self.assertIn("beat_gaps", out["report"])
        zh = spc.compile_files(ROOT / "tools" / "tests" / "fixtures" / "screenplay_e25", "E25", brief={})
        self.assertNotIn("beat_gaps", zh["report"])
        self.assertFalse([c for c in zh["report"]["craft_feedback"] if ":DEAD_GAP:" in c])

    def test_english_opening_conflict_window_is_15_s(self):
        shots = self._shots({4: "ATTACK"})  # the conflict at ~12 s
        late = lambda lang: [x for x in spc.opening_check(shots, [], language=lang)["warnings"]  # noqa: E731
                             if x.startswith("OPENING_CONFLICT_LATE")]
        self.assertFalse(late("en"))


class ReactionShareTest(unittest.TestCase):
    def test_english_target_and_listener_two_shots(self):
        with tempfile.TemporaryDirectory() as tmp:
            contract = _compile(_sample(tmp, card=False, stress=""))["contract"]
        self.assertEqual(dp.reaction_share_range(contract), dp.REACTION_SHARE_RANGE_EN)
        directed, report = dp.direct(contract, force=True, aspect="9:16")
        info = report["metrics"]["research_craft"]["info_beats"]
        self.assertEqual(info["share_target"], list(dp.REACTION_SHARE_RANGE_EN))
        # every authored in-frame reaction plays on a face during the line: the English listener two-shot, or the
        # grammar's own TWO decision -- since DIRECTOR_TWO_SHOT_OTS_CLEANUP (Red Chief E01 2026-12-15) a TWO decision
        # is a real two-shot, no longer an over-the-shoulder back the English pass had to redo
        by_id = {s["shot_id"]: s for s in directed["shots"]}
        reactors = [sid for sid, b in info["beats"].items() if b["mode"] == "IN_FRAME" and b["reactor"]]
        self.assertTrue(reactors)
        for sid in reactors:
            self.assertEqual(dp.render_kind(by_id[sid]), "TWO", sid)
        zh = copy.deepcopy(contract)
        zh["dialogue_language"] = "zh"
        _, zh_report = dp.direct(zh, force=True, aspect="9:16")
        zh_info = zh_report["metrics"]["research_craft"]["info_beats"]
        self.assertEqual(zh_info["share_target"], list(dp.REACTION_SHARE_RANGE))
        self.assertGreater(info["share"], zh_info["share"])

    def test_reaction_cut_after_any_line_on_english_only(self):
        def shot(i, speaker, listener, lead=""):
            action = {"lead_in_reaction_en": lead} if lead else {}
            return {"shot_id": f"S-{i}", "scene_id": "S", "dialogue": f"{speaker}: hi",
                    "prompt_spec": {"dialogue": f"{speaker}: hi", "beat_role": "LINE", "action": action,
                                    "role_semantic_disambiguation": {"dialogue_speaker_id": speaker,
                                                                     "dialogue_listener_id": listener}}}
        shots = [shot(1, "A", "B"), shot(2, "B", "A", lead="B's jaw tightens")]
        self.assertEqual(dp.reaction_cut_targets(shots), {})
        self.assertEqual(dp.reaction_cut_targets(shots, any_line=True), {1: ("S-1", "B")})


class GuidanceTest(unittest.TestCase):
    def test_opus_addendum(self):
        for needle in ("result_shot=", "cost=", "英文剧手艺", "重=", "谁先知道", "SCRIPT_CRAFT_REVISE:DEAD_GAP", "58%"):
            self.assertIn(needle, w.OPUS_ADDENDUM)
        self.assertTrue(w.OPUS_ADDENDUM.rstrip().splitlines()[-1].startswith("10. 只输出文件内容"))

    def test_planner_note_only_for_english_series(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp)
            (rt / "qingshan.json").write_text('{"project": {"language": "en"}}', encoding="utf-8")
            self.assertEqual(ap.series_language(rt), "en")
            (rt / "qingshan.json").write_text('{"project": {"language": "zh"}}', encoding="utf-8")
            self.assertEqual(ap.series_language(rt), "zh")
        self.assertIn("58%", ap.EN_MARKET_NOTE)


if __name__ == "__main__":
    unittest.main()
