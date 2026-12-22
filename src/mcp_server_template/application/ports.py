"""mcp-application: outbound ports. Abstractions only; adapters live in infrastructure."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from mcp_server_template.domain.completion import CompletionRequest, CompletionResponse
from mcp_server_template.domain.secrets import Secret

SqlParam = str | int | float | None


class AuditLog(Protocol):
    def record(self, event: str) -> None: ...


class ClockPort(Protocol):
    def now(self) -> float: ...


class LocalePort(Protocol):
    def translate(self, key: str, values: Mapping[str, str], tag: str) -> str: ...

    def negotiate(self, accepted: Sequence[str]) -> str: ...


class StorePort(Protocol):
    def get(self, key: str) -> bytes | None: ...

    def put(self, key: str, value: bytes) -> None: ...

    def delete(self, key: str) -> bool: ...

    def list(self, prefix: str) -> list[str]: ...


class SecretsPort(Protocol):
    def get(self, name: str) -> Secret: ...


class ObjectStorePort(Protocol):
    def put_object(self, bucket: str, key: str, body: bytes, content_type: str) -> str: ...

    def get_object(self, bucket: str, key: str) -> tuple[bytes, str, str]: ...


class SqlPort(Protocol):
    def execute(self, sql: str, params: Sequence[SqlParam]) -> int: ...

    def query(self, sql: str, params: Sequence[SqlParam]) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class Record:
    """Persistence abstraction: the only record type application and domain use."""

    name: str
    text: str


class PersistencePort(Protocol):
    def save(self, record: Record) -> None: ...

    def load(self, name: str) -> Record | None: ...


class TokenVerifierPort(Protocol):
    def verify(self, token: str) -> dict[str, Any]: ...


class CompletionPort(Protocol):
    def complete(self, request: CompletionRequest) -> CompletionResponse: ...
