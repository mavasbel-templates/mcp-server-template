from __future__ import annotations

import asyncio
from typing import Any

import pytest

from mcp_server_template.infrastructure.server import build_server


def list_tools(server: object) -> list[object]:
    return asyncio.run(server.list_tools())  # type: ignore[attr-defined]


def test_build_server_registers_tools() -> None:
    server = build_server()
    assert server.name == "mcp-server-template"


def test_tool_names_and_read_only_hints() -> None:
    tools = list_tools(build_server())
    by_name = {tool.name: tool for tool in tools}  # type: ignore[attr-defined]
    assert sorted(by_name) == ["list_notes", "read_note", "write_note"]
    assert by_name["list_notes"].annotations.read_only_hint is True  # type: ignore[attr-defined]
    assert by_name["read_note"].annotations.read_only_hint is True  # type: ignore[attr-defined]
    assert by_name["write_note"].annotations.read_only_hint is False  # type: ignore[attr-defined]
    assert by_name["write_note"].annotations.idempotent_hint is True  # type: ignore[attr-defined]


def test_tools_call_through_server_read_only_default() -> None:
    server = build_server()
    listed = asyncio.run(server.call_tool("list_notes", {}))
    assert listed is not None
    read = asyncio.run(server.call_tool("read_note", {"name": "welcome"}))
    assert read is not None
    with pytest.raises(Exception, match="Error executing tool write_note"):
        asyncio.run(server.call_tool("write_note", {"name": "x", "text": "y"}))


def _text(result: object) -> str:
    content = result.content  # type: ignore[attr-defined]
    return str(content[0].text)


def test_tool_titles_and_idempotency_are_pinned() -> None:
    tools: list[Any] = list_tools(build_server())
    by_name = {tool.name: tool for tool in tools}
    assert by_name["list_notes"].title == "List notes"
    assert by_name["read_note"].title == "Read note"
    assert by_name["write_note"].title == "Write note (gated)"
    for tool in tools:
        assert tool.annotations.idempotent_hint is True
        expected_read_only = tool.name != "write_note"
        assert tool.annotations.read_only_hint is expected_read_only


def test_default_server_is_read_only_and_seeded(capsys: pytest.CaptureFixture[str]) -> None:
    server = build_server()
    assert (
        _text(asyncio.run(server.call_tool("read_note", {"name": "welcome"}))) == "placeholder note"
    )
    with pytest.raises(Exception, match="Error executing tool write_note"):
        asyncio.run(server.call_tool("write_note", {"name": "x", "text": "y"}))
    err = capsys.readouterr().err
    assert "audit write_denied name='x' reason=server is read-only by default" in err


def test_gated_server_writes_with_matching_token(capsys: pytest.CaptureFixture[str]) -> None:
    server = build_server(allow_write=True, write_token="t")
    written = asyncio.run(
        server.call_tool("write_note", {"name": "n", "text": "body", "confirm_token": "t"})
    )
    assert _text(written) == "n"
    assert _text(asyncio.run(server.call_tool("read_note", {"name": "n"}))) == "body"
    assert "audit write_allowed name='n'" in capsys.readouterr().err


def test_build_server_default_token_is_not_a_literal() -> None:
    server = build_server(allow_write=True)
    with pytest.raises(Exception, match="Error executing tool write_note"):
        asyncio.run(
            server.call_tool("write_note", {"name": "n", "text": "b", "confirm_token": "XXXX"})
        )
