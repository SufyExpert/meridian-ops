# Architecture

```
            MCP client (Claude Desktop, Cursor, VS Code, ...)
                    │  stdio            │  Streamable HTTP / SSE
                    ▼                   ▼
            transport/stdio.py   transport/http.py
            (stdout guard)       (host/origin, rate limit, bearer auth)
                    └─────────┬─────────┘
                              ▼
                     mcp/server.py  (FastMCP, scope provider, subscriptions)
                 ┌────────────┼────────────┐
              tools.py    resources.py   prompts.py
                 └────────────┼────────────┘
                              ▼
        domain/  incidents · diagnostics · runbooks · authz · subscriptions
                              ▼
        core/    db (SQLite, WAL) · metrics (simulated) · llm (OpenAI) · config · logger
```

## Layers

| Layer | Responsibility |
|---|---|
| `transport/` | Wire protocol and perimeter security. Nothing else talks to the network. |
| `mcp/` | Thin adapters that expose domain functions as MCP tools, resources and prompts. |
| `domain/` | Business rules: incident lifecycle, diagnostics thresholds, runbook planning, scope checks. |
| `core/` | Infrastructure: config, async SQLite wrapper, metrics simulator, OpenAI client, redacting logger. |

## Key decisions

- **Entry point:** run only as `python -m meridian.cli --transport stdio|remote`. Never execute files inside `meridian/mcp/` or `meridian/transport/` directly (they would shadow the MCP SDK and the standard library).
- **Authorization:** scopes `ops:read < ops:write < ops:admin`. Remote mode maps three bearer tokens to scopes and fails closed when none are configured. Stdio scopes come from `MERIDIAN_STDIO_SCOPES`.
- **Stdout purity (stdio):** `install_guard()` duplicates the real stdout, then redirects fd 1 and `sys.stdout` to stderr, so stray prints can never corrupt the JSON-RPC stream. Covered by `tests/test_stdout_purity.py`.
- **Logging:** stderr only, with redaction of `sk-` keys, bearer tokens and configured secrets.
- **Database:** one SQLite connection on a dedicated thread, WAL mode, `BEGIN IMMEDIATE` transactions.
- **Service status** is derived from unresolved incidents: P1 → `critical`, P2 → `degraded`, otherwise `healthy`.
- **Runbooks** are dry-run only: steps are parsed and listed, never executed.
- **Prompt-injection hygiene:** every piece of database-derived free text in prompts goes through `quote_untrusted()`.
- **OpenAI** is used only in `core/llm.py` for `run_diagnostic(use_ai=true)` and degrades gracefully with no key.
- **Metrics** are simulated in per-service ring buffers (120 samples); `ingest` runs hot and `billing` runs error-prone by design so diagnostics have something to find.

## Data model

```
services(name PK, display_name, status, version, last_updated)
incidents(id PK, idempotency_key UNIQUE, service FK, title, severity P1-P4, status, description, created_at, updated_at)
incident_events(id PK, incident_id FK, action, payload JSON, timestamp)
runbooks(slug PK, title, service FK, content, updated_at)
deployments(id PK, service FK, version, environment, status, deployed_by, deployed_at)
```

## Incident lifecycle

```
open ──► investigating ──► mitigated ──► resolved
  │            │               │            │
  └────────────┴───────────────┴──► resolved ──► open (reopen)
```
Allowed transitions: `open → investigating|mitigated|resolved`, `investigating → mitigated|resolved|open`,
`mitigated → resolved|investigating`, `resolved → open`.
