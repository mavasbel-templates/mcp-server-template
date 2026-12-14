"""mcp-main: environment parsing and process wiring."""

from __future__ import annotations

import os
from collections.abc import Mapping


def config_from_env(env: Mapping[str, str]) -> tuple[bool, str]:
    allow_write = env.get("MCP_ALLOW_WRITE") == "1"
    token = env.get("MCP_WRITE_TOKEN", "")
    return allow_write, token


def main(env: Mapping[str, str] | None = None) -> int:
    from ..infrastructure.server import build_server

    allow_write, token = config_from_env(
        os.environ if env is None else env  # pragma: no mutate (None means os.environ)
    )
    build_server(allow_write=allow_write, write_token=token).run()
    return 0
