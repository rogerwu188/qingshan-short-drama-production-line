"""READABLE_FACE_PRECHECK_V1 (焚骨宴 E09 S5, 2026-12-11): a free, deterministic text check of every keyframe request
before the paid image call.  E09's four first keyframes were rejected at Q1; three on IDENTITY_REFERENCE_COMPARISON_
UNCERTAIN (pure profiles / bowed heads).  Their requests said 「侧身朝向对方」「跪」「伏在」 for identity-locked people
with no readable-face line.  Face-hiding wording about an identity-critical person is rewritten into a readable
three-quarter face; a face-away pose gets the READABLE_FACES_V1 line when the request has none for that person;
anything else is an advisory.  A deliberate back view (OTS / declared profile) is never touched.  Never a gate."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines/nalu/runtime/tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_keyframe_manifest as bkm  # noqa: E402

BLOCKING = {"characters": [{"character_id": "CHAR-ASHI", "character": "阿拾"},
                           {"character_id": "CHAR-CHENQI", "character": "陈七"},
                           {"character_id": "CHAR-HOUYE", "character": "沈彻"}]}
BINDINGS = [{"role": "character", "entity_id": c} for c in ("CHAR-ASHI", "CHAR-CHENQI", "CHAR-HOUYE")]
SPEC = {"cast": [{"character_id": "CHAR-ASHI", "face_visibility": "FRONT_FACE_VISIBLE"},
                 {"character_id": "CHAR-CHENQI"}, {"character_id": "CHAR-HOUYE"}]}
#: the E09-S03-01 first request's entry-state line (device .11, keyframe_prompt_batch_planned/fe18763b9e...)
E09_S03_01 = ("起始状态（逐项照画，人物侧身朝向所看的人或物、不看镜头）：阿拾站在库房门前的石阶下，侧身朝向陈七，视线落在陈七，"
              "不看镜头；陈七被松开手，跪在阿拾侧后，侧身朝向阿拾，视线落在阿拾，不看镜头；沈彻站在石阶最上一级，侧身朝向阿拾，"
              "视线落在阿拾，不看镜头；残签在阿拾.袖口\n")


def precheck(prompt, spec=SPEC, blocking=BLOCKING, bindings=BINDINGS):
    return bkm.readable_face_precheck(prompt, spec, blocking, bindings, "E09-S03-01-KEYFRAME-V1")


class ReadableFacePrecheckTest(unittest.TestCase):
    def test_e09_first_request_gets_the_readable_faces_line(self):
        out, rows = precheck(E09_S03_01)
        self.assertEqual({(r["character_id"], r["action"]) for r in rows},
                         {(c, "READABLE_FACES_ADDED") for c in ("CHAR-ASHI", "CHAR-CHENQI", "CHAR-HOUYE")})
        self.assertIn("脸：", out)
        self.assertIn("three-quarter", out)
        self.assertTrue(out.startswith(E09_S03_01.rstrip("\n")))      # the entry pose itself is unchanged
        self.assertTrue(all(r["advisory"].startswith("READABLE_FACE_PRECHECK:E09-S03-01-KEYFRAME-V1:") for r in rows))

    def test_a_request_that_already_has_the_line_is_left_alone(self):
        prompt = E09_S03_01 + bkm.readable_faces_line(SPEC, BLOCKING) + "\n"
        self.assertEqual(precheck(prompt), (prompt, []))

    def test_face_hiding_wording_is_rewritten_to_three_quarter(self):
        out, rows = precheck("人物：阿拾背对镜头站在门前；沈彻纯侧脸看向阿拾\n")
        self.assertIn("阿拾半侧身、脸四分之三转向镜头站在门前", out)
        self.assertIn("沈彻四分之三侧脸看向阿拾", out)
        self.assertEqual(sorted((r["character_id"], r["reason"], r["action"]) for r in rows),
                         [("CHAR-ASHI", "BACK_TO_CAMERA", "REWRITTEN"), ("CHAR-HOUYE", "PURE_PROFILE", "REWRITTEN")])
        out, rows = precheck("Ashi stands in pure profile; 阿拾 in pure profile by the door\n")
        self.assertIn("阿拾 in three-quarter view toward the camera", out)

    def test_no_safe_rewrite_is_an_advisory_only(self):
        out, rows = precheck("阿拾用袖子遮住脸，站在门后\n")
        self.assertEqual(out, "阿拾用袖子遮住脸，站在门后\n")
        self.assertEqual([(r["reason"], r["action"]) for r in rows], [("FACE_HIDDEN", "ADVISORY")])
        self.assertEqual(rows[0]["advisory"], "READABLE_FACE_PRECHECK:E09-S03-01-KEYFRAME-V1:CHAR-ASHI:FACE_HIDDEN:遮住脸")

    def test_deliberate_back_view_of_a_non_identity_critical_person_is_respected(self):
        spec = {"cast": [{"character_id": "CHAR-ASHI", "face_visibility": "OTS_LISTENER"},
                         {"character_id": "CHAR-HOUYE"}]}
        ots = ("过肩前景：阿拾（CHAR-ASHI）背对镜头位于前景画面边缘，只露出阿拾的后脑与一侧肩膀（阿拾 is seen from behind "
               "in the foreground; the face is never shown）\n")
        self.assertEqual(precheck(ots, spec=spec), (ots, []))
        # a person with no identity plate in this request is not identity-critical either
        self.assertEqual(precheck("陈七背对镜头\n", bindings=BINDINGS[:1]), ("陈七背对镜头\n", []))
        self.assertEqual(bkm.identity_critical_characters(spec, BLOCKING, BINDINGS),
                         {"CHAR-CHENQI": "陈七", "CHAR-HOUYE": "沈彻"})

    def test_engine_guard_text_and_cheek_texture_never_match(self):
        guard = bkm.readable_faces_line(SPEC, BLOCKING)
        for text in ("皮肤：阿拾两侧脸颊质感不完全均匀\n", "阿拾的脸不是纯侧脸、后脑或低头遮住的脸\n",
                     "沈彻面部清楚可辨，不缩小或遮挡面部\n", guard + "\n"):
            self.assertEqual(precheck(text), (text, []), text)


if __name__ == "__main__":
    unittest.main()
