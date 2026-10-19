# Meridian Ops MCP: capabilities contract

Scopes: `ops:read` < `ops:write` < `ops:admin` (each implies the lower ones).

## Tools
| Tool | Scope | Description |
|---|---|---|
| get_service_health(service?) | read | Status, version, open incidents, 5-sample metric averages |
| query_incidents(service?, status?, severity?, limit=20) | read | Filtered incident list |
| run_diagnostic(service, use_ai=true) | read | Threshold checks + deployments + incidents + runbook plan; optional OpenAI summary |
| create_incident(service, title, severity, description, idempotency_key?) | write | Idempotent creation; recomputes service status |
| update_incident_status(incident_id, status, note?) | write | Enforces lifecycle; writes audit event |
| reload_runbooks() | admin | Upserts `*.md` from MERIDIAN_RUNBOOKS_DIR into DB |

## Resources
system://health, system://services, system://about, db://schema, db://incidents/open
Templates: system://metrics/{service}, db://incidents/{id}, db://runbooks/{slug}, db://deployments/{service}

## Prompts
triage_incident(incident_id), write_postmortem(incident_id), shift_handoff()
All DB-derived free text is wrapped by `quote_untrusted`.

## Lifecycle
open -> investigating|mitigated|resolved; investigating -> mitigated|resolved|open;
mitigated -> resolved|investigating; resolved -> open (reopen)

## Transports
stdio (stdout carries only JSON-RPC) | remote: Streamable HTTP `/mcp`, legacy SSE `/sse` + `/messages/`, `/healthz`
