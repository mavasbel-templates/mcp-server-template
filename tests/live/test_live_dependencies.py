"""Live tier: each adapter against its real dependency (file system, sqlite file, HTTP server)."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest
from support import (
    closed_port_url,
    completion_server,
    good_claims,
    make_token,
    raises,
    silent_listener,
)

from mcp_server_template.application.ports import Record
from mcp_server_template.application.tools import Ports, Settings, ToolFailure, Tools
from mcp_server_template.domain.completion import CompletionRequest, Message
from mcp_server_template.domain.errors import BadInputError, ComplianceError, MissingError
from mcp_server_template.domain.secrets import Secret
from mcp_server_template.infrastructure.audit import StderrAuditLog
from mcp_server_template.infrastructure.clock import SystemClock
from mcp_server_template.infrastructure.env_file_secrets import EnvFileSecrets
from mcp_server_template.infrastructure.file_object_store import FileObjectStore
from mcp_server_template.infrastructure.file_store import FileStore
from mcp_server_template.infrastructure.fixture_completion import FixtureCompletion
from mcp_server_template.infrastructure.hmac_jwt_verifier import HmacJwtVerifier
from mcp_server_template.infrastructure.http_completion import HttpCompletion
from mcp_server_template.infrastructure.json_file_locale import JsonFileLocale
from mcp_server_template.infrastructure.sqlite_sql import SqliteSql
from mcp_server_template.infrastructure.vault_shape_secrets import VaultShapeSecrets
from mcp_server_template.persistence.memory import MemoryPersistence
from mcp_server_template.persistence.migrate import check, downgrade, upgrade
from mcp_server_template.persistence.sqlmodel_adapter import (
    SqlModelPersistence,
    create_engine_for,
)

LOCALES = Path(__file__).resolve().parents[2] / "src/mcp_server_template/locales"
FIXTURE = Path(__file__).resolve().parents[2] / "src/mcp_server_template/fixtures/completion.jsonl"


def request(prompt: str) -> CompletionRequest:
    return CompletionRequest("model-x", (Message("user", prompt),), 16)


def test_i18n_shipped_bundles() -> None:
    """UC-MCP-I18N-01: the shipped en/es bundles on disk."""
    locale = JsonFileLocale(LOCALES)
    assert locale.negotiate(["es_MX.UTF-8"]) == "es"
    assert locale.translate("greeting", {"name": "Ana"}, "es") == "¡Hola, Ana!"
    assert locale.translate("greeting", {"name": "Ana"}, "en") == "Hello, Ana!"
    assert (
        locale.translate("error.missing_config", {"name": "STORE_ROOT"}, "en")
        == "missing configuration: STORE_ROOT"
    )
    assert (
        locale.translate("error.missing_config", {"name": "STORE_ROOT"}, "es")
        == "falta la configuración: STORE_ROOT"
    )


def test_i18n_negative(tmp_path: Path) -> None:
    """UC-MCP-I18N-N1: malformed bundle on disk; missing key."""
    (tmp_path / "en.json").write_text("{")
    with raises(BadInputError, "locale.bad_bundle", tag="en"):
        JsonFileLocale(tmp_path).translate("greeting", {}, "en")
    with raises(MissingError, "locale.missing_key", key="nope"):
        JsonFileLocale(LOCALES).translate("nope", {}, "en")


def test_store_on_disk(tmp_path: Path) -> None:
    """UC-MCP-STORE-01: atomic writes survive a fresh adapter instance."""
    FileStore(tmp_path).put("notes/a", b"1")
    assert FileStore(tmp_path).get("notes/a") == b"1"
    assert FileStore(tmp_path).list("notes/") == ["notes/a"]
    assert [p.name for p in (tmp_path / "notes").iterdir()] == ["a"]


def test_store_negative(tmp_path: Path) -> None:
    """UC-MCP-STORE-N1: traversal key and missing root."""
    with raises(BadInputError, "key.invalid", key="../escape"):
        FileStore(tmp_path).put("../escape", b"")
    assert not (tmp_path.parent / "escape").exists()
    with raises(MissingError, "store.root_missing", path=str(tmp_path / "absent")):
        FileStore(tmp_path / "absent")


def test_objects_on_disk(tmp_path: Path) -> None:
    """UC-MCP-OBJ-01 / UC-MCP-OBJ-N1."""
    etag = FileObjectStore(tmp_path).put_object("bucket-1", "k", b"hi", "text/plain")
    assert FileObjectStore(tmp_path).get_object("bucket-1", "k") == (b"hi", "text/plain", etag)
    with raises(MissingError, "object.missing", bucket="bucket-1", key="nope"):
        FileObjectStore(tmp_path).get_object("bucket-1", "nope")


def test_secrets_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-SECRETS-01 / UC-MCP-SECRETS-N1: env file and vault-shape file on disk."""
    env_file = tmp_path / ".env"
    env_file.write_text("MCP_WRITE_TOKEN=example-token-not-real\n")
    assert str(EnvFileSecrets(env_file).get("MCP_WRITE_TOKEN")) == "exam****"
    vault = tmp_path / "vault.json"
    vault.write_text(json.dumps({"app/db": {"data": {"data": {"pw": "pw"}}}}))
    secrets = VaultShapeSecrets(vault, ["app/db"], StderrAuditLog())
    assert secrets.get("app/db#pw").reveal() == "pw"
    with raises(ComplianceError, "secret.denied", path="app/root"):
        secrets.get("app/root#pw")
    assert capsys.readouterr().err == "audit event=secret-denied path=app/root\n"


def test_sqlite_file(tmp_path: Path) -> None:
    """UC-MCP-SQL-01 / UC-MCP-SQL-N1: a real sqlite file, shared across threads."""
    database = str(tmp_path / "app.sqlite")
    SqliteSql(database).execute("create table t (a)", [])
    sql = SqliteSql(database)
    worker = threading.Thread(target=lambda: sql.execute("insert into t values (?)", [7]))
    worker.start()
    worker.join()
    assert sql.query("select a from t", []) == [{"a": 7}]
    with raises(MissingError, "sql.unreachable"):
        SqliteSql(str(tmp_path / "absent" / "x.sqlite")).execute("select 1", [])


def test_token_with_system_clock() -> None:
    """UC-MCP-TOKEN-01 / UC-MCP-TOKEN-N1: real clock against exp in the future and past."""
    key = "example-hmac-key-not-real"
    verifier = HmacJwtVerifier(
        lambda: Secret(key), "mcp-server-template", "mcp-server-template", SystemClock()
    )
    assert verifier.verify(make_token(good_claims(), key))["sub"] == "user-1"
    with raises(ComplianceError, "token.expired"):
        verifier.verify(make_token(good_claims(exp=1), key))


def test_llm_fixture_file() -> None:
    """UC-MCP-LLM-01: the shipped fixture transcript."""
    assert FixtureCompletion(FIXTURE).complete(request("hello")).text == "Hello from the fixture."


def test_llm_http_server() -> None:
    """UC-MCP-LLM-01 / UC-MCP-LLM-N1: a local standard-library HTTP server."""
    with completion_server() as base:
        assert (
            HttpCompletion(f"{base}/ok", 5).complete(request("hi")).text
            == "echo: model-x|16|user|hi"
        )
        with raises(MissingError, "llm.http_status", status="503"):
            HttpCompletion(f"{base}/status", 5).complete(request("hi"))
        with raises(BadInputError, "llm.malformed"):
            HttpCompletion(f"{base}/malformed", 5).complete(request("hi"))
    with raises(MissingError, "llm.unreachable"):
        HttpCompletion(closed_port_url(), 5).complete(request("hi"))
    with silent_listener() as url:
        with raises(MissingError, "llm.timeout"):
            HttpCompletion(url, 0.3).complete(request("hi"))
    with silent_listener() as url:
        with raises(MissingError, "llm.timeout"):
            HttpCompletion(url, 0.3).complete(request("x" * 16_000_000))


def test_notes_on_disk_read_first_write_gated(tmp_path: Path) -> None:
    """UC-MCP-01 / UC-MCP-N1: notes on the real disk; a denied write leaves it untouched."""
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "welcome").write_text("on disk")
    (tmp_path / ".env").write_text("MCP_WRITE_TOKEN=example-token-not-real\n")
    ports = Ports(
        store=FileStore(tmp_path),
        audit=StderrAuditLog(),
        locale=JsonFileLocale(LOCALES),
        secrets=EnvFileSecrets(tmp_path / ".env"),
        objects=FileObjectStore(tmp_path),
        sql=SqliteSql(":memory:"),
        verifier=HmacJwtVerifier(lambda: Secret("k"), "i", "a", SystemClock()),
        completion=FixtureCompletion(FIXTURE),
        persistence=MemoryPersistence(),
    )
    tools = Tools(ports, Settings(False, "MCP_WRITE_TOKEN", (), "m"))
    assert tools.list_notes() == ["welcome"]
    assert tools.read_note("welcome") == "on disk"
    with pytest.raises(ToolFailure, match="error 4: Server is read-only by default"):
        tools.write_note("new", "x", "example-token-not-real")
    assert sorted(p.name for p in (tmp_path / "notes").iterdir()) == ["welcome"]
    gated = Tools(ports, Settings(True, "MCP_WRITE_TOKEN", (), "m"))
    assert gated.write_note("new", "x", "example-token-not-real") == "new"
    assert (tmp_path / "notes" / "new").read_text() == "x"


def tables(database: Path) -> set[str]:
    with sqlite3.connect(database) as connection:
        rows = connection.execute("select name from sqlite_master where type = 'table'")
        return {str(row[0]) for row in rows}


def test_persistence_sqlmodel_alembic_sqlite(tmp_path: Path) -> None:
    """UC-MCP-ORM-01 / UC-MCP-ORM-N1: migrations apply, roll back and the adapter maps rows."""
    database = tmp_path / "app.sqlite"
    engine = create_engine_for(str(database))
    upgrade(engine)
    upgrade(engine)
    assert "records" in tables(database)
    adapter = SqlModelPersistence(str(database))
    assert adapter.load("welcome") is None
    adapter.save(Record("welcome", "one"))
    adapter.save(Record("welcome", "two"))
    assert adapter.load("welcome") == Record("welcome", "two")
    with sqlite3.connect(database) as connection:
        assert connection.execute("select name, text from records").fetchall() == [
            ("welcome", "two")
        ]
    check(engine)
    downgrade(engine)
    assert "records" not in tables(database)
    with raises(BadInputError, "persistence.schema_drift"):
        check(engine)
    upgrade(engine)
    assert "records" in tables(database)
    check(engine)
    with raises(MissingError, "persistence.unavailable"):
        SqlModelPersistence(str(tmp_path / "absent" / "db.sqlite"))
    with raises(MissingError, "persistence.unavailable"):
        downgrade(create_engine_for(str(tmp_path / "absent" / "other.sqlite")))
