"""IDENTITY_MATTE_V1 (owner 2026-12-13: 「以后角色身份图不能有油腻」): identity images are matte at the source (prompt
hygiene + soft diffuse key light), every new one is measured for skin sheen on its largest face before it is locked,
a glossy one is regenerated ONCE with a stronger matte correction and the less glossy of the two is kept (never a
gate).  The calibration rows below are the real 焚骨宴 scores (评审与测试/油腻脸AB/身份图哑光刷新, 2026-12-13).
Offline, fakes only."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(TOOLS), str(ROOT / "tools"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import identity_sheen as sheen  # noqa: E402
import render_style as rs  # noqa: E402

# (label, p99 - median, face specular share) on the largest face, skin only -- 全部身份图油光评分.json / data.json
#: judged oily and replaced: the "before" of the 11 adopted matte refreshes + the 12-11 pre-refresh images
REAL_GLOSSY = [
    ("主母 半身", 53.0, 0.0), ("春桃 正面", 54.0, 0.0002), ("刘嬷嬷 多视图(12-11 前)", 57.0, 0.0),
    ("主母 正面", 58.0, 0.0006), ("春桃 多视图", 59.0, 0.0009), ("婆子乙 半身", 60.0, 0.0001),
    ("陈七 半身", 61.0, 0.0001), ("婆子乙 正面", 63.0, 0.0003), ("秋雁 正面", 65.0, 0.0008),
    ("沈砚 半身", 68.0, 0.0), ("沈彻 多视图(12-11 前)", 69.0, 0.0021), ("陈七 正面(12-11 前)", 69.0, 0.0),
    ("沈彻 正面(12-11 前)", 72.0, 0.0042), ("晚翠 半身", 78.0, 0.0001), ("晚翠 正面", 80.0, 0.0002),
]
#: the matte replacements (adopted 2026-12-13) and the 12-11 refreshed images
REAL_MATTE = [
    ("沈彻 正面", 38.0, 0.0001), ("陈七 正面", 41.0, 0.0), ("主母 半身", 42.0, 0.0), ("春桃 正面", 47.0, 0.0001),
    ("晚翠 正面", 48.0, 0.0), ("主母 正面", 48.0, 0.0), ("婆子乙 正面", 50.0, 0.0), ("春桃 多视图", 51.0, 0.0001),
    ("刘嬷嬷 多视图", 52.0, 0.0), ("陈七 半身", 54.0, 0.0), ("婆子乙 半身", 54.0, 0.0001), ("秋雁 正面", 57.0, 0.0007),
    ("晚翠 半身", 57.0, 0.0), ("沈彻 多视图", 59.0, 0.0004), ("沈砚 半身", 61.0, 0.0),
]


def _m(p99: float, spec: float) -> dict:
    return {"status": "MEASURED", "p99_minus_median": p99, "face_specular_fraction": spec}


class Calibration(unittest.TestCase):
    def test_bar_separates_the_real_oily_and_matte_identity_images(self):
        caught = [label for label, p, s in REAL_GLOSSY if sheen.is_glossy(_m(p, s))]
        flagged = [label for label, p, s in REAL_MATTE if sheen.is_glossy(_m(p, s))]
        self.assertGreaterEqual(len(caught), 12, caught)
        self.assertLessEqual(len(flagged), 2, flagged)
        # the clearly oily ones are always caught, the clean matte ones never
        for label in ("晚翠 正面", "晚翠 半身", "沈彻 正面(12-11 前)", "沈砚 半身", "秋雁 正面"):
            self.assertIn(label, caught)
        for label in ("沈彻 正面", "陈七 正面", "主母 正面", "主母 半身", "晚翠 正面"):
            self.assertNotIn(label, flagged)

    def test_specular_share_alone_flags_a_card(self):
        # 秋雁 多视图 (2026-12-13 candidate): highlights read as specular, p99 - median below the bar
        v = sheen.verdict(_m(50.0, 0.0171))
        self.assertTrue(v["glossy"])
        self.assertEqual(v["reasons"], ["FACE_SPECULAR_SHARE"])

    def test_not_measured_is_never_glossy(self):
        for m in ({"status": "NO_FACE"}, {"status": "FACE_TOO_SMALL"}, {"status": "ERROR"}, None):
            self.assertFalse(sheen.is_glossy(m))
            self.assertEqual(sheen.severity(m), 0.0)

    def test_severity_orders_a_less_glossy_redo(self):
        self.assertLess(sheen.severity(_m(61.0, 0.0)), sheen.severity(_m(80.0, 0.0002)))
        self.assertLess(sheen.severity(_m(48.0, 0.0)), 1.0)


class FaceCrop(unittest.TestCase):
    def _skin(self, spots: int = 0):
        import numpy as np
        img = np.full((600, 400, 3), 128, np.uint8)
        rng = np.random.default_rng(3)
        face = np.clip(rng.normal(0, 3, (200, 160, 3)) + np.array([120, 150, 200]), 0, 255).astype(np.uint8)
        img[150:350, 120:280] = face  # BGR skin tone
        for i in range(spots):  # forehead / nose-bridge highlights (thin: inside the closed skin mask)
            img[165 + 10 * i:169 + 10 * i, 150:250] = (250, 252, 255)
        return img

    def test_highlights_on_the_face_crop_read_glossy_and_clean_skin_matte(self):
        box = (120, 150, 160, 200)
        matte = sheen.face_sheen(self._skin(0), box)
        oily = sheen.face_sheen(self._skin(12), box)
        self.assertEqual(matte["status"], "MEASURED")
        self.assertFalse(sheen.is_glossy(matte), matte)
        self.assertTrue(sheen.is_glossy(oily), oily)

    def test_a_face_without_skin_pixels_is_not_measured(self):
        import numpy as np
        img = np.zeros((300, 300, 3), np.uint8)
        self.assertEqual(sheen.face_sheen(img, (10, 10, 20, 20))["status"], "FACE_TOO_SMALL")


class PromptHygiene(unittest.TestCase):
    OLD_V1 = ("皮肤真实感：自然半哑光肌肤；嘴唇有竖向唇纹、唇中略润而唇边偏干；高光只在鼻梁上段、颧骨与下唇中央呈细碎小块，"
              "脸颊与下颌低反光；同一人物各镜头肤质一致。轮廓光勾勒发丝，鼻梁高光，水光肌。")

    def test_gloss_inviting_wording_is_removed(self):
        out = sheen.strip_gloss_wording(self.OLD_V1 + " Glossy skin under a beauty light.")
        for word in ("半哑光", "唇中略润", "高光只在", "轮廓光", "鼻梁高光", "水光肌", "Glossy skin", "beauty light"):
            self.assertNotIn(word, out)
        self.assertIn("自然哑光肌肤", out)
        self.assertIn("同一人物各镜头肤质一致", out)

    def test_negated_mentions_and_the_engine_skin_text_are_kept(self):
        for text in (rs.LIVE_SKIN_FINISH_ZH, rs.LIVE_SKIN_POSITIVE_FULL_ZH, rs.LIVE_SKIN_POSITIVE_BASE_ZH,
                     rs.LIVE_SKIN_POSITIVE_FULL_EN, rs.LIVE_SKIN_POSITIVE_BASE_EN, sheen.MATTE_KEY_LIGHT_ZH,
                     "【严格禁止】unmotivated rim light；no specular highlights；脸上无油光、无轮廓光",
                     "光线：自然动机光、柔和高光滚降、保留暗部细节；冷调日光与昏黄油灯"):
            self.assertEqual(sheen.strip_gloss_wording(text), text)

    def test_matte_prompt_adds_the_diffuse_key_light_once(self):
        out = sheen.matte_identity_prompt("构图：单人。")
        self.assertIn(sheen.MATTE_KEY_LIGHT_ZH, out)
        self.assertEqual(sheen.matte_identity_prompt(out).count(sheen.MATTE_KEY_LIGHT_MARK), 1)

    def test_base_card_and_sheet_prompts_are_matte(self):
        import build_episode_asset_requirements as bar
        import character_reference_sheet as crs
        row = {"asset_id": "CHAR-A", "specification": {"canonical_name": "甲", "apparent_age_range": "30",
                                                       "sex": "男", "appearance_ch1": "方脸，额头油光满面"}}
        body, _ = bar.character_prompt(row, "青布袍", "【视觉文化档案】X")
        self.assertIn(sheen.MATTE_KEY_LIGHT_ZH, body)
        self.assertNotIn("油光满面", body)
        sheet = crs.sheet_prompt({"canonical_name": "甲", "appearance_ch1": "方脸"})
        self.assertIn(sheen.MATTE_KEY_LIGHT_ZH, sheet)
        self.assertIn(crs.SHEET_HEADSHOT_CLAUSE_ZH, sheet)
        anime = crs.sheet_prompt({"canonical_name": "甲"}, render_style="anime")
        self.assertNotIn(sheen.MATTE_KEY_LIGHT_ZH, anime)

    def test_view_prompts_carry_the_key_light(self):
        import bootstrap_identity_cards as bic
        base = "构图：单人，纯净中性灰底。\n" + rs.LIVE_SKIN_FINISH_ZH + "\n" + rs.live_skin_positive("FULL_BODY", "zh") \
            + "\n\n【视觉文化档案】X\n"
        view = bic.view_prompt_text(base, "FRONT_NEUTRAL_HEADSHOT", reference_clause="【参考图】同一人")
        self.assertIn(sheen.MATTE_KEY_LIGHT_ZH, view)
        self.assertIn(rs.LIVE_SKIN_POSITIVE_FULL_ZH, view)


class Regeneration(unittest.TestCase):
    """The S3 state machine with a fake measurement keyed by plate content."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.plates = self.tmp / "identity/plates"
        self.plates.mkdir(parents=True)
        self.prompts = self.tmp / "preproduction/prompts"
        self.prompts.mkdir(parents=True)
        self.scores = {b"oily": _m(78.0, 0.0001), b"oilier": _m(84.0, 0.0002), b"less": _m(62.0, 0.0),
                       b"matte": _m(48.0, 0.0)}

    def measure(self, path: Path) -> dict:
        return self.scores[Path(path).read_bytes()]

    def plate(self, row_id: str, task: str, payload: bytes) -> Path:
        path = self.plates / f"E07_{row_id}_tsk_{task}.png"
        path.write_bytes(payload)
        return path

    def row(self, row_id: str, view: str = "FRONT_NEUTRAL_HEADSHOT") -> dict:
        prompt = self.prompts / f"E07-{row_id}.txt"
        if not prompt.is_file():
            prompt.write_text("构图：正面头像。\n", encoding="utf-8")
        return {"id": row_id, "kind": "CHARACTER", "view": view,
                "prompt_file": str(sheen.apply_to_prompt(self.prompts, row_id, prompt))}

    def run_(self, rows, **kw):
        return sheen.evaluate_rows(rows, plates_dir=self.plates, episode="E07", prompt_dir=self.prompts,
                                   measure=self.measure, **kw)

    def test_matte_plate_is_recorded_once_and_costs_nothing(self):
        self.plate("CHAR-A__FRONT_NEUTRAL_HEADSHOT", "aaaaaaaa", b"matte")
        rep = self.run_([self.row("CHAR-A__FRONT_NEUTRAL_HEADSHOT")])
        self.assertEqual((rep["status"], rep["regenerate"]), ("PASS", []))
        again = self.run_([self.row("CHAR-A__FRONT_NEUTRAL_HEADSHOT")])
        self.assertEqual(again["measured"], [])  # already measured: no second look
        self.assertEqual(Path(self.row("CHAR-A__FRONT_NEUTRAL_HEADSHOT")["prompt_file"]).name,
                         "E07-CHAR-A__FRONT_NEUTRAL_HEADSHOT.txt")

    def test_glossy_view_regenerates_once_then_matte_is_kept(self):
        rid = "CHAR-A__FRONT_NEUTRAL_HEADSHOT"
        self.plate(rid, "aaaaaaaa", b"oily")
        rep = self.run_([self.row(rid)])
        self.assertEqual(rep["status"], "REGENERATE")
        self.assertIsNone(sheen.plate_for(self.plates, "E07", rid))  # parked: the store cannot hand it back
        self.assertTrue((self.plates / sheen.PARK_DIR / f"E07_{rid}_tsk_aaaaaaaa.png").is_file())
        prompt = Path(self.row(rid)["prompt_file"])
        self.assertEqual(prompt.name, f"E07-{rid}{sheen.SUFFIX}.txt")
        self.assertIn("【哑光重做·硬性】", prompt.read_text(encoding="utf-8"))
        self.assertIn("78.0", prompt.read_text(encoding="utf-8"))
        self.plate(rid, "bbbbbbbb", b"matte")
        done = self.run_([self.row(rid)])
        self.assertEqual(done["regenerate"], [])
        entry = sheen.load_policy(self.prompts)["rows"][rid]
        self.assertEqual(entry["status"], sheen.MATTE_AFTER_REGEN)
        self.assertEqual(Path(self.row(rid)["prompt_file"]).name, f"E07-{rid}{sheen.SUFFIX}.txt")
        self.assertEqual(self.run_([self.row(rid)])["measured"], [])  # settled: never a second regeneration

    def test_still_glossy_keeps_the_less_glossy_redo_with_a_finding(self):
        rid = "CHAR-A__THREE_QUARTER_BUST"
        self.plate(rid, "aaaaaaaa", b"oily")
        self.run_([self.row(rid, "THREE_QUARTER_BUST")])
        self.plate(rid, "bbbbbbbb", b"less")
        rep = self.run_([self.row(rid, "THREE_QUARTER_BUST")])
        self.assertEqual(rep["findings"][0]["finding"], sheen.KEPT_REGENERATED)
        self.assertEqual(sheen.plate_for(self.plates, "E07", rid).read_bytes(), b"less")

    def test_still_glossier_restores_the_original_and_its_prompt(self):
        rid = "CHAR-A__FRONT_NEUTRAL_HEADSHOT"
        self.plate(rid, "aaaaaaaa", b"oily")
        self.run_([self.row(rid)])
        self.plate(rid, "bbbbbbbb", b"oilier")
        rep = self.run_([self.row(rid)])
        self.assertEqual(rep["status"], "RESTORED")
        self.assertEqual(rep["findings"][0]["finding"], sheen.KEPT_ORIGINAL)
        self.assertEqual(sheen.plate_for(self.plates, "E07", rid).read_bytes(), b"oily")
        self.assertTrue((self.plates / sheen.PARK_DIR / f"E07_{rid}_tsk_bbbbbbbb.png").is_file())
        # the original prompt again = the original (bound, harvested) take is recovered, never re-POSTed
        self.assertEqual(Path(self.row(rid)["prompt_file"]).name, f"E07-{rid}.txt")
        self.assertEqual(self.run_([self.row(rid)])["measured"], [])

    def test_never_a_gate_no_paid_run_s6_started_or_views_already_made(self):
        rid = "CHAR-A__FRONT_NEUTRAL_HEADSHOT"
        self.plate(rid, "aaaaaaaa", b"oily")
        rep = self.run_([self.row(rid)], paid=False)
        self.assertEqual(rep["regenerate"], [])
        self.assertEqual(rep["advisories"][0]["reason"], "GLOSSY_NEEDS_PAID_RUN")
        self.assertIsNotNone(sheen.plate_for(self.plates, "E07", rid))  # nothing parked
        rep = self.run_([self.row(rid)], may_regenerate=False)
        self.assertEqual(rep["findings"][0]["reason"], "S6_STARTED_CARD_ALREADY_IN_VIDEO")
        self.assertIsNotNone(sheen.plate_for(self.plates, "E07", rid))
        # a glossy base whose views were already made from it is recorded, not redrawn (views would be re-paid)
        self.plate("CHAR-B", "cccccccc", b"oily")
        self.plate("CHAR-B__THREE_QUARTER_BUST", "dddddddd", b"matte")
        rep = self.run_([self.row("CHAR-B", "FULL_BODY_STANDING")])
        self.assertEqual(rep["findings"][0]["reason"], "BASE_VIEWS_ALREADY_MADE_FROM_IT")

    def test_locked_rows_and_props_are_skipped_and_errors_never_raise(self):
        self.plate("CHAR-A__FRONT_NEUTRAL_HEADSHOT", "aaaaaaaa", b"oily")
        rows = [self.row("CHAR-A__FRONT_NEUTRAL_HEADSHOT"), {"id": "PROP-X", "kind": "PROP"}]
        self.assertEqual(self.run_(rows, skip_ids={"CHAR-A__FRONT_NEUTRAL_HEADSHOT"})["measured"], [])
        bad = sheen.evaluate_rows(rows, plates_dir=self.plates, episode="E07", prompt_dir=self.prompts,
                                  measure=lambda p: 1 / 0)
        self.assertEqual(bad["status"], "ERROR")

    def test_a_new_design_gets_its_own_check(self):
        rid = "CHAR-A__FRONT_NEUTRAL_HEADSHOT"
        self.plate(rid, "aaaaaaaa", b"matte")
        self.run_([self.row(rid)])
        (self.plates / f"E07_{rid}_tsk_aaaaaaaa.png").unlink()  # distinctness redo parked it
        self.plate(rid, "eeeeeeee", b"oily")
        redesigned = dict(self.row(rid), prompt_file=str(self.prompts / f"E07-{rid}__DISTINCT_R1.txt"))
        rep = self.run_([redesigned])
        self.assertEqual(rep["status"], "REGENERATE")


class SheetWaitsForTheHeadshot(unittest.TestCase):
    def test_new_character_card_is_made_from_its_headshot(self):
        import character_reference_sheet as crs
        tmp = Path(tempfile.mkdtemp())
        plates, prompts = tmp / "plates", tmp / "prompts"
        plates.mkdir()
        (plates / "E07_CHAR-A_tsk_aaaaaaaa.png").write_bytes(b"base")
        contract = {"character_entities": [{"character_id": "CHAR-A", "canonical_name": "甲"}]}
        original = crs.active
        crs.active = lambda *a, **k: True
        try:
            plan = lambda: crs.plan_rows(contract, {}, episode="E07", prompt_dir=prompts, plates_dir=plates,
                                         new_subject_ids={"CHAR-A"}, headshot_subject_ids={"CHAR-A"})
            rows, deferred, _ = plan()
            self.assertEqual(rows, [])
            self.assertEqual(deferred[0]["reason"], "HEADSHOT_NOT_HARVESTED_YET")
            (plates / "E07_CHAR-A__FRONT_NEUTRAL_HEADSHOT_tsk_bbbbbbbb.png").write_bytes(b"head")
            rows, deferred, _ = plan()
            self.assertEqual(len(rows[0]["reference_images"]), 2)
            self.assertTrue(rows[0]["reference_images"][1].endswith("FRONT_NEUTRAL_HEADSHOT_tsk_bbbbbbbb.png"))
            # without a headshot view in the card (or the old call) the base alone still makes the card
            rows, deferred, _ = crs.plan_rows(contract, {}, episode="E07", prompt_dir=prompts, plates_dir=plates,
                                              new_subject_ids={"CHAR-A"})
            self.assertEqual(len(rows), 1)
        finally:
            crs.active = original


class RefreshRetry(unittest.TestCase):
    """identity_refresh generate: a glossy candidate is regenerated once, the less glossy one is returned."""

    def test_glossy_candidate_gets_one_matte_retry_and_from_headshot_uses_both_plates(self):
        import identity_refresh as ir
        tmp = Path(tempfile.mkdtemp())
        plates = tmp / "plates"
        plates.mkdir()
        files = {}
        for name in ("base", "head", "sheet", "matte_head"):
            files[name] = plates / f"{name}.png"
            files[name].write_bytes(name.encode())
        sha = ir.sha256_file
        row = {"asset_id": "CHAR-X", "label": "甲", "status": "LOCKED", "qa": {"status": "PASS"},
               "specification": {"canonical_name": "甲", "appearance_ch1": "长脸"},
               "artifacts": [{"role": "FULL_BODY_STANDING", "path": str(files["base"]), "sha256": sha(files["base"])},
                             {"role": "FRONT_NEUTRAL_HEADSHOT", "path": str(files["head"]),
                              "sha256": sha(files["head"])}],
               "reference_sheets": {"DEFAULT": {"path": str(files["sheet"]), "sha256": sha(files["sheet"])}}}
        library = tmp / "asset_library.json"
        library.write_text(json.dumps({"assets": {"characters": {"CHAR-X": row}}}), encoding="utf-8")
        seen = []

        class Client:
            n = 0

            @staticmethod
            def estimated_task_credits(references=None):
                return 0.5

            @staticmethod
            def prepare_request(*, prompt, reference_paths, aspect_ratio, task_key):
                seen.append((prompt, list(reference_paths), task_key))
                return {"payload": {"task": "Img2Img"}}

            @staticmethod
            def create_image_task(payload):
                Client.n += 1
                return {"task_id": f"tsk_{Client.n}"}

            @staticmethod
            def query_task(task_id):
                return {"status": "completed", "urls": ["u"], "cost": 0.3}

            @staticmethod
            def download_image(url, path):
                Path(path).write_bytes(b"oily" if Client.n == 1 else b"less")

            @staticmethod
            def normalise_to_aspect(path, aspect):
                return None

        fake = {b"oily": _m(80.0, 0.0), b"less": _m(55.0, 0.0)}
        original = ir._sheen.measure_file
        ir._sheen.measure_file = lambda p: fake[Path(p).read_bytes()]
        try:
            out = ir.generate("CHAR-X", ir.SHEET_VIEW, out_dir=tmp / "out", library_path=library, cap=5.0,
                              client=Client, poll_s=0, from_headshot=files["matte_head"])
        finally:
            ir._sheen.measure_file = original
        self.assertEqual(len(out["attempts"]), 2)
        self.assertFalse(out["glossy"])
        self.assertEqual(Path(out["candidate"]).read_bytes(), b"less")
        self.assertEqual(seen[0][1], [str(files["base"]), str(files["matte_head"])])
        self.assertIn("四个视图", seen[0][0])
        self.assertIn("【哑光重做·硬性】", seen[1][0])
        self.assertTrue(seen[1][2].endswith("-matte"))
        with self.assertRaises(SystemExit):
            ir.generate("CHAR-X", "FRONT_NEUTRAL_HEADSHOT", out_dir=tmp / "out", library_path=library, cap=5.0,
                        client=Client, from_headshot=files["matte_head"])


class PipelineS3(unittest.TestCase):
    """nalu_pipeline.s3_identity_sheen: the S3 round hook (paid run regenerates, anime / errors never block)."""

    def test_round_hook(self):
        from types import SimpleNamespace
        from unittest import mock
        import nalu_pipeline as pipeline
        tmp = Path(tempfile.mkdtemp())
        identity, prompts = tmp / "identity", tmp / "pre/prompts"
        plates = identity / "plates"
        plates.mkdir(parents=True)
        prompts.mkdir(parents=True)
        (prompts / "E07-CHAR-A__FRONT_NEUTRAL_HEADSHOT.txt").write_text("x", encoding="utf-8")
        (plates / "E07_CHAR-A__FRONT_NEUTRAL_HEADSHOT_tsk_aaaaaaaa.png").write_bytes(b"oily")
        rows = [{"id": "CHAR-A__FRONT_NEUTRAL_HEADSHOT", "kind": "CHARACTER", "view": "FRONT_NEUTRAL_HEADSHOT",
                 "prompt_file": str(prompts / "E07-CHAR-A__FRONT_NEUTRAL_HEADSHOT.txt")}]
        ctx = SimpleNamespace(p=SimpleNamespace(identity=identity, identity_harvest_dir=plates, prompt_dir=prompts),
                              episode="E07", paid_enabled=True, dry=False, say=lambda *_: None)
        res = SimpleNamespace(receipts=[])
        fake = lambda path: _m(80.0, 0.0) if Path(path).read_bytes() == b"oily" else _m(45.0, 0.0)
        with mock.patch.object(pipeline, "s3_s6_started", return_value=False), \
                mock.patch.object(pipeline, "ctx_render_style", return_value="live_action"):
            rep = pipeline.s3_identity_sheen(ctx, res, rows, {}, measure=fake)
        self.assertEqual([r["row_id"] for r in rep["regenerate"]], ["CHAR-A__FRONT_NEUTRAL_HEADSHOT"])
        self.assertTrue((identity / "E07_IDENTITY_SHEEN.json").is_file())
        with mock.patch.object(pipeline, "ctx_render_style", return_value="anime"):
            self.assertEqual(pipeline.s3_identity_sheen(ctx, res, rows, {}, measure=fake)["status"], "NOT_APPLICABLE")
        with mock.patch.object(pipeline, "ctx_render_style", side_effect=RuntimeError("boom")):
            self.assertEqual(pipeline.s3_identity_sheen(ctx, res, rows, {}, measure=fake)["status"], "ERROR")
        self.assertGreaterEqual(pipeline.S3_MAX_ROUNDS, 10)


if __name__ == "__main__":
    unittest.main()
