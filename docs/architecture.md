# Architecture and workflow

## Workflow state machine

`POST /api/workflows/start` creates a durable run record and invokes the compiled LangGraph `StateGraph`. Each registered agent is a named graph node connected in pipeline order. Agents validate a shared typed workflow input and their own Pydantic output model; compact structured output summaries are persisted with each agent run. LangGraph's `AsyncSqliteSaver` persists node checkpoints in `langgraph-checkpoints.sqlite3`, using the workflow ID as its `thread_id`. Recoverable provider/network failures receive up to three attempts with bounded backoff. A failed node is recorded in the application database with its error and duration; `POST /api/workflows/{id}/resume` invokes the same graph with the same `thread_id`, allowing LangGraph to continue from its last checkpoint. Existing state-machine runs without a LangGraph checkpoint are migrated by seeding the graph with their saved state and the last completed node.

The workflow is synchronous in this MVP. The API request remains open while the run executes; persisted statuses and agent logs can be read after each run. Application records and LangGraph checkpoints are deliberately stored in separate SQLite files to avoid competing write transactions. A worker queue and streaming updates are needed for long-running production workflows.

## Registered agents

1. Orchestrator — invokes and checkpoints registered runners.
2. Planner — prepares an execution outline.
3. Research — summarizes available question/evidence coverage.
4. Web Search — searches Brave for questions without keyword evidence when `BRAVE_SEARCH_API_KEY` is configured, and includes explicit URLs in the objective.
5. Web Scraping — retrieves candidate public pages with robots and network checks.
6. Document Extraction — reads supported formats into source references.
7. ESG Mapping — uses the configured hosted chat model; only supplied evidence IDs can be cited. Answer rows include period and a unit when it can be identified unambiguously from extracted metrics.
8. RAG — applies local keyword ranking and optional hosted embedding rank fusion, filtered by selected company and reporting period.
9. Calculation — optionally accepts workflow calculation inputs with selected evidence IDs. Scope 1/2/3 calculations require a user-supplied factor, source, and version; intensity calculations use a positive, evidence-backed denominator. Python and Pint perform the arithmetic and unit conversion.
10. Compliance — reports disclosure found/not found without treating absence as a legal conclusion.
11. Verification — replays each calculation from its recorded inputs and checks cited evidence, units, and reporting period. Mismatches are marked for review; they are not silently resolved.
12. Report Generation — stores report content and generates JSON, XLSX, or PDF output, including calculation results and evidence references.

The registry is defined in `backend/app/agents.py`. `backend/app/workflow.py` resolves the ordered pipeline through registry IDs, builds the LangGraph graph, and wraps each node with durable application-level execution logging.

## Persistence

SQLite tables are initialized by `backend/app/database.py`: documents, evidence, metric_records, questionnaires, questions, workflows, agent_runs, answers, calculations, llm_calls, conflicts, reports, and approval_history. Startup adds new columns to older databases. Document records can carry company and reporting-period metadata; workflows enforce exact matching when those filters are selected. A document's uploaded bytes remain local under `data/uploads/`; evidence records retain source references and content hashes. Metric normalization is intentionally conservative and line-pattern-based; uncertain prose stays as evidence instead of being assigned a guessed metric. Repeated identical evidence chunks are deduplicated for retrieval, while originals remain in the audit store.

The LLM call log records provider, model name, available input/output token counts, latency, and optional estimated cost. Cost estimates are only meaningful when the operator sets current provider pricing. Calculation rows preserve the calculation type, inputs, formula, result, factor citation/version, actual/estimated basis, boundary, and verification status. Workflow calculation rows use deterministic IDs derived from the workflow and input position, so a retried calculation node does not duplicate records. Pint checks unit compatibility and conversion; no authoritative emission factors are bundled.

## Evidence and safety boundaries

An answer with no valid evidence citation is blank. Numeric answer values absent from cited text are sent for review. A possible conflict is raised when extracted records share a metric, reporting period, and facility but disagree in value, unit, boundary, or actual/estimated basis; it is not automatically resolved. A human can edit, approve, reject, or mark conflicts reviewed; approvals require existing evidence and numeric support.

Excel files are read as data and formulas without executing macros. OCR uses the separately installed Tesseract binary. Brave search is opt-in. The web fetcher accepts only HTTP(S) URLs, rejects non-public DNS results and credentials in URLs, does not follow redirects, checks robots.txt, and can be constrained by `WEB_ALLOWED_HOSTS`. Scraping does not execute page JavaScript.

## Current database and product limits

SQLite is appropriate for local demonstration, not concurrent multi-tenant production. There is no user authentication, organization-level access control, background worker, streaming updates, or framework-specific legal assessment. The repository includes a 30-row manually checked extraction dataset for one report; this is a narrow regression measurement, not a general accuracy claim, and auto-fill/evidence coverage have not been measured. Do not deploy confidential documents or expose the service until production safeguards are implemented.
