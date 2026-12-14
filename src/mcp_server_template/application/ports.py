"""mcp-application: inbound tool contracts and outbound ports."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from ..domain.notes import Note


class NoteStore(Protocol):
    def list_names(self) -> Sequence[str]: ...

    def read(self, name: str) -> Note: ...

    def write(self, note: Note) -> None: ...


class AuditLog(Protocol):
    def record(self, event: str) -> None: ...
