"""Unit tests for the persistence mapper and in-memory adapter."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect
from sqlalchemy.pool import StaticPool

from mcp_server_template.application.ports import Record
from mcp_server_template.domain.errors import BadInputError, MissingError
from mcp_server_template.persistence.entity import RecordEntity
from mcp_server_template.persistence.mapper import to_entity, to_record
from mcp_server_template.persistence.memory import MemoryPersistence
from mcp_server_template.persistence.migrate import (
    MIGRATIONS,
    check,
    downgrade,
    upgrade,
)
from mcp_server_template.persistence.sqlmodel_adapter import (
    SqlModelPersistence,
    create_engine_for,
)


def test_mapper_round_trips_record_to_entity_and_back() -> None:
    """UC-MCP-ORM-01: mapper maps port Record <-> SQLModel RecordEntity without loss."""
    record = Record(name="welcome", text="hello")
    entity = to_entity(record)
    assert isinstance(entity, RecordEntity)
    assert (entity.name, entity.text) == ("welcome", "hello")
    assert to_record(entity) == record


def test_memory_persistence_saves_updates_and_loads() -> None:
    """UC-MCP-ORM-01: save inserts or replaces; missing name returns None."""
    persistence = MemoryPersistence()
    assert persistence.load("welcome") is None
    persistence.save(Record("welcome", "one"))
    persistence.save(Record("welcome", "two"))
    assert persistence.load("welcome") == Record("welcome", "two")
    assert persistence.load("other") is None


def query_in_worker(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.exec_driver_sql("select count(*) from records").scalar_one())


def test_sqlmodel_persistence_sqlite_unit() -> None:
    """UC-MCP-ORM-01: the SQLite adapter maps rows, updates, and reports missing names."""
    persistence = SqlModelPersistence(":memory:")
    assert persistence.load("welcome") is None
    persistence.save(Record("welcome", "one"))
    persistence.save(Record("welcome", "two"))
    assert persistence.load("welcome") == Record("welcome", "two")
    assert persistence.load("missing") is None


def test_create_engine_for_memory_uses_static_pool_and_cross_thread_connections() -> None:
    engine = create_engine_for(":memory:")
    assert engine.url.database is None
    assert isinstance(engine.pool, StaticPool)
    upgrade(engine)
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(query_in_worker, engine).result() == 0


def test_create_engine_for_file_accepts_connections_from_a_worker_thread(tmp_path: Path) -> None:
    database = tmp_path / "app.sqlite"
    engine = create_engine_for(str(database))
    assert engine.url.database == str(database)
    upgrade(engine)
    with engine.connect() as connection:
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(connection.exec_driver_sql, "select 1").result().scalar_one() == 1
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(query_in_worker, engine).result() == 0


def test_migrate_creates_checks_and_downgrades_exact_schema(tmp_path: Path) -> None:
    """UC-MCP-ORM-01 / UC-MCP-ORM-N1: Alembic applies the exact schema and check detects drift."""
    engine = create_engine_for(":memory:")
    upgrade(engine)
    columns = {column["name"]: column for column in inspect(engine).get_columns("records")}
    assert list(columns) == ["name", "text"]
    assert columns["name"]["nullable"] is False
    assert columns["text"]["nullable"] is False
    assert inspect(engine).get_pk_constraint("records")["constrained_columns"] == ["name"]
    check(engine)
    downgrade(engine)
    assert "records" not in inspect(engine).get_table_names()
    with pytest.raises(BadInputError):
        check(engine)
    upgrade(engine)
    check(engine)
    with pytest.raises(MissingError):
        upgrade(create_engine_for(str(tmp_path / "missing-directory" / "app.sqlite")))


def test_migrate_url_branch_runs_online_migrations(tmp_path: Path) -> None:
    database = tmp_path / "url.sqlite"
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.upgrade(config, "head")
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "select count(*) from sqlite_master where type = 'table' and name = 'records'"
        ).fetchone() == (1,)
    command.downgrade(config, "base")
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "select count(*) from sqlite_master where type = 'table' and name = 'records'"
        ).fetchone() == (0,)


def test_check_detects_column_type_drift() -> None:
    engine = create_engine_for(":memory:")
    upgrade(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("alter table records rename to records_old")
        connection.exec_driver_sql(
            "create table records (name integer not null primary key, text varchar not null)"
        )
    with pytest.raises(BadInputError):
        check(engine)
