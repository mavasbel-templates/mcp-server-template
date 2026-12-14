"""mcp-domain: pure note policy and validation. No external imports."""

from __future__ import annotations

from dataclasses import dataclass


class NoteNotFoundError(LookupError):
    """A requested note does not exist (UC-MCP-N1)."""


class WriteDeniedError(PermissionError):
    """A write was attempted without write access or a valid token."""


@dataclass(frozen=True)
class Note:
    name: str
    text: str


def validate_name(name: str) -> str:
    if not isinstance(name, str):
        raise TypeError("name must be a string")
    trimmed = name.strip()
    if not trimmed:
        raise ValueError("name must not be empty or blank")
    if "/" in trimmed or "\\" in trimmed:
        raise ValueError("name must not contain path separators")
    return trimmed


def authorize_write(allow_write: bool, expected_token: str, provided_token: str) -> None:
    # Read-only is the default; both the environment switch and the token must agree.
    if not allow_write:
        raise WriteDeniedError("server is read-only by default")
    if not expected_token or provided_token != expected_token:
        raise WriteDeniedError("missing or invalid confirm token")
