# LangGraph Support Agent Design

## Purpose

The HealthCore support agent makes the existing policy RAG flow observable as a compiled state graph. It is for patient-experience coordinators and grounded policy questions, not clinical patient data.

## State

`AgentState` contains only:

- `question`: the single user question for this run.
- `context`: payloads returned by RAG retrieval.
- `route`: `rag`, `ticket`, `inventory`, `both_ticket`, or `both_inventory`.
- `tool_result`: a typed incident or inventory result.
- `answer`: the final generated, tool, or no-context answer.
- `error`: a user-safe routing error.
- `trace`: ordered node observations.

Conversation history is intentionally absent because this milestone's routing needs only the current question and retrieved context. If future memory is required, it should be stored separately and bounded to avoid PHI and prompt bloat.

## Nodes and transitions

1. `receive` trims and validates the question.
2. `retrieve` calls `data.pipelines.rag.retrieve(question)` directly.
3. `generate` calls `data.pipelines.rag.generate_answer(question, context)` with retrieved chunks.
4. `route_intent` classifies ticket IDs, stock/product language, policy language, and both-needed questions.
5. `lookup_ticket` and `lookup_inventory` call typed read-only tools against the existing database service layer.
6. `tool_failure` produces an honest answer after timeout, service error, or missing record.
7. `synthesize_answer` combines tool and RAG context for both-needed questions.
8. `no_context` returns an honest refusal when no chunks survive the threshold.
9. `error` ends blank questions safely.

Routing is conditional: blank questions go to `error`; retrieval with context goes to `generate`; retrieval with no context goes to `no_context`.

## Compilation and checkpointing

The graph is constructed and compiled at startup with `langgraph.checkpoint.memory.MemorySaver`. Every run uses a UUID `thread_id`, allowing `MemorySaver` checkpoints to be associated with the run. The endpoint exposes a trace and checkpoint summary through `GET /agent/traces/{run_id}`.

## External tools

`agent_tools.py` defines Pydantic input/output contracts. Ticket lookup reads `ManagedIncident` by numeric ID and excludes title, description, corrective action, and audit actor fields. Inventory lookup reads `MedicalSupply`, `SupplyDelivery`, and `SupplyConsumption` and derives current stock. Both tools use a 3-second `ThreadPoolExecutor` timeout and catch timeout/service/not-found outcomes into typed fallback output. There are no create, update, delete, or direct stock mutation operations.

## Tracing

Each node appends `{node, produced}` to the trace state. The trace store retains the run ID, answer, error, and ordered trace in memory. This is a development trace store; production persistence would require an approved database and sensitive-data retention controls.

## Grounding

The graph never calls the monolithic `query()` function. `retrieve()` and `generate_answer()` remain separate RAG responsibilities, preserving the milestone migration requirement and existing RAG tests.

## Error behavior

Node failures are logged only as broad failure categories and transformed into a generic HTTP 503. Generated and retrieved content is not returned as a raw database result.
