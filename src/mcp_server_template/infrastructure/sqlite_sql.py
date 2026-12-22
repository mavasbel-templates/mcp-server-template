"""mcp-infrastructure: SqlPort (Postgres-shape) adapter on the standard-library sqlite3.

Parameters are always bound; query() runs with `PRAGMA query_only` so it cannot write.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from mcp_server_template.application.ports import SqlParam
from mcp_server_template.domain.errors import BadInputError, MissingError


class SqliteSql:
    def __init__(self, database: str) -> None:
        self._database = database
        self._connection: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._connection is None:
            try:
                # MCP runs synchronous tools in worker threads; calls are sequential per request.
                # Equivalent mutant False -> None: sqlite3 reads check_same_thread as a truth
                # value, so None disables the check exactly like False.
                self._connection = sqlite3.connect(
                    self._database,
                    check_same_thread=False,  # pragma: no mutate
                )
                self._connection.row_factory = sqlite3.Row
            except sqlite3.Error as error:
                raise MissingError("sql.unreachable") from error
        return self._connection

    def execute(self, sql: str, params: Sequence[SqlParam]) -> int:
        connection = self._connect()
        try:
            with connection:
                return connection.execute(sql, tuple(params)).rowcount
        except sqlite3.Error as error:
            raise BadInputError("sql.error", detail=str(error)) from error

    def query(self, sql: str, params: Sequence[SqlParam]) -> list[dict[str, Any]]:
        connection = self._connect()
        # Equivalent mutants: SQL keywords and pragma names are case-insensitive.
        connection.execute("PRAGMA query_only = ON")  # pragma: no mutate
        try:
            return [dict(row) for row in connection.execute(sql, tuple(params)).fetchall()]
        except sqlite3.Error as error:
            raise BadInputError("sql.error", detail=str(error)) from error
        finally:
            connection.execute("PRAGMA query_only = OFF")  # pragma: no mutate
