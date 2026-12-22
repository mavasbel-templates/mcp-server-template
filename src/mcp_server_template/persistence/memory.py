"""mcp-persistence: in-memory PersistencePort adapter for the default/zero-config path."""

from __future__ import annotations

from mcp_server_template.application.ports import Record


class MemoryPersistence:
    def __init__(self) -> None:
        self._records: dict[str, Record] = {}

    def save(self, record: Record) -> None:
        self._records[record.name] = record

    def load(self, name: str) -> Record | None:
        return self._records.get(name)
