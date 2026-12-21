"""mcp-persistence: SQLModel table entity. Only the persistence layer imports ORM types."""

from __future__ import annotations

from sqlmodel import Field, SQLModel


class RecordEntity(SQLModel, table=True):
    __tablename__ = "records"

    name: str = Field(primary_key=True)
    text: str
