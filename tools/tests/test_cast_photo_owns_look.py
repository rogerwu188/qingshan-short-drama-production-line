"""CAST_PHOTO_OWNS_LOOK_V1: a ROAN cast photo owns the card's hair and expression (声音的钥匙, 2027-01-02)."""
import importlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'lines/nalu/runtime/tools'))

look = importlib.import_module('cast_photo_look')

# the card the 声音的钥匙 writer produced for a woman whose photo shows a loose bun and a soft smile
CARD = (
    "【人物身份基准卡】主播（CHAR-LEAD）\n表观年龄 25-29；性别 female\n"
    "外貌（原著第一章）：与提供的照片一致——成年女性，齐肩深色直发，发尾整齐落在肩线，额头完整露出，"
    "头发顺直贴合头侧，不要短发、卷发或高马尾，眼尾略长，鼻梁直，嘴唇薄，下颌线清楚\n"
    "服装：素面深灰工作夹克，里面一件白色圆领衫\n\n"
    "建立 主播（CHAR-LEAD）的身份基准卡：正面中性表情、无动作、直立、目视镜头\n\n"
    "构图：单人，纯净中性灰底，无环境。\n身份锁定要素必须清晰可辨：脸型骨骼、发型、眼型、肤色、体型。\n\n"
    "【视觉文化档案】VCC-X\n画幅：9:16 竖构图。\n"
)


class CastPhotoOwnsLook(unittest.TestCase):
    def test_hair_leaves_the_appearance_line_face_and_build_stay(self):
        text = look.photo_card_text(CARD)
        line = next(l for l in text.splitlines() if l.startswith('外貌'))
        for hair in ('齐肩', '直发', '发尾', '头发', '马尾'):
            self.assertNotIn(hair, line)
        for face in ('成年女性', '额头完整露出', '眼尾略长', '鼻梁直', '嘴唇薄', '下颌线清楚'):
            self.assertIn(face, line)
        self.assertIn('服装：素面深灰工作夹克', text)  # wardrobe stays with the card

    def test_expression_follows_the_photo_and_block_closes_the_prompt(self):
        text = look.photo_card_text(CARD + "【返工修正（上一版审核未通过，本版逐条改正）】\n- 本版必须：真实照片质感。\n")
        self.assertNotIn('中性表情', text)
        self.assertIn(look.PHOTO_EXPRESSION_ZH, text)
        self.assertTrue(text.rstrip().endswith(look.PHOTO_LOOK_BLOCK_ZH))  # after the redo block
        self.assertIn('浅笑', look.PHOTO_LOOK_BLOCK_ZH)
        self.assertEqual(look.photo_card_text(text), text)  # idempotent

    def test_view_prompt_of_a_photo_card_drops_neutral_expression(self):
        mod = importlib.import_module('bootstrap_identity_cards')
        base = look.photo_card_text(CARD)
        photo_view = mod.view_prompt_text(base, 'FRONT_NEUTRAL_HEADSHOT',
                                          reference_clause=mod.SAME_IDENTITY_PLUS_SOURCE_CLAUSE_PHOTO)
        self.assertNotIn('中性表情', photo_view)
        self.assertIn('中性灰底', photo_view)  # the grey backdrop is not an expression
        plain_view = mod.view_prompt_text(CARD, 'FRONT_NEUTRAL_HEADSHOT', reference_clause=mod.SAME_IDENTITY_CLAUSE)
        self.assertIn('中性表情', plain_view)  # a designed (non-photo) character keeps the neutral card

    def test_redo_findings_about_hair_expression_or_the_photo_are_not_corrections(self):
        # the two review rounds that drove 声音的钥匙's cards away from the photo
        corrections = [
            {"finding": "appearance_matches_script",
             "sentence": "本版必须：脸、发型、体型和标志特征严格按上文人物描述，任何一处都不得与之矛盾。"},
            {"finding": "APPEARANCE_HAIR_MISMATCH",
             "sentence": "上一版：身份牌中的发型为高位盘发或发髻，和合同要求的齐肩深色直发不一致。。本版必须改正这一点。"},
            {"finding": "REALISM_DIGITAL_SOURCE",
             "sentence": "上一版：随附主播来源图具有明显塑料般平滑皮肤。本版必须改正这一点。"},
            {"finding": "NOT_NEUTRAL_EXPRESSION", "sentence": "上一版：不是中性表情，带微笑。本版必须改正这一点。"},
            {"finding": "wardrobe_matches_bible", "sentence": "上一版：夹克是黑色。本版必须：服装严格按上文服装描述。"},
        ]
        out = look.photo_corrections(corrections)
        self.assertEqual([c["finding"] for c in out], ["appearance_matches_script", "wardrobe_matches_bible"])
        self.assertIn('参考照片', out[0]["sentence"])
        self.assertNotIn('严格按上文人物描述', out[0]["sentence"])
        self.assertEqual(look.photo_corrections(corrections[1:4]), [])

    def test_review_expectations_point_hair_at_the_photo(self):
        exp = look.review_expectations({"appearance": "成年女性，齐肩深色直发，鼻梁直", "sex": "female"})
        self.assertNotIn('齐肩', exp["appearance"])
        self.assertIn('鼻梁直', exp["appearance"])
        self.assertIn('OPERATOR_SOURCE_REFERENCE', exp["appearance"])
        self.assertIn('hairstyle', exp["source_photo_rule"])
        self.assertEqual(exp["sex"], "female")

    def test_photo_source_lookup_is_anchored_on_the_full_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'CHAR-LEADX__SOURCE_PHOTO.webp').write_bytes(b'x')
            self.assertIsNone(look.photo_source_for('CHAR-LEAD', root))
            (root / 'CHAR-LEAD__SOURCE_PHOTO.webp').write_bytes(b'y')
            self.assertEqual(look.photo_source_for('CHAR-LEAD', root).name, 'CHAR-LEAD__SOURCE_PHOTO.webp')
            self.assertIsNone(look.photo_source_for('CHAR-LEAD', root / 'missing'))
            self.assertFalse(look.is_photo_path(root / 'CHAR-LEAD.png'))


class PipelineRedo(unittest.TestCase):
    def test_hair_only_rejection_of_a_photo_card_is_not_a_redo_away_from_the_photo(self):
        import json
        from types import SimpleNamespace
        from unittest import mock
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
        np_ = importlib.import_module('nalu_pipeline')
        rev = importlib.import_module('redo_prompt_revision')
        item = {"item_id": "CHAR-LEAD", "verdict": "REJECT", "failed_answers": ["appearance_matches_script"],
                "defects": [{"code": "APPEARANCE_HAIR_MISMATCH", "severity": "P1",
                             "question": "appearance_matches_script",
                             "description": "身份牌中的发型为高位盘发或发髻，和合同要求的齐肩深色直发不一致"}]}
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            prompts = tmp / "pre" / "prompts"
            prompts.mkdir(parents=True)
            card = prompts / "E01-CHAR-LEAD.txt"
            card.write_text(CARD, encoding="utf-8")
            plan = tmp / "plan.json"
            plan.write_text(json.dumps({"new_asset_groups": [{"id": "CHAR-LEAD", "prompt_file": str(card)}]}))
            plates = tmp / "plates"
            plates.mkdir()
            (plates / "E01_CHAR-LEAD_tsk_abcdefgh123.png").write_bytes(b"p")
            sources = tmp / "character_sources"
            sources.mkdir()
            review = tmp / "review_submitted.json"
            review.write_text(json.dumps({"items": [item]}), encoding="utf-8")
            ctx = SimpleNamespace(p=SimpleNamespace(prompt_dir=prompts, identity_plan=plan, identity=tmp,
                                                    identity_harvest_dir=plates,
                                                    scope={"character_sources": str(sources)}),
                                  episode="E01", say=lambda *_a: None)
            patches = (mock.patch.object(np_, "latest_submitted_review", return_value=(review, {"items": [item]})),
                       mock.patch.object(np_, "_identity_order_texts", return_value=[]))
            (sources / "CHAR-LEAD__SOURCE_PHOTO.webp").write_bytes(b"photo")
            with patches[0], patches[1]:
                out = np_.s3_identity_redo_revisions(ctx, {})
            self.assertEqual(out["rows"], {"CHAR-LEAD": "PHOTO_OWNED_FINDINGS_ONLY"})
            self.assertIsNone(rev.identity_redo_for(prompts, "CHAR-LEAD"))
            self.assertTrue(any(plates.glob("*.png")))  # nothing parked, nothing re-bought
            # the same finding on a designed (non-photo) character still redoes as before
            (sources / "CHAR-LEAD__SOURCE_PHOTO.webp").unlink()
            with patches[0], patches[1]:
                out = np_.s3_identity_redo_revisions(ctx, {})
            self.assertEqual(out["rows"], {"CHAR-LEAD": rev.CHANGED})


if __name__ == '__main__':
    unittest.main()
