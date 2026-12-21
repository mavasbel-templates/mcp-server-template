from __future__ import annotations

from typing import Any

import pytest
from support import WRITE_TOKEN

from mcp_server_template.application.tools import (
    Ports,
    Settings,
    ToolFailure,
    Tools,
    accepted_tags,
)
from mcp_server_template.domain.completion import CompletionRequest, CompletionResponse, Usage
from mcp_server_template.domain.errors import BadInputError, ComplianceError, MissingError
from mcp_server_template.domain.secrets import Secret
from mcp_server_template.infrastructure.memory_locale import MemoryLocale
from mcp_server_template.infrastructure.memory_object_store import MemoryObjectStore
from mcp_server_template.infrastructure.memory_store import MemoryStore
from mcp_server_template.infrastructure.sqlite_sql import SqliteSql
from mcp_server_template.persistence.memory import MemoryPersistence

BUNDLES = {
    "en": {
        "greeting": "Hello, {name}!",
        "note.not_found": "Note not found: {name}",
        "write.read_only": "read-only",
        "write.bad_token": "bad token",
        "bad.var": "needs {missing}",
    },
    "es": {
        "greeting": "¡Hola, {name}!",
        "note.not_found": "Nota no encontrada: {name}",
        "write.bad_token": "token incorrecto",
        "secret.missing": "falta {name}",
        "object.missing": "falta {bucket}/{key}",
        "sql.error": "SQL: {detail}",
        "token.bad_signature": "firma",
        "llm.no_match": "sin fixture",
        "locale.missing_key": "falta traducción {key}",
        "record.not_found": "falta registro {name}",
    },
}


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[str] = []

    def record(self, event: str) -> None:
        self.events.append(event)


class FakeSecrets:
    def __init__(self, values: dict[str, str]) -> None:
        self.values = values
        self.calls: list[str] = []

    def get(self, name: str) -> Secret:
        self.calls.append(name)
        if name not in self.values:
            raise MissingError("secret.missing", name=name)
        return Secret(self.values[name])


class FakeVerifier:
    def verify(self, token: str) -> dict[str, Any]:
        if token != "good":
            raise ComplianceError("token.bad_signature")
        return {"sub": "user-1"}


class FakeCompletion:
    def __init__(self) -> None:
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.requests.append(request)
        if request.messages[-1].content == "fail":
            raise MissingError("llm.no_match")
        return CompletionResponse("reply", "end_turn", Usage(3, 4))


def build(
    *,
    allow_write: bool = False,
    secrets: dict[str, str] | None = None,
    locales: tuple[str, ...] = (),
    bundles: dict[str, dict[str, str]] = BUNDLES,
) -> tuple[Tools, FakeAudit, Ports]:
    audit = FakeAudit()
    ports = Ports(
        store=MemoryStore({"notes/welcome": b"text of welcome"}),
        audit=audit,
        locale=MemoryLocale(bundles),
        secrets=FakeSecrets({"WT": WRITE_TOKEN} if secrets is None else secrets),
        objects=MemoryObjectStore(),
        sql=SqliteSql(":memory:"),
        verifier=FakeVerifier(),
        completion=FakeCompletion(),
        persistence=MemoryPersistence(),
    )
    settings = Settings(
        allow_write=allow_write, write_token_secret="WT", locales=locales, model="model-1"
    )
    return Tools(ports, settings), audit, ports


def failure(call: Any) -> ToolFailure:
    with pytest.raises(ToolFailure) as caught:
        call()
    return caught.value


def test_accepted_tags() -> None:
    assert accepted_tags(None) == []
    assert accepted_tags("") == []
    assert accepted_tags(" es-MX , es;q=0.9,, ;q=1 ") == ["es-MX", "es"]


def test_tool_failure_payload() -> None:
    assert str(ToolFailure(3, "msg")) == "error 3: msg"


def test_greet_negotiates_locale() -> None:
    """UC-MCP-I18N-01: the locale argument wins, then the configured locales, then en."""
    tools, _, _ = build(locales=("es_MX.UTF-8",))
    assert tools.greet("Ana") == "¡Hola, Ana!"
    assert tools.greet("Ana", "en") == "Hello, Ana!"
    assert tools.greet("Ana", "fr, es") == "¡Hola, Ana!"
    plain, _, _ = build()
    assert plain.greet("Ana") == "Hello, Ana!"


def test_error_messages_are_localised_with_exit_code() -> None:
    """UC-MCP-I18N-01 / UC-MCP-N1: failures carry the localised message and the exit code."""
    tools, _, _ = build()
    error = failure(lambda: tools.read_note("nope", "es"))
    assert str(error) == "error 3: Nota no encontrada: nope"
    assert isinstance(error.__cause__, MissingError)
    assert str(failure(lambda: tools.read_note("nope"))) == "error 3: Note not found: nope"


def test_untranslatable_error_falls_back_to_key() -> None:
    """UC-MCP-I18N-N1: a message key missing everywhere falls back to the key itself."""
    tools, _, _ = build()
    assert str(failure(lambda: tools.read_note("a/b"))) == "error 2: note.name_invalid"


def test_translation_failure_inside_message_falls_back_to_key() -> None:
    tools, _, ports = build()
    with pytest.raises(BadInputError):
        ports.locale.translate("bad.var", {}, "en")
    assert tools._message(None, BadInputError("bad.var")) == "bad.var"


def test_list_and_read_notes() -> None:
    """UC-MCP-01: read-only tools list and read without write access."""
    tools, audit, ports = build()
    ports.store.put("other/x", b"")
    ports.store.put("notes/b", b"")
    assert tools.list_notes() == ["b", "welcome"]
    assert tools.read_note(" welcome ") == "text of welcome"
    assert audit.events == []


def test_write_denied_by_default_is_audited_without_reading_secret() -> None:
    """UC-MCP-N1: writes are denied by default and audited."""
    tools, audit, ports = build()
    error = failure(lambda: tools.write_note("new", "body", WRITE_TOKEN))
    assert str(error) == "error 4: read-only"
    assert audit.events == ["write_denied tool=write_note target='new' reason=write.read_only"]
    assert ports.secrets.calls == []  # type: ignore[attr-defined]
    assert ports.store.get("notes/new") is None


def test_write_with_token_from_secrets_is_audited() -> None:
    """UC-MCP-SECRETS-01: the write token comes through SecretsPort."""
    tools, audit, ports = build(allow_write=True)
    assert tools.write_note("  new  ", "body", WRITE_TOKEN) == "new"
    assert ports.store.get("notes/new") == b"body"
    assert ports.secrets.calls == ["WT"]  # type: ignore[attr-defined]
    assert audit.events == ["write_allowed tool=write_note target='  new  '"]


def test_write_wrong_or_default_token_denied() -> None:
    tools, audit, _ = build(allow_write=True, secrets={"WT": "XXXX"})
    assert str(failure(lambda: tools.write_note("n", "b"))) == "error 4: bad token"
    assert str(failure(lambda: tools.write_note("n", "b", "wrong"))) == "error 4: bad token"
    assert audit.events[0] == "write_denied tool=write_note target='n' reason=write.bad_token"


def test_write_token_secret_missing_denies_and_audits() -> None:
    """UC-MCP-SECRETS-N1: a missing write-token secret denies every write."""
    tools, audit, _ = build(allow_write=True, secrets={})
    assert str(failure(lambda: tools.write_note("n", "b", ""))) == "error 4: bad token"
    assert audit.events == [
        "write_token_unavailable reason=secret.missing",
        "write_denied tool=write_note target='n' reason=write.bad_token",
    ]


def test_write_rejects_blank_text_and_bad_name() -> None:
    tools, audit, _ = build(allow_write=True)
    error = failure(lambda: tools.write_note("n", "  ", WRITE_TOKEN))
    assert str(error) == "error 2: note.text_blank"
    assert audit.events == []
    assert str(failure(lambda: tools.write_note("a b", "t", WRITE_TOKEN))) == "error 2: key.invalid"


def test_delete_note_gated() -> None:
    """UC-MCP-STORE-01 / UC-MCP-STORE-N1: delete is write-gated and audited."""
    tools, audit, ports = build(allow_write=True)
    assert str(failure(lambda: tools.delete_note("welcome"))) == "error 4: bad token"
    assert tools.delete_note("welcome", WRITE_TOKEN) is True
    assert tools.delete_note("welcome", WRITE_TOKEN) is False
    assert ports.store.get("notes/welcome") is None
    assert (
        audit.events[0] == "write_denied tool=delete_note target='welcome' reason=write.bad_token"
    )
    assert audit.events[1] == "write_allowed tool=delete_note target='welcome'"


def test_secret_status_masks() -> None:
    """UC-MCP-SECRETS-01 / UC-MCP-SECRETS-N1: only the masked value is returned."""
    tools, _, _ = build(secrets={"LONG": "abcdefghijk", "SHORT": "abc"})
    assert tools.secret_status("LONG") == "abcd****"
    assert tools.secret_status("SHORT") == "****"
    assert str(failure(lambda: tools.secret_status("NONE"))) == "error 3: secret.missing"


def test_save_and_read_record_through_port() -> None:
    """UC-MCP-ORM-01: a gated save persists through PersistencePort and reads back."""
    tools, audit, _ = build(allow_write=True)
    assert tools.save_record("  welcome ", "hello", WRITE_TOKEN) == "welcome"
    assert tools.read_record("welcome") == {"name": "welcome", "text": "hello"}
    assert tools.save_record("welcome", "updated", WRITE_TOKEN) == "welcome"
    assert tools.read_record(" welcome ") == {"name": "welcome", "text": "updated"}
    assert audit.events == [
        "write_allowed tool=save_record target='  welcome '",
        "write_allowed tool=save_record target='welcome'",
    ]


def test_record_negatives_deny_and_validate() -> None:
    """UC-MCP-ORM-N1: unauthorized, blank and invalid writes do not reach persistence."""
    tools, audit, _ = build()
    assert str(failure(lambda: tools.save_record("r", "text", WRITE_TOKEN))) == (
        "error 4: read-only"
    )
    assert str(failure(lambda: tools.read_record("missing"))) == "error 3: record.not_found"
    assert str(failure(lambda: tools.read_record("a/b"))) == "error 2: record.name_invalid"
    assert audit.events == ["write_denied tool=save_record target='r' reason=write.read_only"]
    allowed, allowed_audit, _ = build(allow_write=True)
    assert str(failure(lambda: allowed.save_record("r", "  ", WRITE_TOKEN))) == (
        "error 2: record.text_blank"
    )
    assert str(failure(lambda: allowed.save_record("a/b", "t", WRITE_TOKEN))) == (
        "error 2: record.name_invalid"
    )
    assert str(failure(lambda: allowed.read_record("r"))) == "error 3: record.not_found"
    assert allowed_audit.events[-1] == "write_allowed tool=save_record target='a/b'"


def test_objects() -> None:
    """UC-MCP-OBJ-01 / UC-MCP-OBJ-N1: put is gated, get returns body, type and etag."""
    tools, audit, _ = build(allow_write=True)
    assert str(failure(lambda: tools.put_object("bucket-1", "k", "hi"))) == "error 4: bad token"
    etag = tools.put_object("bucket-1", "k", "hi", confirm_token=WRITE_TOKEN)
    assert tools.get_object("bucket-1", "k") == {
        "body": "hi",
        "content_type": "text/plain",
        "etag": etag,
    }
    tools.put_object("bucket-1", "j", "{}", "application/json", WRITE_TOKEN)
    assert tools.get_object("bucket-1", "j")["content_type"] == "application/json"
    assert audit.events[1] == "write_allowed tool=put_object target='bucket-1/k'"
    assert str(failure(lambda: tools.get_object("bucket-1", "x"))) == "error 3: object.missing"


def test_sql() -> None:
    """UC-MCP-SQL-01 / UC-MCP-SQL-N1: query is read-only; execute is gated."""
    tools, audit, _ = build(allow_write=True)
    assert tools.sql_query("select ? as a", [1]) == [{"a": 1}]
    assert tools.sql_query("select 2 as b") == [{"b": 2}]
    assert str(failure(lambda: tools.sql_execute("create table t (a)"))) == "error 4: bad token"
    assert tools.sql_execute("create table t (a)", confirm_token=WRITE_TOKEN) == -1
    assert tools.sql_execute("insert into t values (?)", [5], WRITE_TOKEN) == 1
    assert tools.sql_query("select a from t") == [{"a": 5}]
    assert audit.events[0] == "write_denied tool=sql_execute target='sql' reason=write.bad_token"
    assert str(failure(lambda: tools.sql_query("insert into t values (1)"))) == "error 2: sql.error"


def test_verify_token() -> None:
    """UC-MCP-TOKEN-01 / UC-MCP-TOKEN-N1."""
    tools, _, _ = build()
    assert tools.verify_token("good") == {"sub": "user-1"}
    error = failure(lambda: tools.verify_token("bad"))
    assert str(error) == "error 4: token.bad_signature"


def test_complete_builds_request() -> None:
    """UC-MCP-LLM-01: one user message, configured model, default max_tokens 256."""
    tools, _, ports = build()
    assert tools.complete("hello") == {
        "text": "reply",
        "stop_reason": "end_turn",
        "input_tokens": 3,
        "output_tokens": 4,
    }
    tools.complete("again", 9)
    requests = ports.completion.requests  # type: ignore[attr-defined]
    tools.complete("zero", 0)
    limits = [(r.model, r.max_tokens) for r in requests]
    assert limits == [("model-1", 256), ("model-1", 9), ("model-1", 0)]
    assert [(m.role, m.content) for m in requests[0].messages] == [("user", "hello")]


def test_every_tool_localises_its_failure() -> None:
    """UC-MCP-I18N-01: each tool passes its locale argument to the error message."""
    tools, _, _ = build(allow_write=True)
    calls = {
        "list_notes": None,
        "write_note": lambda: tools.write_note("n", "b", "wrong", "es"),
        "delete_note": lambda: tools.delete_note("n", "wrong", "es"),
        "secret_status": lambda: tools.secret_status("NONE", "es"),
        "put_object": lambda: tools.put_object("bucket-1", "k", "b", "t", "wrong", "es"),
        "get_object": lambda: tools.get_object("bucket-1", "k", "es"),
        "sql_query": lambda: tools.sql_query("select * from nope", [], "es"),
        "sql_execute": lambda: tools.sql_execute("x", [], "wrong", "es"),
        "verify_token": lambda: tools.verify_token("bad", "es"),
        "complete": lambda: tools.complete("fail", 1, "es"),
        "save_record": lambda: tools.save_record("r", "t", "wrong", "es"),
        "read_record": lambda: tools.read_record("missing", "es"),
    }
    expected = {
        "write_note": "error 4: token incorrecto",
        "delete_note": "error 4: token incorrecto",
        "secret_status": "error 3: falta NONE",
        "put_object": "error 4: token incorrecto",
        "get_object": "error 3: falta bucket-1/k",
        "sql_query": "error 2: SQL: no such table: nope",
        "sql_execute": "error 4: token incorrecto",
        "verify_token": "error 4: firma",
        "complete": "error 3: sin fixture",
        "save_record": "error 4: token incorrecto",
        "read_record": "error 3: falta registro missing",
    }
    for name, call in calls.items():
        if call is not None:
            assert str(failure(call)) == expected[name], name


def test_greet_localises_failures() -> None:
    """UC-MCP-I18N-N1: a missing greeting falls back to the localised missing-key message."""
    bundles = {"es": {"locale.missing_key": "falta traducción {key}"}}
    tools, _, ports = build(bundles=bundles)
    assert str(failure(lambda: tools.greet("A", "es"))) == "error 3: falta traducción greeting"


def test_default_confirm_token_never_matches_any_gated_tool() -> None:
    """UC-MCP-N1: omitting confirm_token is denied even if the secret were a literal."""
    tools, audit, _ = build(allow_write=True, secrets={"WT": "XXXX"})
    for call in (
        lambda: tools.delete_note("n"),
        lambda: tools.put_object("bucket-1", "k", "b"),
        lambda: tools.sql_execute("select 1"),
        lambda: tools.save_record("r", "t"),
    ):
        assert str(failure(call)) == "error 4: bad token"
    assert len(audit.events) == 4


def test_unavailable_write_token_never_matches() -> None:
    """UC-MCP-SECRETS-N1: a missing secret cannot be matched by any provided token."""
    tools, _, _ = build(allow_write=True, secrets={})
    for token in ("", "XXXX", "None"):
        error = failure(lambda token=token: tools.write_note("n", "b", token))
        assert str(error) == "error 4: bad token"
