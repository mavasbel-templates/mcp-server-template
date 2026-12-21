"""Component tier: the MCP server over Tools with in-memory fakes at every port."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from support import ISSUER, WRITE_TOKEN, good_claims, make_token

from mcp_server_template.application.ports import Record
from mcp_server_template.application.tools import Ports, Settings, Tools
from mcp_server_template.domain.completion import CompletionRequest, CompletionResponse, Usage
from mcp_server_template.domain.errors import MissingError
from mcp_server_template.domain.messages import EN
from mcp_server_template.domain.secrets import Secret
from mcp_server_template.infrastructure.hmac_jwt_verifier import HmacJwtVerifier
from mcp_server_template.infrastructure.memory_locale import MemoryLocale
from mcp_server_template.infrastructure.memory_object_store import MemoryObjectStore
from mcp_server_template.infrastructure.memory_store import MemoryStore
from mcp_server_template.infrastructure.server import build_server
from mcp_server_template.infrastructure.sqlite_sql import SqliteSql

ES = {"greeting": "¡Hola, {name}!", "write.read_only": "Solo lectura"}


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[str] = []

    def record(self, event: str) -> None:
        self.events.append(event)


class FakeSecrets:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = values

    def get(self, name: str) -> Secret:
        if name not in self._values:
            raise MissingError("secret.missing", name=name)
        return Secret(self._values[name])


class FakeClock:
    def now(self) -> float:
        return 1000.0


class FakeCompletion:
    def complete(self, request: CompletionRequest) -> CompletionResponse:
        prompt = request.messages[-1].content
        if prompt == "unknown":
            raise MissingError("llm.no_match")
        return CompletionResponse(f"echo: {prompt}", "end_turn", Usage(1, 2))


class FakePersistence:
    def __init__(self) -> None:
        self.saved: list[Record] = []
        self.loaded: list[str] = []
        self.records: dict[str, Record] = {}

    def save(self, record: Record) -> None:
        self.saved.append(record)
        self.records[record.name] = record

    def load(self, name: str) -> Record | None:
        self.loaded.append(name)
        return self.records.get(name)


def server(*, allow_write: bool = False) -> tuple[MCPServer, FakeAudit, FakePersistence]:
    audit = FakeAudit()
    persistence = FakePersistence()
    secrets = FakeSecrets(
        {"WT": WRITE_TOKEN, "HK": "example-hmac-key-not-real", "LONG": "abcdefghij"}
    )
    ports = Ports(
        store=MemoryStore({"notes/welcome": b"placeholder note"}),
        audit=audit,
        locale=MemoryLocale({"en": EN, "es": ES}),
        secrets=secrets,
        objects=MemoryObjectStore(),
        sql=SqliteSql(":memory:"),
        verifier=HmacJwtVerifier(lambda: secrets.get("HK"), ISSUER, ISSUER, FakeClock()),
        completion=FakeCompletion(),
        persistence=persistence,
    )
    settings = Settings(allow_write=allow_write, write_token_secret="WT", locales=(), model="m")
    return build_server(Tools(ports, settings)), audit, persistence


def call(target: MCPServer, tool: str, **arguments: Any) -> Any:
    result: Any = asyncio.run(target.call_tool(tool, arguments))
    content = result.structured_content
    return content.get("result", content)


def fail(target: MCPServer, tool: str, **arguments: Any) -> str:
    with pytest.raises(ToolError) as caught:
        asyncio.run(target.call_tool(tool, arguments))
    return str(caught.value).removeprefix(f"Error executing tool {tool}: ")


def test_read_tools_and_denied_write() -> None:
    """UC-MCP-01 / UC-MCP-N1: read without access; writes denied by default and audited."""
    target, audit, _ = server()
    assert call(target, "list_notes") == ["welcome"]
    assert call(target, "read_note", name="welcome") == "placeholder note"
    assert (
        fail(target, "write_note", name="x", text="y") == "error 4: Server is read-only by default"
    )
    assert audit.events == ["write_denied tool=write_note target='x' reason=write.read_only"]


def test_i18n() -> None:
    """UC-MCP-I18N-01 / UC-MCP-I18N-N1: localised replies; missing translation falls back."""
    target, _, _ = server()
    assert call(target, "greet", name="Ana", locale="es-MX") == "¡Hola, Ana!"
    assert fail(target, "write_note", name="x", text="y", locale="es") == "error 4: Solo lectura"
    assert fail(target, "read_note", name="nope", locale="es") == "error 3: Note not found: nope"


def test_store() -> None:
    """UC-MCP-STORE-01 / UC-MCP-STORE-N1: gated write and delete; bad key is bad input."""
    target, audit, _ = server(allow_write=True)
    assert call(target, "write_note", name="n", text="body", confirm_token=WRITE_TOKEN) == "n"
    assert call(target, "read_note", name="n") == "body"
    assert call(target, "delete_note", name="n", confirm_token=WRITE_TOKEN) is True
    assert fail(target, "read_note", name="a b") == "error 2: Invalid key: a b"
    assert audit.events[-1] == "write_allowed tool=delete_note target='n'"


def test_secrets() -> None:
    """UC-MCP-SECRETS-01 / UC-MCP-SECRETS-N1: masked status only; missing is 3."""
    target, _, _ = server()
    assert call(target, "secret_status", name="LONG") == "abcd****"
    assert fail(target, "secret_status", name="NONE") == "error 3: Secret not found: NONE"


def test_objects() -> None:
    """UC-MCP-OBJ-01 / UC-MCP-OBJ-N1."""
    target, _, _ = server(allow_write=True)
    etag = call(
        target, "put_object", bucket="bucket-1", key="k", body="hi", confirm_token=WRITE_TOKEN
    )
    assert call(target, "get_object", bucket="bucket-1", key="k") == {
        "body": "hi",
        "content_type": "text/plain",
        "etag": etag,
    }
    assert fail(target, "get_object", bucket="B", key="k") == "error 2: Invalid bucket name: B"


def test_sql() -> None:
    """UC-MCP-SQL-01 / UC-MCP-SQL-N1: query is read-only, execute is gated."""
    target, _, _ = server(allow_write=True)
    assert call(target, "sql_execute", sql="create table t (a)", confirm_token=WRITE_TOKEN) == -1
    assert (
        call(
            target,
            "sql_execute",
            sql="insert into t values (?)",
            params=[1],
            confirm_token=WRITE_TOKEN,
        )
        == 1
    )
    assert call(target, "sql_query", sql="select a from t") == [{"a": 1}]
    assert (
        fail(target, "sql_query", sql="delete from t")
        == "error 2: SQL error: attempt to write a readonly database"
    )


def test_token() -> None:
    """UC-MCP-TOKEN-01 / UC-MCP-TOKEN-N1."""
    target, _, _ = server()
    claims = good_claims()
    assert call(target, "verify_token", token=make_token(claims)) == claims
    forged = make_token(claims, header={"alg": "none"})
    assert fail(target, "verify_token", token=forged) == "error 4: Token algorithm not allowed"


def test_llm() -> None:
    """UC-MCP-LLM-01 / UC-MCP-LLM-N1."""
    target, _, _ = server()
    assert call(target, "complete", prompt="hello")["text"] == "echo: hello"
    assert fail(target, "complete", prompt="unknown") == "error 3: No fixture matches the prompt"


def test_persistence() -> None:
    """UC-MCP-ORM-01 / UC-MCP-ORM-N1: MCP save/read goes through the port, gated and validated."""
    target, audit, persistence = server(allow_write=True)
    assert fail(target, "save_record", name="r", text="t") == (
        "error 4: Missing or invalid confirm token"
    )
    assert persistence.saved == []
    assert fail(target, "save_record", name="r", text="t", confirm_token="wrong") == (
        "error 4: Missing or invalid confirm token"
    )
    assert persistence.saved == []
    assert fail(target, "save_record", name="a/b", text="t", confirm_token=WRITE_TOKEN) == (
        "error 2: Invalid record name: a/b"
    )
    assert fail(target, "save_record", name="r", text="  ", confirm_token=WRITE_TOKEN) == (
        "error 2: Record text must not be empty or blank"
    )
    assert persistence.saved == []
    assert call(target, "save_record", name=" r ", text="body", confirm_token=WRITE_TOKEN) == "r"
    assert call(target, "read_record", name=" r ") == {"name": "r", "text": "body"}
    assert persistence.saved == [Record("r", "body")]
    assert persistence.loaded == ["r"]
    assert fail(target, "read_record", name="missing") == "error 3: Record not found: missing"
    assert audit.events == [
        "write_denied tool=save_record target='r' reason=write.bad_token",
        "write_denied tool=save_record target='r' reason=write.bad_token",
        "write_allowed tool=save_record target='a/b'",
        "write_allowed tool=save_record target=' r '",
    ]
    denied, denied_audit, denied_persistence = server()
    assert fail(denied, "save_record", name="r", text="t", confirm_token=WRITE_TOKEN) == (
        "error 4: Server is read-only by default"
    )
    assert denied_persistence.saved == []
    assert denied_audit.events == [
        "write_denied tool=save_record target='r' reason=write.read_only"
    ]
