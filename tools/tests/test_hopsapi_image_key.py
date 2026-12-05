"""Optional image-only HopsAPI key (owner 2026-12-04, temporary).

HOPSAPI_IMAGE_API_KEY, when configured (env or the engine .env), serves every gpt-image-2 call (reference
upload, create, query, outage / health evidence) and is recorded as ``image_key: secondary``; video and
everything else keep HOPSAPI_API_KEY.  Unset = the old single-key behaviour.  All HTTP is mocked.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for _path in (str(ROOT), str(ROOT / "tools"), str(ROOT / "lines" / "nalu" / "runtime" / "tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tools import hopsapi_image_client as images  # noqa: E402

hops = images.hops
PRIMARY = "primary-key-not-real-1234"
SECONDARY = "secondary-key-not-real-5678"


def fp(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


class Recorder:
    def __init__(self, *, query_404_for: set[str] | None = None):
        self.calls: list[tuple[str, str, str]] = []
        self.query_404_for = query_404_for or set()

    def __call__(self, method, url, *, body=None, headers=None, timeout=None):
        bearer = str((headers or {}).get("Authorization") or "").replace("Bearer ", "")
        self.calls.append((method, url, bearer))
        if url.endswith("/api/file-stream-upload"):
            return 200, {"success": True, "code": 200, "data": {
                "fileUrl": "https://assets.hopsapi.com/public/tmp/1/x/ref.png", "mimeType": "image/png",
                "expiresAt": "2026-12-05T00:00:00Z"}}, ""
        if url.endswith("/router/task/create"):
            return 200, {"code": 200, "message": "success", "task_id": "tsk_img_1"}, ""
        if bearer in self.query_404_for:
            raise hops.HopsapiHTTPError(404, {"message": "Task not found"}, '{"message":"Task not found"}')
        return 200, {"code": 200, "data": {"task_id": "tsk_img_1", "status": 2, "urls": ["https://x/y.png"],
                                           "cost": 3}}, ""


class ImageKeyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"HOPSAPI_API_KEY": PRIMARY, "NALU_ENGINE_ROOT": str(self.engine),
                                           "HOPSAPI_RETRY_DELAY_SECONDS": "0",
                                           "QINGSHAN_DURABLE_SUBMITTER_CONTEXT": "1"})
        self.env.start()
        os.environ.pop("HOPSAPI_IMAGE_API_KEY", None)
        # the repo-root .env fallback must not leak a real key into the test
        self.repo_dotenv = patch.object(hops, "_engine_dotenv_value",
                                        wraps=lambda name: self._dotenv(name))
        self.repo_dotenv.start()

    def tearDown(self):
        self.repo_dotenv.stop()
        self.env.stop()
        self.tmp.cleanup()

    def _dotenv(self, name):
        path = self.engine / ".env"
        if not path.is_file():
            return ""
        for line in path.read_text().splitlines():
            text = line.strip().removeprefix("export ").strip()
            if text.startswith(f"{name}="):
                return text.split("=", 1)[1].strip().strip("'\"")
        return ""

    def _image_calls(self, fake: Recorder):
        with patch.object(hops, "_http", fake):
            prepared = images.prepare_request(prompt="a stone", reference_paths=["ref.png"],
                                              read=lambda _v: b"\x89PNG\r\n\x1a\n" + b"\0" * 2048)
            fields = images.intent_fields(prepared, estimated_credits=3)
            images.create_image_task(prepared["payload"])
            images.query_task("tsk_img_1")
            # a video-side call in the same process stays on the production key
            hops.query_task("tsk_vid_1")
        return fields

    def test_unset_keeps_single_key(self):
        fake = Recorder()
        fields = self._image_calls(fake)
        self.assertEqual({bearer for _m, _u, bearer in fake.calls}, {PRIMARY})
        self.assertEqual(fields["image_key"], "primary")
        self.assertEqual(fields["hopsapi_key_fingerprint"], fp(PRIMARY))

    def test_env_key_serves_image_calls_only(self):
        os.environ["HOPSAPI_IMAGE_API_KEY"] = SECONDARY
        fake = Recorder()
        fields = self._image_calls(fake)
        image_calls = fake.calls[:-1]
        self.assertEqual({bearer for _m, _u, bearer in image_calls}, {SECONDARY})
        self.assertTrue(any(url.endswith("/api/file-stream-upload") for _m, url, _b in image_calls))
        self.assertTrue(any(url.endswith("/router/task/create") for _m, url, _b in image_calls))
        self.assertEqual(fake.calls[-1][2], PRIMARY)
        self.assertEqual(fields["image_key"], "secondary")
        self.assertEqual(fields["hopsapi_key_fingerprint"], fp(SECONDARY))
        self.assertNotIn(SECONDARY, json.dumps(fields))
        self.assertEqual(hops.key_fingerprint(), fp(PRIMARY))  # outside the image scope

    def test_engine_dotenv_key(self):
        (self.engine / ".env").write_text(f"HOPSAPI_API_KEY='{PRIMARY}'\nexport HOPSAPI_IMAGE_API_KEY='{SECONDARY}'\n")
        fake = Recorder()
        fields = self._image_calls(fake)
        self.assertEqual(fields["image_key"], "secondary")
        self.assertEqual(fake.calls[-2][2], SECONDARY)

    def test_real_dotenv_parser(self):
        self.repo_dotenv.stop()
        try:
            (self.engine / ".env").write_text(f"# c\nexport HOPSAPI_IMAGE_API_KEY=\"{SECONDARY}\"\n")
            self.assertEqual(hops._engine_dotenv_value("HOPSAPI_IMAGE_API_KEY"), SECONDARY)
            self.assertEqual(hops.image_api_key(), SECONDARY)
        finally:
            self.repo_dotenv.start()

    def test_query_falls_back_to_primary_for_a_task_created_before_the_switch(self):
        os.environ["HOPSAPI_IMAGE_API_KEY"] = SECONDARY
        fake = Recorder(query_404_for={SECONDARY})
        with patch.object(hops, "_http", fake):
            status = images.query_task("tsk_old")
        self.assertEqual(status["remote_status"], "completed")
        self.assertEqual([b for _m, _u, b in fake.calls], [SECONDARY, PRIMARY])

    def test_query_404_under_both_keys_raises(self):
        os.environ["HOPSAPI_IMAGE_API_KEY"] = SECONDARY
        fake = Recorder(query_404_for={SECONDARY, PRIMARY})
        with patch.object(hops, "_http", fake), self.assertRaises(hops.HopsapiHTTPError):
            images.query_task("tsk_gone")

    def _write_rows(self, store: Path, fingerprint: str, count: int = 4):
        episode = store / "E01"
        episode.mkdir(parents=True, exist_ok=True)
        for index in range(count):
            row = {"provider": "hopsapi", "provider_model": images.MODEL, "task_key": f"T{index}",
                   "task_id": f"tsk_{fingerprint[:4]}_{index}", "hopsapi_key_fingerprint": fingerprint,
                   "provider_remote_status": "failed", "remote_terminal_state": "failed",
                   "provider_code": 424, "provider_failure": "Provider error",
                   "error": "Provider error", "provider_status_code": 424,
                   "intent_recorded_at": f"2026-12-04T10:0{index}:00Z",
                   "remote_terminal_observed_at": f"2026-12-04T10:0{index}:10Z"}
            (episode / f"T{index}.json").write_text(json.dumps(row))

    def test_outage_evidence_is_per_key(self):
        store = self.engine / "store"
        self._write_rows(store, fp(PRIMARY))
        from datetime import datetime, timezone
        now = datetime(2026, 12, 4, 10, 10, tzinfo=timezone.utc).timestamp()
        with patch.object(images, "is_provider_error_failure", lambda _row: True):
            self.assertIsNotNone(images.recent_provider_outage(store, now=now))
            os.environ["HOPSAPI_IMAGE_API_KEY"] = SECONDARY
            self.assertIsNone(images.recent_provider_outage(store, now=now))
            self.assertEqual(list(images._store_rows(store)), [])
            self._write_rows(store / "k2", fp(SECONDARY))
            store2 = store / "k2"
            self.assertIsNotNone(images.recent_provider_outage(store2, now=now))


class LedgerImageKeyTest(unittest.TestCase):
    def test_spend_split_by_image_key(self):
        import nalu_budget_ledger as ledger
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "workflow" / "tasks" / ledger.IMAGE_TRANSACTION_DIRNAME / "E02"
            directory.mkdir(parents=True)
            for index, key in enumerate(("secondary", "secondary", None)):
                row = {"provider": "hopsapi", "state": "SUBMITTED_TASK_ID_BOUND", "task_id": f"tsk_{index}",
                       "task_key": f"K{index}", "provider_cost_credits": 3}
                if key:
                    row["image_key"] = key
                (directory / f"K{index}.json").write_text(json.dumps(row))
            with patch.object(ledger, "ENGINE_ROOT", root):
                result = ledger.scan_hopsapi_spend("E02", kinds=("image",))
        self.assertEqual(result["settled_credits"], 9)
        self.assertEqual(result["by_image_key"], {"secondary": 6})
        self.assertEqual(sum(1 for row in result["rows"] if row.get("image_key") == "secondary"), 2)


if __name__ == "__main__":
    unittest.main()
