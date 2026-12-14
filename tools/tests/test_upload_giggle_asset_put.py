"""PRESIGN_UNTYPED_PUT_V1: a presigned URL signed without content-type still uploads (焚骨宴 E13 S4)."""

from __future__ import annotations

import http.server
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools import upload_giggle_asset as uga


class _OssLike(http.server.BaseHTTPRequestHandler):
    signs_content_type = False
    seen: list = []

    def do_PUT(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        ctype = self.headers.get("Content-Type")
        type(self).seen.append((ctype, body))
        if (ctype is not None) != type(self).signs_content_type:
            payload = b"<Error><Code>SignatureDoesNotMatch</Code></Error>"
            self.send_response(403)
        else:
            payload = b""
            self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        pass


class PresignUntypedPutTest(unittest.TestCase):
    def setUp(self):
        _OssLike.seen = []
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _OssLike)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/bucket/public/a.wav?x-oss-signature=sig"
        self.tmp = TemporaryDirectory()
        self.file = Path(self.tmp.name) / "a.wav"
        self.file.write_bytes(b"RIFF-bytes")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_untyped_signature_retries_same_url_without_content_type(self):
        _OssLike.signs_content_type = False
        sent = uga.put_file(self.url, self.file, "audio/x-wav")
        self.assertEqual(sent, "")
        self.assertEqual([c for c, _ in _OssLike.seen], ["audio/x-wav", None])
        self.assertEqual(_OssLike.seen[-1][1], b"RIFF-bytes")

    def test_typed_signature_uploads_once_with_content_type(self):
        _OssLike.signs_content_type = True
        sent = uga.put_file(self.url, self.file, "audio/x-wav")
        self.assertEqual(sent, "audio/x-wav")
        self.assertEqual(len(_OssLike.seen), 1)

    def test_other_errors_are_reported_not_retried(self):
        server = self.server

        class _Denied(_OssLike):
            def do_PUT(self):  # noqa: N802
                type(self).seen.append((self.headers.get("Content-Type"), b""))
                self.send_response(403)
                payload = b"<Error><Code>AccessDenied</Code></Error>"
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server.RequestHandlerClass = _Denied
        with self.assertRaises(RuntimeError) as ctx:
            uga.put_file(self.url, self.file, "audio/x-wav")
        self.assertIn("AccessDenied", str(ctx.exception))
        self.assertEqual(len(_OssLike.seen), 1)


if __name__ == "__main__":
    unittest.main()
