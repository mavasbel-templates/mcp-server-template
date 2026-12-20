# MCP Server Template

Gated MCP server starter (`mcp==2.3.0`, no other runtime dependency): read-only tools by
default, token-gated and audited writes, localised messages, stdio transport and
`server.json` for registry publishing. Every external dependency sits behind a port with
two adapters (hexagonal architecture); provider-shaped ports (S3, Postgres, OIDC, LLM)
use the standard library only, with no SDK and no network in the gates.

## Quickstart

```sh
uv sync --locked
cp .env.example .env                # names only; fill in local values
uv run mcp-server-template          # stdio server
```

Read-only tools: `greet`, `list_notes`, `read_note`, `secret_status` (masked value only),
`get_object`, `sql_query` (runs with `PRAGMA query_only`), `verify_token`, `complete`.

Write tools (`write_note`, `delete_note`, `put_object`, `sql_execute`) are denied unless
`MCP_ALLOW_WRITE=1` and `confirm_token` equals the secret named by
`MCP_WRITE_TOKEN_SECRET` (default `MCP_WRITE_TOKEN`), read through the secrets port.
Every attempt writes one `audit ...` line to stderr. Every tool takes an optional
`locale` (for example `es-MX,es;q=0.9`); failures come back as
`error <code>: <localised message>`.

## Error codes

| Code | Meaning |
|---|---|
| 0 | success |
| 2 | bad input: invalid key, bucket, name, token format, malformed file or JSON, missing placeholder, invalid configuration value |
| 3 | missing resource or configuration: note, object, secret, translation, file, store root, endpoint, timeout, required environment variable |
| 4 | compliance: write denied, secret path denied (audited), token rejected |

Startup errors print one line `error: <message>` to stderr in English and exit with
code 2 (invalid configuration), 3 (missing configuration or resource) or 4 (compliance).
Messages never contain a secret value.

## Configuration

Variables marked required below must be set to a non-empty value for the selected
backend; the others are optional and `.env.example` lists them. The first value is the
default.

| Variable | Values |
|---|---|
| `MCP_ALLOW_WRITE` | `1` enables write tools |
| `MCP_WRITE_TOKEN_SECRET` | secret name of the write token (`MCP_WRITE_TOKEN`) |
| `APP_LOCALE`, `LC_ALL`, `LANG` | preferred locales, in this order, after the tool `locale` argument |
| `LOCALE_BACKEND` | `file` (`LOCALE_DIR`, default the shipped `locales/`) or `memory` (built-in English) |
| `STORE_BACKEND` | `memory` (seeded `welcome` note) or `file` (`STORE_ROOT` required for `file`) |
| `SECRETS_BACKEND` | `envfile` or `vault-shape`; `SECRETS_FILE` (`.env`); `SECRETS_ALLOWED_PATHS` (comma list) |
| `OBJECT_BACKEND` | `memory` or `file` (`OBJECT_ROOT` required for `file`) |
| `SQL_DATABASE` | sqlite path (`:memory:`) |
| `TOKEN_SECRET`, `TOKEN_ISSUER`, `TOKEN_AUDIENCE` | HS256 key secret name (`TOKEN_HMAC_SECRET`), expected `iss` and `aud` (`mcp-server-template`) |
| `LLM_BACKEND` | `fixture` (`LLM_FIXTURE`, default the shipped transcript) or `http` (`LLM_URL` required, `LLM_TIMEOUT` required in seconds, no default) |
| `LLM_MODEL` | model name sent to the provider (`fixture-model`) |

A vault-shape secrets file mirrors a KV-v2 read response:
`{"app/db": {"data": {"data": {"password": "..."}}}}`; the secret name is `app/db#password`.

## Architecture

| Layer | Path | Contents |
|---|---|---|
| core (domain) | `src/mcp_server_template/domain/` | `errors.py` (typed errors with exit codes), `notes.py` (write policy), `keys.py`, `locale.py`, `secrets.py` (`Secret` masking, file formats), `token.py` (HS256), `completion.py`, `messages.py` (built-in English bundle) |
| ports | `src/mcp_server_template/application/ports.py` | `AuditLog`, `ClockPort`, `LocalePort`, `StorePort`, `SecretsPort`, `ObjectStorePort`, `SqlPort`, `TokenVerifierPort`, `CompletionPort` |
| use cases | `src/mcp_server_template/application/tools.py` | `Tools`: one method per MCP tool, read-first, write-gated, audited, localised failures |
| adapters | `src/mcp_server_template/infrastructure/` | `json_file_locale.py`, `memory_locale.py`, `file_store.py`, `memory_store.py`, `env_file_secrets.py`, `vault_shape_secrets.py`, `file_object_store.py`, `memory_object_store.py`, `sqlite_sql.py`, `hmac_jwt_verifier.py`, `clock.py`, `fixture_completion.py`, `http_completion.py`, `audit.py`; shared helper `atomic.py` |
| inbound adapter | `src/mcp_server_template/infrastructure/server.py` | MCP tool registration and error mapping |
| composition | `src/mcp_server_template/main/run.py` | the only module that reads the environment; `__main__.py` starts stdio |
| data | `src/mcp_server_template/locales/{en,es}.json`, `fixtures/completion.jsonl` | message bundles, completion transcript |

`scripts/check_arch.py` enforces the layer rules.

## Gates

```sh
uv run ruff check . && uv run ruff format --check . && uv run mypy --strict src tests
uv run python scripts/check_arch.py
uv run coverage erase && TEST_TIER=unit uv run coverage run -m pytest && uv run coverage report   # unit, 100 % line+branch
TEST_TIER=component uv run pytest                                                                 # component (fakes at the ports)
TEST_TIER=live uv run pytest                                                                      # live (file system, sqlite, local HTTP server)
uv run coverage erase && TEST_TIER=e2e uv run coverage run -m pytest && uv run coverage report    # e2e, 100 % line+branch
bash scripts/mutation.sh            # mutmut, unit + component suites kill mutants over the whole package, 100 %
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template --method tools/list
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template --method tools/call --tool-name write_note --tool-arg name=x --tool-arg text=y   # expect isError: error 4
mcp-publisher validate server.json
bash scripts/check_secrets.sh
```

Mutation boundary: `bash scripts/mutation.sh` is one gate; the unit and component suites
together kill every mutant over the whole package at 100 %. The e2e suite is not used for
mutation; e2e coverage is measured from the e2e run alone at 100 % lines and branches over
the whole package.

Test IDs: `UC-MCP-01`, `UC-MCP-N1` and `UC-MCP-<PORT>-01` / `-N1` for `I18N`, `STORE`,
`SECRETS`, `OBJ`, `SQL`, `TOKEN`, `LLM` appear in the test docstrings of every tier.

## Registry metadata

`server.json` follows the MCP Registry schema `2025-12-11`. `name` is a placeholder
(`io.github.mavasbel-templates/...`); the package is not published. Validate locally with
`mcp-publisher validate server.json`; publishing is owner-only.

## Front-skill wiring

See `docs-reference/front-skill.md` for `uipro init --ai opencode` and the documented
vendored fallback for offline use (`UC-UX-01`).
