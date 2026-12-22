"""mcp-infrastructure: StorePort adapter on the file system (atomic writes)."""

from __future__ import annotations

from pathlib import Path

from mcp_server_template.domain.errors import MissingError
from mcp_server_template.domain.keys import validate_key, with_prefix
from mcp_server_template.infrastructure.atomic import atomic_write


class FileStore:
    def __init__(self, root: Path) -> None:
        if not root.is_dir():
            raise MissingError("store.root_missing", path=str(root))
        self._root = root

    def get(self, key: str) -> bytes | None:
        try:
            return (self._root / validate_key(key)).read_bytes()
        except FileNotFoundError:
            return None

    def put(self, key: str, value: bytes) -> None:
        atomic_write(self._root / validate_key(key), value)

    def delete(self, key: str) -> bool:
        try:
            (self._root / validate_key(key)).unlink()
        except FileNotFoundError:
            return False
        return True

    def list(self, prefix: str) -> list[str]:
        files = (path for path in self._root.rglob("*") if path.is_file())
        return with_prefix((path.relative_to(self._root).as_posix() for path in files), prefix)
