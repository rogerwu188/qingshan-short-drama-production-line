"""anime_look (2026-12-14): an anime-family series picks its LOOK -- jp_tv_anime (default) or us_tv_cartoon (an
original American adult animated-sitcom 2D TV-cartoon look).

Covers: the look resolution (contract -> brief -> qingshan.json, aliases, render_style "cartoon" = anime + the US
look, the stamp); jp_tv_anime text unchanged; the us_tv_cartoon text at every site (image style / texture, culture
locks, identity / sheet clauses, asset requirements, keyframes, location stills, H3 V1 + V2 + rescue, poster, Codex
note, VLM questionnaires, final review); every anime gate decision unchanged; no live-action skin / de-shine text and
no real show or character name in any look text (checked against hashed names, never written out here).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import render_style as rs  # noqa: E402  (runtime tools dir)
from tools import render_style as rs_shim  # noqa: E402
from tools import visual_culture_contract as vcc_mod  # noqa: E402

US = rs.US_TV_CARTOON
JP = rs.JP_TV_ANIME
US_VCC = {"render_style": "anime", "anime_look": US}

#: sha256[:20] of lower-case real animated-show / character / creator names (1-3 word n-grams); the names
#: themselves are never written in the repository
_DENY = {
    "0150f83e72f22eeee6a6", "0b661d1a06123504d5f0", "126cd01ceb1da6e7ac5c", "1cd74f74444cc669da0d",
    "1d6dc98486fbd887e28c", "234d6d31ecb9d31204f9", "2aaab795b3836904f82e", "432d4a9f43ba249ddace",
    "467b1b85a0ee941df09a", "488d23edcde96fab024f", "5a48828e2c529f4b742a", "5bf57a4affaf5115ffa6",
    "5c56d72f5abbc203aada", "6453ce03311861b683af", "6d6232014f0e450f0a73", "708e4b2a324e91922e63",
    "71563ba2f7be347d76f3", "7ba84b57db28dcd3757a", "7c83bf3f728d72e4c1f5", "8ba3469aab841680e1dc",
    "8d6ea6035669b07fa13c", "91aa0f8632b61d1e3386", "9551dadbf76a27457946", "96874feedc3c209d13d1",
    "9fd3fc3efe4e52dd174d", "a3ba71613364a2da6455", "a5d4ccfd4bc38ceea304", "b1a9ebe695ffda38cd9d",
    "b4b811fa40505329ae87", "b7fc6eaae1bc7d072af2", "baa3cadedb5c5b75a7ca", "cf4633fbc02e3a9fa6f2",
    "d1d2e33966ffce08f51b", "e111a1ef7daa8597240e", "e14fe6b4516aeda74d3f", "e226306f3f87b8f3f73a",
    "fc51faad8db3c20edb31",
}


def _ngrams(text: str) -> set[str]:
    words = re.findall(r"[a-z]+", str(text).lower().replace("'", ""))
    grams = set(words)
    for n in (2, 3):
        grams.update(" ".join(words[i:i + n]) for i in range(len(words) - n + 1))
    return grams


def _named_shows(text: str) -> set[str]:
    return {g for g in _ngrams(text) if hashlib.sha256(g.encode()).hexdigest()[:20] in _DENY}


def _write(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


class _EmptyRuntime(unittest.TestCase):
    """Every test runs against an empty runtime root: the look comes only from what the test declares."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = rs.default_runtime_root
        rs.default_runtime_root = lambda: Path(self._tmp.name)  # type: ignore[assignment]

    def tearDown(self):
        rs.default_runtime_root = self._orig  # type: ignore[assignment]
        self._tmp.cleanup()


# --------------------------------------------------------------------------- resolution
class LookResolution(_EmptyRuntime):
    def test_aliases(self):
        for value in ("us_tv_cartoon", "western cartoon", "adult-animated-sitcom", "American cartoon", "tv_cartoon",
                      "cartoon", "美式动画", "美式卡通"):
            self.assertEqual(rs.normalise_look(value), US, value)
        for value in ("jp_tv_anime", "japanese_anime", "日式动画"):
            self.assertEqual(rs.normalise_look(value), JP, value)
        self.assertIsNone(rs.normalise_look("anime"))  # the family name never picks a look
        self.assertIsNone(rs.normalise_look("watercolour"))

    def test_cartoon_render_style_is_anime_family_and_us_look(self):
        for value in ("cartoon", "us_tv_cartoon", "美式动画", "western_cartoon"):
            self.assertEqual(rs.normalise(value), rs.ANIME, value)
            self.assertTrue(rs.is_anime({"visual_culture_contract": {"render_style": value}}))
            self.assertEqual(rs.resolve_look(None, None, {"project": {"render_style": value}}), US)
        self.assertEqual(rs.resolve(None, None, {"project": {"render_style": "cartoon"}}), rs.ANIME)
        self.assertEqual(rs.resolve_look(None, None, {"project": {"render_style": "anime"}}), JP)

    def test_contract_beats_brief_beats_config(self):
        self.assertEqual(rs.resolve_look(), JP)
        self.assertEqual(rs.resolve_look({"visual_culture_contract": {"anime_look": US}}, {"anime_look": JP}), US)
        self.assertEqual(rs.resolve_look(None, {"anime_look": US}, {"project": {"anime_look": JP}}), US)
        self.assertEqual(rs.resolve_look(None, {}, {"project": {"anime_look": US}}), US)
        self.assertEqual(rs.resolve_look({"visual_culture_contract": {"anime_look": JP}}, None,
                                         {"project": {"anime_look": US}}), JP)

    def test_runtime_files(self):
        root = Path(self._tmp.name)
        self.assertEqual(rs.resolve_look_runtime("E01"), JP)
        _write(root / "qingshan.json", {"project": {"render_style": "anime", "anime_look": "us_tv_cartoon",
                                                    "language": "en-US"}})
        self.assertEqual(rs.resolve_look_runtime("E01"), US)
        self.assertEqual(rs.resolve_runtime("E01", runtime_root=root), rs.ANIME)
        _write(root / "briefs" / "E01_PRODUCTION_BRIEF.json", {"anime_look": "jp_tv_anime"})
        self.assertEqual(rs.resolve_look_runtime("E01"), JP)
        self.assertEqual(rs.resolve_look_runtime("E01", contract={"visual_culture_contract": US_VCC}), US)
        # look_of: explicit value -> dict sources -> runtime
        self.assertEqual(rs.look_of(None, "anime", {"visual_culture_contract": {}}, episode="E02"), US)
        self.assertEqual(rs.look_of("jp_tv_anime", episode="E02"), JP)
        self.assertEqual(rs.look_of({"render_style": "cartoon"}), US)

    def test_stamp(self):
        vcc = {"profile_id": "X"}
        self.assertIs(rs.stamp(vcc, "live_action", US), vcc)
        self.assertEqual(rs.stamp(vcc, "anime"), {"profile_id": "X", "render_style": "anime"})
        self.assertEqual(rs.stamp(vcc, "anime", JP), {"profile_id": "X", "render_style": "anime"})
        self.assertEqual(rs.stamp(vcc, "anime", US), {"profile_id": "X", "render_style": "anime", "anime_look": US})
        self.assertEqual(rs.stamp(vcc, "cartoon"), {"profile_id": "X", "render_style": "anime", "anime_look": US})
        self.assertEqual(rs.stamp({"anime_look": US}, "anime")["anime_look"], US)

    def test_shim_reexports(self):
        self.assertEqual(rs_shim.look_text("H3_GENRE", US), rs.look_text("H3_GENRE", US))
        self.assertEqual(rs_shim.US_TV_CARTOON, US)


# --------------------------------------------------------------------------- text
class LookText(_EmptyRuntime):
    def test_jp_text_is_the_constant(self):
        for name in rs.US_TEXT:
            if hasattr(rs, name):
                self.assertIs(rs.look_text(name, None), getattr(rs, name), name)
                self.assertIs(rs.look_text(name, JP), getattr(rs, name), name)
        self.assertEqual(rs.h3_insert_genre("a cup"), rs.h3_insert_genre("a cup", JP))
        self.assertEqual(rs.anime_lock("soft motivated light, real materials"),
                         rs.anime_lock("soft motivated light, real materials", JP))
        for kind in ("identity", "keyframe", "video_q2"):
            base = {"plate_is_photographic_not_illustrated": {}, "x": {}}
            self.assertEqual(rs.style_questionnaire(kind, base, "anime"),
                             rs.style_questionnaire(kind, base, "anime", JP))

    def test_us_text_differs_and_says_cartoon(self):
        for name, value in rs.US_TEXT.items():
            text = json.dumps(value, ensure_ascii=False)
            self.assertNotEqual(value, rs.look_text(name, JP), name)
            self.assertNotIn("modern high-quality Japanese TV anime", text, name)
            self.assertNotIn("日式电视动画（", text, name)
            self.assertNotIn("large expressive anime eyes", text, name)
            self.assertNotIn("动画式大眼睛", text, name)
        self.assertIn("2D TV cartoon", rs.look_text("IMAGE_STYLE_BLOCK_EN", US))
        self.assertIn("thick clean", rs.look_text("IMAGE_STYLE_BLOCK_EN", US))
        self.assertIn("粗而干净", rs.look_text("IMAGE_STYLE_BLOCK_ZH", US))
        self.assertIn("Japanese anime style, big anime eyes, photorealistic, live-action, 3D CGI",
                      rs.look_text("H3_NEGATIVES", US))
        self.assertIn("2D cartoon insert", rs.h3_insert_genre("a ransom note", US))
        lock = rs.anime_lock("soft motivated light, real materials; 自然柔光、真实材质", US)
        self.assertNotIn("real materials", lock)
        self.assertNotIn("真实材质", lock)
        self.assertIn("cartoon outlines", lock)

    def test_skin_tones_never_uniform_yellow(self):
        for name in ("IMAGE_STYLE_BLOCK_EN", "IMAGE_STYLE_BLOCK_ZH", "H3_ART_STYLE_LINE", "CODEX_NOTE_ZH"):
            text = rs.look_text(name, US)
            self.assertTrue(re.search(r"natural varied|自然多样", text), name)
        self.assertIn("one uniform yellow skin tone for every character", rs.look_text("FORBIDDEN_INFLUENCES_EN", US))
        for name, value in rs.US_TEXT.items():
            if name == "FORBIDDEN_INFLUENCES_EN":  # a ban list: every entry is forbidden
                continue
            text = json.dumps(value, ensure_ascii=False)
            for match in re.finditer(r"yellow|黄色", text):
                before = text[max(0, match.start() - 40):match.start()]
                self.assertTrue(re.search(r"never|绝不|不统一", before), f"{name}: {before}")

    def test_no_real_show_or_character_names(self):
        texts = [json.dumps(rs.US_TEXT, ensure_ascii=False)]
        texts += [json.dumps(v, ensure_ascii=False) for k, v in vars(rs).items()
                  if k.isupper() and isinstance(v, (str, tuple, dict))]
        texts += [json.dumps(rs.style_questionnaire(kind, {"plate_is_photographic_not_illustrated": {}}, "anime", US))
                  for kind in ("identity", "keyframe", "video_q2")]
        texts += [Path(__file__).read_text(encoding="utf-8"), (TOOLS / "render_style.py").read_text(encoding="utf-8")]
        for text in texts:
            self.assertEqual(_named_shows(text), set())
        self.assertTrue(_DENY)


# --------------------------------------------------------------------------- image prompt sites
class ImageSites(_EmptyRuntime):
    def test_visual_culture_blocks(self):
        contract = {**vcc_mod.DEFAULT_CONTRACT, **US_VCC}
        self.assertEqual(vcc_mod.image_texture(contract), rs.US_TEXT["IMAGE_TEXTURE_ZH"])
        self.assertEqual(vcc_mod.image_texture(contract, language="en"), rs.US_TEXT["IMAGE_TEXTURE_EN"])
        self.assertIn("cartoon", vcc_mod.prompt_block_en(contract))
        self.assertNotIn("real materials", vcc_mod.prompt_block_en(contract))
        world = {"profile_id": "EN01", "story_world": "a small town in the American South, early 1900s",
                 "palette_system": {"skin": "natural complexions as each character is described, real skin texture"}}
        block = vcc_mod.authored_world_prompt_block(world, language="en", render_style="cartoon")
        self.assertTrue(block.endswith(rs.US_TEXT["IMAGE_STYLE_BLOCK_EN"]))
        self.assertNotIn("real skin texture", block)
        self.assertNotIn("game-poster", block)

    def test_culture_lock_english_line(self):
        import bootstrap_identity_cards as bic
        gc = {"dialogue_language": "en", "visual_culture_contract": {"profile_id": "EN01", **US_VCC,
                                                                     "story_world": "a small Southern town"}}
        contract, block = bic.culture_lock_for("E01", gc)
        self.assertEqual(contract["render_style"], "anime")
        self.assertEqual(contract["anime_look"], US)
        self.assertEqual(contract["image_texture"], rs.US_TEXT["IMAGE_TEXTURE_EN"])
        self.assertIn("Japanese anime look or big anime eyes", contract["forbidden_influences"])
        self.assertTrue(block.endswith(rs.US_TEXT["IMAGE_STYLE_BLOCK_EN"]))
        self.assertNotIn("live-action", contract["image_texture"])
        # one config key on the box is enough
        _write(Path(self._tmp.name) / "qingshan.json", {"project": {"render_style": "cartoon", "language": "en-US"}})
        plain = {"dialogue_language": "en", "visual_culture_contract": {"profile_id": "EN01"}}
        contract, block = bic.culture_lock_for("E01", plain, render_style=rs.resolve_runtime("E01"))
        self.assertEqual(contract["anime_look"], US)
        self.assertTrue(block.endswith(rs.US_TEXT["IMAGE_STYLE_BLOCK_EN"]))

    def test_identity_views_and_sheet(self):
        import bootstrap_identity_cards as bic
        import character_reference_sheet as crs
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prompts = tmp / "prompts"
            prompts.mkdir()
            (prompts / "E01-CHAR-BILL.txt").write_text("【人物身份基准卡】Bill\n构图：全身\n", encoding="utf-8")
            plates = tmp / "plates"
            plates.mkdir()
            (plates / "E01_CHAR-BILL_tsk_abcdefgh12.png").write_bytes(b"base plate")
            subject = {"subject_id": "CHAR-BILL", "kind": "CHARACTER", "canonical_name": "Bill",
                       "card_deliverables": ["FULL_BODY_STANDING", "FRONT_NEUTRAL_HEADSHOT"]}
            gc = {"dialogue_language": "en", "visual_culture_contract": {"profile_id": "EN01", **US_VCC}}
            plan, _, _ = bic.build_plan([subject], {}, episode="E01", prompt_dir=prompts,
                                        gate_report_path=tmp / "gate.json", authorization_ref="R", plates_dir=plates,
                                        generation_contract=gc, render_style="anime")
            rows = {row["id"]: row for row in plan["new_asset_groups"]}
            view = Path(rows["CHAR-BILL__FRONT_NEUTRAL_HEADSHOT"]["prompt_file"]).read_text(encoding="utf-8")
            self.assertIn(rs.US_TEXT["SAME_IDENTITY_CLAUSE_ZH"], view)
            self.assertNotIn(rs.LIVE_SKIN_FINISH_ZH, view)
            self.assertEqual(rows["CHAR-BILL"]["visual_culture_contract"]["anime_look"], US)
        entity = {"character_id": "CHAR-BILL", "english_name": "Bill", "appearance_en": "Red hair, freckles."}
        sheet = crs.sheet_prompt(entity, render_style="anime", anime_look=US)
        self.assertIn(rs.US_TEXT["SHEET_REFERENCE_CLAUSE_ZH"], sheet)
        self.assertIn(rs.US_TEXT["IMAGE_STYLE_BLOCK_ZH"], sheet)
        self.assertNotIn(rs.LIVE_SKIN_FINISH_ZH, sheet)
        self.assertEqual(crs.sheet_prompt(entity, render_style="anime"), crs.sheet_prompt(entity, render_style="anime",
                                                                                          anime_look=JP))

    def test_asset_requirements(self):
        import build_episode_asset_requirements as bear
        vcc = {**vcc_mod.DEFAULT_CONTRACT,
               "palette_system": {**vcc_mod.DEFAULT_CONTRACT["palette_system"], "skin": "自然肤色，保留真实皮肤纹理"}}
        style = bear.style_block(vcc, "anime", anime_look=US)
        self.assertIn(f"质感：{rs.US_TEXT['IMAGE_TEXTURE_ZH']}", style)
        self.assertIn(rs.US_TEXT["IMAGE_STYLE_BLOCK_ZH"], style)
        self.assertNotIn("真实皮肤纹理", style)
        row = {"asset_id": "CHAR-BILL", "specification": {"canonical_name": "Bill", "apparent_age_range": "30-40",
                                                          "sex": "male", "appearance_ch1": "red hair"}}
        body, _ = bear.character_prompt(row, "a brown suit", style)
        self.assertNotIn(rs.LIVE_SKIN_FINISH_ZH, body)  # an anime-family style block, any look
        self.assertNotIn("皮肤真实感", body)
        loc = {"asset_id": "LOC-CAVE", "label": "Cave",
               "specification": {"lighting_variants_required": ["day"], "spatial_topology": "cave",
                                 "scene_states": [{"time_id": "DAY", "weather": "clear"}],
                                 "key_fixed_elements": ["fire pit"]}}
        loc_body, _ = bear.location_prompt(loc, {"global_space_map_id": "G"}, {"room_id": "R"}, style, "anime",
                                           anime_look=US)
        self.assertIn(rs.US_TEXT["LOCATION_OUTPUT_ZH"], loc_body)
        self.assertNotIn("实拍", loc_body)

    def test_keyframe_block_and_still(self):
        import build_keyframe_manifest as bkm
        import scene_location_still as sls
        contract = {**vcc_mod.DEFAULT_CONTRACT, **US_VCC,
                    "palette_system": {**vcc_mod.DEFAULT_CONTRACT["palette_system"],
                                       "skin": "natural complexions as each character is described, real skin texture"}}
        block = bkm.visual_culture_block(contract, shot_scale="MEDIUM_CLOSE_UP", people=True)
        self.assertIn(f"质感：{rs.US_TEXT['IMAGE_TEXTURE_ZH']}", block)
        self.assertNotIn("real skin texture", block)
        self.assertNotIn(rs.LIVE_SKIN_FINISH_ZH, block)
        self.assertNotIn("皮肤真实感", block)
        still = sls.first_still_prompt({"location_id": "L", "location_words": "cave"}, anime=True, anime_look=US)
        self.assertIn(rs.US_TEXT["LOCATION_OUTPUT_ZH"], still)
        self.assertNotIn("Photographic", still)
        self.assertEqual(sls.angle_common(False), sls.ANGLE_COMMON)
        self.assertNotIn("photorealistic film still", sls.angle_common(True))

    def test_prompt_batch_frame_line(self):
        from tools import compile_episode_parallel_prompt_batch as batch
        self.assertEqual(batch.anime_frame_line(), batch.ANIME_FRAME_LINE)
        self.assertEqual(batch.anime_frame_line(JP), batch.ANIME_FRAME_LINE)
        self.assertEqual(batch.anime_frame_line(US), rs.US_TEXT["PROMPT_BATCH_FRAME_EN"])


# --------------------------------------------------------------------------- H3
class H3Sites(_EmptyRuntime):
    def _unit(self, style: bool = True, director: bool = True):
        from tools.tests.test_h3_director_prompt_v2 import fixture
        unit, plan = fixture(style=style, director=director)
        unit["visual_culture_contract"] = {**(unit.get("visual_culture_contract") or {}), **US_VCC}
        return unit, plan

    def test_v1_prompt(self):
        from tools.h3_provider_prompt_renderer import render_h3_prompt
        unit, plan = self._unit(style=False, director=False)
        text, receipt = render_h3_prompt(unit, plan)
        self.assertEqual(receipt["status"], "PASS")
        self.assertIn(rs.US_TEXT["H3_GENRE"], text)
        self.assertIn("\n" + rs.US_TEXT["H3_ART_STYLE_LINE"] + "\n", text)
        self.assertIn("Japanese anime style, big anime eyes, photorealistic, live-action, 3D CGI", text)
        self.assertNotIn("live-action short drama", text)
        self.assertNotIn("2D anime short drama", text)
        self.assertNotIn("Japanese TV anime", text)
        self.assertNotIn("real materials", text)
        self.assertEqual(_named_shows(text), set())

    def test_v2_director_prompt(self):
        from tools.h3_provider_prompt_renderer import render_h3_prompt
        unit, plan = self._unit()
        text, receipt = render_h3_prompt(unit, plan)
        self.assertEqual(receipt["status"], "PASS")
        self.assertIn("Art style: original American adult animated-sitcom 2D TV cartoon", text)
        self.assertIn("Japanese anime style, big anime eyes", text)
        self.assertNotIn("Japanese TV anime", text)
        self.assertNotIn("cel shading)", text)

    def test_finish_negatives(self):
        from tools import h3_director_prompt_v2 as v2
        from tools import h3_provider_prompt_renderer as h3
        self.assertEqual(h3.anime_finish_negative(), h3.ANIME_FINISH_NEGATIVE)
        self.assertEqual(h3.anime_finish_negative(JP), h3.ANIME_FINISH_NEGATIVE)
        self.assertIn("flat matte cartoon colours", h3.anime_finish_negative(US))
        self.assertEqual(v2.anime_finish_never(JP), v2.ANIME_FINISH_NEVER)
        self.assertIn("cartoon", v2.anime_finish_never(US))
        self.assertEqual(rs._JP_EXTRA["ANIME_FINISH_NEGATIVE"], h3.ANIME_FINISH_NEGATIVE)
        self.assertEqual(rs._JP_EXTRA["ANIME_FINISH_NEVER"], v2.ANIME_FINISH_NEVER)

    def test_world_lock_and_rescue(self):
        from tools import h3_provider_prompt_renderer as h3
        from tools.minimax_h3_prompt_compiler import compile_h3_english_machine_audio_rescue_prompt as rescue
        unit = {"unit_id": "E01-VU-001", "dialogue_language": "en", "visual_culture_contract": dict(US_VCC)}
        lock = h3.h3_visual_culture_block(unit)
        self.assertNotIn("real materials", lock)
        self.assertNotIn("anime line art", lock)
        base = {"reference_images": [{"path": "a.png"}], "ordered_prompt_specs": [{"dialogue": "Bill：Hello"}],
                "duration_seconds": 5, "dialogue_language": "en", "visual_culture_contract": dict(US_VCC)}
        text = rescue(base)
        self.assertTrue(text.startswith(rs.US_TEXT["H3_RESCUE_HEADER"]))
        self.assertIn(rs.US_TEXT["H3_RESCUE_STYLE"], text)
        self.assertNotIn("LIVE_ACTION", text)


# --------------------------------------------------------------------------- review / notes / poster
class ReviewSites(_EmptyRuntime):
    def test_questionnaires_same_keys_cartoon_wording(self):
        base = {"plate_is_photographic_not_illustrated": {"enum": ["PASS", "FAIL"]}, "other": {"enum": ["PASS"]}}
        for kind in ("identity", "keyframe", "video_q2"):
            jp = rs.style_questionnaire(kind, base, "anime", JP)
            us = rs.style_questionnaire(kind, base, "anime", US)
            self.assertEqual(list(jp), list(us), kind)
            for key in jp:
                self.assertEqual(jp[key].get("enum"), us[key].get("enum"), key)
                self.assertEqual(jp[key].get("maps_to"), us[key].get("maps_to"), key)
            question = us[rs.VLM_IDENTITY_QUESTION]["question"]
            for word in ("2D cartoon design", "skin tone", "body shape", "outline weight", "face design"):
                self.assertIn(word, question)
            self.assertNotIn("eye colour", question)
            if kind != "video_q2":
                self.assertIn("not Japanese anime", us[rs.ART_STYLE_QUESTION]["question"])
        self.assertIn("skin tone", rs.style_questionnaire("identity", base, "anime", US)
                      [rs.CAST_DISTINCT_QUESTION]["question"])
        self.assertIs(rs.style_questionnaire("identity", base, "live_action", US), base)

    def test_final_review_anti_ai(self):
        import final_audience_review as far
        self.assertEqual(far.dimension_questions("anime"), far.dimension_questions("anime", JP))
        us = far.dimension_questions("anime", US)
        self.assertEqual(set(us), set(far.dimension_questions("anime")))
        self.assertIn("flat 2D cartoon stylization", us["anti_ai"])
        self.assertIn("toward photoreal, 3D or Japanese anime", us["anti_ai"])
        self.assertEqual(far.dimension_questions("live_action", US), far.dimension_questions("live_action"))

    def test_codex_note(self):
        import nalu_craft_standard as craft
        us = craft.codex_section(ROOT, render_style="anime", anime_look=US)
        self.assertIn(rs.US_TEXT["CODEX_NOTE_ZH"], us)
        self.assertIn('anime_look="us_tv_cartoon"', us)
        self.assertLessEqual(len(us), craft.MAX_CODEX_SECTION_CHARS)
        self.assertEqual(craft.codex_section(ROOT, render_style="anime"),
                         craft.codex_section(ROOT, render_style="anime", anime_look=JP))
        self.assertEqual(craft.codex_section(ROOT), craft.codex_section(ROOT, anime_look=US))

    def test_poster(self):
        from tools import series_poster as sp
        ident = {"title": "T", "genre": "comedy", "style": "", "synopsis": "Two crooks kidnap a boy.",
                 "render_style": "anime"}
        refs = [{"role": "LEAD", "path": "a.png"}]
        jp = sp.build_art_prompt(ident, refs)
        self.assertTrue(jp.startswith(rs.POSTER_OPENING_EN))
        self.assertIn("the anime character in reference image 1", jp)
        us = sp.build_art_prompt({**ident, "anime_look": US}, refs)
        self.assertTrue(us.startswith(rs.US_TEXT["POSTER_OPENING_EN"]))
        self.assertIn("the cartoon character in reference image 1", us)
        self.assertIn("ABSOLUTELY NO TEXT", us)
        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp) / "qingshan.json", {"project": {"render_style": "cartoon"}})
            self.assertEqual(sp.poster_render_style({}, Path(tmp)), "anime")
            self.assertEqual(sp.poster_anime_look({}, Path(tmp)), US)


# --------------------------------------------------------------------------- gates / leaks unchanged
class GatesUnchanged(_EmptyRuntime):
    def test_cartoon_is_anime_everywhere(self):
        from tools import human_realism_prompt_contract as hr
        from tools import push_in_compensation as pic
        for value in ("anime", "cartoon", "us_tv_cartoon", "美式动画"):
            self.assertFalse(hr.applies(value), value)
            self.assertFalse(pic.applies(value), value)
        self.assertTrue(hr.applies("live_action"))
        self.assertTrue(pic.applies(None))
        self.assertEqual(rs.vlm_identity_failures({rs.VLM_IDENTITY_QUESTION: "PASS"}), [])
        self.assertEqual(rs.not_applicable_measurement("INSIGHTFACE_COSINE_V1")["decision"], "NOT_APPLICABLE")

    def test_exemplar_profile_normalises_cartoon(self):
        from tools.collective_learning import authoring
        with tempfile.TemporaryDirectory() as tmp:
            _write(Path(tmp) / "qingshan.json", {"project": {"render_style": "cartoon"}})
            self.assertEqual(authoring.episode_profile(Path(tmp), "E01")["render_style"], "anime")

    def test_tail_normalize_skips_skin_highlights_for_anime(self):
        import nalu_pipeline as pipe
        calls = []
        fake = types.ModuleType("tail_frame_normalize")
        fake.HIGHLIGHT_FLAG = "NALU_TAIL_HIGHLIGHT_SUPPRESS"
        fake.companion_paths = lambda final: (final.with_suffix(".raw.png"), final.with_suffix(".json"))
        fake.normalize_tail_frame = lambda *a, **k: calls.append(k) or {"status": "NORMALIZED"}
        saved = sys.modules.get("tail_frame_normalize")
        sys.modules["tail_frame_normalize"] = fake
        orig_anchor, orig_start = pipe.tail_normalize_anchor, pipe.unit_start_keyframe
        pipe.tail_normalize_anchor = lambda ctx, uid: None
        pipe.unit_start_keyframe = lambda ctx, uid: None
        try:
            pipe._tail_normalize(types.SimpleNamespace(render_style="anime"), "VU-001", Path("a.png"), Path("b.png"))
            pipe._tail_normalize(types.SimpleNamespace(render_style="live_action"), "VU-001", Path("a.png"),
                                 Path("b.png"))
        finally:
            pipe.tail_normalize_anchor, pipe.unit_start_keyframe = orig_anchor, orig_start
            if saved is not None:
                sys.modules["tail_frame_normalize"] = saved
            else:
                sys.modules.pop("tail_frame_normalize", None)
        self.assertEqual(calls[0]["env"]["NALU_TAIL_HIGHLIGHT_SUPPRESS"], "0")
        self.assertNotIn("env", calls[1])

    def test_compile_grouped_stamp(self):
        # the grouped compiler stamps the look through render_style.stamp (only us_tv_cartoon adds a key)
        source = (ROOT / "tools" / "compile_grouped_seedance_manifest.py").read_text(encoding="utf-8")
        self.assertIn("--anime-look", source)
        self.assertIn("_rs.stamp(vc, _rs.ANIME", source)


if __name__ == "__main__":
    unittest.main()
