# HealthCore Support Agent

This agent wraps the existing HealthCore RAG pipeline in an explicit LangGraph state machine.

## Responsibility

- Receive and validate a policy question.
- Call the existing `data.pipelines.rag.retrieve()` function without duplicating retrieval logic.
- Call `data.pipelines.rag.generate_answer()` only when context is retrieved.
- Return a no-context answer without forcing generation when retrieval finds no grounded chunks.
- Produce a run ID, ordered trace, and in-process checkpoint record.

## Graph

The graph uses a minimal `AgentState` containing `question`, `route`, `context`, `tool_result`, `answer`, `error`, and `trace` only. It does not store full conversation history.

```text
START -> receive -> route_intent
                         |-> rag -> retrieve -> generate -> END
                         |-> ticket -> lookup_ticket (authenticated MCP) -> synthesize/fallback -> END
                         |-> inventory -> lookup_inventory (authenticated MCP) -> synthesize/fallback -> END
                         |-> both_ticket/both_inventory -> retrieve -> MCP tool -> synthesize/fallback -> END
                         |-> incident status -> incident_lookup (authenticated MCP) -> END
                         -> error -> END
```

The compiled graph is created at module load and uses `MemorySaver` checkpointing keyed by `run_id`.

## API

- `POST /agent/query` invokes the graph and returns `{run_id, answer, trace}`.
- `GET /agent/traces/{run_id}` returns the stored trace and checkpoint summary.
- Neither endpoint exposes raw stack traces. Graph failures return a generic 503 message.

Both routes require the existing bearer-token authentication dependency.

## External tools

- `incident_lookup(incident_id)` uses the authenticated HealthCore MCP server and returns only operational fields; incident description, corrective action, and actor identifiers are excluded.
- `inventory_lookup(product_id, product_query)` uses the same authenticated MCP server and returns product identity, category, country, and derived stock only. Inventory writes are explicitly rejected by the server.
- MCP failures and missing records return generic safe fallback answers and never fabricated status or stock.

Set `HEALTHCORE_MCP_URL` (default `http://127.0.0.1:8001/mcp`) and a least-privilege `MCP_ACCESS_TOKEN` for the agent service. MCP authorization scopes are enforced by the server; the agent's HealthCore API bearer token is not forwarded.

## Safety

The agent uses only policy and procedure documents already approved for the RAG knowledge base. It must not receive or log patient-identifying details or PHI. Existing RAG prompt constraints remain authoritative.

## Validation

```bash
uv run --project services/api python -m pytest tests/pipelines/test_agent.py tests/pipelines/test_agent_tools.py services/api/tests/test_agent_endpoint.py
uv run --project services/api python -m pytest tests/pipelines/test_rag.py
```
