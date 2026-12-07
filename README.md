# ESG_PROJECT

**ESG Sustainability Intelligence** is a local-first ESG reporting MVP for document ingestion, questionnaire drafting, source traceability, deterministic calculations, review checkpoints, and downloadable reports.

Repository: [MURUGAN08ADS/ESG_PROJECT](https://github.com/MURUGAN08ADS/ESG_PROJECT).

## What works today

- FastAPI backend and React/TypeScript dashboard.
- Twelve named, dynamically registered workflow agents with agent-specific Pydantic output contracts, structured execution summaries, and persisted statuses.
- LangGraph `StateGraph` orchestration with SQLite-backed checkpoints and resume; legacy state-machine snapshots are seeded into the graph when resumed.
- SQLite persistence for documents, evidence, questions, workflow checkpoints, answers, conflicts, calculations, LLM call telemetry, and reports.
- PDF text extraction and optional OCR with Tesseract; Excel formula/cached values, hidden sheets and merged ranges; Word, text, and CSV extraction.
- Conservative, line-pattern-based metric normalization with source evidence ID, unit, detected year, and a heuristic confidence score; ambiguous lines are retained as evidence but not promoted to metrics.
- Questionnaires from CSV/XLSX or pasted question lists.
- Hybrid ranking: BM25-style keyword retrieval, plus optional hosted embeddings and rank fusion.
- Hosted OpenAI-compatible chat-completions mapping (Groq by default); without a configured key, answers remain blank rather than being fabricated.
- Deterministic Scope 1, Scope 2, Scope 3-category, and emissions-intensity calculations using Pint unit compatibility/conversion. Factor calculations require a supplied source and version; the application does not invent official factors.
- Optional workflow calculations can be entered in the dashboard with a cited evidence record; the verification step replays each result and reports unsupported or mismatched calculations for review. Reports include calculation results and evidence references.
- Evidence-ID validation, numeric-source checks, potential-conflict flags, manual answer corrections, approval/rejection actions, and audit history.
- JSON, XLSX, and PDF questionnaire report downloads.
- Resumable workflow execution from the last completed agent checkpoint.
- Optional Brave web search for evidence-coverage gaps, plus explicit-URL scraping subject to robots.txt, public-IP checks, rate delay, and optional host allowlisting. Automatic search requires `BRAVE_SEARCH_API_KEY`.

## Deliberate MVP choices and limits

This repository starts from an empty workspace. It uses LangGraph `StateGraph` orchestration and the LangGraph SQLite checkpointer for resumable execution. Application records (documents, evidence, agent logs, answers, and reports) remain in a separate SQLite database so checkpoint writes do not contend with application transactions. The agent registry keeps each step separately discoverable and executable; graph nodes invoke the registered runners.

This is not yet a production enterprise deployment. It has no authentication or tenant isolation, background worker/SSE, or integration with framework-specific legal applicability rules. PostgreSQL remains a future production database choice; local persistence uses SQLite. Brave search is optional and requires a user-provided key; without it, users can supply URLs directly. JavaScript-rendered pages, OCR quality review, and framework applicability/materiality decisions remain future work. Configure an embedding endpoint to enable semantic vector ranking; otherwise retrieval is keyword-only. Company and reporting-period filters are strict metadata filters, so selected files must have matching metadata.

The application database defaults to `data/esg.sqlite3`; LangGraph checkpoints default to the separate `data/langgraph-checkpoints.sqlite3` file. `ESG_CHECKPOINT_DATABASE_PATH` can override the checkpoint location. Startup adds newly introduced columns to existing SQLite databases. The separate files avoid SQLite write contention between application transactions and LangGraph checkpoint writes.

Emission factors are never bundled as authoritative defaults. Supply and cite the factor appropriate to the reporting boundary, period, and methodology. The standalone calculation endpoint and optional workflow calculations use Pint to convert activity values to a factor's input unit and reject incompatible units; intensity calculations convert emissions and validate a positive denominator. Workflow calculations additionally require source evidence IDs that belong to the selected documents and numeric inputs found in that evidence.

## Architecture

```text
React dashboard
    │ REST / JSON
FastAPI
    ├── document extraction → source-addressable evidence
    ├── 12-agent registry → persisted SQLite checkpoints
    ├── keyword retrieval + optional hosted embeddings
    ├── hosted LLM mapping → answer + evidence IDs + confidence
    ├── evidence-backed deterministic calculation and replay verification
    └── JSON / XLSX / PDF report generation
```

See [docs/architecture.md](docs/architecture.md) for workflow, agent registry, persistence, and known constraints.

## Local setup (Windows)

Requirements: Python 3.11+, Node.js 20+, and Tesseract OCR if scanned PDFs must be indexed.

```powershell
Copy-Item .env.example .env
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
python -m uvicorn app.main:app --app-dir backend --reload --port 8000
```

In another terminal:

```powershell
Set-Location frontend
npm install
npm run dev
```

Open `http://localhost:5173`. The API health check and interactive API documentation are at `http://localhost:8000/api/health` and `http://localhost:8000/docs`.

To enable hosted answer mapping, set `LLM_API_KEY` in `.env` (Groq-compatible by default). For an OpenAI-compatible embedding endpoint set `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, and optionally `EMBEDDING_API_KEY`. Set the input/output price variables to the provider's current per-million-token prices to record an estimated cost; defaults are zero and are not a claim of free usage.

To enable automatic coverage-gap web search, set `BRAVE_SEARCH_API_KEY`. Search results are only treated as candidate URLs; the existing URL validation and robots.txt checks still govern page retrieval.

To OCR scanned PDFs, install the Tesseract system binary and ensure it is on `PATH`. The Docker backend image installs Tesseract.

## Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up --build
```

The dashboard and API bind to localhost only. Application data, LangGraph checkpoints, and uploaded documents are persisted under `data\`; do not commit that directory or share it publicly. For deployment, add authentication, authorization, encrypted storage, private networking, rate limits, and a production database before exposing the service.

## API overview

- `POST /api/documents/upload` (optional `company` and `reporting_period` form fields), `GET /api/documents`, `DELETE /api/documents/{id}`
- `POST /api/questionnaires`, `POST /api/questionnaires/upload`, `GET /api/questionnaires`
- `POST /api/workflows/start` (optional `calculation_inputs` with cited evidence; optional strict company/period filters), `GET /api/workflows`, `GET /api/workflows/{id}`, `POST /api/workflows/{id}/resume`
- `GET /api/agents`, `GET /api/agents/{id}`, `GET /api/agents/{id}/logs`
- `GET /api/evidence`, `GET /api/metrics`, `POST /api/calculations`, `GET /api/calculations`
- `GET /api/conflicts`, `POST /api/conflicts/{id}/resolve`, `POST /api/answers/{id}/review`, `GET /api/approvals`
- `GET /api/monitoring`, `GET /api/workflows/{id}/llm-calls`, `GET /api/reports`, `GET /api/reports/{id}/download?format=json|xlsx|pdf`

## Evaluation

The benchmark uses Microsoft's public [Environmental Sustainability Report Data Fact Sheet 2024](https://cdn-dynmedia-1.microsoft.com/is/content/microsoftcorp/microsoft/msc/documents/presentations/CSR/2024-Environmental-Sustainability-Report-Data-Fact.pdf) (FY2023 data). Download the PDF from that official URL; it is not redistributed in this repository. [datasets/ground-truth.csv](datasets/ground-truth.csv) records 30 checked metrics, each with expected value, unit, period, page/table/row/column reference, company, facility applicability, and reporting boundary. [datasets/questionnaire-ground-truth.csv](datasets/questionnaire-ground-truth.csv) records 12 questions, their correct answers, units, periods, and evidence references. Both sets use one report and one company-wide reporting boundary; they are a small, curated benchmark rather than a representative multi-company evaluation.

### Measured results

| Measure | Result | Method |
| --- | ---: | --- |
| Extraction accuracy | 30/30 (100%) | Ran the PDF through the extraction and metric-normalization pipeline; a match requires source reference, metric name, period, value, and unit. |
| Auto-fill accuracy (no-key workflow run) | 0/12 (0%) | Ran the app workflow without `LLM_API_KEY`; compared returned answers with the expected answers. |
| Evidence coverage (no-key workflow run) | 0/12 (0%) | Counted non-empty answers with a non-empty set of valid evidence IDs. |
| Validation pass rate (no-key workflow run) | 0/12 (0%) | Counted answers with draft/approved status and valid evidence IDs; no calculation items were submitted. |
| Auto-fill accuracy (configured-key rerun) | N/A | The app workflow failed with provider HTTP 429 before returning answer records, so answer accuracy could not be measured. |
| Evidence coverage (configured-key rerun) | N/A | No answer records were returned, so the evaluator had a zero-item denominator. |
| Validation pass rate (configured-key rerun) | N/A | No answer records or calculation items were returned for verification. |

The no-key workflow completed but returned 3 answers needing review and 9 unanswered; hosted evidence-to-answer mapping was unavailable, and the workflow did not fabricate answers. For the later rerun, `LLM_API_KEY` was detected and a single provider smoke test succeeded, but the full questionnaire workflow received HTTP 429 (Too Many Requests) and returned no answer records. The configured-key run therefore does not establish answer-mapping accuracy; retry after the provider's rate limit/quota permits the full run. The extraction result is from a single curated report and does not establish accuracy on other report formats. No second report was included, so cross-report generalization remains untested. Entity, facility, and boundary are recorded in the ground truth but are not part of the extraction-accuracy comparator.

To reproduce the extraction measurement, run from the `backend` directory after downloading the official PDF:

```powershell
python -m app.evaluation --source "C:\path\to\report.pdf" --ground-truth "..\datasets\ground-truth.csv"
```

The app's workflow can be run with the same PDF and the 12 questions in `datasets\questionnaire-ground-truth.csv`; set `LLM_API_KEY` to evaluate hosted answer mapping. The blank metric dataset format remains in [datasets/ground-truth.template.csv](datasets/ground-truth.template.csv).

Focused tests:

```powershell
python -m pytest backend\tests -q
```

Frontend tests:

```powershell
Set-Location frontend
npm test
```

Frontend production build:

```powershell
Set-Location frontend
npm run build
```

## Environment variables

See [.env.example](.env.example). Never commit provider keys or confidential source documents. Web scraping is opt-in via URLs in an objective and can be further restricted using `WEB_ALLOWED_HOSTS`.

## Demo and deployment

The app is locally runnable through Docker Compose. No public deployment, screenshots, or demo-video URL are claimed in this MVP.
