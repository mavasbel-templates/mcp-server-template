"""Unit tests per adapter. File adapters use pytest's tmp_path; HTTP is replaced in process."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from support import HMAC_KEY, ISSUER, good_claims, make_token, raises

from mcp_server_template.domain.completion import CompletionRequest, Message
from mcp_server_template.domain.errors import BadInputError, ComplianceError, MissingError
from mcp_server_template.domain.secrets import Secret
from mcp_server_template.infrastructure import atomic
from mcp_server_template.infrastructure.audit import StderrAuditLog
from mcp_server_template.infrastructure.clock import SystemClock
from mcp_server_template.infrastructure.env_file_secrets import EnvFileSecrets
from mcp_server_template.infrastructure.file_object_store import FileObjectStore
from mcp_server_template.infrastructure.file_store import FileStore
from mcp_server_template.infrastructure.fixture_completion import FixtureCompletion
from mcp_server_template.infrastructure.hmac_jwt_verifier import HmacJwtVerifier
from mcp_server_template.infrastructure.http_completion import HttpCompletion
from mcp_server_template.infrastructure.json_file_locale import JsonFileLocale
from mcp_server_template.infrastructure.memory_locale import MemoryLocale
from mcp_server_template.infrastructure.memory_object_store import MemoryObjectStore
from mcp_server_template.infrastructure.memory_store import MemoryStore
from mcp_server_template.infrastructure.sqlite_sql import SqliteSql
from mcp_server_template.infrastructure.vault_shape_secrets import VaultShapeSecrets

REQUEST = CompletionRequest("m", (Message("user", "hello"),), 7)
RESPONSE = {
    "text": "hi",
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 1, "output_tokens": 2},
}


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[str] = []

    def record(self, event: str) -> None:
        self.events.append(event)


def test_stderr_audit_and_clock(capsys: pytest.CaptureFixture[str]) -> None:
    StderrAuditLog().record("event=x")
    assert capsys.readouterr().err == "audit event=x\n"
    assert SystemClock().now() > 1_700_000_000


def test_atomic_write_renames_a_hidden_temp_file_from_the_same_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    moves: list[tuple[Path, Path]] = []
    real = os.replace

    def replace(source: str, target: Path) -> None:
        moves.append((Path(source), target))
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    atomic.atomic_write(tmp_path / "k", b"x")
    source, target = moves[0]
    assert (source.parent, target) == (tmp_path, tmp_path / "k")
    assert source.name.startswith(".") and source.name.endswith(".tmp")


def test_atomic_write_creates_parents_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b.bin"
    atomic.atomic_write(target, b"one")
    atomic.atomic_write(target, b"two")
    assert target.read_bytes() == b"two"
    assert sorted(p.name for p in target.parent.iterdir()) == ["b.bin"]


# locale --------------------------------------------------------------------


def test_memory_locale() -> None:
    """UC-MCP-I18N-01: MemoryLocale translates and negotiates over given bundles."""
    adapter = MemoryLocale({"en": {"g": "Hi {n}"}, "es": {"g": "Hola {n}"}})
    assert adapter.translate("g", {"n": "A"}, "es") == "Hola A"
    assert adapter.negotiate(["es-MX"]) == "es"
    with raises(MissingError, "locale.missing_key", key="x"):
        adapter.translate("x", {}, "es")


def test_json_file_locale(tmp_path: Path) -> None:
    """UC-MCP-I18N-01: JsonFileLocale reads <dir>/<tag>.json."""
    (tmp_path / "en.json").write_text('{"g": "Hi {n}", "only": "en"}', encoding="utf-8")
    (tmp_path / "es.json").write_text('{"g": "Hola {n}"}', encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    adapter = JsonFileLocale(tmp_path)
    assert adapter.negotiate(["fr", "es_MX.UTF-8"]) == "es"
    assert adapter.negotiate(["notes"]) == "en"
    assert adapter.translate("g", {"n": "A"}, "es") == "Hola A"
    assert adapter.translate("only", {}, "es") == "en"
    assert adapter.translate("g", {"n": "B"}, "fr") == "Hi B"


def test_json_file_locale_negatives(tmp_path: Path) -> None:
    """UC-MCP-I18N-N1: malformed bundle or non-string value is bad input; missing key is 3."""
    (tmp_path / "en.json").write_text('{"a": "x"}', encoding="utf-8")
    (tmp_path / "es.json").write_text("{", encoding="utf-8")
    (tmp_path / "de.json").write_text('{"a": 1}', encoding="utf-8")
    adapter = JsonFileLocale(tmp_path)
    with raises(BadInputError, "locale.bad_bundle", tag="es"):
        adapter.translate("a", {}, "es")
    with raises(BadInputError, "locale.bad_bundle", tag="de"):
        adapter.translate("a", {}, "de")
    with raises(MissingError, "locale.missing_key", key="b"):
        adapter.translate("b", {}, "en")
    assert JsonFileLocale(tmp_path / "absent").negotiate(["es"]) == "en"


# store ---------------------------------------------------------------------


def exercise_store(store: Any) -> None:
    store.put("b/x", b"1")
    store.put("a", b"2")
    store.put("b/y", b"3")
    store.put("a", b"4")
    assert store.get("a") == b"4"
    assert store.get("missing") is None
    assert store.list("b/") == ["b/x", "b/y"]
    assert store.list("") == ["a", "b/x", "b/y"]
    assert store.delete("a") is True
    assert store.delete("a") is False
    assert store.get("a") is None


def test_memory_store() -> None:
    """UC-MCP-STORE-01: MemoryStore get/put/delete/list."""
    store = MemoryStore({"seed": b"s"})
    assert store.get("seed") == b"s"
    assert store.delete("seed") is True
    exercise_store(store)
    exercise_store(MemoryStore())


def test_file_store(tmp_path: Path) -> None:
    """UC-MCP-STORE-01: FileStore get/put/delete/list on disk."""
    exercise_store(FileStore(tmp_path))
    assert (tmp_path / "b" / "x").read_bytes() == b"1"


@pytest.mark.parametrize("factory", [MemoryStore, None])
def test_store_rejects_bad_keys(factory: Any, tmp_path: Path) -> None:
    """UC-MCP-STORE-N1: invalid keys are bad input on every method."""
    store = factory() if factory else FileStore(tmp_path)
    for call in (
        lambda: store.get("../x"),
        lambda: store.put("../x", b""),
        lambda: store.delete("../x"),
    ):
        with raises(BadInputError, "key.invalid", key="../x"):
            call()
    with raises(BadInputError, "key.invalid", key="a/"):
        MemoryStore({"a/": b""})


def test_file_store_root_missing(tmp_path: Path) -> None:
    """UC-MCP-STORE-N1: a missing root is a missing resource."""
    with raises(MissingError, "store.root_missing", path=str(tmp_path / "absent")):
        FileStore(tmp_path / "absent")


# object store --------------------------------------------------------------

ETAG_HI = "8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4"


def exercise_objects(store: Any) -> None:
    assert store.put_object("bucket-1", "dir/k", b"hi", "text/plain") == ETAG_HI
    assert store.get_object("bucket-1", "dir/k") == (b"hi", "text/plain", ETAG_HI)
    store.put_object("bucket-1", "dir/k", b"hi", "application/json")
    assert store.get_object("bucket-1", "dir/k")[1] == "application/json"
    with raises(MissingError, "object.missing", bucket="bucket-1", key="other"):
        store.get_object("bucket-1", "other")
    with raises(BadInputError, "bucket.invalid", bucket="B"):
        store.put_object("B", "k", b"", "t")
    with raises(BadInputError, "bucket.invalid", bucket="B"):
        store.get_object("B", "k")
    with raises(BadInputError, "key.invalid", key="../k"):
        store.get_object("bucket-1", "../k")


def test_memory_object_store() -> None:
    """UC-MCP-OBJ-01 / UC-MCP-OBJ-N1: S3-shape put/get in memory."""
    exercise_objects(MemoryObjectStore())


def test_file_object_store(tmp_path: Path) -> None:
    """UC-MCP-OBJ-01 / UC-MCP-OBJ-N1: S3-shape put/get on disk with a sidecar."""
    exercise_objects(FileObjectStore(tmp_path))
    sidecar = tmp_path / "bucket-1" / "dir" / "k.meta.json"
    assert json.loads(sidecar.read_text()) == {"content_type": "application/json"}
    with raises(BadInputError, "key.invalid", key="k.meta.json"):
        FileObjectStore(tmp_path).put_object("bucket-1", "k.meta.json", b"", "t")
    with raises(MissingError, "store.root_missing", path=str(tmp_path / "absent")):
        FileObjectStore(tmp_path / "absent")


# secrets -------------------------------------------------------------------


def test_env_file_secrets(tmp_path: Path) -> None:
    """UC-MCP-SECRETS-01 / UC-MCP-SECRETS-N1: env file get, missing key, missing file."""
    path = tmp_path / ".env"
    path.write_text("export TOKEN='abcdefghijk'\n", encoding="utf-8")
    secrets = EnvFileSecrets(path)
    assert secrets.get("TOKEN").reveal() == "abcdefghijk"
    assert str(secrets.get("TOKEN")) == "abcd****"
    with raises(MissingError, "secret.missing", name="OTHER"):
        secrets.get("OTHER")
    path.write_text("bad line\n", encoding="utf-8")
    with raises(BadInputError, "secret.malformed_line", line="1"):
        secrets.get("TOKEN")
    with raises(MissingError, "secret.file_missing", path=str(tmp_path / "absent")):
        EnvFileSecrets(tmp_path / "absent").get("TOKEN")


def test_vault_shape_secrets(tmp_path: Path) -> None:
    """UC-MCP-SECRETS-01 / UC-MCP-SECRETS-N1: allow-list, audit on denial, missing path/key."""
    path = tmp_path / "vault.json"
    path.write_text(json.dumps({"app/db": {"data": {"data": {"pw": "pw-value"}}}}))
    audit = FakeAudit()
    secrets = VaultShapeSecrets(path, ["app/db", "app/other"], audit)
    assert secrets.get("app/db#pw").reveal() == "pw-value"
    with raises(MissingError, "secret.missing", name="app/db#nope"):
        secrets.get("app/db#nope")
    with raises(MissingError, "secret.missing", name="app/other#pw"):
        secrets.get("app/other#pw")
    assert audit.events == []
    with raises(ComplianceError, "secret.denied", path="app/admin"):
        secrets.get("app/admin#pw")
    assert audit.events == ["event=secret-denied path=app/admin"]
    with raises(BadInputError, "secret.bad_name", name="no-hash"):
        secrets.get("no-hash")
    path.write_text("[]")
    with raises(BadInputError, "secret.malformed_file"):
        secrets.get("app/db#pw")
    missing = tmp_path / "absent.json"
    with raises(MissingError, "secret.file_missing", path=str(missing)):
        VaultShapeSecrets(missing, ["app/db"], audit).get("app/db#pw")


# sql -----------------------------------------------------------------------


def test_sqlite_sql() -> None:
    """UC-MCP-SQL-01: bound parameters; query returns row maps."""
    sql = SqliteSql(":memory:")
    assert sql.execute("create table t (a integer, b text)", []) == -1
    assert sql.execute("insert into t values (?, ?), (?, ?)", [1, "x", 2, None]) == 2
    assert sql.query("select a, b from t where a >= ? order by a", [1]) == [
        {"a": 1, "b": "x"},
        {"a": 2, "b": None},
    ]
    assert sql.query("-- nothing", []) == []
    assert sql.execute("delete from t where a = ?", (1,)) == 1


def test_sqlite_sql_negatives(tmp_path: Path) -> None:
    """UC-MCP-SQL-N1: SQL errors are bad input; query cannot write; unreachable is 3."""
    sql = SqliteSql(":memory:")
    sql.execute("create table t (a)", [])
    with raises(BadInputError, "sql.error", detail="no such table: nope"):
        sql.query("select * from nope", [])
    with raises(BadInputError, "sql.error", detail="no such table: nope"):
        sql.execute("insert into nope values (1)", [])
    with raises(BadInputError, "sql.error", detail="attempt to write a readonly database"):
        sql.query("insert into t values (?)", [1])
    assert sql.execute("insert into t values (?)", [1]) == 1
    with raises(MissingError, "sql.unreachable"):
        SqliteSql(str(tmp_path / "absent" / "db.sqlite")).query("select 1", [])


def test_sqlite_sql_connection_is_shared_and_thread_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    real = sqlite3.connect

    def connect(database: str, **kwargs: Any) -> sqlite3.Connection:
        calls.append({"database": database, **kwargs})
        connection: sqlite3.Connection = real(database, **kwargs)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    sql = SqliteSql(":memory:")
    sql.execute("create table t (a)", [])
    sql.query("select * from t", [])
    assert calls == [{"database": ":memory:", "check_same_thread": False}]


# token ---------------------------------------------------------------------


class FixedClock:
    def __init__(self, now: float) -> None:
        self._now = now

    def now(self) -> float:
        return self._now


def test_hmac_jwt_verifier() -> None:
    """UC-MCP-TOKEN-01 / UC-MCP-TOKEN-N1: key from the secret, time from the clock."""
    verifier = HmacJwtVerifier(lambda: Secret(HMAC_KEY), ISSUER, "aud-1", FixedClock(100))
    claims = good_claims(aud="aud-1", exp=101)
    assert verifier.verify(make_token(claims)) == claims
    with raises(ComplianceError, "token.expired"):
        HmacJwtVerifier(lambda: Secret(HMAC_KEY), ISSUER, "aud-1", FixedClock(101)).verify(
            make_token(claims)
        )
    with raises(ComplianceError, "token.bad_issuer"):
        HmacJwtVerifier(lambda: Secret(HMAC_KEY), "iss-2", "aud-1", FixedClock(1)).verify(
            make_token(claims)
        )
    with raises(ComplianceError, "token.bad_signature"):
        HmacJwtVerifier(lambda: Secret("other"), ISSUER, "aud-1", FixedClock(1)).verify(
            make_token(claims)
        )


# completion ----------------------------------------------------------------


def test_fixture_completion(tmp_path: Path) -> None:
    """UC-MCP-LLM-01 / UC-MCP-LLM-N1: replay a transcript; missing file is 3."""
    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps({"match": "hello", "response": RESPONSE}) + "\n")
    assert FixtureCompletion(path).complete(REQUEST).text == "hi"
    with raises(MissingError, "llm.fixture_missing", path=str(tmp_path / "absent")):
        FixtureCompletion(tmp_path / "absent").complete(REQUEST)


def test_sqlmodel_persistence_and_migrations(tmp_path: Path) -> None:
    """UC-MCP-ORM-01 / UC-MCP-ORM-N1: SQLModel save/load, Alembic upgrade/downgrade, errors."""
    from mcp_server_template.application.ports import Record
    from mcp_server_template.persistence.migrate import check, downgrade, upgrade
    from mcp_server_template.persistence.sqlmodel_adapter import (
        SqlModelPersistence,
        create_engine_for,
    )

    memory = SqlModelPersistence(":memory:")
    assert memory.load("x") is None
    memory.save(Record("x", "one"))
    memory.save(Record("x", "two"))
    assert memory.load("x") == Record("x", "two")

    database = tmp_path / "app.sqlite"
    adapter = SqlModelPersistence(str(database))
    adapter.save(Record("welcome", "one"))
    adapter.save(Record("welcome", "two"))
    assert adapter.load("welcome") == Record("welcome", "two")
    engine = create_engine_for(str(database))
    check(engine)
    downgrade(engine)
    with raises(BadInputError, "persistence.schema_drift"):
        check(engine)
    with raises(MissingError, "persistence.unavailable"):
        adapter.save(Record("welcome", "three"))
    with raises(MissingError, "persistence.unavailable"):
        adapter.load("welcome")
    upgrade(engine)
    assert adapter.load("welcome") is None
    missing = str(tmp_path / "absent" / "db.sqlite")
    with raises(MissingError, "persistence.unavailable"):
        SqlModelPersistence(missing)
    for direction in (upgrade, downgrade, check):
        with raises(MissingError, "persistence.unavailable"):
            direction(create_engine_for(missing))


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def install_urlopen(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> list[Any]:
    seen: list[Any] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        seen.append((request, timeout))
        if isinstance(outcome, BaseException):
            raise outcome
        return FakeResponse(outcome)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return seen


def test_http_completion_posts_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """UC-MCP-LLM-01: generic JSON POST with the request document."""
    seen = install_urlopen(monkeypatch, json.dumps(RESPONSE).encode())
    response = HttpCompletion("http://127.0.0.1:9/v1", 2.5).complete(REQUEST)
    assert response.text == "hi"
    request, timeout = seen[0]
    assert (request.full_url, request.get_method(), timeout) == (
        "http://127.0.0.1:9/v1",
        "POST",
        2.5,
    )
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {
        "model": "m",
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 7,
    }


@pytest.mark.parametrize(
    ("outcome", "kind", "key", "params"),
    [
        (
            urllib.error.HTTPError("http://x", 503, "busy", {}, None),  # type: ignore[arg-type]
            MissingError,
            "llm.http_status",
            {"status": "503"},
        ),
        (TimeoutError("slow"), MissingError, "llm.timeout", {}),
        (urllib.error.URLError(TimeoutError("slow")), MissingError, "llm.timeout", {}),
        (urllib.error.URLError("refused"), MissingError, "llm.unreachable", {}),
        (b"not json", BadInputError, "llm.malformed", {}),
        (b"[]", BadInputError, "llm.malformed", {}),
    ],
)
def test_http_completion_negatives(
    monkeypatch: pytest.MonkeyPatch, outcome: Any, kind: Any, key: str, params: dict[str, str]
) -> None:
    """UC-MCP-LLM-N1: non-2xx, timeout and unreachable are 3; malformed JSON is 2."""
    install_urlopen(monkeypatch, outcome)
    with raises(kind, key, **params):
        HttpCompletion("https://example.invalid/v1", 1).complete(REQUEST)


def test_http_completion_rejects_non_http_url() -> None:
    with raises(BadInputError, "config.invalid", name="LLM_URL"):
        HttpCompletion("file:///etc/passwd", 1)
