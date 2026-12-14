"""mcp-infrastructure: MCPServer transport. Read-only tools by default."""

from __future__ import annotations

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from ..application.tools import Tools
from ..domain.notes import Note
from .memory import InMemoryNoteStore, StderrAuditLog


def build_server(
    *,
    allow_write: bool = False,
    write_token: str = "",
) -> MCPServer:
    store = InMemoryNoteStore([Note(name="welcome", text="placeholder note")])
    tools = Tools(
        store,
        StderrAuditLog(),
        allow_write=allow_write,
        write_token=write_token,
    )
    server = MCPServer("mcp-server-template")
    server.tool(
        title="List notes",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )(tools.list_notes)
    server.tool(
        title="Read note",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True),
    )(tools.read_note)
    server.tool(
        title="Write note (gated)",
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True),
    )(tools.write_note)
    return server
