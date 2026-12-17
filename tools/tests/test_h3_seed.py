"""H3_SEED_V1: every H3 request carries a recorded seed; a resend is the same take; nothing is bought twice."""
import importlib.util
import json
import os
from pathlib import Path
from unittest.mock import patch

from tools import h3_burn_retry, h3_seed
from tools.tests import test_hopsapi_video_transport as transport

FakeHops = transport.FakeHops
video = transport.video
hops = video.hopsapi
KEY = "E10-VU-001"
REFUSED = (400, {"code": 400, "message": "'input.seed' must be an integer", "task_id": ""})
CREATED = (200, {"code": 200, "message": "task created", "task_id": "tsk_mvtw42uw_aead3bfa7fa718aa3ab01c87"})


def answers(*rows):
    """A create script: (status, body) or an exception per POST."""
    left = list(rows)

    def create():
        row = left.pop(0)
        if isinstance(row, BaseException):
            return row
        status, body = row
        return hops.HopsapiHTTPError(status, body, json.dumps(body)) if status >= 400 else row
    return create


class SeedTests(transport.HopsapiTestBase):
    def send(self, env=None, key=KEY, prompt=None, posts=1, **fake):
        task = self.task(key=key)
        if prompt:
            path = self.root / f"{key}.txt"
            path.write_text(prompt, encoding="utf-8")
            task["prompt_sha256"] = video.sha256(path)
        fake = FakeHops(**fake)
        self.error = None
        with patch.dict(os.environ, env or {}):
            try:
                self.submit(task, fake)
            except (RuntimeError, ValueError) as exc:
                self.error = str(exc)
        sent = [json.loads(c["body"])["input"] for c in fake.posts("/router/task/create")]
        self.assertEqual(len(sent), posts, self.error)
        return sent[-1] if sent else None, self.tx(task), task

    def settle(self, task, **status):
        path = video.transaction_path(self.transactions, task)
        row = json.loads(path.read_text(encoding="utf-8"))
        hops.record_settlement(path, row["task_id"], status, now="t")
        return path

    def finish(self, task):
        """Rendered and charged: the next request for this unit is a retake and archives this transaction."""
        return self.settle(task, remote_status="completed", cost=4.34)

    # ---------------------------------------------------------------- on for every line, off when said so
    def test_a_config_without_the_key_records(self):
        self.assertEqual(h3_seed.mode({}, {}), "record")
        self.assertEqual(h3_seed.mode(None, {}), "record")
        self.assertEqual(h3_seed.mode({"h3_seed": "typo"}, {}), "record")
        for off in ("off", "OFF", False):
            self.assertEqual(h3_seed.mode({"h3_seed": off}, {}), "off")
        self.assertEqual(h3_seed.mode({"h3_seed": "record"}, {"NALU_H3_SEED_MODE": "off"}), "off")
        self.assertEqual(h3_seed.mode({"h3_seed": "off"}, {"NALU_H3_SEED_MODE": "record"}), "record")

    def test_the_series_config_turns_it_off(self):
        config = self.root / "qingshan.json"
        config.write_text(json.dumps({"generation": {"h3_seed": "off"}}), encoding="utf-8")
        body, tx, _ = self.send({"QINGSHAN_CONFIG": str(config)})
        self.assertNotIn("seed", json.dumps([body, tx]))
        self.assertEqual(set(tx["request_content_fingerprint"]), {*h3_burn_retry.FINGERPRINT_FIELDS, "digest"})

    def test_every_take_gets_its_own_recorded_seed(self):
        body, tx, task = self.send()
        seed = body["seed"]
        self.assertTrue(100_000 <= seed <= 999_999)
        self.assertEqual(tx["h3_seed"], {"seed": seed, "source": "random"})
        self.assertEqual(tx["provider_request_input"]["seed"], seed)
        first = self.finish(task)
        draws = iter([seed, seed, 777_777])  # the finished take's number is drawn again and refused
        with patch.object(h3_seed.random.SystemRandom, "randint", lambda self, a, b: next(draws)):
            body, tx2, _ = self.send(prompt="retake")
        self.assertEqual(body["seed"], 777_777)
        self.assertFalse(first.exists())  # archived, and its seed was still found
        self.assertNotIn("resend", tx2["h3_seed"])
        delta = h3_burn_retry.request_delta(tx["request_content_fingerprint"], tx2["request_content_fingerprint"])
        self.assertIn("seed", delta["changed"])

    # ---------------------------------------------------------------- one take, one seed
    def test_a_declined_request_is_sent_again_as_the_same_take(self):
        for status in (400, 424):
            key = f"E10-VU-{status}"
            body, tx, _ = self.send(key=key, create=answers((status, {"code": status, "message": "upstream"})))
            self.assertEqual(tx["state"], "VERIFIED_ZERO_RETRYABLE")
            again, tx, _ = self.send(key=key)
            self.assertEqual(again["seed"], body["seed"])
            self.assertEqual(tx["h3_seed"]["resend"], 1)

    def test_a_remote_424_keeps_the_seed_and_the_third_attempt_goes_without(self):
        seeds = []
        for i in range(4):
            body, _tx, task = self.send(create=answers((200, {"code": 200, "task_id": f"tsk_{i}"})))
            seeds.append(body.get("seed"))
            self.settle(task, remote_status="failed", provider_code=424)
            for path in self.transactions.glob("*.zero_cost_failed.*"):
                os.utime(path, (1, 1))  # outside the window that limits such retries per hour
        self.assertEqual(seeds, [seeds[0], seeds[0], None, seeds[0]])

    def test_a_lost_answer_is_never_resent_by_itself_and_keeps_its_seed_when_released(self):
        body, tx, task = self.send(create=answers(TimeoutError("read timed out")))
        self.assertEqual(tx["state"], "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION")
        self.send(posts=0)
        path = video.transaction_path(self.transactions, task)
        row = json.loads(path.read_text())
        row.update(state="VERIFIED_ZERO_NO_REMOTE_TASK", reconciliation={"reconciled_at": "t"})
        path.write_text(json.dumps(row))
        with patch.object(video, "lost_response_retry_open", return_value=True):
            again, tx, _ = self.send()
        self.assertEqual(again["seed"], body["seed"])

    def test_a_bound_take_is_never_posted_again(self):
        self.send()
        self.send(posts=0)

    # ---------------------------------------------------------------- the seed never stops a line
    def test_a_refused_seed_is_dropped_and_the_clip_sent_once_more(self):
        body, tx, _ = self.send(posts=2, create=answers(REFUSED, CREATED))
        self.assertNotIn("seed", body)
        self.assertIsNone(self.error)
        self.assertEqual(tx["state"], "SUBMITTED_TASK_ID_BOUND")
        self.assertIsNone(tx["h3_seed"]["seed"])
        self.assertEqual(tx["h3_seed"]["unsent"], "REFUSED_BY_PROVIDER")
        self.assertIn("must be an integer", tx["provider_response"]["seed_refused"])
        self.assertNotIn("seed", tx["provider_request_input"])
        self.assertNotIn("seed", tx["request_content_fingerprint"])

    def test_the_second_post_is_not_retried_either(self):
        _b, tx, _ = self.send(posts=2, create=answers(REFUSED, (400, {"code": 400, "message": "bad seed"})))
        self.assertEqual(tx["state"], "VERIFIED_ZERO_RETRYABLE")
        _b, tx, _ = self.send(posts=2, key="E10-VU-002", create=answers(REFUSED, TimeoutError("read")))
        self.assertEqual(tx["state"], "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION")
        self.assertIsNone(tx["h3_seed"]["seed"])

    def test_only_a_free_refusal_about_the_seed_is_resent(self):
        for i, row in enumerate([(400, {"code": 400, "message": "'input.images' is invalid"}),
                                 (402, {"code": 402, "message": "insufficient balance, seed"}),
                                 (500, {"code": 500, "message": "seed"}), TimeoutError("seed")]):
            self.send(key=f"E10-VU-10{i}", create=answers(row))  # one POST each

    # ---------------------------------------------------------------- asking for a seed
    def test_a_pin_buys_one_take_and_the_next_retake_gets_another_seed(self):
        pin = {"NALU_H3_SEED": f"{KEY}=123456"}
        body, tx, task = self.send(pin)
        self.assertEqual((body["seed"], tx["h3_seed"]["source"]), (123456, "pinned"))
        self.finish(task)
        body, tx, task = self.send(pin, prompt="second")
        self.assertNotEqual(body["seed"], 123456)
        self.finish(task)
        body, _tx, task = self.send({"NALU_H3_SEED": f"{KEY}=123456#2"}, prompt="third")
        self.assertEqual(body["seed"], 123456)
        self.finish(task)
        body, _tx, _ = self.send({**pin, "NALU_H3_SEED_MODE": "off"}, prompt="fourth")
        self.assertNotIn("seed", body)

    def test_an_attempt_that_rendered_nothing_does_not_spend_the_pin(self):
        pin = {"NALU_H3_SEED": f"{KEY}=123456", "NALU_H3_SEED_MODE": "off"}
        self.send(pin, create=answers((400, {"code": 400, "message": "bad"})))
        body, _tx, task = self.send(pin)
        self.assertEqual(body["seed"], 123456)
        self.settle(task, remote_status="failed")
        body, _tx, _ = self.send(pin, prompt="after a provider failure")
        self.assertEqual(body["seed"], 123456)

    def test_the_same_request_with_its_old_seed_is_not_bought_again(self):
        body, _tx, task = self.send()
        path = self.finish(task)
        aside = path.parent / "_stale_x"
        aside.mkdir()
        path.rename(aside / path.name)
        self.refused({"NALU_H3_SEED": f"{KEY}={body['seed']}"})
        self.assertIn("H3_SEED_SAME_REQUEST", self.error)

    def refused(self, env):
        fake = FakeHops()
        with patch.dict(os.environ, env), self.assertRaises(ValueError) as caught:
            self.submit(self.task(), fake)
        self.error = str(caught.exception)
        self.assertEqual(fake.posts("/router/task/create"), [])

    def test_a_bad_pin_stops_before_anything_is_sent(self):
        for bad in ("E10-VU-001=abc", "E10-VU-001=0", "123456", "E10-VU-001=2147483648"):
            self.refused({"NALU_H3_SEED": bad})
            self.assertIn("H3_SEED_PIN_INVALID", self.error)

    def test_a_seed_the_provider_returns_is_kept(self):
        _body, tx, task = self.send()
        status = hops.normalize_task({"task_id": tx["task_id"], "status": 2, "cost": 1.0, "seed": 42,
                                      "results": [{"urls": ["https://x/y.mp4"]}]})
        row = hops.record_settlement(video.transaction_path(self.transactions, task), tx["task_id"], status, now="t")
        self.assertEqual(row["h3_seed"]["provider_returned"], 42)


class SeedPollTest(transport.HopsapiTestBase):
    bound, poll = transport.PollHarvestTests.bound, transport.PollHarvestTests.poll

    def test_the_clip_row_carries_its_seed(self):
        with patch.dict(os.environ, {"NALU_H3_SEED": f"{KEY}=123456"}):
            _task, _tx, report = self.bound()
        done = (200, {"task_id": "tsk_x", "status": 2, "cost": 1.0, "results": [{"urls": ["https://x/y.mp4"]}]})
        payload, _f, _d = self.poll(report, [done], self.root / "video")
        self.assertEqual(payload["results"][0]["h3_seed"]["seed"], 123456)


def _lab():
    path = Path(__file__).resolve().parents[1] / "lab" / "snippet_lab.py"
    spec = importlib.util.spec_from_file_location("snippet_lab_seed_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LabSeedTest(transport.unittest.TestCase):
    def test_a_lab_clip_records_what_was_sent(self):
        lab, rec, payload = _lab(), {}, {"input": {}}
        note = lab.lab_seed(payload, rec)
        self.assertEqual(payload["input"]["seed"], rec["h3_seed"]["seed"])
        del payload["input"]["seed"]  # what create_task does after a refusal
        note()
        self.assertEqual(rec["h3_seed"]["unsent"], "REFUSED_BY_PROVIDER")
        with patch.dict(os.environ, {"NALU_H3_SEED_MODE": "off"}):
            payload, rec = {"input": {}}, {}
            lab.lab_seed(payload, rec)()
            self.assertEqual((payload, rec), ({"input": {}}, {}))
