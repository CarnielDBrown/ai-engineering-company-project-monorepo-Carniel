
## Part 2: response generation and evaluation

`response_generation.py` consumes the persisted Part 1 `handoff_payload` (ticket ID, summary, metadata, and the three department `key_aspects`/`open_questions` records). It does not open or re-parse the PDF. Each department has a distinct generator prompt; Revenue, Clinical Operations, and Compliance sections run independently in parallel. Each draft is evaluated with `textstat` readability, a relevance evaluator over its department handoff, and deterministic checks anchored to `healthcore-BRIEFING.en.md` (PHI prohibition, US BAA, UK DPA + UK GDPR, and country-specific Revenue currency). Numeric claims must be supported by Part 1 metadata/workstream handoff.

Failed sections receive specific feedback and are regenerated at most twice. The last safe draft and structured `EvaluationResult` are retained on exhaustion with `needs_human_review=true`; a failed section never discards the ticket. Unsafe model output is replaced with a non-sensitive withheld-draft marker before persistence. Ticket status moves through `drafting` and `under_evaluation`, ending at `needs_human_review` if any section fails; otherwise it remains at `under_evaluation` for Part 3. The stored Part 1 handoff is extended with a `response_generation` object.

The readability threshold (Flesch Reading Ease >= 30) and two-attempt loop are implementation defaults, not HealthCore-approved policy. Generated rates, payment terms, capacity, legal sufficiency, and Compliance approval are never invented or asserted.

# RFP Intake Pipeline

The dedicated `graph.py` implements Milestone 9 Part 1 as a LangGraph workflow. It is not part of the HealthCore policy-support graph. FastAPI creates and queries tickets; the existing Celery worker receives only `ticket_id` and runs the graph asynchronously.

## Flow

1. Convert the uploaded PDF to transient Markdown with MarkItDown.
2. Screen the Markdown for patient identifiers or patient-linked clinical details before any model call. A match stops the graph and returns only `phi_detected`, with Compliance review required.
3. Classify formal and informal institutional requests for HealthCore services. Reject unsolicited vendor product pitches as `not_rfp`.
4. Extract only source-supported RFP metadata and compute word count, estimated tokens, and textstat readability measures.
5. Have the orchestrator route line-numbered facts into exactly three workstreams: `revenue` (Tom Callahan), `clinical` (Dr. Marcus Reid), and mandatory `compliance` (Claire Whitfield).
6. Run the three worker calls in parallel. Each worker receives shared metadata and only its selected source lines, not the full Markdown document.
7. Synthesize a Sales-facing summary and persist department key aspects, open questions, and a handoff containing `ticket_id`, metadata, and the department results.

Model output is schema-validated, screened for patient information, and checked so numeric claims are present in its source. Raw model responses and converted Markdown are not persisted or logged. A valid ticket reaches `intake_complete`; non-RFP, PHI, and processing failures use `discarded` with safe reason codes. PHI-blocked records retain no metadata or handoff content.

## Persistence and API

PostgreSQL tables are `rfp_tickets`, `rfp_metadata`, and `rfp_department_sections`, introduced by Alembic revision `0008_rfp_intake`. The raw PDF is saved under `data/raw/rfp-intake/<ticket UUID>.pdf` with local file mode `0600`; the new intake directory is mode `0700`. The client filename is neither stored nor returned. Ticket reads are scoped to the authenticated uploader.

- `POST /rfp-intake/tickets` accepts a PDF, creates an `analyzing` ticket, and returns `202` without waiting for processing.
- `GET /rfp-intake/tickets` lists the authenticated user's tickets.
- `GET /rfp-intake/tickets/{ticket_id}` returns safe metadata and the department handoff, never the source path or source text.
- The Celery queue message contains only the ticket UUID. Late acknowledgments allow queued work to be redelivered; processing is idempotent after a terminal ticket state.

The backoffice screen is `/rfp-intake`; it polls while a ticket remains `analyzing` and displays only persisted, PHI-screened output.

## Configuration and limits

The graph reuses `RAG_GENERATION_API_KEY`, `RAG_GENERATION_MODEL`, and optional `RAG_GENERATION_BASE_URL`. PDF conversion and readability do not require a live model; tests inject deterministic agent calls.

The HealthCore briefing does not specify a maximum file size, source retention duration, production file-storage service, data-residency controls, or who may act on a Compliance review. `RFP_MAX_UPLOAD_BYTES` therefore has a configurable local default of 25 MiB; this default is an implementation safeguard, not a HealthCore policy. Source PDFs remain in the intake directory for the ticket lifetime; no automatic deletion schedule is implemented. Production access controls, encryption, jurisdiction placement, retention, and Compliance-review assignment require explicit approval. The deterministic PHI screen is defense in depth and cannot guarantee detection of every possible identifier.

Do not apply `0008_rfp_intake` to a shared or production database without approval and schema reconciliation.

## Tests

Run the deterministic pipeline, persistence, and endpoint checks:

```bash
uv run --project services/api --extra test python -m pytest tests/pipelines/test_rfp_intake.py tests/pipelines/test_rfp_intake_service.py services/api/tests/test_rfp_intake_endpoint.py -q
```

The HealthCore curriculum sample PDFs are local test inputs and are not committed. They were converted and exercised with deterministic agent stubs; no live model call was made.
