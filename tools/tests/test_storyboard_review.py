"""PRE_VIDEO_STORYBOARD_REVIEW_V1 + LOCATION_SPECIFICITY_V1 (line owner 2026-11-30, 1205 E18).

E18's S01 / S03 were "LOC-CAR · stationary passenger car" with four people; the cut drew a car, a minivan and a city
bus inside one scene and S01-06 had Matilda "step onto the roadside" inside the interior scene.  Fixture: the real
E18 contract trimmed to those two scenes (fixtures/storyboard_e18).

Covers: the text checks (ambiguous vehicle place, an action that leaves the interior), the S1 screenplay checks
(integrity codes), the script review's places list and questionnaire, the storyboard review end to end with a fake
VLM and a fake image editor (repair -> swap in -> re-check; a failed re-check reverts; reuse; no key; budget cap),
the S5 wiring and the final-review items.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "skills" / "nalu-claude-code" / "scripts", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import location_specificity as ls  # noqa: E402
import screenplay_checks as spk  # noqa: E402
import script_review as sr  # noqa: E402
import storyboard_review as sbr  # noqa: E402

FIXTURE = ROOT / "tools" / "tests" / "fixtures" / "storyboard_e18" / "E18_GENERATION_CONTRACT_v1.json"


def contract() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def png(path: Path, color: tuple[int, int, int]) -> Path:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (90, 160), color).save(path)
    return path


class LocationSpecificityTest(unittest.TestCase):
    def test_e18_passenger_car_is_ambiguous(self):
        self.assertEqual(["VEHICLE_TYPE_UNSPECIFIED", "INTERIOR_EXTERIOR_UNSPECIFIED", "SEATS_UNSPECIFIED"],
                         ls.ambiguity("stationary passenger car", people=4))

    def test_concrete_vehicle_and_non_vehicles_pass(self):
        self.assertEqual([], ls.ambiguity("Bryson's grey five-seat SUV, interior, rear bench", people=4))
        self.assertEqual([], ls.ambiguity("布莱森的灰色五座SUV车内", people=4))
        for place in ("Great Hall", "Amelia's suburban backyard", "car park behind the mall", "train station",
                      "停车场", "妖皇宫正殿"):
            self.assertEqual([], ls.ambiguity(place, people=5), place)

    def test_leaving_the_interior(self):
        self.assertEqual("steps onto the roadside", ls.leaves_place(
            "Matilda steps onto the roadside, folds at the waist, and takes three measured breaths"))
        self.assertTrue(ls.leaves_place("Matilda gets out of the car"))
        self.assertTrue(ls.leaves_place("白桃推门下车"))
        self.assertEqual("", ls.leaves_place("Bryson unlocks the front passenger door and steps aside."))

    def test_e18_scene_findings(self):
        rows = ls.scene_findings(contract()["screenplay_v1"]["scenes"])
        kinds = [(r["kind"], r["scene_id"], r.get("shot_id")) for r in rows]
        self.assertIn(("AMBIGUOUS", "E18-S01", None), kinds)
        self.assertIn(("LEAVES_PLACE", "E18-S01", "E18-S01-06"), kinds)


class ScreenplayChecksTest(unittest.TestCase):
    def test_location_codes(self):
        codes = spk.location_checks(contract())
        self.assertIn("LOCATION_AMBIGUOUS:LOC-CAR:VEHICLE_TYPE_UNSPECIFIED+INTERIOR_EXTERIOR_UNSPECIFIED+"
                      "SEATS_UNSPECIFIED", codes)
        self.assertIn("LOCATION_JUMP_IN_SCENE:E18-S01:E18-S01-06", codes)
        self.assertTrue({"LOCATION_AMBIGUOUS", "LOCATION_JUMP_IN_SCENE"} <= spk.INTEGRITY_CODES)
        self.assertIn("five-seat", spk.FIXES["LOCATION_AMBIGUOUS"])

    def test_integrity_under_screenplay_v1(self):
        c = contract()
        if not (spk.active(c) and spk.screenplay(c)):
            self.skipTest("fixture not stamped BILI_V1 / SCREENPLAY_V1")
        out = spk.evaluate(c)
        self.assertTrue(any(code.startswith("LOCATION_AMBIGUOUS:") for code in out["integrity"]), out)
        self.assertIn("LOCATION_JUMP_IN_SCENE", out["fixes"])

    def test_concrete_description_clears_it(self):
        c = contract()
        for scene in c["screenplay_v1"]["scenes"]:
            scene["location_description"] = "Bryson's grey five-seat SUV, interior, rear bench"
            scene["lines"] = [ln for ln in scene["lines"] if "roadside" not in str(ln.get("text"))]
        self.assertEqual([], spk.location_checks(c))


class ScriptReviewTest(unittest.TestCase):
    def test_places_section_names_the_place_and_the_leads(self):
        text = sr.places_section({"LOC-CAR": "L1"}, contract())
        self.assertIn("## Places", text)
        self.assertIn("L1: stationary passenger car", text)
        self.assertIn("VEHICLE_TYPE_UNSPECIFIED", text)
        self.assertIn("steps onto the roadside", text)
        self.assertEqual("", sr.places_section({}, contract()))
        self.assertEqual("", sr.places_section({"LOC-CAR": "L1"}, {}))

    def test_anonymise_returns_the_location_labels(self):
        out = sr.anonymise("pre\n## E18-S01｜LOC-CAR｜日\ntext\n## E18-S02｜LOC-BBQ｜日\n")
        self.assertEqual({"LOC-CAR": "L1", "LOC-BBQ": "L2"}, out["location_labels"])

    def test_questionnaire_asks_places_and_continuity(self):
        import vlm_review_protocol as vrp
        q = vrp.QUESTIONNAIRES["script_review"]
        self.assertIn("places_concrete_and_stable", q)
        self.assertIn("story_continuity_holds", q)
        rules = " ".join(vrp._script_reviewer_contract()["rules"])
        self.assertIn("continuity", rules)


class FakePost:
    """generateContent: the first call is the review, the next the re-check."""

    def __init__(self, review: dict, recheck: dict | None = None, status: int = 200):
        self.answers = [review, recheck or {"shots": []}]
        self.calls: list[dict] = []
        self.status = status

    def __call__(self, url, body, headers, timeout):
        payload = json.loads(body)
        self.calls.append(payload)
        if self.status != 200:
            return self.status, b'{"error": "nope"}'
        answer = self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]
        return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
                                "usageMetadata": {"promptTokenCount": 9000, "candidatesTokenCount": 1500,
                                                  "thoughtsTokenCount": 1000}}).encode()


class FakeGenerate:
    """scene_location_still.generate_one stand-in: lands a green image and records the references."""

    def __init__(self):
        self.calls: list[dict] = []

    def __call__(self, job, registry, *, out_path, reference_paths, prompt, **kwargs):
        self.calls.append({"job": job, "refs": [str(r) for r in reference_paths], "prompt": prompt,
                           "task_key": kwargs.get("task_key")})
        png(Path(out_path), (0, 200, 0))
        return {"location_id": job["location_id"], "status": "READY", "task_id": f"t{len(self.calls)}",
                "cost_credits": 1.2}


class FakeClient:
    PROVIDER_HOPSAPI = "hopsapi"

    @staticmethod
    def resolve_image_provider():
        return {"provider": "hopsapi"}


def e18_review(bus_shots=("E18-S01-01", "E18-S01-02"), reference="E18-S01-03") -> dict:
    ids = [s["shot_id"] for s in contract()["shots"]]
    shots = []
    for sid in ids:
        bad = sid in bus_shots
        shots.append({"shot": sid, "ok": not bad, "classes": ["LOCATION_MISMATCH"] if bad else [],
                      "severity": "P1" if bad else "P3", "seen": "city bus interior, rows of seats" if bad else "car",
                      "fix": "make it the grey five-seat car interior of the reference" if bad else ""})
    return {"scenes": [{"scene": "S01", "place_seen": "car and bus", "consistent": False, "reference_shot": reference},
                       {"scene": "S03", "place_seen": "car", "consistent": True, "reference_shot": "E18-S03-01"}],
            "shots": shots,
            "continuity": [{"shots": ["E18-S03-01", "E18-S03-02"], "class": "STORY_CONTINUITY", "severity": "P1",
                            "note": "Joshua should be outside the window, he sits inside"}]}


class StoryboardReviewRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.kf = self.root / "keyframes"
        for i, row in enumerate(contract()["shots"]):
            png(self.kf / f"{row['shot_id']}-keyframe-v1.png", (200, 10 + i, 10))
        self.preprod = self.root / "preproduction"
        self.env = {"HOPSAPI_API_KEY": "k", "NALU_ENGINE_ROOT": str(self.root),
                    "NALU_STORYBOARD_PHYSICS_CHECK": "off"}  # physics pass: own test below

    def tearDown(self):
        self.tmp.cleanup()

    def run_review(self, post, generate=None, env=None):
        return sbr.run(episode="E18", editorial={}, contract=contract(), keyframe_dir=self.kf, preprod=self.preprod,
                       engine_root=self.root, environ=env or self.env, post=post, client=FakeClient(),
                       generate=generate or FakeGenerate(), sleep=lambda s: None)

    def test_collect_reads_the_storyboard(self):
        board = sbr.collect({}, contract(), self.kf)
        self.assertEqual(13, len(board["shots"]))
        first = board["shots"][0]
        self.assertEqual(("E18-S01", "stationary passenger car"), (first["scene_id"], first["place"]))
        self.assertIn("Matilda", first["cast"])
        self.assertTrue(any(r["kind"] == "LEAVES_PLACE" for r in board["text_leads"]))
        prompt = sbr.review_prompt(board)
        self.assertIn("LOCATION_MISMATCH", prompt)
        self.assertIn("steps onto the roadside", prompt)

    def test_repairs_swap_in_and_keep_the_original(self):
        post = FakePost(e18_review(), {"shots": [{"shot": "E18-S01-01", "ok": True, "note": "car now"},
                                                 {"shot": "E18-S01-02", "ok": True, "note": "car now"}]})
        gen = FakeGenerate()
        before = sbr.sha256_file(self.kf / "E18-S01-01-keyframe-v1.png")
        record = self.run_review(post, gen)
        self.assertEqual("REVIEWED", record["status"])
        self.assertEqual(["E18-S01-01", "E18-S01-02"], [r["shot_id"] for r in record["repairs"]])
        self.assertEqual({"REPAIRED"}, {r["outcome"] for r in record["repairs"]})
        # image 1 = the shot, image 2 = the scene's reference frame
        self.assertTrue(gen.calls[0]["refs"][0].endswith("E18-S01-01-keyframe-v1.png"))
        self.assertTrue(gen.calls[0]["refs"][1].endswith("E18-S01-03-keyframe-v1.png"))
        self.assertIn("do not copy its people", gen.calls[0]["prompt"])
        self.assertTrue(gen.calls[0]["task_key"].startswith("storyboard_repair__"))
        after = sbr.sha256_file(self.kf / "E18-S01-01-keyframe-v1.png")
        self.assertNotEqual(before, after)
        backup = self.preprod / "storyboard_review" / "originals" / "E18-S01-01-keyframe-v1.png"
        self.assertEqual(before, sbr.sha256_file(backup))
        # the continuity break is left for the final review
        self.assertEqual(["STORY_CONTINUITY"], record["remaining"][0]["classes"])
        self.assertEqual(2, len(post.calls))
        self.assertLessEqual(record["credits"]["total"], sbr.DEFAULT_BUDGET)
        # once per episode
        again = self.run_review(FakePost({}))
        self.assertTrue(again["reused"])

    def test_failed_recheck_reverts(self):
        post = FakePost(e18_review(bus_shots=("E18-S01-01",)),
                        {"shots": [{"shot": "E18-S01-01", "ok": False, "note": "still a bus"}]})
        before = sbr.sha256_file(self.kf / "E18-S01-01-keyframe-v1.png")
        record = self.run_review(post)
        self.assertEqual("REVERTED", record["repairs"][0]["outcome"])
        self.assertEqual(before, sbr.sha256_file(self.kf / "E18-S01-01-keyframe-v1.png"))
        self.assertIn("E18-S01-01", [r.get("shot_id") for r in record["remaining"]])

    def test_a_failing_reference_falls_back_to_a_passing_frame(self):
        review = e18_review()
        review["scenes"][0]["reference_shot"] = "E18-S01-01"  # a failing frame is not a reference
        gen = FakeGenerate()
        self.run_review(FakePost(review), gen)
        self.assertTrue(gen.calls[0]["refs"][1].endswith("E18-S01-03-keyframe-v1.png"))

    def test_no_passing_frame_no_repair(self):
        s01 = tuple(s["shot_id"] for s in contract()["shots"] if s["scene_id"] == "E18-S01")
        gen = FakeGenerate()
        record = self.run_review(FakePost(e18_review(bus_shots=s01)), gen)
        self.assertEqual([], gen.calls)
        self.assertEqual("REVIEWED", record["status"])

    def test_budget_caps_the_repairs(self):
        bus = tuple(s["shot_id"] for s in contract()["shots"][:9] if s["shot_id"] != "E18-S01-03")
        gen = FakeGenerate()
        record = self.run_review(FakePost(e18_review(bus_shots=bus)), gen, env={**self.env, sbr.BUDGET_ENV: "5"})
        self.assertLessEqual(len(gen.calls), 3)
        self.assertEqual(len(gen.calls), record["repair_cap_images"])
        gen = FakeGenerate()
        self.assertLessEqual(len(sbr.plan_repairs(sbr.normalise_review(e18_review(bus_shots=bus),
                                                                        sbr.collect({}, contract(), self.kf)),
                                                   sbr.collect({}, contract(), self.kf), max_images=99)), 8)

    def test_no_key_and_http_error_never_block(self):
        record = self.run_review(FakePost({}), env={"NALU_ENGINE_ROOT": str(self.root / "nowhere"),
                                                    "NALU_RUNTIME_ROOT": str(self.root / "nowhere")})
        self.assertEqual("SKIPPED_NO_KEY", record["status"])
        self.assertTrue(record["remaining"])  # the text leads still reach the final review
        (self.preprod / "storyboard_review" / "E18_STORYBOARD_REVIEW.json").unlink()
        record = self.run_review(FakePost({}, status=500))
        self.assertEqual("REVIEW_FAILED", record["status"])

    def test_disabled(self):
        record = self.run_review(FakePost({}), env={**self.env, sbr.MODE_ENV: "off"})
        self.assertEqual("DISABLED", record["status"])


class GenerateOneReferencesTest(unittest.TestCase):
    def test_reference_paths_are_sent_and_bound(self):
        import scene_location_still as sls

        class Hops:
            class HopsapiNotCharged(Exception):
                pass

        class Client:
            MODEL = "gpt-image-2"
            hops = Hops

            def __init__(self):
                self.refs = None

            def prepare_request(self, *, prompt, reference_paths, aspect_ratio, task_key):
                self.refs = reference_paths
                return {"payload": {}, "resolution": "1K"}

            def intent_fields(self, prepared):
                return {}

            def create_image_task(self, payload):
                raise Hops.HopsapiNotCharged("declined")

        with tempfile.TemporaryDirectory() as d:
            a, b = png(Path(d) / "a.png", (1, 2, 3)), png(Path(d) / "b.png", (4, 5, 6))
            client = Client()
            row = {"location_id": "E18-S01-01", "scene_ids": ["E18-S01"], "source_shot_id": "E18-S01-01",
                   "source_keyframe": str(a), "source_keyframe_sha256": sls.sha256_file(a)}
            out = sls.generate_one(row, {}, client=client, engine_root=Path(d), out_dir=Path(d), episode="E18",
                                   reference_paths=[a, b], task_key="storyboard_repair__x")
            self.assertEqual("SUBMIT_DECLINED", out["status"])
            self.assertEqual([str(a), str(b)], client.refs)
            tx = next((Path(d) / "workflow" / "tasks").rglob("*.json"))
            self.assertEqual([sls.sha256_file(a), sls.sha256_file(b)],
                             json.loads(tx.read_text())["reference_image_sha256s"])


class FinalReviewItemsTest(unittest.TestCase):
    def test_gemini_classes(self):
        import gemini_review_passes as grp
        self.assertIn("QA-LOCATION-CONSISTENCY", grp.pass_classes("B"))
        self.assertIn("QA-STORY-CONTINUITY", grp.pass_classes("D"))
        prompt = grp.build_pass_prompt("B", duration=100.0, context={"scenes": [
            {"scene": "S01", "start": 0.0, "end": 30.0, "cast": ["角色A"], "where": "grey five-seat SUV, interior"}]})
        self.assertIn("QA-LOCATION-CONSISTENCY", prompt)
        self.assertIn("grey five-seat SUV", prompt)

    def test_shot_place_prefers_the_authored_words(self):
        import gemini_review_passes as grp
        self.assertEqual("grey five-seat SUV, interior", grp._shot_place(
            {"prompt_spec": {"space": {"location": "LOC-CAR", "location_en": "grey five-seat SUV, interior"}}}))
        self.assertEqual("car", grp._shot_place({"location_id": "LOC-CAR"}))

    def test_final_fix_records_never_redoes(self):
        import final_fix_round as ffr
        self.assertEqual("CONTINUITY", ffr.ITEM_KIND["QA-LOCATION-CONSISTENCY"])
        self.assertEqual("STORY", ffr.ITEM_KIND["QA-STORY-CONTINUITY"])
        self.assertNotIn("CONTINUITY", ffr.PAID_KINDS)
        self.assertNotIn("STORY", ffr.PAID_KINDS)

    def test_must_check_items_and_measurement(self):
        import nalu_qa_defect_checklist as qdc
        self.assertIn("QA-LOCATION-CONSISTENCY", qdc.ITEM_IDS)
        self.assertIn("QA-STORY-CONTINUITY", qdc.ITEM_IDS)
        record = {"status": "REVIEWED", "repairs": [{"shot_id": "E18-S01-01", "outcome": "REPAIRED"}],
                  "remaining": [{"shot_id": "E18-S01-05", "classes": ["LOCATION_MISMATCH"], "severity": "P1",
                                 "seen": "bus"},
                                {"shots": ["E18-S03-01", "E18-S03-02"], "classes": ["STORY_CONTINUITY"],
                                 "severity": "P1", "seen": "inside vs outside"}]}
        m = qdc.measure_storyboard_review(record)
        self.assertEqual(["QA-LOCATION-CONSISTENCY", "QA-STORY-CONTINUITY"], [r["item_id"] for r in m["remaining"]])
        self.assertEqual(["E18-S01-01"], m["repaired_shots"])
        found = qdc._measured_findings({"storyboard_review": m})
        self.assertEqual({"QA-LOCATION-CONSISTENCY", "QA-STORY-CONTINUITY"}, {f["item_id"] for f in found})
        self.assertEqual("RECORDED", qdc.routing("QA-LOCATION-CONSISTENCY"))
        self.assertEqual({}, qdc.measure_storyboard_review(None))

    def test_codex_reviewer_prompts_name_the_items(self):
        import codex_production as cp
        text = cp.reviewer_prompt("E18", Path("/r.json"), Path("/a.json"), "pid", "submit")
        self.assertIn("QA-LOCATION-CONSISTENCY", text)
        self.assertIn("QA-STORY-CONTINUITY", text)
        self.assertIn("Places", cp.script_reviewer_prompt("E18", Path("/r.json"), Path("/a.json"), "pid", "s", "t"))


class PipelineWiringTest(unittest.TestCase):
    def test_s5_runs_the_review_before_q1_and_never_blocks(self):
        src = (TOOLS / "nalu_pipeline.py").read_text(encoding="utf-8")
        body = src[src.index("def s5_finish_q1("):src.index("def s5_storyboard_review(")]
        self.assertLess(body.index("s5_storyboard_review(ctx, res)"), body.index("q1 = s5_q1(ctx, res)"))
        fn = src[src.index("def s5_storyboard_review("):src.index("def s5_scene_location_stills(")]
        self.assertIn('sid="S5"', fn)
        self.assertIn("except Exception", fn)
        self.assertIn("DONE_STATES", fn)


class CompileCarriesThePlaceTest(unittest.TestCase):
    def test_space_carries_the_location_words(self):
        import screenplay_compile as spc
        fixture = ROOT / "tools" / "tests" / "fixtures" / "screenplay_en_e25"
        out = spc.compile_files(fixture, "E25")
        c = out.get("contract") or out
        spaces = [s["prompt_spec"]["space"] for s in c["shots"]]
        self.assertTrue(all(sp.get("location_en") == "Great Hall" for sp in spaces), spaces[:1])
        scene = c["screenplay_v1"]["scenes"][0]
        self.assertEqual("Great Hall", scene["location_name"])


if __name__ == "__main__":
    unittest.main()


def test_impossible_frame_is_a_repairable_state_class_without_a_ledger():
    import storyboard_review as sbr
    assert "IMPOSSIBLE_FRAME" in sbr.CLASSES and "IMPOSSIBLE_FRAME" in sbr.REPAIRABLE
    assert "PHYSICS" in sbr.review_prompt({"scenes": {}, "text_leads": []})
    row = {"shot_id": "S1-01", "classes": ["IMPOSSIBLE_FRAME"], "place": "room",
           "fix": "his fingers close around the scroll on the shelf"}
    prompt = sbr.repair_prompt(row, row["fix"])
    assert "nothing floats" in prompt and "starting moment" not in prompt
    board = {"shots": [{"shot_id": "S1-01", "scene_id": "S1", "place": "room", "keyframe": "k.png",
                        "keyframe_sha256": "x"}], "scenes": {"S1": {}}}
    review = {"shots": {"S1-01": {"ok": False, "classes": ["IMPOSSIBLE_FRAME"], "severity": "P0", "fix": "f"}},
              "scenes": {}}
    assert [r["shot_id"] for r in sbr.plan_repairs(review, board, max_images=2)] == ["S1-01"]


def test_physics_pass_flags_unnatural_arm_and_floating_prop():
    import storyboard_review as sbr
    with tempfile.TemporaryDirectory() as tmp:
        shots = []
        for i in range(3):
            p = Path(tmp) / f"k{i}.png"
            png(p, (100, 10 * i, 10))
            shots.append({"shot_id": f"S1-0{i}", "keyframe": str(p)})
        answers = iter([
            {"hands": [{"owner": "man", "path": "from behind his back to the shelf", "natural": False}],
             "props": [], "impossible": True, "problem": "arm from behind his back", "fix": "arm in front"},
            {"hands": [{"owner": "man", "path": "down to the table", "natural": True}],
             "props": [{"prop": "scroll", "support": "floating"}], "impossible": False},
            {"hands": [{"owner": "woman", "path": "lap", "natural": True}],
             "props": [{"prop": "mirror", "support": "surface"}], "impossible": False}])

        def call(parts):
            assert "trace it from the owner's shoulder" in parts[0]["text"]
            return {"status": "OK", "text": json.dumps(next(answers)), "credits": 0.1}

        found, credits = sbr.physics_findings(shots, call, {})
        assert sorted(found) == ["S1-00", "S1-01"] and credits == 0.3
        review = {"shots": {"S1-00": {"shot_id": "S1-00", "ok": True, "classes": [], "severity": "P3", "seen": "",
                                      "fix": ""}}}
        sbr.merge_physics(review, found)
        assert review["shots"]["S1-00"]["classes"] == ["IMPOSSIBLE_FRAME"]
        assert review["shots"]["S1-00"]["severity"] == "P0" and not review["shots"]["S1-01"]["ok"]
        assert sbr.physics_findings(shots, call, {sbr.PHYSICS_CHECK_ENV: "off"}) == ({}, 0.0)
