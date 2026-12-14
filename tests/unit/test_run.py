from __future__ import annotations

from typing import Any

import pytest

from mcp_server_template.infrastructure.server import build_server
from mcp_server_template.main import run


def test_build_server_registers_tools() -> None:
    server = build_server()
    assert server.name == "mcp-server-template"


def test_config_from_env_defaults_to_read_only() -> None:
    assert run.config_from_env({}) == (False, "")


def test_config_from_env_reads_switch_and_token() -> None:
    assert run.config_from_env({"MCP_ALLOW_WRITE": "1", "MCP_WRITE_TOKEN": "x"}) == (True, "x")


def test_main_wires_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    class FakeServer:
        def run(self) -> None:
            calls.append({"ran": True})

    def fake_build_server(**kwargs: Any) -> FakeServer:
        calls.append(kwargs)
        return FakeServer()

    monkeypatch.setattr("mcp_server_template.infrastructure.server.build_server", fake_build_server)
    assert run.main({"MCP_ALLOW_WRITE": "1", "MCP_WRITE_TOKEN": "t"}) == 0
    assert calls[0] == {"allow_write": True, "write_token": "t"}
    assert calls[1] == {"ran": True}
