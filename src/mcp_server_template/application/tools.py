"""mcp-application: tool use cases over the ports. Read-first, write-gated, audited."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from mcp_server_template.application.ports import (
    AuditLog,
    CompletionPort,
    LocalePort,
    ObjectStorePort,
    PersistencePort,
    Record,
    SecretsPort,
    SqlParam,
    SqlPort,
    StorePort,
    TokenVerifierPort,
)
from mcp_server_template.domain.completion import CompletionRequest, Message
from mcp_server_template.domain.errors import AppError, BadInputError
from mcp_server_template.domain.notes import (
    NOTES_PREFIX,
    NoteNotFoundError,
    authorize_write,
    note_key,
    note_name,
)
from mcp_server_template.domain.records import RecordNotFoundError, record_name


@dataclass(frozen=True)
class Settings:
    allow_write: bool
    write_token_secret: str
    locales: tuple[str, ...]
    model: str


@dataclass(frozen=True)
class Ports:
    store: StorePort
    audit: AuditLog
    locale: LocalePort
    secrets: SecretsPort
    objects: ObjectStorePort
    sql: SqlPort
    verifier: TokenVerifierPort
    completion: CompletionPort
    persistence: PersistencePort


class ToolFailure(Exception):
    """A localised, anticipated tool failure carrying the contract exit code."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"error {code}: {message}")


def accepted_tags(locale: str | None) -> list[str]:
    """`es-MX,es;q=0.9` -> ["es-MX", "es"]."""
    if locale is None:
        return []
    return [tag for part in locale.split(",") if (tag := part.split(";")[0].strip())]


class Tools:
    def __init__(self, ports: Ports, settings: Settings) -> None:
        self._ports = ports
        self._settings = settings

    def _tag(self, locale: str | None) -> str:
        return self._ports.locale.negotiate([*accepted_tags(locale), *self._settings.locales])

    def _message(self, locale: str | None, error: AppError) -> str:
        try:
            return self._ports.locale.translate(error.key, error.params, self._tag(locale))
        except AppError:
            return error.key

    def _run[T](self, locale: str | None, action: Callable[[], T]) -> T:
        try:
            return action()
        except AppError as error:
            raise ToolFailure(error.exit_code, self._message(locale, error)) from error

    def _expected_token(self) -> str | None:
        if not self._settings.allow_write:
            return None
        try:
            return self._ports.secrets.get(self._settings.write_token_secret).reveal()
        except AppError as error:
            self._ports.audit.record(f"write_token_unavailable reason={error.key}")
            return None

    def _authorize(self, tool: str, target: str, confirm_token: str | None) -> None:
        provided = confirm_token or ""
        try:
            authorize_write(self._settings.allow_write, self._expected_token(), provided)
        except AppError as error:
            self._ports.audit.record(f"write_denied tool={tool} target={target!r} reason={error}")
            raise
        self._ports.audit.record(f"write_allowed tool={tool} target={target!r}")

    def greet(self, name: str, locale: str | None = None) -> str:
        """Greet someone in the negotiated language."""
        return self._run(
            locale,
            lambda: self._ports.locale.translate("greeting", {"name": name}, self._tag(locale)),
        )

    def list_notes(self) -> list[str]:
        """List the names of available notes."""
        return [note_name(key) for key in self._ports.store.list(NOTES_PREFIX)]

    def _read_note(self, name: str) -> str:
        data = self._ports.store.get(note_key(name))
        if data is None:
            raise NoteNotFoundError("note.not_found", name=name)
        return data.decode()

    def read_note(self, name: str, locale: str | None = None) -> str:
        """Read one note by name."""
        return self._run(locale, lambda: self._read_note(name))

    def _write_note(self, name: str, text: str, confirm_token: str | None) -> str:
        if not text.strip():
            raise BadInputError("note.text_blank")
        self._authorize("write_note", name, confirm_token)
        key = note_key(name)
        self._ports.store.put(key, text.encode())
        return note_name(key)

    def write_note(
        self, name: str, text: str, confirm_token: str | None = None, locale: str | None = None
    ) -> str:
        """Write a note. Denied unless write access and a matching confirm token are set."""
        return self._run(locale, lambda: self._write_note(name, text, confirm_token))

    def _delete_note(self, name: str, confirm_token: str | None) -> bool:
        self._authorize("delete_note", name, confirm_token)
        return self._ports.store.delete(note_key(name))

    def delete_note(
        self, name: str, confirm_token: str | None = None, locale: str | None = None
    ) -> bool:
        """Delete a note (gated). Returns whether it existed."""
        return self._run(locale, lambda: self._delete_note(name, confirm_token))

    def secret_status(self, name: str, locale: str | None = None) -> str:
        """Report a secret as a masked value; the value itself is never returned."""
        return self._run(locale, lambda: str(self._ports.secrets.get(name)))

    def _save_record(self, name: str, text: str, confirm_token: str | None) -> str:
        if not text.strip():
            raise BadInputError("record.text_blank")
        self._authorize("save_record", name, confirm_token)
        record = Record(record_name(name), text)
        self._ports.persistence.save(record)
        return record.name

    def save_record(
        self, name: str, text: str, confirm_token: str | None = None, locale: str | None = None
    ) -> str:
        """Persist a record (gated). Returns its validated name."""
        return self._run(locale, lambda: self._save_record(name, text, confirm_token))

    def _read_record(self, name: str) -> dict[str, str]:
        clean = record_name(name)
        record = self._ports.persistence.load(clean)
        if record is None:
            raise RecordNotFoundError("record.not_found", name=clean)
        return {"name": record.name, "text": record.text}

    def read_record(self, name: str, locale: str | None = None) -> dict[str, str]:
        """Read a persisted record by name."""
        return self._run(locale, lambda: self._read_record(name))

    def _put_object(
        self, bucket: str, key: str, body: str, content_type: str | None, confirm_token: str | None
    ) -> str:
        self._authorize("put_object", f"{bucket}/{key}", confirm_token)
        kind = content_type or "text/plain"
        return self._ports.objects.put_object(bucket, key, body.encode(), kind)

    def put_object(
        self,
        bucket: str,
        key: str,
        body: str,
        content_type: str | None = None,
        confirm_token: str | None = None,
        locale: str | None = None,
    ) -> str:
        """Store an object (gated). Returns its sha256 etag."""
        return self._run(
            locale, lambda: self._put_object(bucket, key, body, content_type, confirm_token)
        )

    def _get_object(self, bucket: str, key: str) -> dict[str, str]:
        body, content_type, tag = self._ports.objects.get_object(bucket, key)
        return {"body": body.decode(), "content_type": content_type, "etag": tag}

    def get_object(self, bucket: str, key: str, locale: str | None = None) -> dict[str, str]:
        """Read an object with its content type and etag."""
        return self._run(locale, lambda: self._get_object(bucket, key))

    def sql_query(
        self, sql: str, params: Sequence[SqlParam] = (), locale: str | None = None
    ) -> list[dict[str, Any]]:
        """Run a read-only SQL query with bound parameters."""
        return self._run(locale, lambda: self._ports.sql.query(sql, params))

    def _sql_execute(self, sql: str, params: Sequence[SqlParam], confirm_token: str | None) -> int:
        self._authorize("sql_execute", "sql", confirm_token)
        return self._ports.sql.execute(sql, params)

    def sql_execute(
        self,
        sql: str,
        params: Sequence[SqlParam] = (),
        confirm_token: str | None = None,
        locale: str | None = None,
    ) -> int:
        """Run a SQL statement with bound parameters (gated). Returns the row count."""
        return self._run(locale, lambda: self._sql_execute(sql, params, confirm_token))

    def verify_token(self, token: str, locale: str | None = None) -> dict[str, Any]:
        """Verify an HS256 bearer token and return its claims."""
        return self._run(locale, lambda: self._ports.verifier.verify(token))

    def _complete(self, prompt: str, max_tokens: int | None) -> dict[str, Any]:
        limit = 256 if max_tokens is None else max_tokens
        request = CompletionRequest(self._settings.model, (Message("user", prompt),), limit)
        response = self._ports.completion.complete(request)
        return {
            "text": response.text,
            "stop_reason": response.stop_reason,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
        }

    def complete(
        self, prompt: str, max_tokens: int | None = None, locale: str | None = None
    ) -> dict[str, Any]:
        """Ask the configured completion provider for a reply."""
        return self._run(locale, lambda: self._complete(prompt, max_tokens))
