# MCP Server Template

Gated Python 3.15 MCP server starter with stdin/stdout MCP transport, read-only tools by
default, token-gated and audited writes, localised messages, SQLModel + Alembic
persistence behind a dedicated `PersistencePort`, and `server.json` for registry
publishing. Every external dependency sits behind a port with two adapters (hexagonal
architecture); provider-shaped ports (S3, Postgres, OIDC, LLM) use the standard library
only, with no SDK and no network in the gates.

## Overview

What this template gives you:

- a pure domain (`src/mcp_server_template/domain/`) with typed errors and exit codes,
  write policy, key/bucket grammars, locale negotiation, secret masking, env-file parsing,
  token rules, completion shapes and record validation;
- outbound ports (`application/ports.py`) for `StorePort`, `SqlPort`, `ObjectStorePort`,
  `SecretsPort`, `TokenVerifierPort`, `CompletionPort`, `LocalePort`, `AuditLog` and the
  dedicated `PersistencePort` with the abstraction record `Record(name, text)`;
- working adapters (`infrastructure/`) for memory and file stores, memory and file object
  stores, env-file and vault-shaped secrets, SQLite raw SQL, HS256 token verification,
  clock, fixture and HTTP completion, JSON-file and memory locales, and stderr audit;
- SQLModel persistence (`persistence/`) with `RecordEntity`, `SqlModelPersistence`,
  `MemoryPersistence`, the `mapper` functions, and Alembic migrations under
  `persistence/migrations/` (`versions/0001_records.py`);
- MCP tools (`application/tools.py` + `infrastructure/server.py`) including the
  token-gated `save_record` and read-only `read_record` persistence path;
- four test tiers (unit, component, live, e2e) with 100 % line/branch e2e coverage and
  100 % mutation score.

Boundaries:

- `domain/` imports only the standard library and `domain/`.
- `application/` imports only the standard library, `domain/` and `application/`.
- `persistence/` imports the standard library, `domain/`, `application.ports`,
  `persistence/` and SQLModel/SQLAlchemy/Alembic. It never imports `infrastructure/` or
  `main/`.
- `infrastructure/` adapters import the standard library, `domain/`,
  `application.ports` and shared helper `atomic.py`; only `infrastructure/server.py` may
  import the MCP SDK. No adapter imports another adapter.
- Only `main/run.py` reads the process environment.
- `scripts/check_arch.py` enforces these rules.

## Architecture

All source paths are under `src/mcp_server_template/`.

| Layer | Path | Contents |
|---|---|---|
| domain | `domain/` | `errors.py`, `notes.py`, `keys.py`, `records.py` (`record_name`, `RecordNotFoundError`), `locale.py`, `secrets.py`, `token.py`, `completion.py`, `messages.py` |
| application | `application/` | `ports.py` (all ports plus `Record` and `PersistencePort`), `tools.py` (`Tools`: one method per MCP tool, read-first, write-gated, audited, localised failures) |
| persistence | `src/mcp_server_template/persistence/` | `entity.py` (`RecordEntity` SQLModel table), `mapper.py` (`to_entity`, `to_record`), `sqlmodel_adapter.py` (`SqlModelPersistence`, `create_engine_for`), `memory.py` (`MemoryPersistence`), `migrate.py` (`upgrade`, `downgrade`, `check`) |
| migrations | `persistence/migrations/` | `env.py`, `script.py.mako`, `versions/0001_records.py` (Alembic scripts, outside the mutated runtime package) |
| adapters | `infrastructure/` | `json_file_locale.py`, `memory_locale.py`, `file_store.py`, `memory_store.py`, `env_file_secrets.py`, `vault_shape_secrets.py`, `file_object_store.py`, `memory_object_store.py`, `sqlite_sql.py`, `hmac_jwt_verifier.py`, `clock.py`, `fixture_completion.py`, `http_completion.py`, `audit.py`; shared `atomic.py` |
| inbound adapter | `infrastructure/server.py` | `build_server`: MCP tool registration, annotations, and error mapping |
| composition | `main/run.py` | `build`, `build_tools`, `build_persistence`, adapter selectors; the only module that reads the environment. `main/__main__.py` starts stdio |
| data | `locales/{en,es}.json`, `fixtures/completion.jsonl` | message bundles and completion transcript |
| migration config | `alembic.ini` | repository-root Alembic entry point (`sqlite:///app.sqlite`, script location `persistence/migrations`) |

![Class: mcp-server-template persistence and MCP tools](docs/diagrams/architecture.drawio.svg)

`Tools` depends on the ports only. `save_record` and `read_record` call
`PersistencePort.save(Record)` and `load(name)`; they never import SQLModel. The SQLModel
adapter maps `Record` to and from `RecordEntity` through `persistence/mapper.py`, applies
Alembic migrations on construction, and is the only place where sessions, engines and ORM
types appear. `MemoryPersistence` is the zero-configuration and test fake implementing
the same port.

## Request and data flow

Primary persistence flow: an MCP client calls `save_record`. The server dispatches to
`Tools`, which validates input, authorizes the write against `SecretsPort` (same
read-only/token policy as every other write tool), maps to `Record`, and calls
`PersistencePort.save`. `SqlModelPersistence` commits a `RecordEntity` through a SQLModel
session into SQLite; `read_record` loads it back. Denied or invalid writes never reach the
port: denied attempts are audited to stderr and return `ToolFailure` mapped to an MCP
`ToolError` (`isError: true`) with a localised `error <code>: <message>`.

![Sequence: MCP save_record persistence flow](docs/diagrams/sequence-save-record.drawio.svg)

Key messages:

1. `tools/call save_record(name, text, confirm_token)` over MCP.
2. `MCPServer` calls `Tools.save_record(name, text, confirm_token, locale)`.
3. `Tools` authorizes: read-only default check, then reads the secret named by
   `MCP_WRITE_TOKEN_SECRET` through `SecretsPort` and compares `confirm_token`.
4. Invalid token or read-only mode: `Tools` records `write_denied` through `AuditLog` and
   returns `ToolFailure` (error 4); blank text or invalid name returns error 2.
5. On success `Tools` calls `PersistencePort.save(Record(name, text))`.
6. `SqlModelPersistence` inserts or updates `RecordEntity` and commits; `read_record`
   performs the matching `load(name)` and raises error 3 when the record is absent.

## Quickstart

Prerequisites: Python 3.15 (managed by `uv`) and `uv`.

```sh
uv sync --locked
cp .env.example .env                # names only; fill in local values
uv run mcp-server-template          # stdio MCP server
```

Try the tool surface with the MCP Inspector CLI:

```sh
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template --method tools/list
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template --method tools/call --tool-name read_record --tool-arg name=welcome
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template --method tools/call --tool-name save_record --tool-arg name=x --tool-arg text=y
# expected: isError true, error 4: Server is read-only by default
```

Tool surface:

- Read-only tools: `greet`, `list_notes`, `read_note`, `secret_status` (masked value only),
  `get_object`, `sql_query` (runs with `PRAGMA query_only`), `verify_token`, `complete`,
  `read_record`.
- Write tools: `write_note`, `delete_note`, `put_object`, `sql_execute`, `save_record`.
  They are denied unless `MCP_ALLOW_WRITE=1` and `confirm_token` equals the secret named by
  `MCP_WRITE_TOKEN_SECRET` (default `MCP_WRITE_TOKEN`), read through the secrets port.
  Every attempt writes one `audit ...` line to stderr.

To save and read back a record with a real token:

```sh
# .env: MCP_ALLOW_WRITE=1 and MCP_WRITE_TOKEN=<your-local-token>
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template \
  --method tools/call --tool-name save_record \
  --tool-arg name=demo --tool-arg text=hello --tool-arg confirm_token=<your-local-token>
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template \
  --method tools/call --tool-name read_record --tool-arg name=demo
```

Every tool takes an optional `locale` (for example `es-MX,es;q=0.9`); failures come back
as `error <code>: <localised message>`.

## Persistence and migrations

`PersistencePort` (`application/ports.py`) is the ORM-neutral persistence contract:

```python
class PersistencePort(Protocol):
    def save(self, record: Record) -> None: ...
    def load(self, name: str) -> Record | None: ...
```

`Record` is the frozen abstraction dataclass `(name, text)`. `record_name` in
`domain/records.py` trims names and applies the shared key grammar (no `/`, `.`, `..`,
spaces or backslashes); blank text is rejected with error 2 (`record.text_blank`).

Backends selected by `main/run.py:build_persistence`:

- `PERSISTENCE_BACKEND=sqlite` (default): `SqlModelPersistence` over SQLite. It creates an
  engine for `PERSISTENCE_DATABASE` (default `:memory:`, private per server instance) and
  applies Alembic `upgrade head` on construction. No `SQLModel.metadata.create_all` is
  used; Alembic owns the schema.
- `PERSISTENCE_BACKEND=memory`: `MemoryPersistence` for tests and local experiments.

Run the migrations directly from the repository root:

```sh
uv run alembic -c alembic.ini upgrade head     # applies versions/0001_records.py (creates records table)
uv run alembic -c alembic.ini check            # schema drift check against SQLModel metadata
uv run alembic -c alembic.ini downgrade base   # drops the records table
```

The default Alembic URL in `alembic.ini` is `sqlite:///app.sqlite` (gitignored); edit the
`sqlalchemy.url` line or pass an engine in tests. `persistence/migrate.py` exposes
`upgrade(engine)`, `downgrade(engine)` and `check(engine)` for code and tests; failures
map to typed domain errors (`persistence.unavailable` error 3 on database failure,
`persistence.schema_drift` error 2 when the migrated schema differs from the SQLModel
metadata). `persistence/migrations/env.py` configures `compare_type=True` and
`compare_server_default=True`.

To add a schema change: edit `persistence/entity.py`, add a new revision under
`persistence/migrations/versions/` (for example generated with
`uv run alembic -c alembic.ini revision --autogenerate -m "describe change"` against a
migrated database), update `mapper.py` if the port shape changes, and run the live and e2e
tests. `check(engine)` must pass after `upgrade`.

## Error codes

| Code | Meaning |
|---|---|
| 0 | success |
| 2 | bad input: invalid key, bucket, name, record name, blank record text, token format, malformed file or JSON, missing placeholder, invalid configuration value, schema drift |
| 3 | missing resource or configuration: note, record, object, secret, translation, file, store root, persistence database, endpoint, timeout, required environment variable |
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
| `MCP_ALLOW_WRITE` | `1` enables write tools (default read-only) |
| `MCP_WRITE_TOKEN_SECRET` | secret name of the write token (`MCP_WRITE_TOKEN`) |
| `APP_LOCALE`, `LC_ALL`, `LANG` | preferred locales, in this order, after the tool `locale` argument |
| `LOCALE_BACKEND` | `file` (`LOCALE_DIR`, default the shipped `locales/`) or `memory` (built-in English) |
| `STORE_BACKEND` | `memory` (seeded `welcome` note) or `file` (`STORE_ROOT` required for `file`) |
| `SECRETS_BACKEND` | `envfile` or `vault-shape`; `SECRETS_FILE` (`.env`); `SECRETS_ALLOWED_PATHS` (comma list) |
| `OBJECT_BACKEND` | `memory` or `file` (`OBJECT_ROOT` required for `file`) |
| `SQL_DATABASE` | sqlite path for the raw `sql_query`/`sql_execute` tools (`:memory:`) |
| `PERSISTENCE_BACKEND` | `sqlite` (default, SQLModel + Alembic) or `memory` |
| `PERSISTENCE_DATABASE` | sqlite path for `PersistencePort` (`:memory:`, private per instance) |
| `TOKEN_SECRET`, `TOKEN_ISSUER`, `TOKEN_AUDIENCE` | HS256 key secret name (`TOKEN_HMAC_SECRET`), expected `iss` and `aud` (`mcp-server-template`) |
| `LLM_BACKEND` | `fixture` (`LLM_FIXTURE`, default the shipped transcript) or `http` (`LLM_URL` required, `LLM_TIMEOUT` required in seconds, no default) |
| `LLM_MODEL` | model name sent to the provider (`fixture-model`) |

A vault-shape secrets file mirrors a KV-v2 read response:
`{"app/db": {"data": {"data": {"password": "..."}}}}`; the secret name is `app/db#password`.

## Tests and gates

Python gates use ruff, mypy strict, the architecture script, the README/diagram gate, the
four test tiers with 100 % e2e line+branch coverage, the mutation gate (100 % with unit +
component tests), the MCP Inspector, the registry schema check and the secrets path/PII
scan. CI runs on `ubuntu-26.04` with Python 3.15.

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src tests
uv run python scripts/check_arch.py
uv run python scripts/check_readme.py
uv run coverage erase && TEST_TIER=unit uv run coverage run -m pytest && uv run coverage report   # unit, 100 % line+branch
TEST_TIER=component uv run pytest                                                                 # component (fakes at the ports)
TEST_TIER=live uv run pytest                                                                      # live (file system, sqlite, SQLModel/Alembic, local HTTP server)
uv run coverage erase && TEST_TIER=e2e uv run coverage run -m pytest && uv run coverage report    # e2e, 100 % line+branch
bash scripts/mutation.sh            # mutmut, unit + component suites kill mutants, 100 %
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template --method tools/list
npx -y @modelcontextprotocol/inspector@2.19.0 --cli uv run mcp-server-template --method tools/call --tool-name write_note --tool-arg name=x --tool-arg text=y   # expect isError: error 4
uv run alembic -c alembic.ini upgrade head && uv run alembic -c alembic.ini check
mcp-publisher validate server.json
bash scripts/check_secrets.sh
```

`scripts/check_readme.py` requires the README sections, live relative links, a committed
`.drawio.svg` export newer than each `.drawio` source (with embedded source), and every
diagram embedded in the README.

Mutation boundary: `bash scripts/mutation.sh` is one gate; the unit and component suites
together kill every mutant over the whole package at 100 %. The e2e suite is not used for
mutation; e2e coverage is measured from the e2e run alone at 100 % lines and branches over
the whole package. ORM entity/adapter/migration internals are exercised by live/e2e tiers
and excluded from mutation inside `[tool.mutmut] do_not_mutate`; the domain, ports,
application, composition, mapper and memory adapter remain mutated.

Test IDs: `UC-MCP-01`, `UC-MCP-N1` and `UC-MCP-<PORT>-01` / `-N1` for `I18N`, `STORE`,
`SECRETS`, `OBJ`, `SQL`, `TOKEN`, `LLM`, `ORM` appear in the test docstrings of every tier.

## Extension recipe

- **Add a use case or MCP tool**: add the domain rule (if any) under `domain/`, add the
  method to `Tools` in `application/tools.py` (read-first, use `_authorize` for writes,
  `_run` for localised errors), register it in `infrastructure/server.py` with title,
  annotations and schema, add translations to `domain/messages.py`,
  `locales/en.json` and `locales/es.json`, then add unit, component, live and e2e tests.
- **Add a port**: define `typing.Protocol` plus abstraction dataclasses in
  `application/ports.py`; never import SQLModel, SQLAlchemy or the MCP SDK there. Add one
  module per adapter under `infrastructure/` (or `persistence/` for ORM), wire selection in
  `main/run.py`, and add a fake for component tests.
- **Swap the ORM or database**: implement `PersistencePort` in a new module under
  `persistence/` (for example Postgres with SQLModel or another ORM), keep mapping to
  `Record` in that module, add its migration environment, and select it in
  `build_persistence`. The rest of the application does not change.
- **Add a schema migration**: edit `persistence/entity.py`, add a revision under
  `persistence/migrations/versions/`, run `uv run alembic -c alembic.ini upgrade head` and
  `uv run alembic -c alembic.ini check`, update the live/e2e migration tests, and record the
  rollback command with `downgrade base`.
- **Add a secrets backend**: implement `SecretsPort.get` returning `Secret`, keep masking
  and audit of denials, select it in `build_secrets`, and add negative tests for missing
  and denied paths.
- **Add a persistence-backed tool**: reuse `_authorize` and `record_name`; never write
  directly to SQLite or call SQLModel from `application/`.

## Use recommendations

- **When to use**: MCP servers or stdio tools that need audited, token-gated writes,
  localised errors, provider-shaped adapters without SDK bloat, and a small persistent
  record store with a verified migration path.
- **When not to use**: high-throughput multi-writer production databases with concurrent
  migrations (add a proper database adapter and external migration step), or unauthenticated
  public write access. The template is read-only by default on purpose.
- **Security and secrets**: keep real values in gitignored `.env` or a vault-shape file;
  commit only `.env.example`. Never log secret values; `Secret` masks them. Choose separate
  secrets for the write token and the token-verification HMAC key.
- **Read/write policy**: do not add a write tool without `_authorize` and an audit line.
  Keep `MCP_ALLOW_WRITE` off unless writes are required; pass `confirm_token` from the
  client explicitly.
- **Persistence**: keep ORM types inside `persistence/`; map to `Record` at the boundary.
  Prefer explicit Alembic revisions over `create_all`. Use a file path in
  `PERSISTENCE_DATABASE` when data must survive a restart; default `:memory:` is private
  per server instance. Run `check(engine)` in migrations/tests to catch schema drift.
- **Workflow order**: change the port/domain first, add adapter + migration, wire in
  `main/run.py`, write unit/component tests with fakes, then live/e2e with the real
  SQLite + Alembic path, then run every gate in the Tests section.

## Troubleshooting

- **`error: missing configuration: X`** (exit 3): set the required variable for the
  selected backend, for example `STORE_ROOT` with `STORE_BACKEND=file`, `OBJECT_ROOT` with
  `OBJECT_BACKEND=file`, `LLM_URL`/`LLM_TIMEOUT` with `LLM_BACKEND=http`.
- **`error: Invalid configuration value for PERSISTENCE_BACKEND`** (exit 2): use `sqlite` or
  `memory`.
- **`error: Persistence backend unavailable`** (exit 3): the SQLite directory or path is
  not writable/reachable, the database file is corrupt or a table is missing after manual
  edits. Fix the path or re-run `uv run alembic -c alembic.ini upgrade head`.
- **`persistence.schema_drift`** from `check(engine)`: the migrated schema differs from
  `persistence/entity.py`; add the missing revision or restore the database, then
  upgrade and check again.
- **`error 4: Server is read-only by default`**: set `MCP_ALLOW_WRITE=1`. Still denied?
  Send the exact `confirm_token` matching the secret named by `MCP_WRITE_TOKEN_SECRET`.
- **`error 3: ... not found`** for a record: save it first (`save_record`); check the exact
  name (names are trimmed, `/` and traversal keys are rejected with error 2).
- **`scripts/check_readme.py` reports stale export or diagram not embedded**: re-export with
  `drawio -x -f svg -e --normalize -o docs/diagrams/<name>.drawio.svg docs/diagrams/<name>.drawio`
  and embed `docs/diagrams/<name>.drawio.svg` in this README.
- **`scripts/check_arch.py` violation**: move ORM/SQLAlchemy/Alembic imports back into
  `persistence/` (or adapter modules) and keep `domain/` and `application/ports.py` on
  abstraction types only.
- **Mutation gate reports survivors**: inspect with `mutmut show <id>` in a temporary copy
  (the gate runs outside the repo); add a unit/component test that kills the mutant or an
  inline `# pragma: no mutate` next to an equivalent mutant with a reason.
- **MCP Inspector or stdio failure**: run `uv sync --locked` and use
  `uv run mcp-server-template` as the command; check stderr for one-line startup errors.

## Registry metadata

`server.json` follows the MCP Registry schema `2025-12-11`. `name` is a placeholder
(`io.github.mavasbel-templates/...`); the package is not published. Validate locally with
`mcp-publisher validate server.json`; publishing is owner-only.

## Front-skill wiring

See `docs-reference/front-skill.md` for `uipro init --ai opencode` and the documented
vendored fallback for offline use (`UC-UX-01`).

## License

MIT. See [LICENSE](LICENSE).
