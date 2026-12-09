"""Codex / LLM cost cuts approved by the owner 2026-12-02 (cost study items 1, 3, 4):

1. codex_cache_relay.py -- a localhost relay that adds ``prompt_cache_retention: "24h"`` to Codex's /responses calls
   (fail-open, streams, never logs), wired into every ``codex exec`` launch only when it answers its health check;
3. llm_translate.py (English twins / H3 contracts on gpt-6-luna, sol fallback) and review_subthread.py (image reviews
   in a short separate Codex thread) instead of the producer's own thread;
4. the tick records the contract-fixed §5 orders / runs the translator itself and re-runs the stage.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (SCRIPTS, TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import codex_cache_relay as relay  # noqa: E402
import llm_translate  # noqa: E402

FAKE_CODEX = r"""#!/bin/sh
[ "$1" = "--version" ] && { echo "codex-cli 0.0-test"; exit 0; }
out=""; prev=""
for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
cat >/dev/null 2>&1 || true
echo '{"type":"thread.started","thread_id":"th-1"}'
echo '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}'
[ -n "$out" ] && printf '%s' "${FAKE_REPLY:-OK}" > "$out"
exit 0
"""


# ------------------------------------------------------------------------------------------------ 1. relay
class _Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen: list = []
    reject_field = False

    def log_message(self, *a):
        return

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        _Upstream.seen.append({"path": self.path, "body": json.loads(body or b"{}"),
                               "auth": self.headers.get("Authorization")})
        if _Upstream.reject_field and b"prompt_cache_retention" in body:
            msg = b'{"error":{"message":"Unknown parameter: prompt_cache_retention"}}'
            self.send_response(400)
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for i in range(3):
            chunk = f"data: {{\"n\": {i}}}\n\n".encode()
            self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")


class RelayTest(unittest.TestCase):
    def setUp(self):
        _Upstream.seen, _Upstream.reject_field = [], False
        self.up = ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
        threading.Thread(target=self.up.serve_forever, daemon=True).start()
        self.rl = relay.Relay(("127.0.0.1", 0), f"http://127.0.0.1:{self.up.server_address[1]}/v1")
        threading.Thread(target=self.rl.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.rl.server_address[1]}"

    def tearDown(self):
        for s in (self.rl, self.up):
            s.shutdown()
            s.server_close()

    def post(self, path, payload):
        req = urllib.request.Request(self.base + path, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Authorization": "Bearer sk-test", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()

    def test_inject_only_into_responses_posts(self):
        body = json.dumps({"model": "m", "input": []}).encode()
        out, did = relay.inject(body, "/v1/responses", "POST")
        self.assertTrue(did)
        self.assertEqual(json.loads(out)["prompt_cache_retention"], "24h")
        self.assertFalse(relay.inject(body, "/v1/models", "POST")[1])
        self.assertFalse(relay.inject(body, "/v1/responses", "GET")[1])
        self.assertFalse(relay.inject(b"not json", "/v1/responses", "POST")[1])
        kept = json.dumps({"prompt_cache_retention": "in_memory"}).encode()
        self.assertFalse(relay.inject(kept, "/v1/responses", "POST")[1])   # an explicit choice is never overridden

    def test_streams_through_with_the_field_and_the_auth_header(self):
        status, data = self.post("/v1/responses", {"model": "gpt-6.1-sol", "prompt_cache_key": "th-1", "stream": True})
        self.assertEqual(status, 200)
        self.assertEqual(data.count(b"data: "), 3)
        seen = _Upstream.seen[-1]
        self.assertEqual(seen["path"], "/v1/responses")
        self.assertEqual(seen["body"]["prompt_cache_retention"], "24h")
        self.assertEqual(seen["body"]["prompt_cache_key"], "th-1")
        self.assertEqual(seen["auth"], "Bearer sk-test")
        health = json.loads(urllib.request.urlopen(self.base + relay.HEALTH_PATH, timeout=5).read())
        self.assertEqual((health["injected"], health["fallbacks"]), (1, 0))
        self.assertNotIn("sk-test", json.dumps(health))

    def test_fails_open_when_the_provider_rejects_the_field(self):
        _Upstream.reject_field = True
        status, data = self.post("/v1/responses", {"model": "m"})
        self.assertEqual(status, 200)                       # retried without the field
        self.assertNotIn("prompt_cache_retention", _Upstream.seen[-1]["body"])
        self.assertFalse(self.rl.inject_on)                 # and stops injecting for the process
        self.post("/v1/responses", {"model": "m"})
        self.assertEqual(len(_Upstream.seen), 3)

    def test_fleet_status_reports_relay_counts_without_secrets(self):
        import fleet_sync  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(fleet_sync.codex_relay_status(root))              # never ran
            self.post("/v1/responses", {"model": "m"})
            state = relay.state_path(root)
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps({"port": self.rl.server_address[1], "version": relay.VERSION}))
            out = fleet_sync.codex_relay_status(root)
            self.assertEqual((out["up"], out["requests"], out["injected"], out["version"]), (True, 1, 1, "1"))
            self.assertNotIn("sk-test", json.dumps(out))
            self.rl.shutdown()
            self.rl.server_close()
            self.assertEqual(fleet_sync.codex_relay_status(root), {"up": False, "version": "1"})
            self.rl = relay.Relay(("127.0.0.1", 0), "http://127.0.0.1:9/v1")   # tearDown shuts a live one down
            threading.Thread(target=self.rl.serve_forever, daemon=True).start()

    def test_ensure_only_for_hopsapi_and_never_when_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(relay.ensure(Path(tmp), "https://relay.example/v1"))
            saved = os.environ.get(relay.ENV_SWITCH)
            os.environ[relay.ENV_SWITCH] = "off"
            try:
                self.assertIsNone(relay.ensure(Path(tmp), "https://hopsapi.com/v1"))
            finally:
                if saved is None:
                    os.environ.pop(relay.ENV_SWITCH, None)
                else:
                    os.environ[relay.ENV_SWITCH] = saved


# ------------------------------------------------------------------------------------------------ 3. translator
def _fake_post(replies):
    calls = []

    def post(url, body, headers, timeout):
        req = json.loads(body)
        calls.append(req["model"])
        text = replies.pop(0)(req) if replies else "{}"
        return 200, json.dumps({"choices": [{"message": {"content": text}}],
                                "usage": {"prompt_tokens": 1000, "completion_tokens": 200}}).encode()
    return post, calls


class TranslateTest(unittest.TestCase):
    def test_screenplay_twins_luna_first_sol_for_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            scripts = Path(tmp)
            rows = [{"key": f"k{i}", "field": "flow", "zh": f"他把碗推到桌边{i}"} for i in range(3)]
            (scripts / "E07_SCREENPLAY_EN_REQUEST.json").write_text(json.dumps(
                {"instruction": "literal", "instruction_by_field": {"flow": "in progress"}, "rows": rows,
                 "answer_schema": "nalu.screenplay_en.v1"}, ensure_ascii=False))
            (scripts / "E07_SCREENPLAY_EN.json").write_text(json.dumps({"rows": {"old": "kept"}}))
            luna = lambda req: json.dumps({"rows": {"k0": "He pushes the bowl to the table edge.", "k1": "他推碗"}})
            sol = lambda req: "```json\n" + json.dumps({"rows": {"k1": "He is pushing the bowl.",
                                                                 "k2": "He pushes the bowl away."}}) + "\n```"
            post, calls = _fake_post([luna, sol])
            client = llm_translate.Client("k", base_url="https://x/v1", episode="", post=post)
            out = llm_translate.translate_screenplay("E07", client, scripts=scripts)
            self.assertEqual(calls, ["gpt-6-luna", "gpt-6.1-sol"])   # only the failed rows go to sol
            self.assertEqual(out["status"], "OK")
            saved = json.loads((scripts / "E07_SCREENPLAY_EN.json").read_text())["rows"]
            self.assertEqual(saved["old"], "kept")
            self.assertEqual(set(saved), {"old", "k0", "k1", "k2"})
            self.assertNotRegex("".join(saved.values()), "[㐀-鿿]")

    def test_h3_contract_shape_is_validated_and_misses_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            ans = Path(tmp) / "E07_H3_ENGLISH_CONTRACTS.json"
            unit = {"answer_key": "VU-1@ab", "unit_id": "VU-1", "execution_semantics_sha256": "s1",
                    "source_digest": "d1", "source": {"beats": [{"primary_action": "拔剑"}]},
                    "english": {"beats": [{"primary_action": ""}], "identity_prop_fact": ""}}
            req = Path(tmp) / "E07_H3_ENGLISH_CONTRACTS.REQUEST.json"
            req.write_text(json.dumps({"answers_file": str(ans), "answers_schema": "nalu.h3_english_contracts.v1",
                                       "instructions": "translate", "units": [unit]}, ensure_ascii=False))
            wrong = lambda r: json.dumps({"units": {"VU-1@ab": {"english": {"beats": []}}}})   # wrong shape
            post, calls = _fake_post([wrong, wrong])
            out = llm_translate.translate_h3(req, llm_translate.Client("k", base_url="https://x/v1", episode="",
                                                                        post=post))
            self.assertEqual((out["status"], out["missing"]), ("PARTIAL", ["VU-1@ab"]))
            good = lambda r: json.dumps({"units": {"VU-1@ab": {"english": {
                "beats": [{"primary_action": "draws the sword"}], "identity_prop_fact": "a long sword"}}}})
            post, calls = _fake_post([good])
            out = llm_translate.translate_h3(req, llm_translate.Client("k", base_url="https://x/v1", episode="",
                                                                        post=post))
            self.assertEqual(out["status"], "OK")
            row = json.loads(ans.read_text())["units"]["VU-1@ab"]
            self.assertEqual((row["execution_semantics_sha256"], row["source_digest"]), ("s1", "d1"))


# ------------------------------------------------------------------------------------------------ tick (3 + 4)
class TickCostCutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home, self.runtime, self.engine = root / "home", root / "runtime", root / "engine"
        bindir = root / "bin"
        for d in (self.home, self.runtime / "credentials", self.engine / "skills/nalu-claude-code", bindir):
            d.mkdir(parents=True)
        (self.engine / "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md").write_text(
            "## 1. 绝对规则\n- 不写假 PASS\n## 4. S3→S7\n审核通用做法\n## 5. 质量\n", encoding="utf-8")
        (bindir / "codex").write_text(FAKE_CODEX)
        (bindir / "codex").chmod(0o755)
        self.saved = dict(os.environ)
        os.environ.update(HOME=str(self.home), NALU_RUNTIME_ROOT=str(self.runtime), NALU_ENGINE_ROOT=str(self.engine),
                          PATH=f"{bindir}:{os.environ['PATH']}")
        (self.runtime / "credentials/llm_provider.json").write_text(json.dumps(
            {"base_url": "https://relay.example/v1", "api_key": "sk-test-1234", "model": "gpt-6.1-sol"}))
        import codex_production
        self.cp = codex_production
        self.resumed, self.reruns = [], []
        self._patch("resume", lambda ep, msg: self.resumed.append(msg) or {"status": "STARTED"})
        self._patch("launch_paid_rerun",
                    lambda ep, a, b: self.reruns.append((ep, a, b)) or {"status": "STARTED", "pid": 1})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def _patch(self, name, fn):
        saved = getattr(self.cp, name)
        setattr(self.cp, name, fn)
        self.addCleanup(setattr, self.cp, name, saved)

    def start(self, reply, ep="E08"):
        os.environ["FAKE_REPLY"] = reply
        out = self.cp.start(ep)
        self.assertEqual(out["status"], "STARTED")
        try:
            os.waitpid(out["pid"], 0)
        except ChildProcessError:
            pass

    def waiting(self, ep="E08", stage="S7", stages=None, record=True):
        import paid_run_status as prs  # noqa: PLC0415
        self.start(f'等\nNALU_STATUS: {{"episode":"{ep}","state":"WAITING_REMOTE","stage":"{stage}"}}', ep)
        path = self.runtime / "runtime/pipeline_state" / f"{ep}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"stages": stages or {}}, ensure_ascii=False))
        if record:
            prs.record(self.runtime, ep, stage, stage, 1, "/x.log", time.time() - 2)

    def test_loudness_stop_is_recorded_and_rerun_without_codex(self):
        media = self.runtime / "final_levelled.mp4"
        media.write_bytes(b"x")
        self.waiting(stages={"S6": {"status": "PASS"}, "S7": {
            "status": "BLOCKED", "blockers": ["RELEASE_AUDIO_LEVELLING_FAILED"],
            "details": {"release_audio_loudness_acceptance_lookup": {
                "gate_id": "RELEASE-AUDIO-LOUDNESS", "failing": ["integrated_lufs:-19.2"], "media": str(media)}}}})
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": 9})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual(self.resumed, [])
        self.assertEqual(self.reruns, [("E08", "S7", "S7")])
        ep, gate, detectors, media_args, _ = orders[0]
        self.assertEqual((gate, detectors, media_args),
                         ("RELEASE-AUDIO-LOUDNESS", ["integrated_lufs:-19.2"], [f"integrated_lufs={media}"]))
        # the same stop again in this producer turn: the producer decides
        wait = {"action": "RESUME", "record": {"stage": "S7", "from": "S7", "until": "S7"}}
        session = self.cp.read_json(self.cp.run_dir("E08") / "session.json")
        self.assertIsNone(self.cp.mechanical_step("E08", session, wait))

    def test_s7_camera_and_audience_gate_orders_are_recorded_by_the_engine(self):
        # S7_GATE_ORDERS_NEEDED (Mac lines L02 E04 / L03 E03, 2026-12-09): §5 default-terms S7 gates, exact order
        import hashlib  # noqa: PLC0415
        cand = self.runtime / "E08_final_candidate_9x16.mp4"
        cand.write_bytes(b"cut")
        sha = hashlib.sha256(b"cut").hexdigest()
        needed = [{"gate_id": "FINAL-CUT-CAMERA-MOTION", "detectors": ["CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT:0.5"],
                   "media": [f"camera_motion={cand}"], "media_sha256": sha, "acceptable": True},
                  {"gate_id": "FINAL-CUT-AUDIENCE-DETECTORS", "detectors": ["dialogue_coverage", "loudness"],
                   "media": [f"loudness={cand}", f"dialogue_coverage={cand}"], "media_sha256": sha,
                   "acceptable": True}]
        s7 = {"status": "BLOCKED", "blockers": ["FINAL_CUT_CAMERA_MOTION_FAIL:CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT:0.5",
                                                "FINAL_CUT_AUDIENCE_DETECTORS_FAIL:{\"loudness\": \"FAIL\"}"],
              "details": {"s7_gate_orders_needed": needed}}
        self.waiting(stages={"S6": {"status": "PASS"}, "S7": s7})
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": 9})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual((self.resumed, self.reruns), ([], [("E08", "S7", "S7")]))
        self.assertEqual([(o[1], o[2], o[3]) for o in orders],
                         [(n["gate_id"], n["detectors"], n["media"]) for n in needed])

    def test_s7_stop_of_a_direct_pipeline_run_is_answered_too(self):
        # the producer starts S7 with nalu_pipeline.py run (no paid-run record): NO_RECORD used to wake Codex with
        # "继续" for every S7 order (L03 E03: 5 S7 orders, all by Codex)
        import hashlib  # noqa: PLC0415
        cand = self.runtime / "E08_final_candidate_9x16.mp4"
        cand.write_bytes(b"cut")
        need = {"gate_id": "FINAL-CUT-CAMERA-MOTION", "detectors": ["CAMERA_UNSTABLE_UNITS:1"],
                "media": [f"camera_motion={cand}", f"CAMERA_UNSTABLE_UNITS={cand}"],
                "media_sha256": hashlib.sha256(b"cut").hexdigest(), "acceptable": True}
        later = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 5))
        s7 = {"status": "BLOCKED", "finished_at": later, "blockers": ["FINAL_CUT_CAMERA_MOTION_FAIL:CAMERA_UNSTABLE_UNITS:1"],
              "details": {"s7_gate_orders_needed": [need]}}
        self.waiting(stages={"S6": {"status": "PASS"}, "S7": s7}, record=False)
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": 4})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual((self.resumed, self.reruns), ([], [("E08", "S7", "S8")]))
        self.assertEqual(orders[0][1:4], ("FINAL-CUT-CAMERA-MOTION", need["detectors"], need["media"]))
        # an S7 row older than this producer turn is not ours to answer: the producer is woken as before
        self.reruns.clear()
        session = self.cp.read_json(self.cp.run_dir("E08") / "session.json")
        old = dict(s7, finished_at="2020-01-01T00:00:00Z", blockers=["FINAL_CUT_CAMERA_MOTION_FAIL:other"])
        (self.runtime / "runtime/pipeline_state/E08.json").write_text(json.dumps({"stages": {"S7": old}}))
        self.assertIsNone(self.cp.direct_run_mechanical_step("E08", session))

    def test_s7_final_release_order_and_its_refusals(self):
        import hashlib  # noqa: PLC0415
        cand = self.runtime / "E08_final_candidate_9x16.mp4"
        cand.write_bytes(b"cut")
        need = {"gate_id": "FINAL-RELEASE-DEFAULT-ACCEPTANCE", "media": [f"final={cand}"], "acceptable": True,
                "detectors": ["final:FINAL_AUDIENCE_REVIEW_REJECTED"], "media_sha256": hashlib.sha256(b"cut").hexdigest()}
        stop = ["FINAL_RELEASE_DEFAULT_ACCEPTANCE_ORDER_REQUIRED:final:FINAL_AUDIENCE_REVIEW_REJECTED"]
        plan = self.cp.s7_gate_default_plan(stop, {"final_release_acceptance": {"order_needed": need}})
        self.assertEqual(plan["orders"][0]["gate_id"], "FINAL-RELEASE-DEFAULT-ACCEPTANCE")
        # never: an evidence gap, a candidate whose bytes moved, a missing entry, or another blocker in the stop
        self.assertIsNone(self.cp.s7_gate_default_plan(stop, {"final_release_acceptance": {
            "order_needed": {**need, "acceptable": False}}}))
        self.assertIsNone(self.cp.s7_gate_default_plan(stop, {"final_release_acceptance": {
            "order_needed": {**need, "media_sha256": "0" * 64}}}))
        self.assertIsNone(self.cp.s7_gate_default_plan(["FINAL_CUT_CAMERA_MOTION_FAIL:X"], {}))
        cam = {**need, "gate_id": "FINAL-CUT-CAMERA-MOTION", "media": [f"camera_motion={cand}"]}
        self.assertIsNone(self.cp.s7_gate_default_plan(["FINAL_CUT_CAMERA_MOTION_FAIL:X", "FINAL_CANDIDATE_MISSING"],
                                                       {"s7_gate_orders_needed": [cam]}))
        self.assertIsNotNone(self.cp.s7_gate_default_plan(["FINAL_CUT_CAMERA_MOTION_FAIL:X"],
                                                          {"s7_gate_orders_needed": [cam]}))

    def test_postgen_only_after_the_one_redo_and_never_for_other_blockers(self):
        clip = self.runtime / "VU-3.mp4"
        clip.write_bytes(b"x")
        needed = [{"unit_id": "VU-3", "reason": "freeze", "reroll": "NOT_EXECUTABLE:ALREADY_REDONE",
                   "detectors": ["VU-3:freeze:FAIL"], "media": str(clip)}]
        s6 = {"status": "BLOCKED", "blockers": ["POST_GENERATION_QA_PARTIAL_9_OF_10", "VU-3:freeze:REROLL_NOT"],
              "details": {"post_generation_qa": {"postgen_orders_needed": needed}}}
        self.waiting(stage="S6", stages={"S6": s6})
        plan = self.cp.mechanical_plan("E08", "S6")
        self.assertEqual(plan["kind"], "POST_GENERATION_QA")
        self.assertEqual(plan["media"], [f"VU-3={clip}"])
        needed[0]["reroll"] = "AVAILABLE_ONCE"          # a redo is still possible: the producer chooses
        path = self.runtime / "runtime/pipeline_state/E08.json"
        path.write_text(json.dumps({"stages": {"S6": s6}}))
        self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))
        s6["blockers"].append("VIDEO_Q2_REVIEW_REQUIRED")
        needed[0]["reroll"] = "NOT_EXECUTABLE"
        path.write_text(json.dumps({"stages": {"S6": s6}}))
        self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))

    def test_h3_contract_request_is_translated_by_the_engine(self):
        req = "/w/E08/preproduction/E08_H3_ENGLISH_CONTRACTS.REQUEST.json"
        self.waiting(stage="S6", stages={"S6": {"status": "BLOCKED",
                                                "blockers": [f"S6_COMPILE: H3_ENGLISH_CONTRACT_REQUIRED:3_units:{req}"]}})
        ran = []
        self._patch("run_translator", lambda argv: ran.append(argv) or {"status": "OK", "answered": 3})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual(ran, [["h3", "--request", req]])
        self.assertEqual(self.resumed, [])

    def test_translator_failure_wakes_the_producer_as_before(self):
        self.waiting(stage="S6", stages={"S6": {"status": "BLOCKED",
                                                "blockers": ["H3_ENGLISH_CONTRACT_REQUIRED:3_units:/a.REQUEST.json"]}})
        self._patch("run_translator", lambda argv: {"status": "PARTIAL"})
        self.cp.tick(system=True)
        self.assertEqual(len(self.resumed), 1)
        self.assertEqual(self.reruns, [])

    def _subthread(self, **st):
        session = self.cp.read_json(self.cp.run_dir("E08") / "session.json")
        d = self.cp.run_dir("E08") / "review_subthreads"
        d.mkdir(parents=True, exist_ok=True)
        self.cp.write_json(d / "state.json", {"episode": "E08", "producer_log": session["log"], **st})

    def test_review_subthread_running_then_all_pass_reruns(self):
        self.waiting(stage="S5", record=False)
        self._subthread(status="RUNNING", pid=os.getpid(), requests=[])
        self.assertEqual(self.cp.tick(system=True)["reason"], "REMOTE_WAIT_REVIEW_SUBTHREAD")
        self._subthread(status="DONE", all_pass=True, rerun=["S5", "S6"],
                        results=[{"request": "/r/E08_keyframe_request.json", "status": "PASS"}])
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_RERUN_STARTED", t)
        self.assertEqual(self.reruns, [("E08", "S5", "S6")])
        self.assertEqual(self.resumed, [])
        self.assertTrue(self.cp.read_json(self.cp.run_dir("E08") / "review_subthreads/state.json")["consumed"])

    def test_review_subthread_reject_resumes_the_producer_with_the_result(self):
        self.waiting(stage="S6", record=False)
        self._subthread(status="DONE", all_pass=False, rerun=["S6", "S6"], results=[
            {"request": "/r/E08_video_q2_request.json", "status": "REJECT", "verdict_counts": {"REJECT": 1},
             "rejects": [{"item": "VU-4", "defects": ["EXTRA_PERSON"]}]}])
        self.cp.tick(system=True)
        self.assertEqual(self.reruns, [])
        self.assertIn("VU-4", self.resumed[0])
        self.assertIn("EXTRA_PERSON", self.resumed[0])

    # ---- cost review item 3 (2026-12-03): review stops whose §5 answer is fixed, recorded by the engine
    def _frame(self, name="VU-3_start.png", data=b"frame"):
        path = self.runtime / name
        path.write_bytes(data)
        import hashlib  # noqa: PLC0415
        return path, hashlib.sha256(data).hexdigest()

    def test_derived_start_frame_receipt_order_is_recorded_by_the_engine(self):
        frame, sha = self._frame()
        needed = [{"unit_id": "VU-3", "gate_id": "START-FRAME-SEMANTIC-EVIDENCE", "media": f"VU-3={frame}",
                   "media_sha256": sha, "not_acceptable": [],
                   "detectors": ["VU-3:REQUIRED_CHARACTER_NOT_OBSERVED:白桃", "VU-3:VLM_REVIEW_REJECT"]}]
        s6 = {"status": "BLOCKED", "blockers": ["S6.sfe_derived:START_FRAME_EVIDENCE_NOT_PASS:VU-3"],
              "details": {"start_frame_orders_needed": needed}}
        self.waiting(stage="S6", stages={"S6": s6})
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": 4})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual(self.resumed, [])
        self.assertEqual(self.reruns, [("E08", "S6", "S6")])
        ep, gate, detectors, media, _ = orders[0]
        self.assertEqual((gate, detectors, media), ("START-FRAME-SEMANTIC-EVIDENCE", needed[0]["detectors"],
                                                    [f"VU-3={frame}"]))
        # never: an integrity blocker, a frame that changed since it was judged, another blocker in the stop
        path = self.runtime / "runtime/pipeline_state/E08.json"
        for change in ({"not_acceptable": ["KEYFRAME_CHANGED_SINCE_REVIEW"]}, {"media_sha256": "0" * 64}):
            bad = [{**needed[0], **change}]
            path.write_text(json.dumps({"stages": {"S6": {**s6, "details": {"start_frame_orders_needed": bad}}}}))
            self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))
        path.write_text(json.dumps({"stages": {"S6": {**s6, "blockers": s6["blockers"] + ["VIDEO_NOT_ALL_COMPLETED"]}}}))
        self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))
        own = ["S6.sfe_own:START_FRAME_EVIDENCE_NOT_PASS:VU-3"]   # an own keyframe: a redo is the producer's call
        path.write_text(json.dumps({"stages": {"S6": {**s6, "blockers": own}}}))
        self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))

    def test_derived_q1_orders_one_per_gate_and_never_for_own_keyframes(self):
        frame, sha = self._frame()
        frame2, sha2 = self._frame("VU-5_start.png", b"other")
        needed = [{"unit_id": "VU-3", "item_id": "S01-04", "media": f"S01-04={frame}", "media_sha256": sha,
                   "orders": [{"gate_id": "CHARACTER-IDENTITY-ADMISSION", "acceptable": True,
                               "detectors": ["S01-04:CHAR-BAITAO"]},
                              {"gate_id": "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF", "acceptable": True,
                               "detectors": ["S01-04:ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"]}]},
                  {"unit_id": "VU-5", "item_id": "S02-01", "media": f"S02-01={frame2}", "media_sha256": sha2,
                   "orders": [{"gate_id": "CHARACTER-IDENTITY-ADMISSION", "acceptable": True,
                               "detectors": ["S02-01:CHAR-ZHANLEI"]}]}]
        s6 = {"status": "BLOCKED", "blockers": ["S6.q1_derived:NOT_ADMITTED:VU-3,VU-5"],
              "details": {"q1_orders_needed": needed}}
        self.waiting(stage="S6", stages={"S6": s6})
        plan = self.cp.mechanical_plan("E08", "S6")
        self.assertEqual(plan["kind"], "Q1_DERIVED")
        by_gate = {o["gate_id"]: o for o in plan["orders"]}
        self.assertEqual(by_gate["CHARACTER-IDENTITY-ADMISSION"]["detectors"], ["S01-04:CHAR-BAITAO", "S02-01:CHAR-ZHANLEI"])
        self.assertEqual(by_gate["CHARACTER-IDENTITY-ADMISSION"]["media"], [f"S01-04={frame}", f"S02-01={frame2}"])
        self.assertEqual(by_gate["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"]["media"], [f"S01-04={frame}"])
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": len(orders)})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual(len(orders), 2)
        path = self.runtime / "runtime/pipeline_state/E08.json"
        needed[1]["orders"][0]["acceptable"] = False          # a gate the engine does not let an order waive
        path.write_text(json.dumps({"stages": {"S6": s6}}))
        self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))
        needed[1]["orders"][0]["acceptable"] = True             # an own keyframe's Q1: a redo is the producer's call
        path.write_text(json.dumps({"stages": {"S6": {**s6, "blockers": ["S6.q1_own:NOT_ADMITTED:VU-3"]}}}))
        self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))

    def _action_role_submission(self, blockers, frame, sha):
        req = self.runtime / "E08-action_role-1_request.json"
        req.write_text("{}")
        self.cp.write_json(req.with_name(req.name.replace("_request", "_submitted")), {
            "kind": "action_role", "validation": {"status": "PASS"},
            "items": [{"item_id": "VU-3", "verdict": "REJECT", "request_item": {"media": [
                {"role": "START_FRAME_KEYFRAME", "path": str(frame), "sha256": sha}]}}],
            "materialisation": {"status": "PARTIAL_0_OF_1", "units": [
                {"unit_id": "VU-3", "status": "FAIL", "reviewed_asset_sha256": sha, "blockers": blockers}]}})
        return str(req)

    def _s6_review_stop(self, blockers):
        path = self.runtime / "runtime/pipeline_state/E08.json"
        path.write_text(json.dumps({"stages": {"S6": {"status": "REVIEW_REQUIRED", "blockers": blockers}}}))

    def test_action_role_reject_is_accepted_by_the_engine_after_the_sub_thread(self):
        frame, sha = self._frame()
        self.waiting(stage="S6", record=False)
        self._s6_review_stop(["S6.are:REVIEW_REQUIRED:action_role"])
        req = self._action_role_submission(["VLM_REVIEW_REJECT", "INITIATOR_IS_EXPECTED_ENTITY_NOT_PASS"], frame, sha)
        self._subthread(status="DONE", all_pass=False, rerun=["S6", "S6"], id="E08-x",
                        results=[{"request": req, "kind": "action_role", "status": "REJECT"}])
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": 7})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_RERUN_STARTED", t)
        self.assertEqual(self.resumed, [])
        self.assertEqual(self.reruns, [("E08", "S6", "S6")])
        ep, gate, detectors, media, _ = orders[0]
        self.assertEqual((gate, detectors, media), ("ACTION-ROLE-EVIDENCE",
                                                    ["VU-3:INITIATOR_IS_EXPECTED_ENTITY_NOT_PASS",
                                                     "VU-3:VLM_REVIEW_REJECT"], [f"VU-3={frame}"]))
        # the engine's own detector naming
        import start_frame_evidence_writer as sfw  # noqa: PLC0415
        for b in (["REQUIRED_PROP_NOT_OBSERVED:A,B", "X"], ["VLM_REVIEW_REJECT"]):
            self.assertEqual(self.cp.blocker_detectors("U", b), sfw.blocker_detectors("U", b))

    def test_review_rejects_that_need_judgement_still_wake_the_producer(self):
        frame, sha = self._frame()
        self.waiting(stage="S6", record=False)
        self._patch("record_default_order", lambda *a: self.fail("no order may be recorded"))
        cases = [  # (S6 stop, rejects)
            (["S6.are:REVIEW_REQUIRED:action_role"],
             [{"kind": "action_role", "blockers": ["CONTRACT_INITIATOR_OR_TARGET_UNDECLARED"]}]),   # script gap
            (["S6.q1_own:REVIEW_REQUIRED:keyframe"], [{"kind": "keyframe"}]),                     # own keyframe
            # an own keyframe's Q1 in the same stop as a Q2 verdict: the redo is the producer's call
            (["S6.q2:REVIEW_REQUIRED:video_q2", "S6.q1_own:REVIEW_REQUIRED:keyframe"],
             [{"kind": "video_q2"}, {"kind": "keyframe"}]),
            (["S6.q2:REVIEW_REQUIRED:video_q2"], [{"kind": "identity"}]),                         # not a verdict re-run
        ]
        for n, (stop, rejects) in enumerate(cases):
            self._s6_review_stop(stop)
            results = []
            for r in rejects:
                req = (self._action_role_submission(r["blockers"], frame, sha) if r["kind"] == "action_role"
                       else f"/r/E08_{r['kind']}_request.json")
                results.append({"request": req, "kind": r["kind"], "status": "REJECT"})
            self._subthread(status="DONE", all_pass=False, rerun=["S6", "S6"], id=f"E08-{n}", results=results)
            self.cp.tick(system=True)
            self.assertEqual(len(self.resumed), n + 1, stop)
        self.assertEqual(self.reruns, [])

    def test_start_frame_and_derived_q1_rejects_rerun_s6_without_the_producer(self):
        self.waiting(stage="S6", record=False)
        self._s6_review_stop(["S6.q1_derived:REVIEW_REQUIRED:keyframe", "S6.q1_derived:REVIEW_REQUIRED:2_frames",
                              "S6.sfe_derived:REVIEW_REQUIRED:start_frame"])
        self._subthread(status="DONE", all_pass=False, rerun=["S6", "S6"], id="E08-y", results=[
            {"request": "/r/E08_keyframe_request.json", "kind": "keyframe", "status": "REJECT"},
            {"request": "/r/E08_start_frame_request.json", "kind": "start_frame", "status": "REJECT"}])
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_RERUN_STARTED", t)
        self.assertEqual((self.resumed, self.reruns), ([], [("E08", "S6", "S6")]))

    def test_q2_and_postgen_rejects_rerun_s6_and_the_next_wake_carries_the_verdict(self):
        # REVIEW_VERDICT_RERUN (Mac lines L03 E03 / L02 E04, 2026-12-09): Codex was woken only to re-run S6 so the
        # engine reads the verdict; the tick re-runs, and if that re-run still needs the producer the wake-up says why
        for n, (stop, kind) in enumerate(((["S6.q2:REVIEW_REQUIRED:video_q2"], "video_q2"),
                                          (["S6.qa:REVIEW_REQUIRED:post_gen_plot"], "post_gen_plot"))):
            self.resumed.clear()
            self.reruns.clear()
            self.waiting(stage="S6", record=False)
            self._s6_review_stop(stop)
            self._patch("record_default_order", lambda *a: self.fail("no order may be recorded"))
            self._subthread(status="DONE", all_pass=False, rerun=["S6", "S8"], id=f"E08-v{n}", results=[
                {"request": f"/r/E08-{kind}-1_request.json", "kind": kind, "status": "REJECT",
                 "rejects": [{"item": "E08-VU-004", "defects": ["STATE_HANDOFF_INCOMPLETE"]}]}])
            t = self.cp.tick(system=True)
            self.assertEqual(t["reason"], "REMOTE_WAIT_RERUN_STARTED", (kind, t))
            self.assertEqual((self.resumed, self.reruns), ([], [("E08", "S6", "S8")]))
            msg = self.cp.wake_message("E08", {"reason": "S6_BLOCKED", "reruns": 1, "record": {}})
            self.assertIn("E08-VU-004（STATE_HANDOFF_INCOMPLETE）", msg)

    def test_screenplay_twins_translated_before_the_writer_is_resumed(self):
        self.start('缺英文\nNALU_STATUS: {"episode":"E08","state":"BLOCKED","stage":"S1"}')
        path = self.runtime / "runtime/pipeline_state/E08.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"stages": {"S1": {"status": "BLOCKED", "blockers": [
            "SCREENPLAY_EN_TRANSLATION_REQUIRED:abc123:12_rows"]}}}))
        ran = []
        self._patch("run_translator", lambda argv: ran.append(argv) or {"status": "OK", "answered": 12})
        self.cp.tick(system=True)
        self.assertEqual(ran, [["screenplay", "--episode", "E08"]])
        self.assertEqual(self.resumed, [self.cp.TRANSLATION_DONE_MESSAGE])

    def test_cache_relay_args_only_for_the_nalu_config(self):
        cfg = self.home / ".codex" / "config.toml"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text('model = "x"\n')
        self.assertEqual(self.cp.cache_relay_args(), [])
        cfg.write_text('# NALU configure_codex.py\nmodel_provider = "nalu"\n[model_providers.nalu]\n'
                       'base_url = "https://hopsapi.com/v1"\n')
        import codex_cache_relay  # noqa: PLC0415
        seen = []
        saved = codex_cache_relay.ensure
        codex_cache_relay.ensure = lambda runtime, upstream: seen.append(upstream) or "http://127.0.0.1:5/v1"
        try:
            self.assertEqual(self.cp.cache_relay_args(),
                             ["-c", 'model_providers.nalu.base_url="http://127.0.0.1:5/v1"'])
            codex_cache_relay.ensure = lambda runtime, upstream: None   # relay down: Codex goes direct
            self.assertEqual(self.cp.cache_relay_args(), [])
        finally:
            codex_cache_relay.ensure = saved
        self.assertEqual(seen, ["https://hopsapi.com/v1"])

    def test_review_subthread_results_read_the_submission_of_this_request(self):
        import review_subthread as rs  # noqa: PLC0415
        req = self.runtime / "E08_keyframe_request.json"
        req.write_text("{}")
        st = {"requests": [str(req)], "request_sha256": {str(req): rs._sha(req)}}
        self.assertEqual(rs.results(st)[0]["status"], "NOT_SUBMITTED")
        rs.submitted_path(req).write_text(json.dumps({
            "request_sha256": rs._sha(req), "validation": {"status": "PASS"}, "verdict_counts": {"REJECT": 1},
            "materialisation": {"status": "OK"},
            "items": [{"item_id": "S01-02", "verdict": "REJECT", "defects": [{"code": "WRONG_FACE"}]}]}))
        row = rs.results(st)[0]
        self.assertEqual((row["status"], row["rejects"][0]["defects"]), ("REJECT", ["WRONG_FACE"]))
        self.assertIn("WRONG_FACE", rs.summary_message({"episode": "E08", "results": [row]}))
        prompt = rs.reviewer_prompt("E08", [req], "pid-1")
        self.assertIn("vlm_review_protocol.py submit", prompt)
        self.assertIn("审核通用做法", prompt)


if __name__ == "__main__":
    unittest.main()
