#!/usr/bin/env python3
"""Local prompt-cache relay for Codex on HopsAPI (owner 2026-12-02, cost study item 1).

Why: about 45% of the Codex bill was the whole 150-230K-token context re-billed at the uncached price after Codex sat
idle waiting on remote H3 work -- HopsAPI's default prompt-cache retention is best-effort (a 12-minute idle gap lost
it, a 23-minute one kept it).  ``prompt_cache_retention: "24h"`` kept the cache across 12- and 35-minute gaps, costs
no cache-write fee, and adds nothing when the request carries its own ``instructions`` (Codex always does).  The
Codex CLI cannot send that field (it sends ``prompt_cache_key`` only), so this relay adds it.

Measured catch (0899 E24/E25 and a direct probe, 2026-12-03): on HopsAPI a hit on the 24 h cache is capped at exactly
92% of the input (20764 / 22570 cached, two 24 h calls; a default call after a 24 h one is capped too; a 24 h call
after default ones misses completely), so every Codex step pays 8% uncached -- E25: 8.3M of its 10.6M uncached tokens.
The default retention gives 99% on back-to-back calls, but calls minutes apart hit or miss at random (4- and 8-minute
probes, touched or not), so neither turning the field off nor keep-warm touches is reliably cheaper.  The lever is on
the provider side (lift the 92% cap); keep the field until then.

What it does, and nothing more:
* listens on 127.0.0.1 only; forwards every request to the provider base URL unchanged, except that a JSON
  ``POST .../responses`` body without ``prompt_cache_retention`` gets ``"prompt_cache_retention": "24h"``;
* streams the response back as it arrives (Codex reads SSE);
* fail-open: an upstream 400 that names the field is retried once without it, and injection stays off for the rest
  of the process; ``codex_production`` only points Codex at the relay after its health check answers, otherwise Codex
  talks to the provider directly as before (``relay_base_url``);
* never logs, prints or stores a header or a body (the Authorization header is passed through in memory only).

  codex_cache_relay.py serve --upstream https://hopsapi.com/v1 [--port 0]   (run detached by ``ensure``)
  codex_cache_relay.py status

``NALU_CODEX_CACHE_RELAY=off`` disables it (Codex goes direct).
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

VERSION = "1"
RETENTION = "24h"
HEALTH_PATH = "/__nalu_relay_health"
ENV_SWITCH = "NALU_CODEX_CACHE_RELAY"
STATE_NAME = "codex_cache_relay.json"
UPSTREAM_TIMEOUT_S = 900
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
               "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}


def enabled(environ: Any = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(ENV_SWITCH) or "").strip().lower() not in ("off", "0", "false", "no")


def inject(body: bytes, path: str, method: str, *, retention: str = RETENTION) -> tuple[bytes, bool]:
    """(body to send, injected?).  Only a JSON object POSTed to a ``/responses`` path without the field."""
    if method != "POST" or not urllib.parse.urlsplit(path).path.rstrip("/").endswith("/responses"):
        return body, False
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return body, False
    if not isinstance(payload, dict) or "prompt_cache_retention" in payload:
        return body, False
    payload["prompt_cache_retention"] = retention
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), True


def rejects_field(status: int, body: bytes) -> bool:
    return status == 400 and b"prompt_cache_retention" in body


class Relay(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], upstream: str, *, opener: Any = None) -> None:
        super().__init__(addr, Handler)
        parts = urllib.parse.urlsplit(upstream.rstrip("/"))
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ValueError("upstream must be an http(s) URL")
        self.upstream = parts
        self.inject_on = True
        self.lock = threading.Lock()
        self.counts = {"requests": 0, "injected": 0, "fallbacks": 0, "errors": 0}
        self.opener = opener or self._connect

    def _connect(self) -> http.client.HTTPConnection:
        port = self.upstream.port or (443 if self.upstream.scheme == "https" else 80)
        if self.upstream.scheme == "https":
            return http.client.HTTPSConnection(self.upstream.hostname, port, timeout=UPSTREAM_TIMEOUT_S,
                                               context=ssl.create_default_context())
        return http.client.HTTPConnection(self.upstream.hostname, port, timeout=UPSTREAM_TIMEOUT_S)

    def count(self, key: str) -> None:
        with self.lock:
            self.counts[key] += 1

    def target(self, path: str) -> str:
        """Local ``/v1/responses?x`` -> upstream ``<base path>/responses?x`` (the local prefix mirrors the base)."""
        local = urllib.parse.urlsplit(path)
        base = self.upstream.path.rstrip("/")
        rest = local.path
        if base and rest.startswith(base + "/"):
            rest = rest[len(base):]
        elif rest.startswith("/v1/"):
            rest = rest[3:]
        return base + rest + (f"?{local.query}" if local.query else "")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Relay

    def log_message(self, *args: Any) -> None:  # never log requests (headers carry the key)
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path == HEALTH_PATH:
            out = json.dumps({"ok": True, "version": VERSION, "pid": os.getpid(),
                              "upstream": f"{self.server.upstream.scheme}://{self.server.upstream.netloc}"
                                          f"{self.server.upstream.path}",
                              "inject": self.server.inject_on, **self.server.counts}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self._forward(b"")

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self._forward(self.rfile.read(length) if length > 0 else b"")

    do_PUT = do_POST  # noqa: N815
    do_DELETE = do_GET  # noqa: N815

    def _send_upstream(self, body: bytes) -> tuple[Any, Any]:
        conn = self.server.opener()
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        headers["Host"] = self.server.upstream.netloc
        headers["Accept-Encoding"] = "identity"
        if body or self.command in ("POST", "PUT"):
            headers["Content-Length"] = str(len(body))
        conn.request(self.command, self.server.target(self.path), body=body or None, headers=headers)
        return conn, conn.getresponse()

    def _forward(self, body: bytes) -> None:
        self.server.count("requests")
        injected = False
        send = body
        if self.server.inject_on:
            send, injected = inject(body, self.path, self.command)
        try:
            conn, resp = self._send_upstream(send)
            if injected and resp.status == 400:
                first = resp.read()
                conn.close()
                if rejects_field(400, first):  # the provider does not know the field: fail open, stop injecting
                    self.server.inject_on = False
                    self.server.count("fallbacks")
                    conn, resp = self._send_upstream(body)
                else:
                    self._reply_bytes(resp, first)
                    return
            if injected:
                self.server.count("injected")
            self._stream(resp)
            conn.close()
        except (OSError, http.client.HTTPException) as exc:
            self.server.count("errors")
            msg = json.dumps({"error": {"message": f"nalu relay upstream error: {type(exc).__name__}",
                                        "type": "relay_upstream_error"}}).encode()
            try:
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(msg)
            except OSError:
                pass
            self.close_connection = True

    def _headers_from(self, resp: Any) -> None:
        self.send_response(resp.status, resp.reason)
        for k, v in resp.getheaders():
            if k.lower() not in HOP_HEADERS:
                self.send_header(k, v)

    def _reply_bytes(self, resp: Any, data: bytes) -> None:
        self._headers_from(resp)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, resp: Any) -> None:
        """Chunked pass-through, flushed per read: Codex sees each SSE event as soon as the provider sends it."""
        self._headers_from(resp)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        while True:
            chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
            if not chunk:
                break
            self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


# ------------------------------------------------------------------------------------------------ lifecycle
def state_path(runtime: Path) -> Path:
    return Path(runtime) / "runtime" / "run" / STATE_NAME


def health(port: int, timeout: float = 1.5) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}{HEALTH_PATH}", timeout=timeout) as r:  # noqa: S310
            data = json.loads(r.read() or b"{}")
            return data if data.get("ok") else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _norm(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def ensure(runtime: Path, upstream: str, *, wait_s: float = 5.0, python: str | None = None) -> str | None:
    """The relay's local base URL (``http://127.0.0.1:<port><base path>``), starting it detached when needed;
    None when disabled, not a HopsAPI upstream, or not healthy -- the caller then talks to the provider directly."""
    if not enabled():
        return None
    upstream = _norm(upstream)
    parts = urllib.parse.urlsplit(upstream)
    if parts.scheme != "https" or not (parts.hostname or "").endswith("hopsapi.com"):
        return None   # the field was measured on HopsAPI only
    path = state_path(runtime)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    port = state.get("port")
    if isinstance(port, int) and _norm(state.get("upstream")) == upstream:
        h = health(port)
        if h and _norm(h.get("upstream")) == upstream and str(h.get("version")) == VERSION:
            return f"http://127.0.0.1:{port}{parts.path.rstrip('/')}"
    port = _free_port()
    path.parent.mkdir(parents=True, exist_ok=True)
    log = path.with_suffix(".err")
    try:
        with open(log, "ab") as err:
            proc = subprocess.Popen([python or sys.executable, str(Path(__file__).resolve()), "serve", "--upstream",
                                     upstream, "--port", str(port)], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=err, start_new_session=True)
    except OSError:
        return None
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if health(port, timeout=0.5):
            tmp = path.with_suffix(".part")
            tmp.write_text(json.dumps({"pid": proc.pid, "port": port, "upstream": upstream, "version": VERSION,
                                       "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}),
                           encoding="utf-8")
            os.replace(tmp, path)
            return f"http://127.0.0.1:{port}{parts.path.rstrip('/')}"
        if proc.poll() is not None:
            return None
        time.sleep(0.1)
    try:
        proc.terminate()
    except OSError:
        pass
    return None


def serve(upstream: str, port: int) -> int:
    server = Relay(("127.0.0.1", port), upstream)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--upstream", required=True)
    s.add_argument("--port", type=int, default=0)
    st = sub.add_parser("status")
    st.add_argument("--runtime-root", default=os.environ.get("NALU_RUNTIME_ROOT") or "~/nalu_runtime")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        return serve(a.upstream, a.port)
    path = state_path(Path(a.runtime_root).expanduser())
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    print(json.dumps({"state": state, "health": health(state["port"]) if state.get("port") else None}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
