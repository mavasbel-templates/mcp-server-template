from __future__ import annotations

import asyncio
import importlib
import json
import os
import runpy
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from support import raises

from mcp_server_template.application.tools import Settings, ToolFailure
from mcp_server_template.domain.errors import BadInputError, ComplianceError, MissingError
from mcp_server_template.domain.messages import EN
from mcp_server_template.infrastructure import server as server_module
from mcp_server_template.infrastructure.audit import StderrAuditLog
from mcp_server_template.infrastructure.clock import SystemClock
from mcp_server_template.infrastructure.env_file_secrets import EnvFileSecrets
from mcp_server_template.infrastructure.file_object_store import FileObjectStore
from mcp_server_template.infrastructure.file_store import FileStore
from mcp_server_template.infrastructure.fixture_completion import FixtureCompletion
from mcp_server_template.infrastructure.http_completion import HttpCompletion
from mcp_server_template.infrastructure.json_file_locale import JsonFileLocale
from mcp_server_template.infrastructure.memory_locale import MemoryLocale
from mcp_server_template.infrastructure.memory_object_store import MemoryObjectStore
from mcp_server_template.infrastructure.memory_store import MemoryStore
from mcp_server_template.infrastructure.vault_shape_secrets import VaultShapeSecrets
from mcp_server_template.main import run
from mcp_server_template.persistence.memory import MemoryPersistence
from mcp_server_template.persistence.sqlmodel_adapter import SqlModelPersistence

TITLES = {
    "greet": ("Greet", True, True),
    "list_notes": ("List notes", True, True),
    "read_note": ("Read note", True, True),
    "write_note": ("Write note (gated)", False, True),
    "delete_note": ("Delete note (gated)", False, True),
    "secret_status": ("Secret status (masked)", True, True),
    "put_object": ("Put object (gated)", False, True),
    "get_object": ("Get object", True, True),
    "sql_query": ("SQL query (read-only)", True, True),
    "sql_execute": ("SQL execute (gated)", False, False),
    "verify_token": ("Verify token", True, True),
    "complete": ("Complete", True, True),
    "save_record": ("Save record (gated)", False, True),
    "read_record": ("Read record", True, True),
}


def test_guarded_maps_tool_failure_to_tool_error() -> None:
    def ok(x: int) -> int:
        """Doc."""
        return x + 1

    def fails() -> None:
        raise ToolFailure(4, "denied")

    assert server_module.guarded(ok)(1) == 2
    assert server_module.guarded(ok).__doc__ == "Doc."
    with pytest.raises(ToolError) as caught:
        server_module.guarded(fails)()
    assert str(caught.value) == "error 4: denied"
    assert isinstance(caught.value.__cause__, ToolFailure)


def test_server_registers_every_tool_with_hints() -> None:
    server = run.build({"LOCALE_BACKEND": "memory"})
    assert server.name == "mcp-server-template"
    tools = asyncio.run(server.list_tools())
    found = {
        t.name: (t.title, t.annotations.read_only_hint, t.annotations.idempotent_hint)  # type: ignore[union-attr]
        for t in tools
    }
    assert found == TITLES
    result: Any = asyncio.run(server.call_tool("greet", {"name": "A"}))
    assert result.structured_content == {"result": "Hello, A!"}
    with pytest.raises(ToolError, match="Error executing tool write_note: error 4: Server is"):
        asyncio.run(server.call_tool("write_note", {"name": "x", "text": "y"}))


def test_choice_required_split() -> None:
    assert run.choice({}, "X", ("a", "b")) == "a"
    assert run.choice({"X": "b"}, "X", ("a", "b")) == "b"
    with raises(BadInputError, "config.invalid", name="X"):
        run.choice({"X": "c"}, "X", ("a", "b"))
    assert run.required({"X": "v"}, "X") == "v"
    for env in ({}, {"X": ""}):
        with raises(MissingError, "error.missing_config", name="X"):
            run.required(env, "X")
    assert run.split_list(None) == []
    assert run.split_list("") == []
    assert run.split_list(" a, ,b ") == ["a", "b"]


def test_builders_select_adapters(tmp_path: Path) -> None:
    root = str(tmp_path)
    assert isinstance(run.build_locale({}), JsonFileLocale)
    assert run.build_locale({}).negotiate(["es"]) == "es"
    assert run.build_locale({"LOCALE_DIR": root}).negotiate(["es"]) == "en"
    memory = run.build_locale({"LOCALE_BACKEND": "memory"})
    assert isinstance(memory, MemoryLocale)
    assert memory.translate("greeting", {"name": "A"}, "en") == "Hello, A!"
    store = run.build_store({})
    assert isinstance(store, MemoryStore)
    assert store.get("notes/welcome") == b"placeholder note"
    assert isinstance(run.build_store({"STORE_BACKEND": "file", "STORE_ROOT": root}), FileStore)
    assert isinstance(run.build_objects({}), MemoryObjectStore)
    assert isinstance(
        run.build_objects({"OBJECT_BACKEND": "file", "OBJECT_ROOT": root}), FileObjectStore
    )
    assert isinstance(run.build_persistence({}), SqlModelPersistence)
    assert isinstance(run.build_persistence({"PERSISTENCE_BACKEND": "memory"}), MemoryPersistence)
    assert isinstance(run.build_completion({}), FixtureCompletion)
    assert isinstance(
        run.build_completion(
            {"LLM_BACKEND": "http", "LLM_URL": "http://127.0.0.1:9", "LLM_TIMEOUT": "1"}
        ),
        HttpCompletion,
    )


def test_build_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("A=default-file\n")
    (tmp_path / "v.json").write_text('{"p": {"data": {"data": {"k": "v-value"}}}}')
    audit = StderrAuditLog()
    envfile = run.build_secrets({}, audit)
    assert isinstance(envfile, EnvFileSecrets)
    assert envfile.get("A").reveal() == "default-file"
    vault = run.build_secrets(
        {
            "SECRETS_BACKEND": "vault-shape",
            "SECRETS_FILE": "v.json",
            "SECRETS_ALLOWED_PATHS": "q,p",
        },
        audit,
    )
    assert isinstance(vault, VaultShapeSecrets)
    assert vault.get("p#k").reveal() == "v-value"
    closed = run.build_secrets({"SECRETS_BACKEND": "vault-shape", "SECRETS_FILE": "v.json"}, audit)
    with raises(ComplianceError, "secret.denied", path="p"):
        closed.get("p#k")


def test_build_persistence_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    """UC-MCP-ORM-01 / UC-MCP-ORM-N1: default and explicit database paths and backend choice."""
    captured: list[Any] = []
    monkeypatch.setattr(run, "SqlModelPersistence", lambda database: captured.append(database))
    assert run.build_persistence({}) is None
    assert run.build_persistence({"PERSISTENCE_BACKEND": "sqlite"}) is None
    assert run.build_persistence({"PERSISTENCE_DATABASE": "custom.sqlite"}) is None
    assert captured == [":memory:", ":memory:", "custom.sqlite"]
    assert run.build_persistence({"PERSISTENCE_BACKEND": "memory"}) is not None
    with raises(BadInputError, "config.invalid", name="PERSISTENCE_BACKEND"):
        run.build_persistence({"PERSISTENCE_BACKEND": "nope"})
    first = SqlModelPersistence(":memory:")
    second = SqlModelPersistence(":memory:")
    from mcp_server_template.application.ports import Record

    first.save(Record("x", "one"))
    assert first.load("x") == Record("x", "one")
    assert second.load("x") is None


def test_build_completion_negatives() -> None:
    """UC-CFG-MISSING-N1 / UC-CFG-TIMEOUT-N1: missing required settings and bad timeouts."""
    with raises(MissingError, "error.missing_config", name="LLM_URL"):
        run.build_completion({"LLM_BACKEND": "http", "LLM_TIMEOUT": "1"})
    with raises(MissingError, "error.missing_config", name="LLM_URL"):
        run.build_completion({"LLM_BACKEND": "http", "LLM_URL": "", "LLM_TIMEOUT": "1"})
    for env in (
        {"LLM_BACKEND": "http", "LLM_URL": "http://x"},
        {"LLM_BACKEND": "http", "LLM_URL": "http://x", "LLM_TIMEOUT": ""},
    ):
        with raises(MissingError, "error.missing_config", name="LLM_TIMEOUT"):
            run.build_completion(env)
    for value in ("x", "0", "-5"):
        with raises(BadInputError, "config.invalid", name="LLM_TIMEOUT"):
            run.build_completion(
                {"LLM_BACKEND": "http", "LLM_URL": "http://x", "LLM_TIMEOUT": value}
            )


def test_build_completion_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, float]] = []
    monkeypatch.setattr(run, "HttpCompletion", lambda url, timeout: seen.append((url, timeout)))
    run.build_completion({"LLM_BACKEND": "http", "LLM_URL": "http://x", "LLM_TIMEOUT": "1.5"})
    assert seen == [("http://x", 1.5)]


def test_build_tools_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[Any] = []
    monkeypatch.setattr(run, "Tools", lambda ports, settings: captured.append((ports, settings)))
    run.build_tools({})
    run.build_tools(
        {
            "MCP_ALLOW_WRITE": "1",
            "MCP_WRITE_TOKEN_SECRET": "WT",
            "LANG": "de",
            "APP_LOCALE": "es",
            "LC_ALL": "",
            "LLM_MODEL": "m",
        }
    )
    defaults, custom = captured[0][1], captured[1][1]
    assert defaults == Settings(False, "MCP_WRITE_TOKEN", (), "fixture-model")
    assert custom == Settings(True, "WT", ("es", "de"), "m")
    assert run.build_tools({"MCP_ALLOW_WRITE": "true"}) is None
    assert captured[2][1].allow_write is False


def test_build_tools_verifier_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[Any] = []
    monkeypatch.setattr(run, "HmacJwtVerifier", lambda *args: captured.append(args))
    monkeypatch.setattr(run, "SqliteSql", lambda database: captured.append(database))
    run.build_tools({"SECRETS_FILE": "absent-file"})
    run.build_tools(
        {"TOKEN_ISSUER": "i", "TOKEN_AUDIENCE": "a", "TOKEN_SECRET": "S", "SQL_DATABASE": "d"}
    )
    database, first, other, second = captured
    assert first[1:3] == ("mcp-server-template", "mcp-server-template")
    assert isinstance(first[3], SystemClock)
    assert database == ":memory:"
    with raises(MissingError, "secret.file_missing", path="absent-file"):
        first[0]()
    assert second[1:3] == ("i", "a")
    assert other == "d"


def test_build_tools_token_secret_name(tmp_path: Path) -> None:
    env_file = tmp_path / "s.env"
    env_file.write_text("TOKEN_HMAC_SECRET=default-key\nS=custom-key\n")
    default = run.build_tools({"SECRETS_FILE": str(env_file)})
    custom = run.build_tools({"SECRETS_FILE": str(env_file), "TOKEN_SECRET": "S"})
    assert default._ports.verifier._secret().reveal() == "default-key"  # type: ignore[attr-defined]
    assert custom._ports.verifier._secret().reveal() == "custom-key"  # type: ignore[attr-defined]


def test_main_runs_server(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []

    class FakeServer:
        def run(self) -> None:
            calls.append("ran")

    def fake_build(env: dict[str, str]) -> FakeServer:
        calls.append(dict(env))
        return FakeServer()

    monkeypatch.setattr(run, "build", fake_build)
    assert run.main({"A": "1"}) == 0
    assert calls == [{"A": "1"}, "ran"]


def test_main_maps_config_error_to_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert run.main({"STORE_BACKEND": "nope"}) == 2
    assert capsys.readouterr().err == "error: Invalid configuration value for STORE_BACKEND\n"
    assert run.main({"STORE_BACKEND": "file"}) == 3
    assert capsys.readouterr().err == "error: missing configuration: STORE_ROOT\n"
    assert run.main({"STORE_BACKEND": "file", "STORE_ROOT": "absent-dir"}) == 3
    assert capsys.readouterr().err == "error: Storage root does not exist: absent-dir\n"


def test_main_missing_message_key_falls_back_to_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(env: dict[str, str]) -> None:
        raise BadInputError("bad.var", name="X")

    monkeypatch.setattr(run, "build", broken)
    assert run.main({}) == 2
    assert capsys.readouterr().err == "error: bad.var\n"


def test_missing_config_message_in_shipped_locales() -> None:
    """UC-CFG-MISSING-N1: en, es and the embedded bundle share the new key and messages."""
    locales = Path(run.__file__).resolve().parent.parent / "locales"
    english = json.loads((locales / "en.json").read_text(encoding="utf-8"))
    spanish = json.loads((locales / "es.json").read_text(encoding="utf-8"))
    missing_key = "config." + "missing"
    for bundle in (english, spanish, EN):
        assert missing_key not in bundle
        assert "error.missing_config" in bundle
    assert english["error.missing_config"] == "missing configuration: {name}"
    assert EN["error.missing_config"] == "missing configuration: {name}"
    assert spanish["error.missing_config"] == "falta la configuración: {name}"


def test_module_entry_point(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "main", lambda: 3)
    with pytest.raises(SystemExit) as raised:
        runpy.run_module("mcp_server_template.main", run_name="__main__")
    assert raised.value.code == 3
    assert importlib.import_module("mcp_server_template.main.__main__") is not None


def test_first_option_is_accepted_explicitly(tmp_path: Path) -> None:
    assert isinstance(run.build_locale({"LOCALE_BACKEND": "file"}), JsonFileLocale)
    assert isinstance(run.build_store({"STORE_BACKEND": "memory"}), MemoryStore)
    assert isinstance(run.build_objects({"OBJECT_BACKEND": "memory"}), MemoryObjectStore)
    assert isinstance(run.build_persistence({"PERSISTENCE_BACKEND": "sqlite"}), SqlModelPersistence)
    assert isinstance(run.build_completion({"LLM_BACKEND": "fixture"}), FixtureCompletion)
    audit = StderrAuditLog()
    assert isinstance(run.build_secrets({"SECRETS_BACKEND": "envfile"}, audit), EnvFileSecrets)


def test_default_paths_are_exact() -> None:
    package = Path(run.__file__).resolve().parent.parent
    assert run.build_locale({})._directory == package / "locales"  # type: ignore[attr-defined]
    fixture = run.build_completion({})
    assert fixture._path == package / "fixtures" / "completion.jsonl"  # type: ignore[attr-defined]
    custom = run.build_completion({"LLM_FIXTURE": "f.jsonl"})
    assert custom._path == Path("f.jsonl")  # type: ignore[attr-defined]
    secrets = run.build_secrets({}, StderrAuditLog())
    assert secrets._path == Path(".env")  # type: ignore[attr-defined]


def test_build_tools_wires_every_port(tmp_path: Path) -> None:
    vault = tmp_path / "v.json"
    vault.write_text("{}")
    tools = run.build_tools(
        {
            "SECRETS_BACKEND": "vault-shape",
            "SECRETS_FILE": str(vault),
            "OBJECT_BACKEND": "file",
            "OBJECT_ROOT": str(tmp_path),
            "LLM_FIXTURE": "f.jsonl",
        }
    )
    ports = tools._ports
    assert isinstance(ports.secrets, VaultShapeSecrets)
    assert ports.secrets._audit is ports.audit
    assert isinstance(ports.objects, FileObjectStore)
    assert isinstance(ports.persistence, SqlModelPersistence)
    assert ports.completion._path == Path("f.jsonl")  # type: ignore[attr-defined]


def test_lc_all_is_a_locale_source(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[Any] = []
    monkeypatch.setattr(run, "Tools", lambda ports, settings: captured.append(settings))
    run.build_tools({"LC_ALL": "es_MX.UTF-8"})
    assert captured[0].locales == ("es_MX.UTF-8",)


def test_main_without_env_reads_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    class FakeServer:
        def run(self) -> None:
            seen.append("ran")

    def fake_build(env: Any) -> FakeServer:
        seen.append(env)
        return FakeServer()

    monkeypatch.setattr(run, "build", fake_build)
    assert run.main() == 0
    assert seen[0] is os.environ
    assert seen[1:] == ["ran"]
