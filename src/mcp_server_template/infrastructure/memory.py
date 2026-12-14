"""mcp-infrastructure: in-memory store and stderr audit adapters."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from ..domain.notes import Note, NoteNotFoundError


class InMemoryNoteStore:
    def __init__(self, initial: Sequence[Note] | None = None) -> None:
        self._notes = {note.name: note for note in initial or ()}

    def list_names(self) -> Sequence[str]:
        return list(self._notes)

    def read(self, name: str) -> Note:
        try:
            return self._notes[name]
        except KeyError as error:
            raise NoteNotFoundError(name) from error

    def write(self, note: Note) -> None:
        self._notes[note.name] = note


class StderrAuditLog:
    def record(self, event: str) -> None:
        print(f"audit {event}", file=sys.stderr)
