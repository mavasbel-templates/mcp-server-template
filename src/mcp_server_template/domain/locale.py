"""mcp-domain: locale tags, fallback chain and message rendering."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence

from mcp_server_template.domain.errors import BadInputError, MissingError

DEFAULT_TAG = "en"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")

Bundle = Mapping[str, str]


def normalize_tag(raw: str) -> str:
    """`es_MX.UTF-8` -> `es-MX`."""
    language, _, region = raw.split(".")[0].replace("_", "-").partition("-")
    return "-".join(filter(None, (language.lower(), region.upper())))


def candidates(raw: str) -> list[str]:
    tag = normalize_tag(raw)
    return [tag, tag.partition("-")[0]]


def fallback_chain(tag: str) -> list[str]:
    return list(dict.fromkeys([*candidates(tag), DEFAULT_TAG]))


def negotiate(accepted: Sequence[str], available: Collection[str]) -> str:
    for raw in accepted:
        for tag in candidates(raw):
            if tag in available:
                return tag
    return DEFAULT_TAG


def render(template: str, values: Mapping[str, str]) -> str:
    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise BadInputError("locale.missing_var", name=name)
        return values[name]

    return _PLACEHOLDER.sub(substitute, template)


def lookup(
    load: Callable[[str], Bundle | None], tag: str, key: str, values: Mapping[str, str]
) -> str:
    for candidate in fallback_chain(tag):
        bundle = load(candidate)
        if bundle is not None and key in bundle:
            return render(bundle[key], values)
    raise MissingError("locale.missing_key", key=key)


def validate_bundle(document: object, tag: str) -> dict[str, str]:
    if not isinstance(document, dict) or not all(
        isinstance(value, str) for value in document.values()
    ):
        raise BadInputError("locale.bad_bundle", tag=tag)
    return document
