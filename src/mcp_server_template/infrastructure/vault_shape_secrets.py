"""mcp-infrastructure: SecretsPort adapter over a KV-v2-shaped JSON file (no network, no SDK)."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from ..application.ports import AuditLog
from ..domain.errors import ComplianceError, MissingError
from ..domain.secrets import Secret, parse_vault_shape, split_name


class VaultShapeSecrets:
    def __init__(self, path: Path, allowed_paths: Collection[str], audit: AuditLog) -> None:
        self._path = path
        self._allowed = frozenset(allowed_paths)
        self._audit = audit

    def get(self, name: str) -> Secret:
        path, key = split_name(name)
        if path not in self._allowed:
            self._audit.record(f"event=secret-denied path={path}")
            raise ComplianceError("secret.denied", path=path)
        try:
            text = self._path.read_bytes().decode()
        except FileNotFoundError as error:
            raise MissingError("secret.file_missing", path=str(self._path)) from error
        values = parse_vault_shape(text).get(path, {})
        if key not in values:
            raise MissingError("secret.missing", name=name)
        return Secret(values[key])
