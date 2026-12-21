"""E2E tier: the stdio transport, in process through `python -m` entry code and as a subprocess."""

from __future__ import annotations

import importlib
import io
import json
import os
import runpy
import subprocess
import sys
import threading
from pathlib import Path
from typing import IO, Any

import pytest
from support import WRITE_TOKEN

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "e2e", "version": "0"},
    },
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def tool_call(request_id: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    params = {"name": name, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": params}


def session(send: IO[str], receive: IO[str]) -> list[dict[str, Any]]:
    """Initialise, list tools, call a read tool and a denied write tool."""
    replies: list[dict[str, Any]] = []
    for message in (
        INITIALIZE,
        INITIALIZED,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        tool_call(3, "greet", {"name": "Ana", "locale": "es"}),
        tool_call(4, "write_note", {"name": "x", "text": "y", "confirm_token": WRITE_TOKEN}),
    ):
        send.write(json.dumps(message) + "\n")
        send.flush()
        if "id" in message:
            replies.append(json.loads(receive.readline()))
    return replies


def check(replies: list[dict[str, Any]]) -> None:
    assert replies[0]["result"]["serverInfo"]["name"] == "mcp-server-template"
    assert len(replies[1]["result"]["tools"]) == 14
    assert replies[2]["result"]["structuredContent"] == {"result": "¡Hola, Ana!"}
    denied = replies[3]["result"]
    assert denied["isError"] is True
    assert denied["content"][0]["text"] == (
        "Error executing tool write_note: error 4: Server is read-only by default"
    )


def test_stdio_in_process_through_module_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """UC-MCP-01 / UC-MCP-N1: `python -m mcp_server_template.main` code path, in process."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith(
            ("MCP_", "APP_", "LC_", "LANG", "STORE_", "SECRETS_", "LLM_", "LOCALE_")
        ):
            monkeypatch.delenv(name)
    stdin_read, stdin_write = os.pipe()
    stdout_read, stdout_write = os.pipe()
    monkeypatch.setattr(
        sys, "stdin", io.TextIOWrapper(os.fdopen(stdin_read, "rb"), encoding="utf-8")
    )
    monkeypatch.setattr(
        sys,
        "stdout",
        io.TextIOWrapper(os.fdopen(stdout_write, "wb"), encoding="utf-8", write_through=True),
    )
    outcome: dict[str, object] = {}

    def serve() -> None:
        try:
            runpy.run_module("mcp_server_template.main", run_name="__main__")
        except SystemExit as stop:
            outcome["code"] = stop.code

    worker = threading.Thread(target=serve)
    worker.start()
    with os.fdopen(stdin_write, "w") as send, os.fdopen(stdout_read, "r") as receive:
        replies = session(send, receive)
        send.close()
        worker.join(timeout=30)
    assert outcome == {"code": 0}
    check(replies)


def test_plain_import_does_not_start_a_server() -> None:
    module = importlib.import_module("mcp_server_template.main.__main__")
    assert module.__name__ == "mcp_server_template.main.__main__"


def test_stdio_subprocess_smoke(tmp_path: Path) -> None:
    """UC-MCP-01: the installed module runs as a stdio server process."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "MCP_ALLOW_WRITE": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    process = subprocess.Popen(  # noqa: S603 (fixed argv)
        [sys.executable, "-m", "mcp_server_template.main"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        env=env,
    )
    assert process.stdin is not None and process.stdout is not None
    replies = session(process.stdin, process.stdout)
    process.stdin.close()
    assert process.wait(timeout=30) == 0
    check(replies)
    assert process.stderr is not None
    assert (
        "audit write_denied tool=write_note target='x' reason=write.read_only"
        in process.stderr.read()
    )
