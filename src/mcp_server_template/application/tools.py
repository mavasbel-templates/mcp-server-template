"""mcp-application: tool use cases over the ports."""

from __future__ import annotations

from ..domain.notes import (
    Note,
    WriteDeniedError,
    authorize_write,
    validate_name,
)
from .ports import AuditLog, NoteStore


class Tools:
    def __init__(
        self,
        store: NoteStore,
        audit: AuditLog,
        *,
        allow_write: bool = False,
        write_token: str = "",
    ) -> None:
        self._store = store
        self._audit = audit
        self._allow_write = allow_write
        self._write_token = write_token

    def list_notes(self) -> list[str]:
        """List the names of available notes."""
        return sorted(self._store.list_names())

    def read_note(self, name: str) -> str:
        """Read one note by name."""
        note = self._store.read(validate_name(name))
        return note.text

    def write_note(self, name: str, text: str, confirm_token: str = "") -> str:
        """Write a note. Denied unless write access and a matching confirm token are set."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must not be empty or blank")
        try:
            authorize_write(self._allow_write, self._write_token, confirm_token)
        except WriteDeniedError as error:
            self._audit.record(f"write_denied name={name!r} reason={error}")
            raise
        cleaned = validate_name(name)
        self._store.write(Note(name=cleaned, text=text))
        self._audit.record(f"write_allowed name={cleaned!r}")
        return cleaned
