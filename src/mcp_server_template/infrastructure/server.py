"""mcp-infrastructure: inbound MCP adapter. Registers the tools; read-only tools by default."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from mcp_server_template.application.tools import ToolFailure, Tools

READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, idempotent_hint=True)
WRITE_ONCE = ToolAnnotations(read_only_hint=False, idempotent_hint=False)


def guarded(tool: Callable[..., Any]) -> Callable[..., Any]:
    """Turn a ToolFailure into an MCP ToolError so its localised message reaches the client."""

    @functools.wraps(tool)
    def call(*args: Any, **kwargs: Any) -> Any:
        try:
            return tool(*args, **kwargs)
        except ToolFailure as failure:
            raise ToolError(str(failure)) from failure

    return call


def build_server(tools: Tools) -> MCPServer:
    server = MCPServer("mcp-server-template")
    registrations: list[tuple[Callable[..., Any], str, ToolAnnotations]] = [
        (tools.greet, "Greet", READ),
        (tools.list_notes, "List notes", READ),
        (tools.read_note, "Read note", READ),
        (tools.write_note, "Write note (gated)", WRITE),
        (tools.delete_note, "Delete note (gated)", WRITE),
        (tools.secret_status, "Secret status (masked)", READ),
        (tools.put_object, "Put object (gated)", WRITE),
        (tools.get_object, "Get object", READ),
        (tools.sql_query, "SQL query (read-only)", READ),
        (tools.sql_execute, "SQL execute (gated)", WRITE_ONCE),
        (tools.verify_token, "Verify token", READ),
        (tools.complete, "Complete", READ),
        (tools.save_record, "Save record (gated)", WRITE),
        (tools.read_record, "Read record", READ),
    ]
    for tool, title, hints in registrations:
        server.tool(title=title, annotations=hints)(guarded(tool))
    return server
