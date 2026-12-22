"""mcp-infrastructure: CompletionPort (LLM-shape) adapter: generic JSON POST via urllib."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from mcp_server_template.domain.completion import (
    CompletionRequest,
    CompletionResponse,
    parse_response,
    request_document,
)
from mcp_server_template.domain.errors import BadInputError, MissingError


class HttpCompletion:
    def __init__(self, url: str, timeout: float) -> None:
        if not url.startswith(("http://", "https://")):
            raise BadInputError("config.invalid", name="LLM_URL")
        self._url = url
        self._timeout = timeout

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        outgoing = urllib.request.Request(  # noqa: S310 (scheme checked in __init__)
            self._url,
            data=json.dumps(request_document(request)).encode(),
            # Equivalent mutants: urllib normalises header names with str.capitalize().
            headers={"Content-Type": "application/json"},  # pragma: no mutate
        )
        try:
            with urllib.request.urlopen(outgoing, timeout=self._timeout) as response:  # noqa: S310
                body = response.read()
        except urllib.error.HTTPError as error:
            raise MissingError("llm.http_status", status=str(error.code)) from error
        except TimeoutError as error:
            raise MissingError("llm.timeout") from error
        except urllib.error.URLError as error:
            timed_out = isinstance(error.reason, TimeoutError)
            raise MissingError("llm.timeout" if timed_out else "llm.unreachable") from error
        try:
            document = json.loads(body)
        except ValueError as error:
            raise BadInputError("llm.malformed") from error
        return parse_response(document)
