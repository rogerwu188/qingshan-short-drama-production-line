"""H3_SIX_SECTION_V1 (tools/h3_six_section.py): H3 prompts written by a model, read by another, off by default.

No network and no key: the two models are scripted.  The golden digests were taken on the engine before this change
(ccc7a9f5), so "off" is compared with what that engine planned and sent, not with itself.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT, Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hero_props  # noqa: E402
import test_hopsapi_video_transport as transport  # noqa: E402
import test_long_take_fight as fights  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402
from tools import h3_six_section as six  # noqa: E402

GOLDEN_PLANS = {"L01_E02": "1059deb7068c2ff0f0e00be17e42aa5382df4273eea9b07a22d27161fb36b77e", "L02_E04": "f7f86639f7126fca190751dfa766f5ac06b7cc058909ee0c69d0e7115b9e08fb", "L02_E06": "06ba7271bd8340ae462aa37c646e272f8237ba23169ae13a14f4b985fdf4ac26", "L03_E03": "b2544fd8bf38c0eb1b2905d8c1e8d04bda2a53e79e30ce0cd618c1d3bb339720"}
GOLDEN_REQUEST = "d2507d2e99574f68fd92fb84e903e92c86245e9767ea3f4b623093bd79867733"
OFF = {six.ENV: "", "NALU_RUNTIME_ROOT": "", "QINGSHAN_CONFIG": ""}

LINE = "名分民女不争。"
COMPILED = ("subject_definitions:\n<Subject 1> is Ashi.\n\nsummary:\n[x] y\n\nretention_analysis:\nz\n\n"
            "detailed_description:\nThe target video is a live-action drama.\n"
            f"[Shot 1] She says, <d>[Chinese] {LINE}</d>\n[Shot 2] At 00:02.500, the shot cuts to the judge.\n\n"
            "overall_soundscape:\nWind.\n\nnon_diegetic_music:\nN/A\n")


def six_text(words: str = LINE, cut: str = "00:02.500", extra: str = "") -> str:
    return ("subject_definitions:\n<Subject 1> is the young woman whose face comes from <Picture 2>.\n"
            "<Subject 2> is the hall in <Picture 1>.\n<Picture 1> is the first frame of [Shot 1].\n"
            "<Audio 1> is the voice-timbre reference for <Subject 1> (S1).\n\n"
            "summary:\n[keyframe completion + reference generation] A short scene.\n\n"
            "retention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved - her face.\n\n"
            "detailed_description:\nLive-action drama.\n"
            f"[Shot 1] The shot begins from <Picture 1>. <Subject 1> (S1) says, <d>[Chinese] {words}</d>{extra}\n"
            f"[Shot 2] At {cut}, the shot cuts to <Subject 2>.\n\n"
            "overall_soundscape:\nWind.\n\nnon_diegetic_music:\nN/A\n")


class Scripted:
    """Answers in order; records every call."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, model, system, turns, *, episode, tool):
        self.calls.append({"model": model, "system": system, "turns": turns, "tool": tool})
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer, 1.0


def reading(*issues) -> str:
    return json.dumps({"film": "A woman speaks to a judge.", "issues": [
        {"severity": s, "where": "Shot 1", "problem": p, "suggestion": "say it"} for s, p in issues]})


class Base(transport.HopsapiTestBase):
    def setUp(self):
        super().setUp()
        from PIL import Image
        for i, path in enumerate(self.refs):
            Image.new("RGB", (90, 160), (40 * i, 80, 120)).save(path)
        env = mock.patch.dict(os.environ, {**OFF, "NALU_WORK_ROOT": str(self.root / "work"), "NALU_LLM_SPEND": "off"})
        env.start()
        self.addCleanup(env.stop)

    def unit(self, **extra) -> dict:
        task = self.task(duration=5)
        Path(task["prompt_file"]).write_text(COMPILED, encoding="utf-8")
        task["prompt_sha256"] = transport.video.sha256(Path(task["prompt_file"]))
        task.update({
            "reference_roles": ["ADMITTED_NEW_EVENT_ENTRY_STATE", "CHARACTER_IDENTITY_REFERENCE"],
            "provider_scope_projection": {"reference_identity_bindings": [
                {"reference_index": 2, "entity_id": "CHAR-ASHI", "binding_role": "IDENTITY"}]},
            "character_entities": [{"character_id": "CHAR-ASHI", "english_name": "Ashi", "gender": "女"}],
            "ordered_prompt_specs": [
                {"cast": [{"character_id": "CHAR-ASHI", "face_visibility": "FRONT_FACE_VISIBLE"}],
                 "action": {"primary_action": "阿拾说话", "start_state": "站着"}, "dialogue": LINE,
                 "role_semantic_disambiguation": {"dialogue_speaker_id": "CHAR-ASHI"}},
                {"cast": [], "action": {"primary_action": "杜推官抬头"}}],
            **extra})
        return task


class OffIsToday(Base):
    def request(self, task) -> str:
        fake = transport.FakeHops()
        self.submit(task, fake)
        body = fake.posts("/router/task/create")[0]["body"]
        tx = self.tx(task)
        seen = json.dumps([json.loads(body), sorted(tx),
                           tx["sent_prompt_sha256"], tx["sent_reference_sha256"], tx["request_content_fingerprint"]],
                          sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(re.sub(re.escape(str(self.root)), "", seen).encode()).hexdigest()

    def test_the_request_and_the_record_are_the_same_as_before_the_change(self):
        task = self.task(duration=5)  # the fixed PNG bytes of the transport tests
        for i, path in enumerate(self.refs):
            path.write_bytes(transport.PNG + bytes([i]))
        task["reference_sha256"] = [transport.video.sha256(p) for p in self.refs]
        with mock.patch.dict(os.environ, {"NALU_H3_SEED_MODE": "off"}):  # H3_SEED_V1 draws a new number per take
            self.assertEqual(self.request(task), GOLDEN_REQUEST)
        self.assertFalse((self.root / "work").exists())

    def test_the_unit_plans_are_the_same_as_before_the_change(self):
        for tag, digest in GOLDEN_PLANS.items():
            got = hashlib.sha256(json.dumps(fights.rows(tag), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            self.assertEqual(got, digest, tag)

    def test_off_calls_no_model_and_unknown_values_are_off(self):
        def never(*_a, **_k):
            raise AssertionError("a model was called")
        for value in ("", "off", "gpt-7", "no"):
            with mock.patch.dict(os.environ, {six.ENV: value}):
                self.assertIsNone(six.prepare(self.unit(), COMPILED, llm=never))
                six.prewrite([(self.unit(), COMPILED)] * 2, llm=never)

    def test_the_prop_card_text_is_unchanged(self):
        card = {"description_en": "A straight sword with a black scabbard, black cloth on the hilt."}
        self.assertEqual(hero_props.card_description(card), card["description_en"])


class Writing(Base):
    def run_write(self, *answers, **extra):
        llm = Scripted(*answers)
        return six.write(self.unit(**extra), COMPILED, model=six.SOL, llm=llm), llm

    def test_writer_then_reader_then_revision(self):
        fix = json.dumps({"edits": [{"old": "The shot begins from <Picture 1>.",
                                     "new": "The shot begins from <Picture 1>, her right hand on the desk."}]})
        out, llm = self.run_write(six_text(), reading(("wrong", "which hand?")), fix, reading())
        self.assertEqual(out["status"], "PASS")
        self.assertIn("her right hand on the desk", out["prompt"])
        self.assertEqual([c["model"] for c in llm.calls], [six.SOL, six.SOL_READER, six.SOL, six.SOL_READER])
        told = json.dumps([p.get("text") for _r, ps in llm.calls[1]["turns"] for p in ps], ensure_ascii=False)
        self.assertNotIn("Facts of this clip", told)  # the reader has the prompt and the pictures, nothing else
        self.assertEqual(out["credits"], 4.0)

    def test_at_most_two_readings_then_it_goes(self):
        fix = json.dumps({"edits": []})
        out, llm = self.run_write(six_text(), reading(("wrong", "a")), fix, reading(("wrong", "b")), fix)
        self.assertEqual((out["status"], len(llm.calls)), ("PASS", 5))

    def test_a_still_stretch_is_sent_back_like_an_error(self):
        still = json.dumps({"film": "They hold.", "issues": [], "still": [
            {"from_s": 0.0, "to_s": 3.0, "what": "blades pressed", "suggestion": "she tears free"}]})
        out, llm = self.run_write(six_text(), still, json.dumps({"edits": []}), reading())
        told = llm.calls[2]["turns"][-1][1][0]["text"]
        self.assertIn("stands still for 3.0 s", told)
        self.assertIn("she tears free", told)
        short = json.dumps({"film": "x", "issues": [], "still": [{"from_s": 1, "to_s": 1.8, "what": "a look"}]})
        out, llm = self.run_write(six_text(), short)
        self.assertEqual(len(llm.calls), 2)

    def test_a_reader_that_fails_does_not_stop_the_prompt(self):
        out, _ = self.run_write(six_text(), RuntimeError("HTTP_500"))
        self.assertEqual(out["status"], "PASS")

    def test_small_slips_are_put_right_by_code(self):
        out, _ = self.run_write(six_text("名分民女不争", "00:02.600"), reading())
        self.assertIn(f"<d>[Chinese] {LINE}</d>", out["prompt"])
        self.assertIn("[Shot 2] At 00:02.500", out["prompt"])

    def test_wrong_words_never_go_out(self):
        bad = six_text("名分民女要争。")
        out, llm = self.run_write(bad, bad, bad)
        self.assertEqual((out["status"], len(llm.calls)), ("FALLBACK", 3))

    def test_each_exact_rule(self):
        rules = dict(lines=[("Chinese", LINE)], cuts=[2.5], pictures=2, audios=1, duration=5.0)
        self.assertEqual(six.check(six_text(), **rules), [])
        for text, part in ((six_text().replace("<Picture 2>", "<Picture 3>"), "<Picture N>"),
                           (six_text().replace("<Audio 1>", "the voice"), "<Audio N>"),
                           (six_text(extra=" <Subject 9> nods."), "undefined"),
                           (six_text(cut="00:04.000"), "Cut times"),
                           (six_text(extra=" 她按住纸。"), "English"),
                           (six_text(extra=" CHAR-ASHI nods."), "English"),
                           (six_text(extra=" x" * 6000), "limit"),
                           (six_text().replace("The shot begins from <Picture 1>.", ""), "first sentence"),
                           (six_text().replace("is the first frame of [Shot 1]", "shows the room"), "first sentence"),
                           (six_text().replace("summary:\n", ""), "summary")):
            self.assertTrue(any(part in f for f in six.check(text, **rules)), part)

    def test_the_line_is_not_repeated_in_the_acting_direction(self):
        line = [("English", "Sit down before he lets you sit, Sam.")]
        text = "She says, <d>[English] Sit down before he lets you sit, Sam.</d>"
        self.assertEqual(six.spoken_in_direction("Her voice is low and slow. " + text, line), [])
        self.assertTrue(six.spoken_in_direction(text + ' She leaves "sit" hanging.', line))
        self.assertTrue(six.spoken_in_direction("She tells him to sit down before he leaves. " + text, line))
        self.assertEqual(six.spoken_in_direction('A sign reads "B 4827". ' + text, line), [])
        self.assertEqual(six._unquoted('slows, landing the stress on "money"'), "slows, landing the stress on the key word")

    def test_corrections_reach_the_writer_and_not_as_an_appended_block(self):
        task = {"h3_redo_revision": {"sentences": ["The door stays shut."]}, "h3_burn_retry": 1,
                "h3_final_fix": {"sentence": "Skin is matte."}}
        out, llm = self.run_write(six_text(), reading(), **task)
        facts = out["facts"]["corrections_from_the_last_take"]
        self.assertEqual((facts[0], facts[-1], len(facts)), ("The door stays shut.", "Skin is matte.", 3))
        self.assertNotIn("The door stays shut.", out["prompt"])

    def test_floor_plans_state_frames_and_a_second_sheet_are_not_sent(self):
        refs = six.references({
            "reference_images": ["/w/nalu/E1/k.png", "/w/a.png", "/w/b.png", "/w/space_map_assets/GSM.png", "/w/tail.png", "/w/loc.png"],
            "reference_roles": ["X", "CHARACTER_IDENTITY_REFERENCE", "CHARACTER_IDENTITY_REFERENCE", "SCENE_LOCATION_REFERENCE",
                                "PREVIOUS_REAL_TAIL_STATE_AUTHORITY", "SCENE_LOCATION_REFERENCE"],
            "provider_scope_projection": {"reference_identity_bindings": [
                {"reference_index": 2, "entity_id": "CHAR-A"}, {"reference_index": 3, "entity_id": "CHAR-A"}]}})
        self.assertEqual([r["source_index"] for r in refs], [1, 2, 6])

    def test_one_picture_of_the_place_goes_along_the_side_the_cut_turns_to(self):
        def unit(angles, faces):
            return {"reference_images": ["/k.png", "/a.png", "/L_LOCATION_STILL.png", "/L_ANGLE_SIDE.png"],
                    "reference_roles": ["X", "CHARACTER_IDENTITY_REFERENCE", "SCENE_LOCATION_REFERENCE", "SCENE_ANGLE_PLATE"],
                    "scene_chunk": {"angles": angles}, "ordered_prompt_specs": [
                        {"cast": [{"character_id": f, "face_visibility": "FRONT_FACE_VISIBLE"}]} for f in faces]}
        for angles, faces, sent in ((["MASTER"], "A", [1, 2, 3]), (["MASTER", "MASTER"], "AA", [1, 2, 3]),
                                    (["MASTER", "SIDE"], "AA", [1, 2, 4]), (["MASTER", "MASTER"], "AB", [1, 2, 3])):
            self.assertEqual([r["source_index"] for r in six.references(unit(angles, faces))], sent)


class Submitting(Base):
    def go(self, task, llm, writer=six.SOL):
        fake = transport.FakeHops()
        module = transport.video.h3_six_section  # the submitter's own import
        with mock.patch.dict(os.environ, {six.ENV: writer}), mock.patch.object(
                module, "prepare", lambda t, c, _p=module.prepare: _p(t, c, llm=llm)):
            self.submit(task, fake)
        return json.loads(fake.posts("/router/task/create")[0]["body"])["input"], self.tx(task)

    def test_the_written_prompt_is_sent_and_the_task_stays_as_it_was(self):
        task = self.unit()
        sent, tx = self.go(task, Scripted(six_text(), reading()))
        self.assertTrue(sent["prompt"].startswith("subject_definitions:\n<Subject 1> is the young woman"))
        self.assertEqual(tx["prompt_sha256"], task["prompt_sha256"])
        self.assertEqual(tx["sent_prompt_sha256"], hashlib.sha256(sent["prompt"].encode()).hexdigest())
        record = json.loads(Path(tx["h3_six_section"]["record"]).read_text(encoding="utf-8"))
        self.assertEqual((record["writer"], record["compiled_prompt"], record["credits"]), (six.SOL, COMPILED, 2.0))
        self.assertEqual(len(record["rounds"][0]["reader_film"]) > 0, True)

    def test_a_failed_call_sends_the_compiled_prompt(self):
        sent, tx = self.go(self.unit(), Scripted(RuntimeError("HTTP_503")))
        self.assertEqual(sent["prompt"], COMPILED)
        self.assertNotIn("h3_six_section", tx)

    def test_a_second_entry_is_free_and_a_redo_is_written_again_from_the_last_prompt(self):
        with mock.patch.dict(os.environ, {six.ENV: six.SOL}):
            first = six.prepare(self.unit(), COMPILED, llm=Scripted(six_text(), reading()))
            again = six.prepare(self.unit(), COMPILED, llm=Scripted())
            self.assertEqual(first["prompt"], again["prompt"])
            redo = Scripted(six_text(extra=" The door stays shut."), reading())
            got = six.prepare(self.unit(h3_redo_revision={"sentences": ["The door stays shut."]}),
                              COMPILED + "Redo.\n", llm=redo)
            self.assertIn("door stays shut", got["prompt"])
            asked = "\n".join(p.get("text", "") for p in redo.calls[0]["turns"][0][1])
            self.assertIn("The prompt of the last take", asked)

    def test_the_episode_cap_returns_to_the_compiled_prompt(self):
        task = self.unit()
        folder = self.root / "work" / "E10" / "preproduction" / "six_section"
        folder.mkdir(parents=True)
        (folder / "x__1.json").write_text(json.dumps({"credits": 999}))
        with mock.patch.dict(os.environ, {six.ENV: six.OPUS}):
            self.assertIsNone(six.prepare(task, COMPILED, llm=Scripted()))


class Planning(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        env = mock.patch.dict(os.environ, {six.ENV: six.SOL, "NALU_RUNTIME_ROOT": str(self.root / "rt"),
                                           "NALU_WORK_ROOT": str(self.root / "work"), "QINGSHAN_CONFIG": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_fight_clips_hold_at_most_two_actions_and_keep_every_shot(self):
        for tag in ("L02_E04", "L02_E06", "L01_E02"):
            rows = fights.rows(tag)
            self.assertTrue(all(len(r["shot_ids"]) <= 2 for r in rows if r.get(hc.EXCHANGE_FIELD)), tag)
            with mock.patch.dict(os.environ, {six.ENV: ""}):
                before = fights.rows(tag)
            self.assertEqual([s for r in rows for s in r["shot_ids"]], [s for r in before for s in r["shot_ids"]])
            for r in rows:
                if r.get(hc.LONG_TAKE_FIELD):  # two actions in 5 s: 8 s of them was filmed as a held pose
                    self.assertEqual((r["request_seconds"], round(sum(r["seconds"]), 1)), (5, 5.0))

    def test_the_script_is_timed_with_the_shorter_fight_clips(self):
        import screenplay_compile as sc
        shots = fights.shots_of("L02_E04")
        planned = sum(r["content_seconds"] for r in fights.rows("L02_E04"))
        got = sc.cut_runtime_estimate(shots, unit_model="SCENE_CHUNK")["estimated_cut_seconds"]
        self.assertAlmostEqual(got, planned, delta=0.2)

    @staticmethod
    def shot(people, scale="MEDIUM", front="CHAR-A"):
        return {"prompt_spec": {"camera_plan": {"shot_scale": scale, "camera_side": "AXIS_A"},
                                "cast": [{"character_id": c, "face_visibility": "FRONT" if c == front else "BACK"}
                                         for c in people]}}

    def test_only_the_same_picture_continues_on_the_last_frame(self):
        a = self.shot(["CHAR-A", "CHAR-B"])
        self.assertTrue(six.same_view(a, self.shot(["CHAR-B", "CHAR-A"])))
        for other in (self.shot(["CHAR-A"]), self.shot(["CHAR-A", "CHAR-B"], "CLOSE_UP"),
                      self.shot(["CHAR-A", "CHAR-B"], front="CHAR-B")):
            self.assertFalse(six.same_view(a, other))

    def test_an_episode_already_planned_keeps_its_plan(self):
        plan = self.root / "work" / "E07" / "preproduction" / "E07_VIDEO_UNIT_GROUPING_PLAN_V1.json"
        plan.parent.mkdir(parents=True)
        plan.write_text("{}")
        self.assertFalse(six.episode_planning("E07"))
        self.assertTrue(six.episode_planning("E08"))
        later = self.root / "work" / "E08" / "preproduction" / "E08_VIDEO_UNIT_GROUPING_PLAN_V1.json"
        later.parent.mkdir(parents=True)
        later.write_text("{}")
        self.assertTrue(six.episode_planning("E08"))  # decided once

    def test_the_prop_card_shows_the_sword_alone(self):
        card = {"description_en": "A straight sword with a jet-black scabbard, black cloth on the hilt."}
        text = hero_props.card_description(card, one_object=True)
        self.assertTrue(text.startswith("A straight sword, black cloth on the hilt."))


class DeliveryNote(unittest.TestCase):
    def test_unquoted_words_of_the_line_leave_the_note(self):
        # 0430 E01 VU-011, 2026-12-16
        note = six._without_line_words("A faint ironic brightness on good chair, then remember falls into a softer private register.",
                                       [("English", "The good chair. I remember.")])
        self.assertEqual(note, "A faint ironic brightness on the words, then the words falls into a softer private register.")
        self.assertEqual(six._without_line_words("The pitch rises at the end.", [("English", "I sit at the table.")]),
                         "The pitch rises at the end.")


if __name__ == "__main__":
    unittest.main()
