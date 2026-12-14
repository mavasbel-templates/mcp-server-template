from __future__ import annotations

import pytest

from mcp_server_template.application.tools import Tools
from mcp_server_template.domain.notes import Note, NoteNotFoundError, WriteDeniedError
from mcp_server_template.infrastructure.memory import InMemoryNoteStore


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[str] = []

    def record(self, event: str) -> None:
        self.events.append(event)


def build_tools(*, allow_write: bool = False, token: str = "") -> tuple[Tools, FakeAudit]:
    audit = FakeAudit()
    store = InMemoryNoteStore([Note(name="welcome", text="text of welcome")])
    return Tools(store, audit, allow_write=allow_write, write_token=token), audit


def test_list_and_read() -> None:
    """UC-MCP-01: read-only tools list and read without write access."""
    tools, _ = build_tools()
    assert tools.list_notes() == ["welcome"]
    assert tools.read_note("welcome") == "text of welcome"


def test_read_missing_note_is_typed_error() -> None:
    tools, _ = build_tools()
    with pytest.raises(NoteNotFoundError):
        tools.read_note("missing")


def test_write_denied_by_default_is_audited() -> None:
    tools, audit = build_tools()
    with pytest.raises(WriteDeniedError):
        tools.write_note("new", "body", "anything")
    assert audit.events and "write_denied" in audit.events[0]


def test_write_denied_on_bad_token_is_audited() -> None:
    tools, audit = build_tools(allow_write=True, token="right")
    with pytest.raises(WriteDeniedError):
        tools.write_note("new", "body", "wrong")
    assert "write_denied" in audit.events[0]


def test_write_allowed_with_token_and_audited() -> None:
    tools, audit = build_tools(allow_write=True, token="right")
    assert tools.write_note("  new  ", "body", "right") == "new"
    assert "write_allowed" in audit.events[0]
    assert tools.read_note("new") == "body"


def test_write_rejects_blank_text() -> None:
    tools, _ = build_tools(allow_write=True, token="right")
    with pytest.raises(ValueError, match="text must not be empty"):
        tools.write_note("new", "   ", "right")


def test_list_is_sorted() -> None:
    audit = FakeAudit()
    tools = Tools(InMemoryNoteStore([Note("b", "x"), Note("a", "y")]), audit)
    assert tools.list_notes() == ["a", "b"]


def test_constructor_defaults_deny_writes() -> None:
    audit = FakeAudit()
    tools = Tools(InMemoryNoteStore(), audit)
    with pytest.raises(WriteDeniedError) as caught:
        tools.write_note("n", "b")
    assert str(caught.value) == "server is read-only by default"
    assert audit.events[0].startswith("write_denied name='n' reason=server is read-only")


def test_constructor_default_token_is_empty() -> None:
    tools = Tools(InMemoryNoteStore(), FakeAudit(), allow_write=True)
    with pytest.raises(WriteDeniedError) as caught:
        tools.write_note("n", "b", "")
    assert str(caught.value) == "missing or invalid confirm token"


def test_default_confirm_token_never_matches() -> None:
    tools = Tools(InMemoryNoteStore(), FakeAudit(), allow_write=True, write_token="XXXX")
    with pytest.raises(WriteDeniedError):
        tools.write_note("n", "b")


def test_write_blank_text_message_is_exact() -> None:
    tools = Tools(InMemoryNoteStore(), FakeAudit(), allow_write=True, write_token="t")
    with pytest.raises(ValueError) as caught:
        tools.write_note("n", "   ", "t")
    assert str(caught.value) == "text must not be empty or blank"


def test_default_token_is_not_a_literal() -> None:
    tools = Tools(InMemoryNoteStore(), FakeAudit(), allow_write=True)
    with pytest.raises(WriteDeniedError):
        tools.write_note("n", "b", "XXXX")
