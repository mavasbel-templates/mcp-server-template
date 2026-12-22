"""mcp-domain: pure note policy and validation. No external imports."""

from __future__ import annotations

import hmac

from mcp_server_template.domain.errors import BadInputError, ComplianceError, MissingError
from mcp_server_template.domain.keys import validate_key

NOTES_PREFIX = "notes/"


class NoteNotFoundError(MissingError):
    """A requested note does not exist (UC-MCP-N1)."""


class WriteDeniedError(ComplianceError):
    """A write was attempted without write access or a valid token."""


def note_key(name: str) -> str:
    trimmed = name.strip()
    if "/" in trimmed:
        raise BadInputError("note.name_invalid", name=trimmed)
    return NOTES_PREFIX + validate_key(trimmed)


def note_name(key: str) -> str:
    return key.removeprefix(NOTES_PREFIX)


def authorize_write(allow_write: bool, expected_token: str | None, provided_token: str) -> None:
    # Read-only is the default; both the environment switch and the token must agree.
    if not allow_write:
        raise WriteDeniedError("write.read_only")
    if not expected_token or not hmac.compare_digest(
        expected_token.encode(), provided_token.encode()
    ):
        raise WriteDeniedError("write.bad_token")
