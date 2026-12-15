"""Test helpers shared by every tier. Values are obviously fake."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from mcp_server_template.domain.errors import AppError

HMAC_KEY = "example-hmac-key-not-real"
WRITE_TOKEN = "example-token-not-real"
ISSUER = "mcp-server-template"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_token(
    claims: dict[str, Any], key: str = HMAC_KEY, header: dict[str, Any] | None = None
) -> str:
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"} if header is None else header).encode())
    body = b64(json.dumps(claims).encode())
    signature = hmac.new(key.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{b64(signature)}"


def good_claims(**extra: Any) -> dict[str, Any]:
    return {"iss": ISSUER, "aud": ISSUER, "exp": 4_000_000_000, "sub": "user-1", **extra}


@contextmanager
def raises(kind: type[AppError], key: str, /, **params: str) -> Iterator[None]:
    """Expect exactly `kind` with this message key and these parameters."""
    with pytest.raises(AppError) as caught:
        yield
    assert type(caught.value) is kind, caught.value
    assert (caught.value.key, caught.value.params) == (key, params)


def completion_reply(text: str) -> dict[str, Any]:
    return {
        "text": text,
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 2},
    }


class CompletionHandler(http.server.BaseHTTPRequestHandler):
    """POST /ok echoes model, max_tokens and last message; /status 503; /malformed, /shape bad."""

    def do_POST(self) -> None:  # noqa: N802 (http.server naming)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/status":
            self.send_response(503)
            self.end_headers()
            return
        if self.path == "/malformed":
            body = b"not json"
        elif self.path == "/shape":
            body = b"[]"
        else:
            last = request["messages"][-1]
            text = (
                f"echo: {request['model']}|{request['max_tokens']}|{last['role']}|{last['content']}"
            )
            body = json.dumps(completion_reply(text)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return None


@contextmanager
def completion_server() -> Iterator[str]:
    """A local standard-library HTTP server; yields its base URL."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CompletionHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def silent_listener() -> Iterator[str]:
    """A socket that listens but never answers; yields its URL (requests time out)."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/"


def closed_port_url() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}/"
