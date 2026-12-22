"""mcp-infrastructure: LocalePort adapter over bundles given as data."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from mcp_server_template.domain.locale import Bundle, lookup, negotiate


class MemoryLocale:
    def __init__(self, bundles: Mapping[str, Bundle]) -> None:
        self._bundles = dict(bundles)

    def translate(self, key: str, values: Mapping[str, str], tag: str) -> str:
        return lookup(self._bundles.get, tag, key, values)

    def negotiate(self, accepted: Sequence[str]) -> str:
        return negotiate(accepted, self._bundles)
