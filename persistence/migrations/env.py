"""Alembic environment: SQLModel metadata, online migrations with a caller or URL engine."""

from __future__ import annotations

from typing import cast

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import Connection
from sqlmodel import SQLModel

from mcp_server_template.persistence import entity  # noqa: F401  (registers the table)

config = context.config
target_metadata = SQLModel.metadata


def _migrate(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    supplied = cast("Connection | None", config.attributes.get("connection"))
    if supplied is not None:
        _migrate(supplied)
        return
    url = config.get_main_option("sqlalchemy.url")
    engine = create_engine(url if url is not None else "", poolclass=pool.NullPool)
    with engine.connect() as connection:
        _migrate(connection)


run_migrations_online()
