"""E2E tier: the real composition root (`main.run`) driven through the MCP server object.

Every adapter is real (temporary directories, sqlite, a local HTTP server). The only
instrumentation is freezing `time.time` for exact token-expiry boundaries and spying on
`os.replace` to observe where the atomic write puts its temporary file.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from support import (
    HMAC_KEY,
    ISSUER,
    WRITE_TOKEN,
    b64,
    closed_port_url,
    completion_reply,
    completion_server,
    good_claims,
    make_token,
    raises,
    silent_listener,
)

from mcp_server_template.domain.errors import BadInputError, MissingError
from mcp_server_template.main import run
from mcp_server_template.persistence.migrate import MIGRATIONS, check, downgrade, upgrade
from mcp_server_template.persistence.sqlmodel_adapter import create_engine_for

ENV_FILE = "\n".join(
    [
        "# e2e secrets (fake values)",
        "",
        f"MCP_WRITE_TOKEN='{WRITE_TOKEN}'",
        f'TOKEN_HMAC_SECRET="{HMAC_KEY}"',
        "export LONG_VALUE=abcdefghij",
        "EIGHT=12345678",
        "NINE=123456789",
        'EMPTY_QUOTED=""',
        "MIXED='abcdefgh\"",
        "LITERAL=XXXX",
        "  SPACED=spaced-value  ",
    ]
)


@pytest.fixture(autouse=True)
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(ENV_FILE + "\n", encoding="utf-8")
    return tmp_path


def build(**env: str) -> MCPServer:
    return run.build(env)


def call(server: MCPServer, tool: str, **arguments: Any) -> Any:
    result: Any = asyncio.run(server.call_tool(tool, arguments))
    assert result.is_error is False
    content = result.structured_content
    return content["result"] if set(content) == {"result"} else content


def fail(server: MCPServer, tool: str, **arguments: Any) -> str:
    with pytest.raises(ToolError) as caught:
        asyncio.run(server.call_tool(tool, arguments))
    return str(caught.value).removeprefix(f"Error executing tool {tool}: ")


# tool surface -----------------------------------------------------------------

SURFACE = {
    "greet": ("Greet", True, True, ["name", "locale"]),
    "list_notes": ("List notes", True, True, []),
    "read_note": ("Read note", True, True, ["name", "locale"]),
    "write_note": ("Write note (gated)", False, True, ["name", "text", "confirm_token", "locale"]),
    "delete_note": ("Delete note (gated)", False, True, ["name", "confirm_token", "locale"]),
    "secret_status": ("Secret status (masked)", True, True, ["name", "locale"]),
    "put_object": (
        "Put object (gated)",
        False,
        True,
        ["bucket", "key", "body", "content_type", "confirm_token", "locale"],
    ),
    "get_object": ("Get object", True, True, ["bucket", "key", "locale"]),
    "sql_query": ("SQL query (read-only)", True, True, ["sql", "params", "locale"]),
    "sql_execute": (
        "SQL execute (gated)",
        False,
        False,
        ["sql", "params", "confirm_token", "locale"],
    ),
    "verify_token": ("Verify token", True, True, ["token", "locale"]),
    "complete": ("Complete", True, True, ["prompt", "max_tokens", "locale"]),
    "save_record": (
        "Save record (gated)",
        False,
        True,
        ["name", "text", "confirm_token", "locale"],
    ),
    "read_record": ("Read record", True, True, ["name", "locale"]),
}


def test_tool_surface() -> None:
    """UC-MCP-01: every port is reachable from a tool; write tools are not read-only."""
    tools: Any = asyncio.run(build().list_tools())
    found = {
        tool.name: (
            tool.title,
            tool.annotations.read_only_hint,
            tool.annotations.idempotent_hint,
            list(tool.input_schema["properties"]),
        )
        for tool in tools
    }
    assert found == SURFACE
    assert build().name == "mcp-server-template"


# notes and store (UC-MCP-01, UC-MCP-N1, STORE) ---------------------------------


def test_read_only_default(capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-01 / UC-MCP-N1: read tools work; a write is denied, audited and typed."""
    server = build()
    assert call(server, "list_notes") == ["welcome"]
    assert call(server, "read_note", name=" welcome ") == "placeholder note"
    message = fail(server, "write_note", name="x", text="y", confirm_token=WRITE_TOKEN)
    assert message == "error 4: Server is read-only by default"
    assert capsys.readouterr().err == (
        "audit write_denied tool=write_note target='x' reason=write.read_only\n"
    )
    assert fail(server, "read_note", name="x") == "error 3: Note not found: x"
    assert build(MCP_ALLOW_WRITE="true") is not None
    assert fail(
        build(MCP_ALLOW_WRITE="true"), "delete_note", name="x", confirm_token=WRITE_TOKEN
    ) == ("error 4: Server is read-only by default")


def test_gated_write_memory_store(capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-STORE-01: write, read, list and delete with the token from SecretsPort."""
    server = build(MCP_ALLOW_WRITE="1", STORE_BACKEND="memory")
    assert call(server, "write_note", name=" b ", text="body", confirm_token=WRITE_TOKEN) == "b"
    assert call(server, "list_notes") == ["b", "welcome"]
    assert call(server, "read_note", name="b") == "body"
    assert call(server, "delete_note", name="b", confirm_token=WRITE_TOKEN) is True
    assert call(server, "delete_note", name="b", confirm_token=WRITE_TOKEN) is False
    assert fail(server, "read_note", name="b") == "error 3: Note not found: b"
    assert capsys.readouterr().err.splitlines() == [
        "audit write_allowed tool=write_note target=' b '",
        "audit write_allowed tool=delete_note target='b'",
        "audit write_allowed tool=delete_note target='b'",
    ]


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"confirm_token": "wrong"}, "error 4: Missing or invalid confirm token"),
        ({}, "error 4: Missing or invalid confirm token"),
        (
            {"confirm_token": WRITE_TOKEN, "text": "  "},
            "error 2: Note text must not be empty or blank",
        ),
        ({"confirm_token": WRITE_TOKEN, "name": "a/b"}, "error 2: Invalid note name: a/b"),
        ({"confirm_token": WRITE_TOKEN, "name": "a b"}, "error 2: Invalid key: a b"),
        ({"confirm_token": WRITE_TOKEN, "name": "a\\b"}, "error 2: Invalid key: a\\b"),
        ({"confirm_token": WRITE_TOKEN, "name": ".."}, "error 2: Invalid key: .."),
        ({"confirm_token": WRITE_TOKEN, "name": "."}, "error 2: Invalid key: ."),
        ({"confirm_token": WRITE_TOKEN, "name": "  "}, "error 2: Invalid key: "),
    ],
)
def test_write_negatives(arguments: dict[str, str], message: str) -> None:
    """UC-MCP-STORE-N1 / UC-MCP-N1: wrong or missing token, blank text, invalid names."""
    server = build(MCP_ALLOW_WRITE="1")
    assert fail(server, "write_note", **{"name": "n", "text": "t", **arguments}) == message


def test_write_token_secret_selection(capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-SECRETS-01 / UC-MCP-SECRETS-N1: the token secret name is configurable."""
    literal = build(MCP_ALLOW_WRITE="1", MCP_WRITE_TOKEN_SECRET="LITERAL")
    for tool, arguments in (
        ("write_note", {"name": "n", "text": "t"}),
        ("delete_note", {"name": "n"}),
        ("put_object", {"bucket": "bucket-1", "key": "k", "body": "b"}),
        ("sql_execute", {"sql": "select 1"}),
    ):
        assert fail(literal, tool, **arguments) == "error 4: Missing or invalid confirm token"
    assert call(literal, "write_note", name="n", text="t", confirm_token="XXXX") == "n"
    empty = build(MCP_ALLOW_WRITE="1", MCP_WRITE_TOKEN_SECRET="EMPTY_QUOTED")
    assert fail(empty, "write_note", name="n", text="t", confirm_token='""') == (
        "error 4: Missing or invalid confirm token"
    )
    absent = build(MCP_ALLOW_WRITE="1", MCP_WRITE_TOKEN_SECRET="ABSENT")
    capsys.readouterr()
    for token in ("", "XXXX", "None"):
        assert fail(absent, "write_note", name="n", text="t", confirm_token=token) == (
            "error 4: Missing or invalid confirm token"
        )
    assert capsys.readouterr().err.splitlines()[:2] == [
        "audit write_token_unavailable reason=secret.missing",
        "audit write_denied tool=write_note target='n' reason=write.bad_token",
    ]


def test_file_store_persists_and_lists_only_note_files(workdir: Path) -> None:
    """UC-MCP-STORE-01: FileStore persists across composition roots; only files under notes/."""
    root = workdir / "store"
    (root / "notes" / "folder").mkdir(parents=True)
    (root / "other").mkdir()
    (root / "other" / "x").write_text("not a note")
    env = {"STORE_BACKEND": "file", "STORE_ROOT": str(root), "MCP_ALLOW_WRITE": "1"}
    assert call(run.build(env), "list_notes") == []
    assert call(run.build(env), "write_note", name="a", text="1", confirm_token=WRITE_TOKEN) == "a"
    assert call(run.build(env), "list_notes") == ["a"]
    assert (root / "notes" / "a").read_text() == "1"
    assert fail(run.build(env), "read_note", name="welcome") == "error 3: Note not found: welcome"
    assert call(run.build(env), "delete_note", name="a", confirm_token=WRITE_TOKEN) is True
    assert call(run.build(env), "delete_note", name="a", confirm_token=WRITE_TOKEN) is False


def test_atomic_write_uses_hidden_temp_file_in_target_dir(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UC-MCP-STORE-01: the write lands via rename from a hidden temp file beside the target."""
    moves: list[tuple[Path, Path]] = []
    real = os.replace

    def spy(source: str, target: Path) -> None:
        moves.append((Path(source), Path(target)))
        real(source, target)

    monkeypatch.setattr(os, "replace", spy)
    root = workdir / "store"
    root.mkdir()
    server = build(STORE_BACKEND="file", STORE_ROOT=str(root), MCP_ALLOW_WRITE="1")
    call(server, "write_note", name="a", text="1", confirm_token=WRITE_TOKEN)
    source, target = moves[0]
    assert (source.parent, target) == (root / "notes", root / "notes" / "a")
    assert source.name.startswith(".") and source.name.endswith(".tmp")


# i18n -------------------------------------------------------------------------


def test_locale_selection() -> None:
    """UC-MCP-I18N-01: locale argument, then APP_LOCALE, LC_ALL, LANG, then en."""
    assert call(build(), "greet", name="Ana") == "Hello, Ana!"
    assert call(build(APP_LOCALE="es_MX.UTF-8"), "greet", name="Ana") == "¡Hola, Ana!"
    assert call(build(LC_ALL="es"), "greet", name="Ana") == "¡Hola, Ana!"
    assert call(build(LANG="ES.utf8"), "greet", name="Ana") == "¡Hola, Ana!"
    assert call(build(APP_LOCALE="fr", LANG="es"), "greet", name="Ana") == "¡Hola, Ana!"
    assert call(build(LANG="es"), "greet", name="Ana", locale="en") == "Hello, Ana!"
    assert call(build(), "greet", name="Ana", locale="fr, es;q=0.9,,") == "¡Hola, Ana!"
    assert call(build(), "greet", name="Ana", locale=";q=1,es") == "¡Hola, Ana!"
    assert call(build(LOCALE_BACKEND="file"), "greet", name="Ana", locale="es") == "¡Hola, Ana!"
    memory = build(LOCALE_BACKEND="memory")
    assert call(memory, "greet", name="Ana", locale="es") == "Hello, Ana!"


def test_every_tool_localises_failures() -> None:
    """UC-MCP-I18N-01: each tool passes its locale to the error message."""
    server = build(MCP_ALLOW_WRITE="1")
    cases: list[tuple[str, dict[str, str], str]] = [
        ("read_note", {"name": "x"}, "error 3: Nota no encontrada: x"),
        (
            "write_note",
            {"name": "n", "text": "t"},
            "error 4: Falta el token de confirmación o no es válido",
        ),
        ("delete_note", {"name": "n"}, "error 4: Falta el token de confirmación o no es válido"),
        ("secret_status", {"name": "NONE"}, "error 3: Secreto no encontrado: NONE"),
        (
            "put_object",
            {"bucket": "B", "key": "k", "body": "b"},
            "error 4: Falta el token de confirmación o no es válido",
        ),
        ("get_object", {"bucket": "B", "key": "k"}, "error 2: Nombre de bucket no válido: B"),
        ("sql_query", {"sql": "select * from nope"}, "error 2: Error de SQL: no such table: nope"),
        ("sql_execute", {"sql": "x"}, "error 4: Falta el token de confirmación o no es válido"),
        ("verify_token", {"token": "a.b"}, "error 2: Token mal formado"),
        (
            "complete",
            {"prompt": "nothing matches"},
            "error 3: Ningún fixture coincide con la petición",
        ),
        (
            "save_record",
            {"name": "r", "text": "t"},
            "error 4: Falta el token de confirmación o no es válido",
        ),
        ("read_record", {"name": "missing"}, "error 3: Registro no encontrado: missing"),
    ]
    for tool, arguments, message in cases:
        assert fail(server, tool, **arguments, locale="es") == message, tool


def test_custom_locale_dir(workdir: Path) -> None:
    """UC-MCP-I18N-01 / UC-MCP-I18N-N1: region bundles, missing keys, bad bundles, bad vars."""
    locales = workdir / "locales"
    locales.mkdir()
    bundles = {
        "en": {"greeting": "Hi {name}", "note.not_found": "Missing {nope}"},
        "pt": {"greeting": "Olá {name}"},
        "pt-BR": {"greeting": "Oi {name}"},
        "ja": {"greeting": "Hi {nope}", "locale.missing_var": "Var {name}"},
        "ko-KR": {"locale.bad_bundle": "Bad {tag}"},
        "nl-BE": {"locale.bad_bundle": "Bad {tag}"},
        "nl": [],
        "de": [],
        "fr": {"greeting": 1},
    }
    for tag, bundle in bundles.items():
        (locales / f"{tag}.json").write_text(json.dumps(bundle), encoding="utf-8")
    (locales / "it.json").write_text("{", encoding="utf-8")
    (locales / "ko.json").write_text("{", encoding="utf-8")
    (locales / "es.txt").write_text("{}", encoding="utf-8")
    server = build(LOCALE_DIR=str(locales))
    assert call(server, "greet", name="A", locale="pt_BR.UTF-8") == "Oi A"
    assert call(server, "greet", name="A", locale="pt-pt") == "Olá A"
    assert call(server, "greet", name="A", locale="pt_BR_x") == "Olá A"
    assert fail(server, "greet", name="A", locale="ja") == "error 2: Var nope"
    assert fail(server, "greet", name="A", locale="ko-KR") == "error 2: Bad ko"
    assert fail(server, "greet", name="A", locale="nl-BE") == "error 2: Bad nl"
    assert call(server, "greet", name="A", locale="es") == "Hi A"
    assert call(server, "greet", name="A", locale="sv-SE") == "Hi A"
    assert fail(server, "greet", name="A", locale="de") == "error 2: locale.bad_bundle"
    assert fail(server, "greet", name="A", locale="fr") == "error 2: locale.bad_bundle"
    assert fail(server, "greet", name="A", locale="it") == "error 2: locale.bad_bundle"
    assert fail(server, "read_note", name="x") == "error 3: note.not_found"
    spanish_only = workdir / "spanish"
    spanish_only.mkdir()
    (spanish_only / "es.json").write_text('{"locale.missing_key": "falta {key}"}', encoding="utf-8")
    partial = build(LOCALE_DIR=str(spanish_only))
    assert fail(partial, "greet", name="A", locale="es") == "error 3: falta greeting"
    empty = workdir / "empty"
    empty.mkdir()
    assert fail(build(LOCALE_DIR=str(empty)), "greet", name="A") == "error 3: locale.missing_key"


# secrets ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "masked"),
    [
        ("LONG_VALUE", "abcd****"),
        ("EIGHT", "****"),
        ("NINE", "1234****"),
        ("MCP_WRITE_TOKEN", "exam****"),
        ("TOKEN_HMAC_SECRET", "exam****"),
        ("MIXED", "'abc****"),
        ("SPACED", "spac****"),
        ("EMPTY_QUOTED", "****"),
    ],
)
def test_secret_status_envfile(name: str, masked: str) -> None:
    """UC-MCP-SECRETS-01: masked value only, env-file grammar."""
    assert call(build(), "secret_status", name=name) == masked


def test_secret_status_envfile_negatives(workdir: Path) -> None:
    """UC-MCP-SECRETS-N1: missing key, malformed line, missing file."""
    assert fail(build(), "secret_status", name="NONE") == "error 3: Secret not found: NONE"
    (workdir / "bad.env").write_text("# c\nA=1\nnot valid\n")
    assert fail(build(SECRETS_FILE="bad.env"), "secret_status", name="A") == (
        "error 2: Malformed secrets file at line 3"
    )
    assert fail(build(SECRETS_FILE="absent.env"), "secret_status", name="A") == (
        "error 3: Secrets file not found: absent.env"
    )
    assert fail(build(SECRETS_BACKEND="envfile"), "secret_status", name="NONE") == (
        "error 3: Secret not found: NONE"
    )


def write_vault(workdir: Path, text: str) -> str:
    (workdir / "vault.json").write_text(text)
    return "vault.json"


def test_vault_shape(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-SECRETS-01 / UC-MCP-SECRETS-N1: allow-list with audit, missing path and key."""
    document = {
        "app/db": {"data": {"data": {"password": "db-password-value"}, "metadata": {"version": 1}}},
        "a#b": {"data": {"data": {"c": "hash-path-value"}}},
    }
    vault = write_vault(workdir, json.dumps(document))
    env = {"SECRETS_BACKEND": "vault-shape", "SECRETS_FILE": vault}
    server = run.build({**env, "SECRETS_ALLOWED_PATHS": " app/db, ,a#b,app/other "})
    assert call(server, "secret_status", name="app/db#password") == "db-p****"
    assert call(server, "secret_status", name="a#b#c") == "hash****"
    assert (
        fail(server, "secret_status", name="app/db#nope")
        == "error 3: Secret not found: app/db#nope"
    )
    assert (
        fail(server, "secret_status", name="app/other#k")
        == "error 3: Secret not found: app/other#k"
    )
    assert capsys.readouterr().err == ""
    assert fail(server, "secret_status", name="app/admin#k") == (
        "error 4: Access to secret path denied: app/admin"
    )
    assert capsys.readouterr().err == "audit event=secret-denied path=app/admin\n"
    closed = run.build(env)
    assert fail(closed, "secret_status", name="app/db#password") == (
        "error 4: Access to secret path denied: app/db"
    )
    for bad in ("nohash", "#k", "p#"):
        assert fail(server, "secret_status", name=bad) == f"error 2: Invalid secret name: {bad}"
    missing = run.build({**env, "SECRETS_FILE": "absent.json", "SECRETS_ALLOWED_PATHS": "p"})
    assert (
        fail(missing, "secret_status", name="p#k") == "error 3: Secrets file not found: absent.json"
    )


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        '"x"',
        '{"p": 1}',
        '{"p": {"data": {}}}',
        '{"p": {"data": {"data": []}}}',
        '{"p": {"data": {"data": {"k": 1}}}}',
    ],
)
def test_vault_shape_malformed(workdir: Path, text: str) -> None:
    """UC-MCP-SECRETS-N1: malformed JSON or shape is bad input."""
    env = {"SECRETS_BACKEND": "vault-shape", "SECRETS_FILE": write_vault(workdir, text)}
    server = run.build({**env, "SECRETS_ALLOWED_PATHS": "p"})
    assert fail(server, "secret_status", name="p#k") == "error 2: Malformed secrets file"


# objects --------------------------------------------------------------------------

ETAG_HI = "8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4"


@pytest.mark.parametrize("backend", ["memory", "file"])
def test_objects(workdir: Path, backend: str, capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-OBJ-01 / UC-MCP-OBJ-N1: S3-shape put/get on both adapters."""
    server = build(OBJECT_BACKEND=backend, OBJECT_ROOT=str(workdir), MCP_ALLOW_WRITE="1")
    put = {"bucket": "bucket-1", "key": "dir/k", "body": "hi", "confirm_token": WRITE_TOKEN}
    assert call(server, "put_object", **put) == ETAG_HI
    assert call(server, "get_object", bucket="bucket-1", key="dir/k") == {
        "body": "hi",
        "content_type": "text/plain",
        "etag": ETAG_HI,
    }
    call(server, "put_object", **put, content_type="application/json")
    assert call(server, "get_object", bucket="bucket-1", key="dir/k")["content_type"] == (
        "application/json"
    )
    assert fail(server, "get_object", bucket="bucket-1", key="nope") == (
        "error 3: Object not found: bucket-1/nope"
    )
    for bucket in ("ab", "Abc", "-ab", "ab-", "a" * 64):
        assert fail(server, "get_object", bucket=bucket, key="k") == (
            f"error 2: Invalid bucket name: {bucket}"
        )
    assert call(server, "put_object", **{**put, "bucket": "a.b-" + "c" * 59}) == ETAG_HI
    assert fail(server, "put_object", **{**put, "bucket": "B"}) == "error 2: Invalid bucket name: B"
    assert fail(server, "put_object", **{**put, "key": "../k"}) == "error 2: Invalid key: ../k"
    assert fail(server, "put_object", **{**put, "confirm_token": "x"}) == (
        "error 4: Missing or invalid confirm token"
    )
    assert "audit write_allowed tool=put_object target='bucket-1/dir/k'" in capsys.readouterr().err


def test_file_objects_sidecar_and_missing_root(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    server = build(OBJECT_BACKEND="file", OBJECT_ROOT=str(workdir), MCP_ALLOW_WRITE="1")
    put = {"bucket": "bucket-1", "key": "k.meta.json", "body": "x", "confirm_token": WRITE_TOKEN}
    assert fail(server, "put_object", **put) == "error 2: Invalid key: k.meta.json"
    assert fail(server, "get_object", bucket="bucket-1", key="k.meta.json") == (
        "error 2: Invalid key: k.meta.json"
    )
    assert run.main({"OBJECT_BACKEND": "file", "OBJECT_ROOT": "absent"}) == 3
    assert capsys.readouterr().err.endswith("error: Storage root does not exist: absent\n")


# sql ------------------------------------------------------------------------------


def test_sql(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-SQL-01 / UC-MCP-SQL-N1: bound parameters, read-only query, gated execute."""
    database = str(workdir / "app.sqlite")
    server = build(SQL_DATABASE=database, MCP_ALLOW_WRITE="1")
    execute = {"confirm_token": WRITE_TOKEN}
    assert call(server, "sql_execute", sql="create table t (a, b)", **execute) == -1
    rows = [1, "x", 2, None]
    assert (
        call(
            server, "sql_execute", sql="insert into t values (?, ?), (?, ?)", params=rows, **execute
        )
        == 2
    )
    assert call(
        server, "sql_query", sql="select a, b from t where a >= ? order by a", params=[1]
    ) == [
        {"a": 1, "b": "x"},
        {"a": 2, "b": None},
    ]
    assert call(server, "sql_query", sql="-- nothing") == []
    assert fail(server, "sql_query", sql="delete from t") == (
        "error 2: SQL error: attempt to write a readonly database"
    )
    assert call(server, "sql_execute", sql="delete from t where a = ?", params=[1], **execute) == 1
    assert fail(server, "sql_execute", sql="insert into nope values (1)", **execute) == (
        "error 2: SQL error: no such table: nope"
    )
    assert fail(server, "sql_execute", sql="delete from t") == (
        "error 4: Missing or invalid confirm token"
    )
    audit = capsys.readouterr().err.splitlines()
    assert audit[0] == "audit write_allowed tool=sql_execute target='sql'"
    assert audit[-1] == "audit write_denied tool=sql_execute target='sql' reason=write.bad_token"
    unreachable = build(SQL_DATABASE=str(workdir / "absent" / "x.sqlite"))
    assert fail(unreachable, "sql_query", sql="select 1") == "error 3: Database unreachable"


def test_sql_default_is_private_in_memory(workdir: Path) -> None:
    first = build(MCP_ALLOW_WRITE="1")
    call(first, "sql_execute", sql="create table t (a)", confirm_token=WRITE_TOKEN)
    assert call(first, "sql_query", sql="select count(*) as n from t") == [{"n": 0}]
    second = build()
    assert (
        fail(second, "sql_query", sql="select * from t") == "error 2: SQL error: no such table: t"
    )
    assert sorted(p.name for p in workdir.iterdir()) == [".env"]


# token ----------------------------------------------------------------------------

NOW = 1_000_000.0


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(time, "time", lambda: NOW)
    yield


def verify(server: MCPServer, token: str) -> str:
    return fail(server, "verify_token", token=token)


def test_token_valid(frozen: None) -> None:
    """UC-MCP-TOKEN-01: HS256 with the key from SecretsPort and the system clock."""
    server = build()
    for claims in (
        good_claims(),
        good_claims(exp=NOW + 0.5, nbf=NOW),
        good_claims(aud=["other", ISSUER]),
        good_claims(sub="a"),
        good_claims(sub="ab"),
        good_claims(sub="abc"),
    ):
        assert call(server, "verify_token", token=make_token(claims)) == claims
    custom = build(TOKEN_ISSUER="iss-x", TOKEN_AUDIENCE="aud-x", TOKEN_SECRET="LONG_VALUE")
    claims = good_claims(iss="iss-x", aud="aud-x")
    assert call(custom, "verify_token", token=make_token(claims, "abcdefghij")) == claims


@pytest.mark.parametrize(
    ("token", "message"),
    [
        ("a.b", "error 2: Malformed token"),
        ("a.b.c.d", "error 2: Malformed token"),
        (f"{b64(b'not json')}.{b64(b'{}')}.x", "error 2: Malformed token"),
        (f"{b64(b'[]')}.{b64(b'{}')}.x", "error 2: Malformed token"),
        (f"{b64(b'{}')}.{b64(b'[1]')}.x", "error 2: Malformed token"),
        (f"{b64(b'{}')}.{b64(b'{}')}.a", "error 2: Malformed token"),
        (make_token(good_claims(exp="soon")), "error 2: Malformed token"),
        (make_token(good_claims(nbf="later")), "error 2: Malformed token"),
        (make_token({"iss": ISSUER, "aud": ISSUER}), "error 2: Malformed token"),
        (make_token(good_claims(), header={"alg": "none"}), "error 4: Token algorithm not allowed"),
        (
            make_token(good_claims(), header={"alg": "HS512"}),
            "error 4: Token algorithm not allowed",
        ),
        (make_token(good_claims(), header={}), "error 4: Token algorithm not allowed"),
        (
            make_token(good_claims(), key="other-key-not-real"),
            "error 4: Token signature is invalid",
        ),
        (make_token(good_claims(exp=NOW)), "error 4: Token has expired"),
        (make_token(good_claims(exp=NOW - 1)), "error 4: Token has expired"),
        (make_token(good_claims(nbf=NOW + 0.5)), "error 4: Token is not valid yet"),
        (make_token(good_claims(iss="evil")), "error 4: Token issuer is not accepted"),
        (make_token(good_claims(aud="other")), "error 4: Token audience is not accepted"),
        (make_token(good_claims(aud=["other"])), "error 4: Token audience is not accepted"),
        (make_token(good_claims(aud=f"x{ISSUER}x")), "error 4: Token audience is not accepted"),
    ],
)
def test_token_rejected(frozen: None, token: str, message: str) -> None:
    """UC-MCP-TOKEN-N1: malformed is 2; alg, signature, time, iss, aud failures are 4."""
    assert verify(build(), token) == message


def test_token_secret_missing(frozen: None) -> None:
    server = build(TOKEN_SECRET="ABSENT")
    assert verify(server, make_token(good_claims())) == "error 3: Secret not found: ABSENT"


# completion -----------------------------------------------------------------------


def write_fixture(workdir: Path, lines: list[str]) -> str:
    (workdir / "t.jsonl").write_text("\n".join(lines) + "\n")
    return "t.jsonl"


def test_completion_fixture(workdir: Path) -> None:
    """UC-MCP-LLM-01 / UC-MCP-LLM-N1: shipped and custom transcripts."""
    reply = call(build(), "complete", prompt="hello")
    assert reply == {
        "text": "Hello from the fixture.",
        "stop_reason": "end_turn",
        "input_tokens": 1,
        "output_tokens": 4,
    }
    assert call(build(LLM_BACKEND="fixture"), "complete", prompt="hello")["output_tokens"] == 4
    lines = [
        json.dumps({"match": "other", "response": {}}),
        "   ",
        json.dumps({"match": "hi", "response": completion_reply("first")}),
        json.dumps({"match": "hi", "response": completion_reply("second")}),
    ]
    server = build(LLM_FIXTURE=write_fixture(workdir, lines))
    assert call(server, "complete", prompt="hi")["text"] == "first"
    assert fail(server, "complete", prompt="none") == "error 3: No fixture matches the prompt"
    missing = build(LLM_FIXTURE="absent.jsonl")
    assert (
        fail(missing, "complete", prompt="hi")
        == "error 3: Completion fixture not found: absent.jsonl"
    )


GOOD = completion_reply("x")


@pytest.mark.parametrize(
    "line",
    [
        "{",
        '{"response": {}}',
        '{"match": 1}',
        '{"match": "hi"}',
        '{"match": "hi", "response": []}',
        json.dumps({"match": "hi", "response": {"text": "x", "stop_reason": "y"}}),
        json.dumps({"match": "hi", "response": {**GOOD, "text": 1}}),
        json.dumps({"match": "hi", "response": {**GOOD, "stop_reason": None}}),
        json.dumps({"match": "hi", "response": {**GOOD, "usage": []}}),
        json.dumps({"match": "hi", "response": {**GOOD, "usage": {"input_tokens": 1}}}),
        json.dumps(
            {
                "match": "hi",
                "response": {**GOOD, "usage": {"input_tokens": "1", "output_tokens": 2}},
            }
        ),
        json.dumps(
            {
                "match": "hi",
                "response": {**GOOD, "usage": {"input_tokens": 1, "output_tokens": "2"}},
            }
        ),
    ],
)
def test_completion_fixture_malformed(workdir: Path, line: str) -> None:
    server = build(LLM_FIXTURE=write_fixture(workdir, [line]))
    assert fail(server, "complete", prompt="hi") == "error 2: Malformed completion data"


def test_completion_http() -> None:
    """UC-MCP-LLM-01 / UC-MCP-LLM-N1: HttpCompletion against a local HTTP server."""
    with completion_server() as base:
        server = build(LLM_BACKEND="http", LLM_URL=f"{base}/ok", LLM_TIMEOUT="5")
        reply = call(server, "complete", prompt="hi")
        assert reply["text"] == "echo: fixture-model|256|user|hi"
        custom = build(LLM_BACKEND="http", LLM_URL=f"{base}/ok", LLM_MODEL="m2", LLM_TIMEOUT="5")
        assert call(custom, "complete", prompt="yo", max_tokens=9)["text"] == "echo: m2|9|user|yo"
        assert call(custom, "complete", prompt="z", max_tokens=0)["text"] == "echo: m2|0|user|z"
        status = build(LLM_BACKEND="http", LLM_URL=f"{base}/status", LLM_TIMEOUT="5")
        assert (
            fail(status, "complete", prompt="hi")
            == "error 3: Completion endpoint returned HTTP 503"
        )
        malformed = build(LLM_BACKEND="http", LLM_URL=f"{base}/malformed", LLM_TIMEOUT="5")
        assert fail(malformed, "complete", prompt="hi") == "error 2: Malformed completion data"
        shape = build(LLM_BACKEND="http", LLM_URL=f"{base}/shape", LLM_TIMEOUT="5")
        assert fail(shape, "complete", prompt="hi") == "error 2: Malformed completion data"
    refused = build(LLM_BACKEND="http", LLM_URL=closed_port_url(), LLM_TIMEOUT="5")
    assert fail(refused, "complete", prompt="hi") == "error 3: Completion endpoint unreachable"
    with silent_listener() as url:
        slow = build(LLM_BACKEND="http", LLM_URL=url, LLM_TIMEOUT="0.3")
        assert fail(slow, "complete", prompt="hi") == "error 3: Completion request timed out"
    with silent_listener() as url:
        slow = build(LLM_BACKEND="http", LLM_URL=url, LLM_TIMEOUT="0.3")
        big = "x" * 16_000_000
        assert fail(slow, "complete", prompt=big) == "error 3: Completion request timed out"


# composition root -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "code", "stderr"),
    [
        (
            {"STORE_BACKEND": "nope"},
            2,
            "error: Invalid configuration value for STORE_BACKEND\n",
        ),
        (
            {"LOCALE_BACKEND": "nope"},
            2,
            "error: Invalid configuration value for LOCALE_BACKEND\n",
        ),
        (
            {"SECRETS_BACKEND": "nope"},
            2,
            "error: Invalid configuration value for SECRETS_BACKEND\n",
        ),
        (
            {"OBJECT_BACKEND": "nope"},
            2,
            "error: Invalid configuration value for OBJECT_BACKEND\n",
        ),
        (
            {"LLM_BACKEND": "nope"},
            2,
            "error: Invalid configuration value for LLM_BACKEND\n",
        ),
        ({"STORE_BACKEND": "file"}, 3, "error: missing configuration: STORE_ROOT\n"),
        (
            {"STORE_BACKEND": "file", "STORE_ROOT": ""},
            3,
            "error: missing configuration: STORE_ROOT\n",
        ),
        ({"OBJECT_BACKEND": "file"}, 3, "error: missing configuration: OBJECT_ROOT\n"),
        (
            {"OBJECT_BACKEND": "file", "OBJECT_ROOT": ""},
            3,
            "error: missing configuration: OBJECT_ROOT\n",
        ),
        ({"LLM_BACKEND": "http"}, 3, "error: missing configuration: LLM_URL\n"),
        (
            {"LLM_BACKEND": "http", "LLM_URL": "", "LLM_TIMEOUT": "5"},
            3,
            "error: missing configuration: LLM_URL\n",
        ),
        (
            {"LLM_BACKEND": "http", "LLM_URL": "http://x"},
            3,
            "error: missing configuration: LLM_TIMEOUT\n",
        ),
        (
            {"LLM_BACKEND": "http", "LLM_URL": "http://x", "LLM_TIMEOUT": ""},
            3,
            "error: missing configuration: LLM_TIMEOUT\n",
        ),
        (
            {"LLM_BACKEND": "http", "LLM_URL": "file:///x", "LLM_TIMEOUT": "5"},
            2,
            "error: Invalid configuration value for LLM_URL\n",
        ),
        (
            {"LLM_BACKEND": "http", "LLM_URL": "http://x", "LLM_TIMEOUT": "soon"},
            2,
            "error: Invalid configuration value for LLM_TIMEOUT\n",
        ),
        (
            {"LLM_BACKEND": "http", "LLM_URL": "http://x", "LLM_TIMEOUT": "0"},
            2,
            "error: Invalid configuration value for LLM_TIMEOUT\n",
        ),
        (
            {"LLM_BACKEND": "http", "LLM_URL": "http://x", "LLM_TIMEOUT": "-5"},
            2,
            "error: Invalid configuration value for LLM_TIMEOUT\n",
        ),
        (
            {"STORE_BACKEND": "file", "STORE_ROOT": "absent"},
            3,
            "error: Storage root does not exist: absent\n",
        ),
        (
            {"PERSISTENCE_BACKEND": "nope"},
            2,
            "error: Invalid configuration value for PERSISTENCE_BACKEND\n",
        ),
        (
            {"PERSISTENCE_DATABASE": "absent-dir/db.sqlite"},
            3,
            "error: Persistence backend unavailable\n",
        ),
    ],
)
def test_main_config_errors(
    env: dict[str, str], code: int, stderr: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """UC-CFG-MISSING-01 / UC-CFG-TIMEOUT-01: startup errors map to exit codes."""
    assert run.main(env) == code
    assert capsys.readouterr().err == stderr


def test_https_url_is_accepted() -> None:
    server = build(LLM_BACKEND="http", LLM_URL="https://127.0.0.1:9/v1", LLM_TIMEOUT="5")
    assert call(server, "greet", name="A") == "Hello, A!"


# persistence (UC-MCP-ORM-01 / UC-MCP-ORM-N1) -----------------------------------


def test_mcp_persistence_flow_sqlmodel(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """UC-MCP-ORM-01 / UC-MCP-ORM-N1: gated MCP tool writes and reads through SQLModel/Alembic."""
    database = workdir / "records.sqlite"
    env = {"PERSISTENCE_DATABASE": str(database), "MCP_ALLOW_WRITE": "1"}
    server = build(**env)
    assert fail(server, "save_record", name="r", text="body") == (
        "error 4: Missing or invalid confirm token"
    )
    assert capsys.readouterr().err == (
        "audit write_denied tool=save_record target='r' reason=write.bad_token\n"
    )
    assert fail(server, "save_record", name="r", text="body", confirm_token="wrong") == (
        "error 4: Missing or invalid confirm token"
    )
    assert fail(server, "save_record", name="a/b", text="body", confirm_token=WRITE_TOKEN) == (
        "error 2: Invalid record name: a/b"
    )
    assert fail(server, "save_record", name="r", text="  ", confirm_token=WRITE_TOKEN) == (
        "error 2: Record text must not be empty or blank"
    )
    assert fail(server, "read_record", name="r") == "error 3: Record not found: r"
    assert call(server, "save_record", name=" r ", text="body", confirm_token=WRITE_TOKEN) == "r"
    assert call(server, "read_record", name="r") == {"name": "r", "text": "body"}
    assert call(server, "save_record", name="r", text="updated", confirm_token=WRITE_TOKEN) == "r"
    assert call(server, "read_record", name="r") == {"name": "r", "text": "updated"}
    fresh = build(**env)
    assert call(fresh, "read_record", name="r") == {"name": "r", "text": "updated"}
    with sqlite3.connect(database) as connection:
        assert connection.execute("select name, text from records").fetchall() == [("r", "updated")]
    memory = build(PERSISTENCE_BACKEND="memory", MCP_ALLOW_WRITE="1")
    assert call(memory, "save_record", name="m", text="t", confirm_token=WRITE_TOKEN) == "m"
    assert call(memory, "read_record", name="m") == {"name": "m", "text": "t"}
    assert fail(memory, "read_record", name="none") == "error 3: Record not found: none"
    assert capsys.readouterr().err.splitlines() == [
        "audit write_denied tool=save_record target='r' reason=write.bad_token",
        "audit write_allowed tool=save_record target='a/b'",
        "audit write_allowed tool=save_record target=' r '",
        "audit write_allowed tool=save_record target='r'",
        "audit write_allowed tool=save_record target='m'",
    ]


def test_persistence_migration_rollback_and_cli_path(workdir: Path) -> None:
    """UC-MCP-ORM-N1: downgrade drops the table, alembic.ini path migrates, failures are typed."""
    database = workdir / "rollback.sqlite"
    engine = create_engine_for(str(database))
    upgrade(engine)
    assert "records" in table_names(database)
    check(engine)
    downgrade(engine)
    assert "records" not in table_names(database)
    with raises(BadInputError, "persistence.schema_drift"):
        check(engine)
    with raises(MissingError, "persistence.unavailable"):
        downgrade(create_engine_for(str(workdir / "absent" / "x.sqlite")))
    with raises(MissingError, "persistence.unavailable"):
        check(create_engine_for(str(workdir / "absent" / "other.sqlite")))
    cli_database = workdir / "cli.sqlite"
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{cli_database}")
    command.upgrade(config, "head")
    assert "records" in table_names(cli_database)


def table_names(database: Path) -> set[str]:
    with sqlite3.connect(database) as connection:
        rows = connection.execute("select name from sqlite_master where type = 'table'")
        return {str(row[0]) for row in rows}


def test_persistence_backend_failure_is_typed(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """UC-MCP-ORM-N1: a failing database maps to the typed persistence error."""
    database = workdir / "broken.sqlite"
    server = build(
        PERSISTENCE_DATABASE=str(database), MCP_ALLOW_WRITE="1", MCP_WRITE_TOKEN_SECRET="LITERAL"
    )
    with sqlite3.connect(database) as connection:
        connection.execute("drop table records")
    assert (
        fail(server, "save_record", name="r", text="t", confirm_token="XXXX")
        == "error 3: Persistence backend unavailable"
    )
    assert fail(server, "read_record", name="r") == "error 3: Persistence backend unavailable"
    assert capsys.readouterr().err.splitlines()[0] == (
        "audit write_allowed tool=save_record target='r'"
    )
