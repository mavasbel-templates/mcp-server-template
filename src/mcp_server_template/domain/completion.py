"""mcp-domain: LLM-shaped completion request/response and fixture matching."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from mcp_server_template.domain.errors import BadInputError, MissingError


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class CompletionRequest:
    model: str
    messages: tuple[Message, ...]
    max_tokens: int


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class CompletionResponse:
    text: str
    stop_reason: str
    usage: Usage


def request_document(request: CompletionRequest) -> dict[str, Any]:
    return asdict(request)


def _field[T](document: Any, name: str, kind: type[T]) -> T:
    try:
        value = document[name]
    except (TypeError, KeyError) as error:
        raise BadInputError("llm.malformed") from error
    if not isinstance(value, kind):
        raise BadInputError("llm.malformed")
    return value


def parse_response(document: Any) -> CompletionResponse:
    usage = _field(document, "usage", dict)
    return CompletionResponse(
        text=_field(document, "text", str),
        stop_reason=_field(document, "stop_reason", str),
        usage=Usage(_field(usage, "input_tokens", int), _field(usage, "output_tokens", int)),
    )


def last_user_message(request: CompletionRequest) -> str:
    return [message.content for message in request.messages if message.role == "user"][-1]


def match_fixture(text: str, request: CompletionRequest) -> CompletionResponse:
    """Each JSONL line is `{"match": <last user message>, "response": {...}}`."""
    prompt = last_user_message(request)
    for line in filter(str.strip, text.splitlines()):
        try:
            entry = json.loads(line)
        except ValueError as error:
            raise BadInputError("llm.malformed") from error
        if _field(entry, "match", str) == prompt:
            return parse_response(_field(entry, "response", dict))
    raise MissingError("llm.no_match")
