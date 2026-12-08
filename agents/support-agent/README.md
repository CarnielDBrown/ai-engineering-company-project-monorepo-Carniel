# HealthCore Support Agent

This agent wraps the existing HealthCore RAG pipeline and read-only operational lookups in an explicit LangGraph state machine.

## Responsibility

- Receive and validate a policy question.
- Call the existing `data.pipelines.rag.retrieve()` function without duplicating retrieval logic.
- Call `data.pipelines.rag.generate_answer()` only when context is retrieved.
- Return a no-context answer without forcing generation when retrieval finds no grounded chunks.
- Produce a run ID, ordered trace, and in-process checkpoint record.
- Look up ticket and inventory data through typed, read-only repository tools.

## Graph

The graph uses a minimal `AgentState` containing question, route, retrieved context, operational tool result, answer, error, and trace. It does not store full conversation history. Explicit incident-ID status requests use the existing read-only `manage_incident_ticket` MCP operation; ticket-ID requests use the typed local ticket lookup; inventory requests use the typed inventory lookup; policy requests use RAG. Questions needing both policy and operational facts retrieve policy context before looking up the operational record.

```text
START -> receive -> route_intent
                         |-> RAG -> retrieve -> generate/no_context -> END
                         |-> ticket -> lookup_ticket -> synthesize/fallback -> END
                         |-> inventory -> lookup_inventory -> synthesize/fallback -> END
                         |-> both -> retrieve -> tool lookup -> synthesize/fallback -> END
                         |-> explicit incident status -> MCP -> END
                         -> error -> END
```

The compiled graph is created at module load and uses `MemorySaver` checkpointing keyed by `run_id`.

## API

- `POST /agent/query` invokes the graph and returns `{run_id, answer, trace}`.
- `GET /agent/traces/{run_id}` returns the stored trace and checkpoint summary.
- Neither endpoint exposes raw stack traces. Graph failures return a generic 503 message.

Both routes require the existing bearer-token authentication dependency.

The MCP incident branch uses `MCP_AGENT_URL` (the server's `/mcp` endpoint) and a separate, least-privilege OIDC access token from `MCP_AGENT_ACCESS_TOKEN`. Configure the token with `incidents:read` only; the user's HealthCore API bearer token is not forwarded to MCP. Without either setting, the branch returns a safe unavailable response. No direct Incidents Manager HTTP path is present in the agent.

`lookup_ticket(ticket_id)` returns only operational fields (ID, status, category, source, branch, critical flag, and timestamps), excluding title, description, corrective action, and audit actor details. `lookup_inventory(product_id, product_query)` returns product identity/category/country and derived stock. Both tools are read-only; missing records, errors, and timeouts return typed fallback results. Tool calls have a three-second timeout.

## Safety

The agent uses only policy and procedure documents already approved for the RAG knowledge base. It must not receive or log patient-identifying details or PHI. Existing RAG prompt constraints remain authoritative.

## Validation

```bash
uv run --project services/api --extra test python -m pytest tests/pipelines/test_agent.py tests/pipelines/test_agent_tools.py services/api/tests/test_agent_endpoint.py
uv run --project services/api python -m pytest tests/pipelines/test_rag.py
```
