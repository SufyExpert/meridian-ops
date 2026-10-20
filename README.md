# Meridian Ops MCP

An **MCP (Model Context Protocol) server for operations teams**. It lets an AI assistant check service health,
triage incidents, run diagnostics and read runbooks across five seeded demo services
(`gateway`, `billing`, `search`, `auth`, `ingest`), with scoped authorization and an audit trail.

![python](https://img.shields.io/badge/python-3.10%2B-blue) ![license](https://img.shields.io/badge/license-MIT-green)

## Features

- **6 tools:** service health, incident queries, AI-assisted diagnostics, idempotent incident creation, lifecycle updates, runbook reload
- **9 resources** (5 static + 4 templates) and **3 prompts** (`triage_incident`, `write_postmortem`, `shift_handoff`)
- **Two transports:** stdio for local clients, Streamable HTTP + legacy SSE for remote use
- **Scoped auth:** `ops:read` < `ops:write` < `ops:admin`, bearer tokens for remote mode
- **Hardened by default:** host/origin checks, rate limiting, secret-redacting logs, untrusted-text fencing in prompts
- **Optional OpenAI summaries** for diagnostics; works fully without a key

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
cp .env.example .env                                # add OPENAI_API_KEY (optional) and tokens for remote mode
python scripts/seed.py --reset
python -m meridian.cli --transport stdio            # or: --transport remote
```

Run the tests with `python -m pytest -v`.

### Connect a client

Copy a snippet from [`examples/`](examples) into your client's MCP config
(Cursor: `.cursor/mcp.json`, Claude Desktop: `claude_desktop_config.json`) and replace the placeholders.

### Docker

```bash
docker compose -f deploy/docker-compose.yml up --build
curl http://127.0.0.1:8000/healthz
```

## Project layout

```
meridian-ops/
├── src/meridian/
│   ├── cli.py              # entry point
│   ├── core/               # config, db, metrics, llm, logging, errors
│   ├── domain/             # incidents, diagnostics, runbooks, authz, subscriptions
│   ├── mcp/                # tools, resources, prompts, server wiring
│   └── transport/          # stdio + HTTP/SSE with auth middleware
├── tests/
├── scripts/seed.py         # creates the demo database and runbooks
├── deploy/                 # Dockerfile, docker-compose.yml
├── docs/                   # architecture.md, capabilities.md
├── examples/               # MCP client config templates
└── .github/workflows/      # CI
```

## Documentation

- [Architecture](docs/architecture.md): layers, design decisions, schema, incident lifecycle
- [Capabilities contract](docs/capabilities.md): every tool, resource and prompt with required scopes

## Configuration

All settings come from environment variables (see [`.env.example`](.env.example)). Remote mode refuses to start
unless at least one of `MERIDIAN_READ_TOKEN`, `MERIDIAN_WRITE_TOKEN`, `MERIDIAN_ADMIN_TOKEN` is set. Use long random
strings, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

## License

[MIT](LICENSE)
