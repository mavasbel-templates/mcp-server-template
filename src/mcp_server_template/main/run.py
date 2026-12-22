"""mcp-main: composition root. The only module that reads the environment."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from mcp.server import MCPServer

from mcp_server_template.application.ports import (
    CompletionPort,
    LocalePort,
    ObjectStorePort,
    PersistencePort,
    SecretsPort,
    StorePort,
)
from mcp_server_template.application.tools import Ports, Settings, Tools
from mcp_server_template.domain.errors import AppError, BadInputError, MissingError
from mcp_server_template.domain.messages import EN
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
from mcp_server_template.infrastructure.server import build_server
from mcp_server_template.infrastructure.sqlite_sql import SqliteSql
from mcp_server_template.infrastructure.vault_shape_secrets import VaultShapeSecrets
from mcp_server_template.persistence.memory import MemoryPersistence
from mcp_server_template.persistence.sqlmodel_adapter import SqlModelPersistence

PACKAGE = Path(__file__).resolve().parent.parent
# Default paths are constants: on case-insensitive file systems a case mutant of a path
# literal opens the same file, so tests could not tell the two apart.
DEFAULT_LOCALE_DIR = str(PACKAGE / "locales")
DEFAULT_FIXTURE = str(PACKAGE / "fixtures" / "completion.jsonl")
DEFAULT_SECRETS_FILE = ".env"
SEED_NOTES = {"notes/welcome": b"placeholder note"}


def choice(env: Mapping[str, str], name: str, options: tuple[str, ...]) -> str:
    """The first option is the default."""
    value = env.get(name, options[0])
    if value not in options:
        raise BadInputError("config.invalid", name=name)
    return value


def required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        raise MissingError("error.missing_config", name=name)
    return value


def split_list(raw: str | None) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()] if raw else []


def build_locale(env: Mapping[str, str]) -> LocalePort:
    if choice(env, "LOCALE_BACKEND", ("file", "memory")) == "memory":
        return MemoryLocale({"en": EN})
    return JsonFileLocale(Path(env.get("LOCALE_DIR", DEFAULT_LOCALE_DIR)))


def build_store(env: Mapping[str, str]) -> StorePort:
    if choice(env, "STORE_BACKEND", ("memory", "file")) == "file":
        return FileStore(Path(required(env, "STORE_ROOT")))
    return MemoryStore(SEED_NOTES)


def build_secrets(env: Mapping[str, str], audit: StderrAuditLog) -> SecretsPort:
    path = Path(env.get("SECRETS_FILE", DEFAULT_SECRETS_FILE))
    if choice(env, "SECRETS_BACKEND", ("envfile", "vault-shape")) == "vault-shape":
        return VaultShapeSecrets(path, split_list(env.get("SECRETS_ALLOWED_PATHS")), audit)
    return EnvFileSecrets(path)


def build_objects(env: Mapping[str, str]) -> ObjectStorePort:
    if choice(env, "OBJECT_BACKEND", ("memory", "file")) == "file":
        return FileObjectStore(Path(required(env, "OBJECT_ROOT")))
    return MemoryObjectStore()


def build_persistence(env: Mapping[str, str]) -> PersistencePort:
    if choice(env, "PERSISTENCE_BACKEND", ("sqlite", "memory")) == "memory":
        return MemoryPersistence()
    return SqlModelPersistence(env.get("PERSISTENCE_DATABASE", ":memory:"))


def build_completion(env: Mapping[str, str]) -> CompletionPort:
    if choice(env, "LLM_BACKEND", ("fixture", "http")) == "http":
        url = required(env, "LLM_URL")
        raw_timeout = required(env, "LLM_TIMEOUT")
        try:
            timeout = float(raw_timeout)
        except ValueError as error:
            raise BadInputError("config.invalid", name="LLM_TIMEOUT") from error
        if not timeout > 0:
            raise BadInputError("config.invalid", name="LLM_TIMEOUT")
        return HttpCompletion(url, timeout)
    return FixtureCompletion(Path(env.get("LLM_FIXTURE", DEFAULT_FIXTURE)))


def build_tools(env: Mapping[str, str]) -> Tools:
    audit = StderrAuditLog()
    secrets = build_secrets(env, audit)
    token_secret = env.get("TOKEN_SECRET", "TOKEN_HMAC_SECRET")
    ports = Ports(
        store=build_store(env),
        audit=audit,
        locale=build_locale(env),
        secrets=secrets,
        objects=build_objects(env),
        sql=SqliteSql(env.get("SQL_DATABASE", ":memory:")),
        verifier=HmacJwtVerifier(
            lambda: secrets.get(token_secret),
            env.get("TOKEN_ISSUER", "mcp-server-template"),
            env.get("TOKEN_AUDIENCE", "mcp-server-template"),
            SystemClock(),
        ),
        completion=build_completion(env),
        persistence=build_persistence(env),
    )
    settings = Settings(
        allow_write=env.get("MCP_ALLOW_WRITE") == "1",
        write_token_secret=env.get("MCP_WRITE_TOKEN_SECRET", "MCP_WRITE_TOKEN"),
        locales=tuple(env[name] for name in ("APP_LOCALE", "LC_ALL", "LANG") if env.get(name)),
        model=env.get("LLM_MODEL", "fixture-model"),
    )
    return Tools(ports, settings)


def build(env: Mapping[str, str]) -> MCPServer:
    return build_server(build_tools(env))


def main(env: Mapping[str, str] | None = None) -> int:
    try:
        server = build(os.environ if env is None else env)
    except AppError as error:
        template = EN.get(error.key)
        message = template.format(**error.params) if template is not None else error.key
        print(f"error: {message}", file=sys.stderr)
        return error.exit_code
    server.run()
    return 0
