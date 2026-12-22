"""mcp-infrastructure: StorePort adapter held in process memory."""

from __future__ import annotations

from collections.abc import Mapping

from mcp_server_template.domain.keys import validate_key, with_prefix


class MemoryStore:
    def __init__(self, initial: Mapping[str, bytes] | None = None) -> None:
        self._items = {validate_key(key): value for key, value in (initial or {}).items()}

    def get(self, key: str) -> bytes | None:
        return self._items.get(validate_key(key))

    def put(self, key: str, value: bytes) -> None:
        self._items[validate_key(key)] = value

    def delete(self, key: str) -> bool:
        return self._items.pop(validate_key(key), None) is not None

    def list(self, prefix: str) -> list[str]:
        return with_prefix(self._items, prefix)
