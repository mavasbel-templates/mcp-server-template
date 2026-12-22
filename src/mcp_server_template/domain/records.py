"""mcp-domain: pure record policy and validation. No external imports."""

from __future__ import annotations

from mcp_server_template.domain.errors import BadInputError, MissingError
from mcp_server_template.domain.keys import validate_key


class RecordNotFoundError(MissingError):
    """A requested persisted record does not exist (UC-MCP-ORM-N1)."""


def record_name(name: str) -> str:
    trimmed = name.strip()
    if "/" in trimmed:
        raise BadInputError("record.name_invalid", name=trimmed)
    return validate_key(trimmed)
