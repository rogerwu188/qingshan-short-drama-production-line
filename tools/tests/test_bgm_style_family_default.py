"""BGM style family for every line default (owner 2026-12-04, cluster-2 《焚骨宴》 E01: 「背景音乐的选择还是有点怪，是西方式
弦乐+钢琴的悬疑/阴暗音效」).

The family used to be resolved only with ``bgm_mood_cues`` on; a BILI_V1 palace drama without the switch got the
hard-coded Western strings + piano bed.  Now every line default resolves the family; ancient_cn / xianxia take their own
bed with explicit instrument rules, modern / suspense / western keep the historical bed byte for byte.
"""
from __future__ import annotations

import importlib
import json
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

import nalu_bgm_default as bgm  # noqa: E402


def contract(*, era: str | None = "EAST_ASIAN_PERIOD", grammar: bool = True, bgm_value="NO_BGM", **extra):
    shots = [{"shot_id": f"E01-S0{s}-0{i}", "scene_id": f"E01-S0{s}", "target_seconds": 5.0}
             for s in (1, 2, 3, 4) for i in (1, 2, 3, 4)]
    payload = {"episode": "E01", "craft_profile": "BILI_V1", "shots": shots, "audio_contract": {"bgm": bgm_value},
               "dialogue_language": "zh"}
    if grammar:
        payload["camera_grammar_policy"] = "CAMERA_GRAMMAR_V1"
    if era:
        payload["visual_culture_contract"] = {"era_lock": era, "story_world": "架空古代，靖安侯府内宅"}
    payload.update(extra)
    return payload


class _NoRuntime(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.rt = mock.patch.object(bgm._cp, "runtime_sources", return_value=(None, None))
        self.rt.start()

    def tearDown(self) -> None:
        self.rt.stop()
        self.tmp.cleanup()


class DefaultBedTests(_NoRuntime):
    def test_cluster2_e01_shape_gets_the_ancient_bed_not_strings_and_piano(self) -> None:
        # BILI_V1, bgm_mood_cues off, NO_BGM, CAMERA_GRAMMAR_V1, era lock EAST_ASIAN_PERIOD = the E01 that went wrong
        decision = bgm.resolve(contract(), series_dir=self.root / "bgm")
        cue = decision["declaration"]["cues"][0]
        self.assertEqual(decision["declaration"]["style_family"], "ancient_cn")
        self.assertNotEqual(cue["brief"], bgm.EPISODE_BRIEF)
        self.assertIn("guqin", cue["brief"])
        self.assertIn("no piano", cue["brief"])
        self.assertIn("no Western orchestral strings", cue["brief"])
        self.assertEqual(bgm.audit_brief(cue["brief"], "ancient_cn"), [])
        self.assertEqual((cue["fade_in_s"], cue["fade_out_s"]), (2.0, 1.5))   # the bed's shape is unchanged
        lock = json.loads((self.root / "bgm" / bgm.STYLE_FAMILY_LOCK).read_text())
        self.assertEqual(lock["family"], "ancient_cn")

    def test_last_scene_cue_uses_the_family_ending_brief(self) -> None:
        cue = bgm.resolve(contract(grammar=False))["declaration"]["cues"][0]
        self.assertIn("closing moments of an ancient Chinese", cue["brief"])
        self.assertIn("no piano", cue["brief"])

    def test_xianxia_gets_its_own_bed(self) -> None:
        c = contract(series_card={"premise": "一个修仙宗门的废柴逆袭"})
        cue = bgm.resolve(c)["declaration"]["cues"][0]
        self.assertIn("xianxia", cue["brief"])
        self.assertIn("no piano", cue["brief"])

    def test_modern_suspense_and_english_keep_the_historical_bed_byte_for_byte(self) -> None:
        for c in (contract(era=None), contract(era=None, series_card={"premise": "连环凶杀案的刑侦悬疑"}),
                  contract(era=None, dialogue_language="en"), contract(era=None, grammar=False)):
            decl = bgm.resolve(c)["declaration"]
            self.assertEqual(decl["cues"][0]["brief"], bgm.default_cues(c)[0]["brief"])
            self.assertIn(decl["cues"][0]["brief"], (bgm.EPISODE_BRIEF, bgm.DEFAULT_BRIEF))
            self.assertNotIn("style_family", decl)

    def test_mood_cue_briefs_carry_the_instrument_rules(self) -> None:
        c = contract(bgm_mood_cues=True)
        c["pacing"] = {"scene_plan": [{"scene_id": f"E01-S0{s}", "mood": m}
                                      for s, m in zip((1, 2, 3, 4), ("tension", "tension", "scheming", "scheming"))]}
        for cue in bgm.resolve(c)["declaration"]["cues"]:
            self.assertIn("no piano", cue["brief"])
            self.assertEqual(bgm.audit_brief(cue["brief"], "ancient_cn"), [], cue["brief"])

    def test_every_ancient_and_xianxia_palette_brief_passes_the_audit_with_rules(self) -> None:
        palette = bgm.load_palette()
        for family in ("ancient_cn", "fantasy_xianxia"):
            row = palette["families"][family]
            briefs = [b for variants in row["moods"].values() for b in variants] + [row["episode_bed"],
                                                                                   row["ending_cue"]]
            for brief in briefs:
                self.assertEqual(bgm.audit_brief(bgm.apply_family_rules(brief, palette, family), family), [], brief)


class DetectionTests(_NoRuntime):
    def test_brief_style_and_locations_resolve_ancient_without_an_era_lock(self) -> None:
        brief = {"style": "古装权谋（架空古代、深宅复仇、底层女主逆袭），写实电影质感",
                 "locations": [{"name": "清雅院前院", "set_pieces": ["朱红廊柱"]}]}
        self.assertEqual(bgm.detect_family(contract(era=None), brief)[0], "ancient_cn")
        for word in ("侯府", "通房", "主母", "宅斗", "权谋"):
            self.assertEqual(bgm.detect_family(contract(era=None), {"synopsis": f"…{word}…"})[0], "ancient_cn", word)

    def test_palace_suspense_is_ancient_with_suspense_as_a_mood(self) -> None:
        c = contract(era=None, series_card={"premise": "侯府深宅里的连环凶杀悬疑"})
        self.assertEqual(bgm.detect_family(c)[0], "ancient_cn")

    def test_suspense_override_folds_into_the_ancient_setting(self) -> None:
        got = bgm.resolve_style_family({**contract(), "bgm_style_family": "suspense"})
        self.assertEqual((got["family"], got["source"]), ("ancient_cn", "OVERRIDE_CONTRACT_FOLDED"))
        got = bgm.resolve_style_family({**contract(), "bgm_style_family": "modern"})
        self.assertEqual(got["family"], "modern_urban")   # an explicit non-suspense choice stays the owner's

    def test_wrong_locks_are_corrected(self) -> None:
        lock = self.root / bgm.STYLE_FAMILY_LOCK
        bgm.write_lock(lock, "suspense_dark", "GENRE_KEYWORD:悬疑", episode="E01", palette=bgm.load_palette())
        got = bgm.resolve_style_family({**contract(era=None), "episode": "E02",
                                        "series_card": {"premise": "侯府宅斗"}}, series_dir=self.root)
        self.assertEqual((got["family"], got["source"]), ("ancient_cn", "SERIES_LOCK_CORRECTED"))
        self.assertEqual(json.loads(lock.read_text())["corrected_from"], "suspense_dark")
        # a modern lock is only corrected by the era lock, never by a keyword (太子爷 / 公主抱 are modern slang)
        bgm.write_lock(lock, "modern_urban", "DIALOGUE_LANGUAGE:zh", episode="E01", palette=bgm.load_palette())
        got = bgm.resolve_style_family({**contract(era=None), "series_card": {"premise": "侯府"}}, series_dir=self.root)
        self.assertEqual(got["family"], "modern_urban")
        got = bgm.resolve_style_family(contract(), series_dir=self.root)
        self.assertEqual((got["family"], got["source"]), ("ancient_cn", "SERIES_LOCK_CORRECTED"))

    def test_runtime_series_files_are_read_only_in_a_pipeline_run(self) -> None:
        rt = self.root / "rt"
        (rt / "series").mkdir(parents=True)
        (rt / "series" / "ADAPTATION_PLAN.json").write_text(json.dumps(
            {"arc": "洗衣粗婢一步步顶到通房，再把整座侯府送进官府", "episodes": [{"beats": "现代都市"}]},
            ensure_ascii=False), encoding="utf-8")
        config = {"project": {"title": "焚骨宴"}}
        text = bgm.runtime_series_text(config, runtime_root=rt, engine_root=self.root / "none")
        self.assertIn("侯府", text)
        self.assertNotIn("现代都市", text)   # per-episode beats are not series signals
        c = contract(era=None)
        self.rt.stop()
        with mock.patch.object(bgm._cp, "runtime_sources", return_value=(None, config)), \
                mock.patch.object(bgm._cp, "default_runtime_root", return_value=rt):
            self.assertEqual(bgm.resolve_style_family(c, series_dir=self.root / "lock")["family"], "ancient_cn")
            self.assertEqual(bgm.resolve_style_family(c)["family"], "modern_urban")   # no series_dir: contract only
        self.rt.start()

    def test_a_lock_of_another_series_is_ignored(self) -> None:
        lock = self.root / bgm.STYLE_FAMILY_LOCK
        bgm.write_lock(lock, "western_en", "DIALOGUE_LANGUAGE:en", episode="E01", palette=bgm.load_palette(),
                       title="Holmes")
        self.rt.stop()
        with mock.patch.object(bgm._cp, "runtime_sources", return_value=(None, {"project": {"title": "焚骨宴"}})), \
                mock.patch.object(bgm, "runtime_series_text", return_value=""):
            got = bgm.resolve_style_family(contract(), series_dir=self.root)
        self.rt.start()
        self.assertEqual((got["family"], got["source"]), ("ancient_cn", "DETECTED"))
        self.assertEqual(json.loads(lock.read_text())["series_title"], "焚骨宴")


class AuditAndStickinessTests(_NoRuntime):
    def test_audit_flags_the_western_bed_and_respects_negations(self) -> None:
        self.assertEqual(bgm.audit_brief(bgm.EPISODE_BRIEF, "ancient_cn"),
                         ["WESTERN_LEAD:piano", "WESTERN_LEAD:sustained strings", "NO_CHINESE_INSTRUMENT"])
        self.assertEqual(bgm.audit_brief(bgm.EPISODE_BRIEF, "modern_urban"), [])
        self.assertEqual(bgm.audit_brief("guzheng and pipa; no piano, no Western orchestral strings", "ancient_cn"), [])

    def test_authored_western_brief_in_an_ancient_series_is_recorded_not_blocked(self) -> None:
        authored = {"mode": "SELECTIVE", "cues": [{"cue_id": "C1", "narrative_function": "END", "shots": ["E01-S04-04"],
                                                   "brief": "dark suspense strings and a lonely piano"}]}
        sealed = self.root / "E01_GENERATION_CONTRACT_v1.json"
        sealed.write_text(json.dumps(contract(bgm_value=authored), ensure_ascii=False), encoding="utf-8")
        info = bgm.write_effective_contract(sealed, self.root / "bgm" / "E01_DEFAULT.json")
        self.assertEqual((info["source"], info["contract"]), ("AUTHORED", str(sealed)))
        self.assertEqual(info["instrument_warnings"][0]["cue_id"], "C1")
        audit = json.loads((self.root / "bgm" / "E01_BGM_INSTRUMENT_AUDIT.json").read_text())
        self.assertEqual(audit["authority"], "ADVISORY_NOT_A_GATE")

    def test_a_derived_contract_bound_by_an_s6_source_plan_survives_an_engine_update(self) -> None:
        sealed = self.root / "E01_GENERATION_CONTRACT_v1.json"
        sealed.write_text(json.dumps(contract(), ensure_ascii=False), encoding="utf-8")
        out = self.root / "bgm" / "E01_GENERATION_CONTRACT_BGM_DEFAULT.json"
        # what an older engine derived and S6 generated sources for
        old = contract()
        old["audio_contract"]["bgm"] = {"mode": "SELECTIVE_NARRATIVE_CUES", "authored_declaration": "NO_BGM",
                                        "cues": [{"cue_id": "DEFAULT_EPISODE_ENDING", "brief": bgm.EPISODE_BRIEF,
                                                  "shots": ["E01-S04-04"], "narrative_function": "X"}]}
        out.parent.mkdir(parents=True)
        out.write_text(json.dumps(old, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        before = out.read_bytes()
        (out.parent / "E01_BGM_SOURCE_PLAN.json").write_text(json.dumps(
            {"contract_sha256": bgm.hashlib.sha256(before).hexdigest()}), encoding="utf-8")
        info = bgm.write_effective_contract(sealed, out)
        self.assertEqual((info["kept"], out.read_bytes()), ("BOUND_BY_S6_SOURCE_PLAN", before))
        # the writer revised a shot: re-derived (S6 re-plans as before)
        revised = contract()
        revised["shots"][0]["target_seconds"] = 6.0
        sealed.write_text(json.dumps(revised, ensure_ascii=False), encoding="utf-8")
        self.assertNotIn("kept", bgm.write_effective_contract(sealed, out))
        self.assertNotEqual(out.read_bytes(), before)


class LockCliTests(unittest.TestCase):
    def test_series_start_lock_from_the_runtime_sources(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            (rt / "briefs").mkdir()
            (rt / "qingshan.json").write_text(json.dumps({"project": {"title": "焚骨宴"}}), encoding="utf-8")
            (rt / "briefs" / "E01_PRODUCTION_BRIEF.json").write_text(json.dumps(
                {"style": "古装权谋（架空古代、深宅复仇），竖屏 9:16"}, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(bgm, "runtime_series_text", return_value=""):
                out = bgm.lock_series_family(runtime_root=rt)
            self.assertEqual((out["status"], out["family"]), ("LOCKED", "ancient_cn"))
            lock = json.loads((rt / "series" / "bgm" / bgm.STYLE_FAMILY_LOCK).read_text())
            self.assertEqual((lock["series_title"], lock["locked_at_series_start"]), ("焚骨宴", True))
            (rt / "briefs" / "E01_PRODUCTION_BRIEF.json").write_text(json.dumps({"dialogue_language": "zh"}))
            (rt / "series" / "bgm" / bgm.STYLE_FAMILY_LOCK).unlink()
            with mock.patch.object(bgm, "runtime_series_text", return_value=""):
                self.assertEqual(bgm.lock_series_family(runtime_root=rt)["status"], "NOT_LOCKED_WEAK_SIGNAL")
                self.assertEqual(bgm.lock_series_family(runtime_root=rt, family="古风")["family"], "ancient_cn")
                self.assertEqual(bgm.lock_series_family(runtime_root=rt, family="baroque")["status"], "ERROR")


class PipelineLockDirTests(unittest.TestCase):
    def test_unscoped_runtime_keeps_the_lock_in_series_bgm(self) -> None:
        pipeline = importlib.import_module("nalu_pipeline")

        class P:
            scope = {"scope_id": "NALU-YEWUJIANG"}

        class Ctx:
            p = P()

        with tempfile.TemporaryDirectory() as td:
            rt = Path(td)
            with mock.patch.object(pipeline, "RUNTIME", rt), mock.patch.dict("os.environ", {}, clear=False), \
                    mock.patch.object(pipeline._policy, "is_current", return_value=False):
                import os
                os.environ.pop("NALU_BGM_SERIES_CACHE_DIR", None)
                self.assertIsNone(pipeline.bgm_series_dir(Ctx()))        # no runtime series/ dir: nothing written
                (rt / "series").mkdir()
                self.assertEqual(pipeline.bgm_series_dir(Ctx()), rt / "series" / "bgm")
            with mock.patch.object(pipeline, "RUNTIME", rt), \
                    mock.patch.object(pipeline._policy, "is_current", return_value=True):
                self.assertEqual(pipeline.bgm_series_dir(Ctx()), rt / "sources" / "NALU-YEWUJIANG" / "bgm")


if __name__ == "__main__":
    unittest.main()
