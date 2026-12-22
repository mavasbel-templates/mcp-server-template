"""mcp-infrastructure: CompletionPort (LLM-shape) adapter replaying a JSONL transcript."""

from __future__ import annotations

from pathlib import Path

from mcp_server_template.domain.completion import (
    CompletionRequest,
    CompletionResponse,
    match_fixture,
)
from mcp_server_template.domain.errors import MissingError


class FixtureCompletion:
    def __init__(self, path: Path) -> None:
        self._path = path

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        try:
            text = self._path.read_bytes().decode()
        except FileNotFoundError as error:
            raise MissingError("llm.fixture_missing", path=str(self._path)) from error
        return match_fixture(text, request)
