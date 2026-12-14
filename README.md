# MCP Server Template

Gated MCP server starter (`mcp==2.3.0`): read-only tools by default, token-gated
writes with an audit entry, stdio transport, `server.json` for registry publishing.

## Quickstart

```sh
uv sync --locked
uv run mcp-server-template          # stdio server
```

The server exposes `list_notes`, `read_note` (read-only) and `write_note`
(denied unless `MCP_ALLOW_WRITE=1` and `confirm_token` equals `MCP_WRITE_TOKEN`).
Denied writes are audited on stderr and return a typed error, never a success.

## Gates

```sh
uv run ruff check .
uv run mypy --strict src
uv run coverage run -m pytest && uv run coverage report   # 100% line+branch
uv run pytest tests/unit          # unit tier
uv run pytest tests/component     # component tier
npx -y @modelcontextprotocol/inspector@2.19.0 --cli "uv run mcp-server-template" --method tools/list
mcp-publisher validate server.json
bash scripts/check_secrets.sh
```

## Registry metadata`server.json` follows the MCP Registry schema `2025-12-11`. `name` is a
placeholder (`io.github.mavasbel-templates/...`); the package is not published.
Validate locally with `mcp-publisher validate server.json`; publishing is owner-only.

## Front-skill wiring

See `docs-reference/front-skill.md` for `uipro init --ai opencode` and the
documented vendored fallback for offline use (`UC-UX-01`).

## Layout

- `src/mcp_server_template/domain/` — `mcp-domain` pure policy (`UC-MCP-N1` denials)
- `src/mcp_server_template/application/` — `mcp-application` tool contracts + use cases
- `src/mcp_server_template/infrastructure/` — `mcp-infrastructure` store/audit/server
- `src/mcp_server_template/main/` — `mcp-main` composition root (env → server → stdio)
- `server.json` — registry metadata (schema 2025-12-11)
