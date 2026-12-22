"""mcp-domain: masked secret value and the two secrets file formats."""

from __future__ import annotations

import json
import re

from mcp_server_template.domain.errors import BadInputError

_ENV_LINE = re.compile(r"(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)")


def mask(value: str) -> str:
    return value[:4] + "****" if len(value) > 8 else "****"


class Secret:
    """A value that masks itself in str, repr and logs; only reveal() returns it."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __str__(self) -> str:
        return mask(self._value)

    __repr__ = __str__


def _unquote(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        return raw[1:-1]
    return raw


def parse_env_file(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ENV_LINE.fullmatch(stripped)
        if match is None:
            raise BadInputError("secret.malformed_line", line=str(number))
        values[match.group(1)] = _unquote(match.group(2))
    return values


def parse_vault_shape(text: str) -> dict[str, dict[str, str]]:
    """Read `{"<path>": {"data": {"data": {"<key>": "<value>"}}}}` (KV-v2 read shape)."""
    try:
        tree = {path: entry["data"]["data"] for path, entry in json.loads(text).items()}
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise BadInputError("secret.malformed_file") from error
    for values in tree.values():
        if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
            raise BadInputError("secret.malformed_file")
    return tree


def split_name(name: str) -> tuple[str, str]:
    """`<path>#<key>` -> (path, key)."""
    path, _, key = name.rpartition("#")
    if not path or not key:
        raise BadInputError("secret.bad_name", name=name)
    return path, key
