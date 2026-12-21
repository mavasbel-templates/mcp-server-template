"""mcp-persistence: SQLModel adapter for PersistencePort, migrating on construction."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session

from ..application.ports import Record
from ..domain.errors import MissingError
from .entity import RecordEntity
from .mapper import to_entity, to_record
from .migrate import upgrade


def create_engine_for(database: str) -> Engine:
    if database == ":memory:":
        return create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    # SQLAlchemy 2.1 defaults file-backed SQLite engines to check_same_thread=False.
    return create_engine(f"sqlite:///{database}")


class SqlModelPersistence:
    def __init__(self, database: str) -> None:
        self._engine = create_engine_for(database)
        upgrade(self._engine)

    def save(self, record: Record) -> None:
        try:
            with Session(self._engine) as session:
                entity = session.get(RecordEntity, record.name)
                if entity is None:
                    session.add(to_entity(record))
                else:
                    entity.text = record.text
                session.commit()
        except SQLAlchemyError as error:
            raise MissingError("persistence.unavailable") from error

    def load(self, name: str) -> Record | None:
        try:
            with Session(self._engine) as session:
                entity = session.get(RecordEntity, name)
        except SQLAlchemyError as error:
            raise MissingError("persistence.unavailable") from error
        return None if entity is None else to_record(entity)
