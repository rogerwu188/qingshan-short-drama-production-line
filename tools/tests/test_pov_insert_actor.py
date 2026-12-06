"""A point-of-view insert's actor is what the frame shows, never the observer (焚骨宴 E05 S03-13, 2026-12-06).

The ``@关键`` insert of 阿拾 looking at the token showed only the marquis's fingertips on it, but the compiler made
the seer 阿拾 its primary actor while only 侯爷 was visible; the S6 own-keyframe rebuild then stopped on
``ENTRY_STATE_BINDS_TO_ABSENT_ACTOR:CHAR-A``.  Offline:

* the insert's actor / action subject is the character the seen description shows acting, and the seer stays out;
* an object-only insert has no character actor (the prop is the subject) and still builds;
* a mirror insert of the seer's own face keeps the seer (the reflection is her);
* the keyframe builder rebinds an already-compiled contract row (seer as actor, absent) the same way;
* after a failed keyframe-manifest build the own-keyframe diagnosis does not read the stale report's
  REUSE_NO_NEW_KEYFRAME row as this attempt's decision.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    sys.path.insert(0, str(p))

import build_keyframe_manifest as bkm  # noqa: E402
import director_pass as dp  # noqa: E402
import nalu_pipeline as npl  # noqa: E402
import screenplay_compile as spc  # noqa: E402

CAST_PROPS = {
    "episode": "E99", "dialogue_language": "zh",
    "cast": [{"id": "CHAR-A", "name": "阿拾", "english_name": "Ashi", "gender": "女"},
             {"id": "CHAR-H", "name": "沈彻", "aliases": ["侯爷"], "english_name": "Shen Che", "gender": "男"}],
    "props": [{"id": "PROP-D", "name": "对牌", "owner": "CHAR-H", "hand": "右手", "description": "半块乌木对牌",
               "description_en": "half of an ebony matching token"},
              {"id": "PROP-M", "name": "铜镜", "owner": "CHAR-A", "hand": "左手", "description": "铜手镜",
               "description_en": "round bronze hand mirror"}],
    "locations": [{"id": "LOC-R", "name": "外间", "ambience": "雨声"}],
}


def script(seen: str, extra: str = "") -> str:
    return f"""
## S01 外间 · 雨夜 · 油灯
@card goal[阿拾]=保命 | obstacle=侯爷试探 | turn=她认出对牌 | type=揭示
@站位 阿拾=跪在案右前角 | 侯爷=坐在案后 | 物=对牌@侯爷.右手;铜镜@阿拾.左手
侯爷（对阿拾）：认得这个吗？
@接 入=侯爷把对牌推到案沿 | 出=侯爷的手指还压在对牌上
{extra}阿拾（对侯爷）：认得。
@关键 看见={seen} | 谁=阿拾 | 反应=呼吸停了一拍
阿拾（轻）：是他的。 #转折
"""


def compile_(seen: str, extra: str = "") -> dict:
    return spc.compile_screenplay(spc.parse(script(seen, extra)), CAST_PROPS, {}, {}, episode="E99",
                                  en_fallback=True)


def compile_contract(seen: str) -> dict:
    return compile_(seen)["contract"]


def pov_insert(contract: dict) -> dict:
    return next(s for s in contract["shots"]
                if ((s["prompt_spec"].get("continuity") or {}).get("key_moment") or {}).get("role") == "POV_INSERT")


def builds(shot: dict) -> dict:
    spec = shot["prompt_spec"]
    cast = [c["character_id"] for c in spec.get("cast") or []]
    return bkm.normalize_keyframe_role_semantics(spec["role_semantic_disambiguation"], shot_id=shot["shot_id"],
                                                 entry_state=shot["entry_state"], visible_contract_ids=cast)


class PovInsertActorTests(unittest.TestCase):
    def test_seen_hand_owner_is_the_actor_not_the_seer(self):
        shot = pov_insert(compile_contract("案沿上半块乌木对牌，断口磨得发亮，侯爷右手指尖仍压在牌上"))
        spec = shot["prompt_spec"]
        self.assertEqual([c["character_id"] for c in spec["cast"]], ["CHAR-H"])
        role = spec["role_semantic_disambiguation"]
        self.assertEqual(role["primary_actor_id"], "CHAR-H")
        self.assertNotIn("CHAR-A", role["entity_presence"])
        self.assertEqual(spec["action"]["subject_id"], "CHAR-H")
        self.assertEqual(spec["continuity"]["key_moment"]["seer"], "CHAR-A")  # still what 阿拾 sees
        builds(shot)  # was ENTRY_STATE_BINDS_TO_ABSENT_ACTOR:CHAR-A

    def test_directed_insert_still_builds(self):
        out = compile_("案沿上半块乌木对牌，断口磨得发亮，侯爷右手指尖仍压在牌上")
        directed, _ = dp.direct(out["contract"], force=True)
        shot = pov_insert(directed)
        self.assertNotIn("CHAR-A", [c["character_id"] for c in shot["prompt_spec"]["cast"]])
        builds(shot)

    def test_object_only_insert_has_no_character_actor(self):
        shot = pov_insert(compile_contract("案沿上半块乌木对牌，断口磨得发亮"))
        spec = shot["prompt_spec"]
        self.assertEqual(spec["cast"], [])
        role = spec["role_semantic_disambiguation"]
        self.assertEqual(role["primary_actor_id"], "")
        self.assertEqual(role["primary_actor_kind"], "PROP")
        self.assertEqual(role["primary_actor_entity_id"], "PROP-D")
        self.assertNotIn("CHAR-A", role["entity_presence"])
        builds(shot)

    def test_mirror_of_the_seers_own_face_keeps_the_seer(self):
        shot = pov_insert(compile_contract("铜镜里是她自己的新脸"))
        spec = shot["prompt_spec"]
        self.assertEqual([c["character_id"] for c in spec["cast"]], ["CHAR-A"])
        self.assertEqual(spec["role_semantic_disambiguation"]["primary_actor_id"], "CHAR-A")


class BuilderRebindsCompiledSeerTests(unittest.TestCase):
    """A contract compiled before the fix (the E05 S03-13 row as it is on the box) builds without a recompile."""

    ROLE = {"status": "PASS", "primary_actor": "阿拾", "primary_actor_id": "CHAR-ASHI",
            "primary_actor_kind": "CHARACTER", "entity_states": {"CHAR-HOUYE": "沈彻在案与案后的圈椅旁"},
            "entity_presence": {"CHAR-HOUYE": "VISIBLE_AND_IDENTITY_LOCKED"}}
    KEY = {"role": "POV_INSERT", "seer": "CHAR-ASHI", "seen": "案沿上半块乌木对牌，断口磨得发亮，侯爷右手指尖仍压在牌上"}
    ENTRY = "承上一拍动作：对牌推到案沿，他的手指还压在上面"

    def test_old_contract_row_was_refused(self):
        with self.assertRaisesRegex(ValueError, "ENTRY_STATE_BINDS_TO_ABSENT_ACTOR:CHAR-ASHI"):
            bkm.normalize_keyframe_role_semantics(self.ROLE, shot_id="E05-S03-13", entry_state=self.ENTRY,
                                                  visible_contract_ids=["CHAR-HOUYE"])

    def test_visible_hand_owner_takes_the_actor(self):
        role = bkm.pov_insert_role(self.ROLE, self.KEY, ["CHAR-HOUYE"], [], {"CHAR-HOUYE": "沈彻"})
        self.assertEqual((role["primary_actor_id"], role["primary_actor"]), ("CHAR-HOUYE", "沈彻"))
        norm = bkm.normalize_keyframe_role_semantics(role, shot_id="E05-S03-13", entry_state=self.ENTRY,
                                                     visible_contract_ids=["CHAR-HOUYE"])
        self.assertNotIn("CHAR-ASHI", norm["entity_presence"])  # the seer is not pulled into the frame
        self.assertEqual(self.ROLE["primary_actor_id"], "CHAR-ASHI")  # input untouched

    def test_nobody_visible_binds_the_prop(self):
        role = bkm.pov_insert_role(self.ROLE, self.KEY, [], [{"prop": "对牌", "prop_id": "PROP-DUIPAI"}])
        self.assertEqual((role["primary_actor_kind"], role["primary_actor_entity_id"]), ("PROP", "PROP-DUIPAI"))
        bkm.normalize_keyframe_role_semantics(role, shot_id="E05-S03-13", entry_state=self.ENTRY,
                                              visible_contract_ids=[])

    def test_other_shots_untouched(self):
        self.assertIs(bkm.pov_insert_role(self.ROLE, {"role": "LOOK", "seer": "CHAR-ASHI"}, ["CHAR-HOUYE"]),
                      self.ROLE)
        seer_in_frame = dict(self.ROLE, primary_actor_id="CHAR-ASHI")
        self.assertIs(bkm.pov_insert_role(seer_in_frame, self.KEY, ["CHAR-ASHI"]), seer_in_frame)


class DiagnosisAfterBuilderFailureTests(unittest.TestCase):
    def test_stale_reuse_row_is_not_read_after_builder_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            reports = Path(tmp)
            report = reports / "R.json"
            report.write_text(json.dumps({"decision_table": [
                {"shot_id": "E05-S03-13", "decision": "REUSE_NO_NEW_KEYFRAME", "reuse_source": "E05-VU-010"}]}))
            manifest = reports / "M.json"
            manifest.write_text(json.dumps({"tasks": [{"shot_id": "E05-S03-13", "task_key": "old"}]}))
            ctx = SimpleNamespace(p=SimpleNamespace(keyframe_manifest=manifest, keyframe_manifest_report=report))
            with mock.patch.object(npl, "_unit_first_shots", lambda _c: {"E05-VU-010": "E05-S03-13"}), \
                    mock.patch.object(npl, "_harvested_own_keyframe_plates", lambda _c, _s: []):
                ok = npl.own_keyframe_diagnosis(ctx, ["E05-VU-010"])
                self.assertEqual(ok["E05-VU-010"]["keyframe_decision"], "REUSE_NO_NEW_KEYFRAME")
                s5 = npl.StageResult(npl.BLOCKED)
                s5.steps = [{"name": "s5_build_keyframe_manifest", "exit_code": 1, "log": "x.log",
                             "stderr_tail": "ValueError: E05-S03-13: ENTRY_STATE_BINDS_TO_ABSENT_ACTOR:CHAR-ASHI"}]
                out = npl.own_keyframe_diagnosis(ctx, ["E05-VU-010"], s5)
        row = out["E05-VU-010"]
        self.assertEqual(row["keyframe_decision"], "BUILDER_FAILED")
        self.assertIsNone(row["reuse_source"])
        self.assertIsNone(row["manifest_task_key"])
        self.assertIn("ENTRY_STATE_BINDS_TO_ABSENT_ACTOR", out["_builder_failed"]["stderr_tail"])


if __name__ == "__main__":
    unittest.main()
