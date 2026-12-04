"""WP5 music (Bilibili benchmark 2026-11-23, ``~/nalu_lab/bili_work/CHANGE_SPEC.md``).

B (BILI_V1): the bed plays at 0.24 instead of 0.14 with the same -10 dB duck (pauses +4.7 dB), full level only 0.4 s
away from a line; the final-cut pad follows.  C (``bgm_mood_cues``): 2-3 mood cues from a series palette, one cue per
run of same-mood scenes, at most 3, a hard stop on a marked beat, each mood paid once per series (series cache).
LEGACY series are unchanged.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for _p in (str(NALU_TOOLS), str(ROOT / "tools"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bgm_cue_shaping as sh  # noqa: E402
import nalu_bgm_default as bgm_default  # noqa: E402

sbgm = importlib.import_module("nalu_selective_bgm")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def contract(moods, *, seconds=4.0, shots_per_scene=4, profile="BILI_V1", mood_switch=True, extra_cards=None,
             roles=None):
    """Scenes S01..Sn with ``shots_per_scene`` shots of ``seconds``; ``moods`` = one mood (or None) per scene."""
    shots, plan = [], []
    for n, mood in enumerate(moods, 1):
        sid = f"E05-S{n:02d}"
        for i in range(1, shots_per_scene + 1):
            shot = {"shot_id": f"{sid}-{i:02d}", "scene_id": sid, "target_seconds": seconds}
            role = (roles or {}).get(shot["shot_id"])
            if role:
                shot["prompt_spec"] = {"beat_role": role}
            shots.append(shot)
        card = {"scene_id": sid, **({"mood": mood} if mood else {}), **((extra_cards or {}).get(sid) or {})}
        plan.append(card)
    payload = {"episode": "E05", "shots": shots, "audio_contract": {"bgm": "NO_BGM"}, "pacing": {"scene_plan": plan}}
    if profile:
        payload["craft_profile"] = profile
    if mood_switch:
        payload["bgm_mood_cues"] = True
    return payload


class PaletteTests(unittest.TestCase):
    MOODS = {"tender", "comic_bounce", "heartbreak", "tension", "triumph", "mystery",
             "oppressive", "grief_anger", "relief", "scheming", "romance_tension"}
    FAMILIES = {"ancient_cn", "modern_urban", "suspense_dark", "fantasy_xianxia", "western_en"}

    def test_families_x_moods_with_distinct_instrumental_briefs(self) -> None:
        palette = bgm_default.load_palette()
        self.assertEqual(palette["palette_id"], "BGM_MOOD_PALETTE_V2")
        self.assertEqual(set(palette["moods"]), self.MOODS)
        self.assertEqual(set(palette["families"]), self.FAMILIES)
        briefs = []
        for family, row in palette["families"].items():
            self.assertEqual(set(row["moods"]), self.MOODS, family)
            for mood, variants in row["moods"].items():
                self.assertTrue(2 <= len(variants) <= 3, (family, mood))
                briefs += variants
        self.assertEqual(len(set(briefs)), len(briefs))
        for brief in briefs:
            self.assertIn("no vocals", brief)
            self.assertIn("no lyrics", brief)
        self.assertEqual(palette["max_cues_per_episode"], 3)

    def test_ancient_cn_has_no_synth_or_brass_and_uses_chinese_instruments(self) -> None:
        palette = bgm_default.load_palette()
        chinese = ("guzheng", "guqin", "erhu", "dizi", "xiao", "pipa", "bianzhong", "bell", "ruan", "yangqin",
                   "liuqin", "clapper", "gong", "muyu")
        for mood, variants in palette["families"]["ancient_cn"]["moods"].items():
            for brief in variants:
                lead = brief.split(": ", 1)[1].split(";")[0]
                for banned in ("synth", "brass", "piano", "electronic", "french horn", "pizzicato"):
                    self.assertNotIn(banned, lead.lower(), (mood, brief))
                self.assertTrue(any(word in lead for word in chinese), (mood, brief))
                self.assertIn("no synth, no brass", brief)

    def test_western_en_keeps_the_v1_briefs_as_variant_one(self) -> None:
        v1 = json.loads((bgm_default.MOOD_PALETTE_PATH.parent / "BGM_MOOD_PALETTE_V1.json").read_text())
        v2 = bgm_default.load_palette()
        for mood, row in v1["moods"].items():
            self.assertEqual(v2["families"]["western_en"]["moods"][mood][0], row["brief"])

    def test_aliases_are_unique(self) -> None:
        palette = bgm_default.load_palette()
        seen: dict[str, str] = {}
        for mood, row in palette["moods"].items():
            for alias in row["aliases"]:
                key = bgm_default._norm(alias)
                self.assertNotIn(key, seen, (alias, mood, seen.get(key)))
                seen[key] = mood

    def test_aliases_resolve(self) -> None:
        palette = bgm_default.load_palette()
        for value, key in (("TENDER", "tender"), ("comic-bounce", "comic_bounce"), ("悬疑", "mystery"),
                           ("爽", "triumph"), ("紧张", "tension"), ("心碎", "heartbreak"), ("", None)):
            self.assertEqual(bgm_default._mood_key(value, palette), key, value)


class MoodMappingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.palette = bgm_default.load_palette()

    def test_writer_labels_map_to_the_nearest_mood(self) -> None:
        for label, mood in (("tense", "tension"), ("tender_tension", "romance_tension"),
                            ("quiet_suspense", "oppressive"), ("压抑暗涌", "oppressive"), ("悲愤", "grief_anger"),
                            ("悲愤交加", "grief_anger"), ("释然", "relief"), ("宫斗暗流", "scheming"),
                            ("算计", "scheming"), ("暧昧拉扯", "romance_tension"), ("温柔又紧张", "romance_tension"),
                            ("suspenseful", "tension"), ("sad_triumph", "triumph"), ("quiet tension", "oppressive"),
                            ("slow-burn", "oppressive"), ("对峙后的释然", "relief"), ("bittersweet", "heartbreak"),
                            ("court intrigue", "scheming"), ("romantic", "tender"), ("Comedy", "comic_bounce")):
            self.assertEqual(bgm_default.map_mood(label, self.palette)[0], mood, label)

    def test_unknown_label_falls_back_never_none(self) -> None:
        mood, how = bgm_default.map_mood("zzz_qqq", self.palette)
        self.assertEqual((mood, how), (self.palette["fallback_mood"], "FALLBACK"))
        self.assertIn(mood, self.palette["moods"])

    def test_unlisted_labels_no_longer_inherit_the_previous_mood(self) -> None:
        c = contract(["tense", "tender_tension", "quiet_suspense"], shots_per_scene=6)
        bgm = bgm_default.resolve(c)["declaration"]
        self.assertEqual([row["mood"] for row in bgm["mood_map"]], ["tension", "romance_tension", "oppressive"])
        self.assertEqual([cue["mood"] for cue in bgm["cues"]], ["tension", "romance_tension", "oppressive"])

    def test_unlabelled_scene_reads_its_card_before_inheriting(self) -> None:
        c = contract(["tension", None, None], shots_per_scene=6,
                     extra_cards={"E05-S02": {"type": "争吵→喜剧落空"}})
        rows = bgm_default.resolve(c)["declaration"]["mood_map"]
        self.assertEqual((rows[1]["mood"], rows[1]["how"]), ("comic_bounce", "CARD_KEYWORDS"))
        self.assertEqual((rows[2]["mood"], rows[2]["how"]), ("comic_bounce", "INHERITED_UNLABELLED"))


E22_CONTRACT = Path("/Users/stone/Desktop/NALU短剧工作文件/评审与测试/0899_E22_整场生成/E22_GENERATION_CONTRACT_v1.json")


class StyleFamilyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # no runtime qingshan.json / brief leaks in from the machine
        self.rt = mock.patch.object(bgm_default._cp, "runtime_sources", return_value=(None, None))
        self.rt.start()

    def tearDown(self) -> None:
        self.rt.stop()
        self.tmp.cleanup()

    def test_0899_e22_contract_resolves_ancient_cn(self) -> None:
        if not E22_CONTRACT.is_file():
            self.skipTest("0899 E22 contract not on this machine")
        c = json.loads(E22_CONTRACT.read_text(encoding="utf-8"))
        self.assertEqual(bgm_default.detect_family(c)[0], "ancient_cn")
        c["bgm_mood_cues"] = True
        bgm = bgm_default.resolve(c)["declaration"]
        self.assertEqual(bgm["style_family"], "ancient_cn")
        self.assertEqual([row["mood"] for row in bgm["mood_map"]], ["tension", "romance_tension", "oppressive"])
        for cue in bgm["cues"]:
            self.assertIn("traditional Chinese", cue["brief"])
            self.assertNotIn("synth bass", cue["brief"])

    def test_detection_signals(self) -> None:
        cases = (({"visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD"}}, "ancient_cn"),
                 ({"shots": [{"prompt": "Look: EAST-ASIAN PERIOD VISUAL LOCK: Northern Song"}]}, "ancient_cn"),
                 ({"visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD", "profile_id": "LINGYAO-XIANXIA"}},
                  "fantasy_xianxia"),
                 ({"series_card": {"premise": "一个修仙宗门的废柴逆袭"}}, "fantasy_xianxia"),
                 ({"series_card": {"premise": "连环凶杀案的刑侦悬疑"}, "dialogue_language": "zh"}, "suspense_dark"),
                 ({"dialogue_language": "en"}, "western_en"),
                 ({"dialogue_language": "zh"}, "modern_urban"),
                 ({"visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD", "forbidden_influences": ["仙侠"]}},
                  "ancient_cn"))
        for c, family in cases:
            self.assertEqual(bgm_default.detect_family(c)[0], family, c)

    def test_override_wins_and_qingshan_json_key(self) -> None:
        c = {"episode": "E03", "visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD"}}
        self.rt.stop()
        with mock.patch.object(bgm_default._cp, "runtime_sources",
                               return_value=(None, {"project": {"bgm_style_family": "modern"}})):
            got = bgm_default.resolve_style_family(c, series_dir=self.root)
        self.rt.start()
        self.assertEqual((got["family"], got["source"]), ("modern_urban", "OVERRIDE_QINGSHAN_JSON"))
        got = bgm_default.resolve_style_family({**c, "bgm_style_family": "仙侠"})
        self.assertEqual((got["family"], got["source"]), ("fantasy_xianxia", "OVERRIDE_CONTRACT"))

    def test_series_lock_keeps_every_episode_on_one_family(self) -> None:
        first = {"episode": "E01", "visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD"}}
        got = bgm_default.resolve_style_family(first, series_dir=self.root)
        self.assertEqual((got["family"], got["source"]), ("ancient_cn", "DETECTED"))
        lock = json.loads((self.root / bgm_default.STYLE_FAMILY_LOCK).read_text())
        self.assertEqual((lock["family"], lock["decided_on_episode"]), ("ancient_cn", "E01"))
        # a later episode whose contract lost the period signal still gets the series family
        later = {"episode": "E02", "dialogue_language": "zh"}
        got = bgm_default.resolve_style_family(later, series_dir=self.root)
        self.assertEqual((got["family"], got["source"]), ("ancient_cn", "SERIES_LOCK"))

    def test_derived_contract_carries_the_locked_family(self) -> None:
        sealed = self.root / "E04_GENERATION_CONTRACT_v1.json"
        sealed.write_text(json.dumps({**contract(["tension", "tender"]), "episode": "E04",
                                      "visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD"}}), encoding="utf-8")
        info = bgm_default.write_effective_contract(sealed, self.root / "out.json", series_dir=self.root / "bgm")
        derived = json.loads(Path(info["contract"]).read_text())
        self.assertEqual(derived["audio_contract"]["bgm"]["style_family"], "ancient_cn")
        self.assertTrue((self.root / "bgm" / bgm_default.STYLE_FAMILY_LOCK).is_file())

    def test_no_marked_mood_bed_uses_the_family_instrumentation(self) -> None:
        c = {**contract([None, None, None]), "visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD"}}
        bgm = bgm_default.resolve(c)["declaration"]
        self.assertEqual(bgm["style_family"], "ancient_cn")
        self.assertIn("guqin", bgm["cues"][0]["brief"])
        en = {**contract([None, None, None]), "dialogue_language": "en"}
        self.assertEqual(bgm_default.resolve(en)["declaration"]["cues"][0]["brief"],
                         bgm_default.default_cues(en)[0]["brief"])


class VariantRotationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rt = mock.patch.object(bgm_default._cp, "runtime_sources", return_value=(None, None))
        self.rt.start()

    def tearDown(self) -> None:
        self.rt.stop()

    def briefs(self, episode: str) -> list[str]:
        c = {**contract(["tension", "tension", "tender", "tender"]), "episode": episode,
             "visual_culture_contract": {"era_lock": "EAST_ASIAN_PERIOD"}}
        return [cue["brief"] for cue in bgm_default.resolve(c)["declaration"]["cues"]]

    def test_rotation_is_deterministic_by_episode_number(self) -> None:
        palette = bgm_default.load_palette()
        n = len(palette["families"]["ancient_cn"]["moods"]["tension"])
        self.assertEqual(n, 3)
        e1, e2, e3, e4 = (self.briefs(f"E{i:02d}") for i in (1, 2, 3, 4))
        self.assertEqual(e1, self.briefs("E01"))
        self.assertNotEqual(e1[0], e2[0])
        self.assertNotEqual(e2[0], e3[0])
        self.assertEqual(e1, e4)                                   # (4 - 1) % 3 == 0
        self.assertEqual(e1[0], bgm_default.apply_family_rules(palette["families"]["ancient_cn"]["moods"]["tension"][0],
                                                              palette, "ancient_cn"))
        self.assertEqual(bgm_default.mood_brief(palette, "ancient_cn", "tension", 23)[1], 1)

    def test_cache_keys_are_per_variant(self) -> None:
        keys = {sbgm.sha256_text(b)[:16] for ep in ("E01", "E02", "E03") for b in self.briefs(ep)}
        self.assertEqual(len(keys), 6)                             # 2 moods x 3 variants, each paid once
        again = {sbgm.sha256_text(b)[:16] for ep in ("E04", "E05", "E06") for b in self.briefs(ep)}
        self.assertEqual(keys, again)                              # later episodes reuse the cached variants


class MoodGroupingTests(unittest.TestCase):
    def test_consecutive_same_mood_scenes_are_one_cue_and_moods_are_inherited(self) -> None:
        c = contract(["tension", None, "tension", "tender", "tender"])
        decision = bgm_default.resolve(c)
        self.assertEqual(decision["source"], "LINE_DEFAULT")
        bgm = decision["declaration"]
        self.assertTrue(bgm["mood_cues"] and bgm["series_cache"])
        self.assertEqual([cue["mood"] for cue in bgm["cues"]], ["tension", "tender"])
        # 80 s total, coverage limit 64 s: the opening shots of the first cue are trimmed (the hook stays dry)
        covered = sum(4.0 for cue in bgm["cues"] for _ in cue["shots"])
        self.assertLessEqual(covered, 80 * bgm_default.MAX_DEFAULT_COVERAGE_RATIO)
        self.assertEqual(bgm["cues"][1]["shots"][0], "E05-S04-01")       # the mood change sits on a scene cut
        self.assertEqual(bgm["cues"][1]["shots"][-1], "E05-S05-04")      # runs to the end
        self.assertEqual(bgm["cues"][0]["narrative_function"], "MOOD_TENSION")

    def test_cap_three_cues_and_three_sources(self) -> None:
        c = contract(["tension", "tender", "mystery", "triumph", "heartbreak", "tender"], shots_per_scene=4)
        cues = bgm_default.resolve(c)["declaration"]["cues"]
        self.assertLessEqual(len(cues), 3)
        self.assertLessEqual(len({cue["brief"] for cue in cues}), 3)
        for cue in cues:
            self.assertGreaterEqual(len(cue["shots"]) * 4.0, bgm_default.MIN_MOOD_CUE_SECONDS)

    def test_short_mood_run_joins_its_longer_neighbour(self) -> None:
        c = contract(["tension", "tension", "comic_bounce", "tender", "tender"], shots_per_scene=3, seconds=4.0)
        # comic_bounce is a single 12 s scene: long enough to stand; a 2-shot (8 s) run is not
        c["shots"] = [s for s in c["shots"] if s["shot_id"] != "E05-S03-03"]
        moods = [cue["mood"] for cue in bgm_default.resolve(c)["declaration"]["cues"]]
        self.assertNotIn("comic_bounce", moods)
        self.assertLessEqual(len(moods), 3)

    def test_no_marked_mood_keeps_the_line_default(self) -> None:
        c = contract([None, None, None])
        self.assertEqual(bgm_default.resolve(c)["policy"], bgm_default.DEFAULT_POLICY_ID)

    def test_legacy_and_switch_off_are_byte_identical_to_before(self) -> None:
        base = contract(["tension", "tender", "tender"], profile=None, mood_switch=False)
        reference = bgm_default.resolve(copy.deepcopy(base))
        for variant in (contract(["tension", "tender", "tender"], profile=None, mood_switch=True),   # LEGACY + flag
                        contract(["tension", "tender", "tender"], profile="BILI_V1", mood_switch=False),
                        contract(["tension", "tender", "tender"], profile="LEGACY", mood_switch=True)):
            got = bgm_default.resolve(variant)
            self.assertEqual(json.dumps(got, sort_keys=True), json.dumps(reference, sort_keys=True))
        self.assertEqual(reference["policy"], bgm_default.DEFAULT_POLICY_ID)

    def test_authored_selective_cues_win_over_moods(self) -> None:
        c = contract(["tension", "tender"])
        c["audio_contract"]["bgm"] = {"mode": "SELECTIVE", "cues": [
            {"cue_id": "X", "shots": ["E05-S01-01"], "narrative_function": "DREAD", "brief": "strings"}]}
        self.assertEqual(bgm_default.resolve(c)["source"], "AUTHORED")

    def test_music_passage_is_never_trimmed(self) -> None:
        roles = {"E05-S01-01": "MUSIC_PASSAGE"}
        c = contract(["tender", "tender", "tension"], roles=roles)
        first = bgm_default.resolve(c)["declaration"]["cues"][0]
        self.assertEqual(first["shots"][0], "E05-S01-01")


class HardStopTests(unittest.TestCase):
    def test_scene_card_music_stop_splits_on_the_punchline(self) -> None:
        roles = {"E05-S02-03": "PUNCHLINE"}
        c = contract(["comic_bounce", "comic_bounce", "comic_bounce", "tender"],
                     extra_cards={"E05-S02": {"music_stop": True}}, roles=roles)
        bgm = bgm_default.resolve(c)["declaration"]
        self.assertEqual(bgm["hard_stop_shots"], ["E05-S02-03"])
        all_shots = [s for cue in bgm["cues"] for s in cue["shots"]]
        self.assertNotIn("E05-S02-03", all_shots)      # the punchline and the rest of its scene stay dry
        self.assertNotIn("E05-S02-04", all_shots)
        self.assertLessEqual(len(bgm["cues"]), 3)

    def test_shaper_ends_on_the_stop_with_a_short_fade_and_never_merges_across(self) -> None:
        tl = [{"shot_id": f"S{i}", "t0": 4.0 * i, "t1": 4.0 * (i + 1), "scene_id": f"SC{i // 4}",
               "shot": {"shot_id": f"S{i}", "scene_id": f"SC{i // 4}"}} for i in range(12)]
        cues = [{"cue_id": "A", "source_key": "K", "t0": 0.0, "t1": 22.0},
                {"cue_id": "B", "source_key": "K", "t0": 32.0, "t1": 48.0}]
        out = sh.shape(cues, tl, 48.0, {"K": 120.0}, stops=[22.0])
        a = next(c for c in out["cues"] if c["cue_id"] == "A")
        self.assertEqual((a["t1"], a["end_type"], a["fade_out_s"]), (22.0, "HIT_STOP", sh.HARD_STOP_FADE_SECONDS))
        self.assertTrue(a["hard_stop"])
        self.assertEqual(out["merged"], [])
        # without the stop the same source closer than the flicker gap merges (unchanged LEGACY behaviour)
        legacy = sh.shape([dict(c, t0=c["t0"], t1=c["t1"]) for c in
                           ({"cue_id": "A", "source_key": "K", "t0": 0.0, "t1": 22.0},
                            {"cue_id": "B", "source_key": "K", "t0": 26.0, "t1": 48.0})], tl, 48.0, {"K": 120.0})
        self.assertEqual(legacy["merged"], [["A", "B"]])
        self.assertNotIn("stops", legacy["boundaries"])

    def test_no_stops_is_identical_to_before(self) -> None:
        tl = [{"shot_id": f"S{i}", "t0": 4.0 * i, "t1": 4.0 * (i + 1), "scene_id": f"SC{i // 3}",
               "shot": {"shot_id": f"S{i}", "scene_id": f"SC{i // 3}"}} for i in range(9)]
        cues = [{"cue_id": "A", "source_key": "K", "t0": 4.0, "t1": 23.0}]
        self.assertEqual(sh.shape(cues, tl, 36.0, {"K": 60.0}), sh.shape(cues, tl, 36.0, {"K": 60.0}, stops=[]))


class BedLevelTests(unittest.TestCase):
    def test_bed_volume(self) -> None:
        self.assertEqual(sh.bed_volume(None, bili_v1=False), 0.14)
        self.assertEqual(sh.bed_volume(None, bili_v1=True), 0.24)
        self.assertEqual(sh.bed_volume(0.14, bili_v1=True), 0.24)     # the documented boilerplate value
        self.assertEqual(sh.bed_volume(0.10, bili_v1=True), 0.10)     # a deliberate authored level stays
        self.assertEqual(sh.bed_volume(0.20, bili_v1=False), 0.20)
        self.assertAlmostEqual(20 * __import__("math").log10(0.24 / 0.14), 4.68, places=2)

    def test_bili_v1_duck_holds_the_old_under_line_level(self) -> None:
        import math
        self.assertEqual(sh.duck_db(bili_v1=False), sh.DUCK_DB)
        self.assertEqual(sh.duck_db(bili_v1=True), -14.0)
        self.assertTrue(-14.0 <= sh.BILI_V1_DUCK_DB <= -10.0)                 # owner 2026-11-19 range
        legacy_under = 20 * math.log10(sh.LEGACY_BED_VOLUME) + sh.DUCK_DB
        bili_under = 20 * math.log10(sh.BILI_V1_BED_VOLUME) + sh.BILI_V1_DUCK_DB
        self.assertLess(abs(bili_under - legacy_under), 1.0)
        from tools.bgm_authenticity_gate import DUCK_RANGE_DB as gate_range
        self.assertTrue(gate_range[0] <= sh.BILI_V1_DUCK_DB <= gate_range[1])
        self.assertTrue(gate_range[0] <= sh.DUCK_DB <= gate_range[1])

    def test_rendered_levels_pauses_up_lines_held(self) -> None:
        """ffmpeg renders the real duck expression on a tone: pauses +4.7 dB, under lines ~0 dB vs LEGACY."""
        import subprocess
        try:
            import numpy as np
        except ModuleNotFoundError:
            self.skipTest("numpy unavailable")
        try:
            ffmpeg = sbgm._media.require_ffmpeg()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"ffmpeg unavailable: {exc}")

        def render(volume: float, duck: float, guard: float) -> list[float]:
            cue = {"timeline_start": 0.0, "dialogue_duck_db": duck,
                   "dialogue_windows": [{"start": 3.0, "end": 6.0}, {"start": 8.0, "end": 11.0}]}
            if guard:
                cue["duck_guard_s"] = guard
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "o.f32"
                subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=14:sample_rate=48000",
                                "-af", f"volume='{sbgm.duck_expr(cue)}':eval=frame,volume={volume}",
                                "-f", "f32le", "-ac", "1", str(out)], check=True)
                x = np.fromfile(out, dtype=np.float32)

            def level(a: float, b: float) -> float:
                seg = x[int(a * 48000):int(b * 48000)]
                return float(20 * np.log10(np.sqrt(np.mean(seg ** 2))))
            return [level(0.5, 2.4), level(3.5, 5.5), level(11.5, 13.5)]   # pause, line, pause

        legacy = render(sh.LEGACY_BED_VOLUME, sh.duck_db(bili_v1=False), 0.0)
        bili = render(sh.bed_volume(None, bili_v1=True), sh.duck_db(bili_v1=True), sh.BILI_V1_DUCK_GUARD_S)
        self.assertAlmostEqual(bili[0] - legacy[0], 4.7, delta=0.2)
        self.assertAlmostEqual(bili[2] - legacy[2], 4.7, delta=0.2)
        self.assertLess(abs(bili[1] - legacy[1]), 1.0)

    def test_duck_guard_widens_the_full_duck(self) -> None:
        cue = {"timeline_start": 0.0, "dialogue_duck_db": sh.DUCK_DB, "dialogue_windows": [{"start": 4.0, "end": 6.0}]}
        plain, guarded = sbgm.duck_expr(cue), sbgm.duck_expr({**cue, "duck_guard_s": sh.BILI_V1_DUCK_GUARD_S})
        self.assertIn("(t-(3.750))", plain)
        self.assertIn("(t-(3.600))", guarded)     # full level only 0.4 s before the line
        self.assertIn("((6.400)-t)", guarded)


class SourcePlanAndCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tx_base = self.root / "tasks" / "giggle_bgm_transactions" / "SERIES-A"
        self.cache = self.root / "runtime" / "sources" / "SERIES-A" / "bgm"
        self.env = mock.patch.dict(os.environ, {sbgm.SERIES_CACHE_ENV: str(self.cache)})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def derived(self, episode: str, payload: dict) -> Path:
        sealed = self.root / episode / f"{episode}_GENERATION_CONTRACT_v1.json"
        sealed.parent.mkdir(parents=True, exist_ok=True)
        sealed.write_text(json.dumps({**payload, "episode": episode}, ensure_ascii=False), encoding="utf-8")
        return Path(bgm_default.write_effective_contract(sealed, self.root / episode / "bgm/DEFAULT.json")["contract"])

    def paths(self, episode: str, contract_path: Path):
        return sbgm.Paths(episode, contract=contract_path, work=self.root / episode / "work",
                          assembly=self.root / episode / "assembly",
                          grouping=self.root / episode / "grouping.json",
                          project=self.root / episode / "assembly" / "project.json",
                          transactions=(self.tx_base / episode).resolve())

    def complete(self, p, generation: dict, task: str) -> Path:
        candidate = p.work / generation["source_key"] / "bgm_candidate_1.mp3"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_bytes(f"audio-{generation['source_key']}".encode())
        tx_path = p.tx / f"{generation['source_key']}.json"
        tx_path.parent.mkdir(parents=True, exist_ok=True)
        tx_path.write_text(json.dumps({
            "schema": "qingshan.storyclaw_audio_transaction.v1", "state": "TERMINAL_COMPLETED", "task_id": task,
            "request": {"prompt_sha256": generation["prompt_sha256"], "instrumental": True},
            "paid_authority": {"config_lock": "1", "authorization_ref": "order-9", "order_seq": "9",
                               "orders_sha256": "b" * 64},
            "result": {"status": "completed", "files": [{"path": str(candidate), "sha256": sha(candidate)}]}}),
            encoding="utf-8")
        return tx_path

    def plan(self, p, episode: str) -> dict:
        plan = sbgm._source_plan_payload(p, episode)
        sbgm.write_json(p.source_plan, plan)
        return plan

    def test_first_episode_pays_per_mood_second_episode_reuses_the_cache(self) -> None:
        moods = ["tension", "tension", "tender", "tender", "mystery", "mystery"]
        p1 = self.paths("E05", self.derived("E05", contract(moods)))
        plan1 = self.plan(p1, "E05")
        self.assertEqual(plan1["craft_profile"], "BILI_V1")
        self.assertTrue(plan1["series_cache"] and plan1["mood_cues"])
        self.assertEqual(len(plan1["generations"]), 3)
        self.assertEqual(plan1["planned_credits"], 24)                 # +24 on first use (3 moods x 8)
        self.assertEqual({c["volume"] for c in plan1["cues"]}, {0.24})
        pending, completed, blocked = sbgm._pending_generations(p1, plan1)
        self.assertEqual((len(pending), completed, blocked), (3, [], []))
        for i, gen in enumerate(plan1["generations"]):
            tx = self.complete(p1, gen, f"task-{i}")
            self.assertTrue(sbgm._completed_transaction(tx, gen)[0])
            sbgm.store_in_series_cache(p1, gen, tx)
        # a later episode on the same variant ((8 - 1) % 3 == (5 - 1) % 3), same three moods, different scenes:
        # zero new paid sources, nothing in its ledger store
        p2 = self.paths("E08", self.derived("E08", contract(["mystery", "mystery", "tender", "tender", "tension", "tension"])))
        plan2 = self.plan(p2, "E08")
        pending, completed, blocked = sbgm._pending_generations(p2, plan2)
        self.assertEqual((pending, blocked), ([], []))
        self.assertEqual(len(completed), 3)
        self.assertFalse(p2.tx.exists() and any(p2.tx.glob("*.json")))
        self.assertTrue(sbgm._series_cache_only(p2))
        for gen in plan2["generations"]:
            record = sbgm.transaction_path(p2, gen, plan2)
            self.assertTrue(str(record).startswith(str(self.cache)))
        # a cached file that no longer matches its sha is not reused (a fresh, paid source instead)
        gen = plan2["generations"][0]
        record = sbgm.transaction_path(p2, gen, plan2)
        cached_file = Path(json.loads(record.read_text())["result"]["files"][0]["path"])
        cached_file.write_bytes(b"tampered")
        pending, _, _ = sbgm._pending_generations(p2, plan2)
        self.assertEqual([g["source_key"] for g in pending], [gen["source_key"]])

    def test_s7_plan_carries_the_profile_the_guard_and_the_hard_stop(self) -> None:
        roles = {"E05-S03-03": "PUNCHLINE"}
        payload = contract(["comic_bounce"] * 3 + ["tender"] * 3, roles=roles,
                           extra_cards={"E05-S03": {"music_stop": True}})
        derived = self.derived("E05", payload)
        p = self.paths("E05", derived)
        plan = self.plan(p, "E05")
        self.assertEqual(plan["hard_stop_shots"], ["E05-S03-03"])
        shots = [s["shot_id"] for s in payload["shots"]]
        p.grouping.parent.mkdir(parents=True, exist_ok=True)
        p.grouping.write_text(json.dumps({"units": [{"unit_id": f"U{i}", "editorial_shot_ids": [sid]}
                                                    for i, sid in enumerate(shots)]}), encoding="utf-8")
        p.assembly.mkdir(parents=True, exist_ok=True)
        p.release_timeline.write_text(json.dumps({"content_runtime_seconds": 96.0, "segments": [
            {"unit_id": f"U{i}", "output_start": 4.0 * i, "output_end": 4.0 * (i + 1)} for i in range(len(shots))]}),
            encoding="utf-8")
        p.unit_asr.write_text(json.dumps({"U20": [{"start": 1.0, "end": 2.5}]}), encoding="utf-8")
        with mock.patch.object(sbgm, "longest_source_seconds", return_value=120.0):
            code = sbgm.cmd_plan(__import__("argparse").Namespace(
                episode="E05", contract=derived, assembly=p.assembly, grouping=p.grouping, project=p.project,
                work=p.work, bgm_transactions_dir=p.tx))
        out = json.loads(p.plan.read_text(encoding="utf-8"))
        self.assertEqual(code, 0, out.get("failures"))
        self.assertEqual(out["craft_profile"], "BILI_V1")
        stop_t = 4.0 * shots.index("E05-S03-03")
        stopped = [c for c in out["cues"] if c.get("hard_stop")]
        self.assertEqual(len(stopped), 1)
        self.assertAlmostEqual(stopped[0]["timeline_start"] + stopped[0]["duration"], stop_t, places=3)
        self.assertEqual(stopped[0]["fade_out_s"], sh.HARD_STOP_FADE_SECONDS)
        for cue in out["cues"]:
            self.assertEqual(cue["volume"], 0.24)
            self.assertEqual(cue["dialogue_duck_db"], -14.0)
            self.assertEqual(cue["duck_guard_s"], sh.BILI_V1_DUCK_GUARD_S)
            self.assertFalse(cue["timeline_start"] < stop_t < cue["timeline_start"] + cue["duration"] - 1e-6)

    def test_legacy_source_plan_has_no_new_keys_and_keeps_volume(self) -> None:
        payload = contract(["tension", "tender"], profile=None, mood_switch=False)
        p = self.paths("E07", self.derived("E07", payload))
        plan = self.plan(p, "E07")
        for key in ("craft_profile", "mood_cues", "series_cache", "hard_stop_shots"):
            self.assertNotIn(key, plan)
        self.assertEqual(plan["cues"][0]["volume"], 0.14)
        # no series cache without the opt-in, even when a cache record would exist
        gen = plan["generations"][0]
        self.assertEqual(sbgm.transaction_path(p, gen, plan), p.tx / f"{gen['source_key']}.json")

    def test_bili_v1_without_mood_cues_raises_only_the_bed(self) -> None:
        payload = contract(["tension", "tender"], profile="BILI_V1", mood_switch=False)
        p = self.paths("E08", self.derived("E08", payload))
        plan = self.plan(p, "E08")
        self.assertEqual(plan["craft_profile"], "BILI_V1")
        self.assertNotIn("series_cache", plan)
        self.assertEqual(plan["cues"][0]["volume"], 0.24)
        self.assertEqual(plan["cues"][0]["cue_id"], bgm_default.DEFAULT_CUE_ID)

    def test_pipeline_credit_reconciliation_accepts_an_all_cached_episode(self) -> None:
        pipeline = importlib.import_module("nalu_pipeline")
        moods = ["tension", "tension", "tender", "tender"]
        p1 = self.paths("E05", self.derived("E05", contract(moods)))
        plan1 = self.plan(p1, "E05")
        for i, gen in enumerate(plan1["generations"]):
            sbgm.store_in_series_cache(p1, gen, self.complete(p1, gen, f"task-{i}"))
        p2 = self.paths("E08", self.derived("E08", contract(moods)))
        self.plan(p2, "E08")
        with mock.patch.object(pipeline, "selective_bgm_transaction_dir", return_value=p2.tx), \
                mock.patch.object(pipeline, "bgm_work_dir", return_value=p2.work):
            self.assertTrue(pipeline.bgm_credit_reconciled(mock.Mock(episode="E08")))
            (p2.work / "E08_BGM_SOURCE_PLAN.json").unlink()
            self.assertFalse(pipeline.bgm_credit_reconciled(mock.Mock(episode="E08")))


if __name__ == "__main__":
    unittest.main()
