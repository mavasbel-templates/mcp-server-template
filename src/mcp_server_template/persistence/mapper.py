"""mcp-persistence: pure mapping between the persistence port Record and SQLModel entity."""

from __future__ import annotations

from mcp_server_template.application.ports import Record
from mcp_server_template.persistence.entity import RecordEntity


def to_entity(record: Record) -> RecordEntity:
    return RecordEntity(name=record.name, text=record.text)


def to_record(entity: RecordEntity) -> Record:
    return Record(name=entity.name, text=entity.text)
