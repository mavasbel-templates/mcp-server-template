"""mcp-infrastructure: SecretsPort adapter reading a `KEY=VALUE` env file on every call."""

from __future__ import annotations

from pathlib import Path

from mcp_server_template.domain.errors import MissingError
from mcp_server_template.domain.secrets import Secret, parse_env_file


class EnvFileSecrets:
    def __init__(self, path: Path) -> None:
        self._path = path

    def get(self, name: str) -> Secret:
        try:
            text = self._path.read_bytes().decode()
        except FileNotFoundError as error:
            raise MissingError("secret.file_missing", path=str(self._path)) from error
        values = parse_env_file(text)
        if name not in values:
            raise MissingError("secret.missing", name=name)
        return Secret(values[name])
