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
                         |-> ticket -> lookup_ticket -> synthesize/fallback -> END
                         |-> inventory -> lookup_inventory -> synthesize/fallback -> END
                         |-> both_ticket/both_inventory -> retrieve -> tool -> synthesize/fallback -> END
                         -> error -> END
```

The compiled graph is created at module load and uses `MemorySaver` checkpointing keyed by `run_id`.

## API

- `POST /agent/query` invokes the graph and returns `{run_id, answer, trace}`.
- `GET /agent/traces/{run_id}` returns the stored trace and checkpoint summary.
- Neither endpoint exposes raw stack traces. Graph failures return a generic 503 message.

Both routes require the existing bearer-token authentication dependency.

## External tools

- `lookup_ticket(ticket_id)` reads the real managed-incidents repository and returns only operational fields: ID, status, category, source, branch, critical flag, and timestamps. Incident title, description, corrective action, and audit actor/user fields are excluded.
- `lookup_inventory(product_id, product_query)` reads real inventory and stock tables and returns product identity, category, country, and derived stock only.
- Both tools are read-only and run with a 3-second numeric timeout. Missing records, service errors, and timeouts return typed fallback results and route to `tool_failure`, never fabricated status or stock.

The incident and inventory tools use the existing in-process service/repository layer rather than a parallel fake dataset. Authentication is handled at the `/agent/query` and incident/inventory service boundaries; the tool functions themselves perform no writes.

## Safety

The agent uses only policy and procedure documents already approved for the RAG knowledge base. It must not receive or log patient-identifying details or PHI. Existing RAG prompt constraints remain authoritative.

## Validation

```bash
uv run --project services/api python -m pytest tests/pipelines/test_agent.py tests/pipelines/test_agent_tools.py services/api/tests/test_agent_endpoint.py
uv run --project services/api python -m pytest tests/pipelines/test_rag.py
```
