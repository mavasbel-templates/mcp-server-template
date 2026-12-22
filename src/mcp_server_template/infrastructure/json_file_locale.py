"""mcp-infrastructure: LocalePort adapter reading `<dir>/<tag>.json` bundles."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from mcp_server_template.domain.errors import BadInputError
from mcp_server_template.domain.locale import Bundle, lookup, negotiate, validate_bundle


class JsonFileLocale:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def _available(self) -> set[str]:
        return {path.stem for path in self._directory.glob("*.json")}

    def _load(self, tag: str) -> Bundle | None:
        if tag not in self._available():
            return None
        try:
            document = json.loads((self._directory / f"{tag}.json").read_bytes())
        except ValueError as error:
            raise BadInputError("locale.bad_bundle", tag=tag) from error
        return validate_bundle(document, tag)

    def translate(self, key: str, values: Mapping[str, str], tag: str) -> str:
        return lookup(self._load, tag, key, values)

    def negotiate(self, accepted: Sequence[str]) -> str:
        return negotiate(accepted, self._available())
