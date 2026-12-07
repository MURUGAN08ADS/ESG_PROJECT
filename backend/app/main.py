import csv
import io
import json
import os
import re
import textwrap
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from openpyxl import Workbook, load_workbook
from pydantic import BaseModel, Field
import pymupdf
from dotenv import load_dotenv

from . import database
from .calculations import calculate_emissions, calculate_intensity
from .extraction import SUPPORTED_EXTENSIONS, evidence_hash, extract, extract_metrics
from .workflow import execute


@asynccontextmanager
async def lifespan(_app):
    database.initialize()
    yield


load_dotenv()

app = FastAPI(title="ESG Sustainability Intelligence", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(","),
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)


def now():
    return datetime.now(timezone.utc).isoformat()


def _contains_numeric_value(contents, value):
    expected = Decimal(str(value)).normalize()
    return any(
        Decimal(token.replace(",", "")).normalize() == expected
        for content in contents
        for token in re.findall(r"(?<!\w)\d[\d,]*(?:\.\d+)?", content)
    )


def _validate_workflow_calculations(connection, payload):
    if not payload.calculation_inputs:
        return
    if not payload.document_ids:
        raise HTTPException(422, "Workflow calculations require selected source documents.")

    evidence_ids = {
        evidence_id
        for calculation in payload.calculation_inputs
        for evidence_id in calculation.evidence_ids
    }
    if not evidence_ids:
        raise HTTPException(422, "Workflow calculations require source evidence IDs.")
    placeholders = ",".join("?" for _ in evidence_ids)
    rows = connection.execute(
        f"""SELECT e.id, e.content
            FROM evidence e
            WHERE e.id IN ({placeholders})
              AND e.document_id IN ({",".join("?" for _ in payload.document_ids)})""",
        [*evidence_ids, *payload.document_ids],
    ).fetchall()
    contents_by_id = {row["id"]: row["content"] for row in rows}
    if set(contents_by_id) != evidence_ids:
        raise HTTPException(
            422,
            "Calculation evidence must belong to documents selected for this workflow.",
        )

    selected_period = (payload.reporting_period or "").strip()
    for calculation in payload.calculation_inputs:
        if not calculation.evidence_ids:
            raise HTTPException(422, f"{calculation.metric} requires cited activity evidence.")
        if (
            selected_period
            and calculation.reporting_period
            and calculation.reporting_period.strip().casefold() != selected_period.casefold()
        ):
            raise HTTPException(
                422,
                f"{calculation.metric} reporting period does not match the workflow period.",
            )
        if calculation.calculation_type == "scope_3" and not calculation.scope_3_category:
            raise HTTPException(422, "Scope 3 calculations require a category.")
        if calculation.calculation_type == "intensity":
            if calculation.denominator_value is None or not calculation.denominator_unit:
                raise HTTPException(
                    422,
                    "Intensity calculations require a positive denominator and its unit.",
                )
        elif (
            calculation.emission_factor is None
            or not calculation.factor_source
            or not calculation.factor_version
        ):
            raise HTTPException(
                422,
                "Emission calculations require a sourced, versioned emission factor.",
            )

        cited_contents = [contents_by_id[item] for item in calculation.evidence_ids]
        required_values = [calculation.input_value]
        if calculation.calculation_type == "intensity":
            required_values.append(calculation.denominator_value)
        if any(not _contains_numeric_value(cited_contents, value) for value in required_values):
            raise HTTPException(
                422,
                f"Calculation inputs for {calculation.metric} are not supported by its cited evidence.",
            )


class QuestionnaireCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    questions: list[str] = Field(min_length=1, max_length=1000)


class CalculationInput(BaseModel):
    metric: str = Field(min_length=1, max_length=200)
    input_value: float = Field(ge=0, allow_inf_nan=False)
    input_unit: str = Field(min_length=1, max_length=50)
    emission_factor: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    factor_input_unit: str | None = Field(default=None, max_length=50)
    output_unit: str = Field(default="tCO2e", min_length=1, max_length=50)
    factor_source: str | None = Field(default=None, max_length=1000)
    factor_version: str | None = Field(default=None, max_length=100)
    calculation_type: Literal["scope_1", "scope_2", "scope_3", "intensity"] = "scope_1"
    scope_3_category: str | None = Field(default=None, max_length=100)
    actual_estimated: Literal["actual", "estimated"] = "actual"
    boundary: str | None = Field(default=None, max_length=300)
    reporting_period: str | None = Field(default=None, max_length=40)
    denominator_value: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    denominator_unit: str | None = Field(default=None, max_length=50)
    evidence_ids: list[str] = Field(default_factory=list)


class WorkflowStart(BaseModel):
    objective: str = Field(min_length=1, max_length=4000)
    questionnaire_id: str
    document_ids: list[str] = Field(default_factory=list)
    company: str | None = Field(default=None, max_length=200)
    reporting_period: str | None = Field(default=None, max_length=40)
    calculation_inputs: list[CalculationInput] = Field(default_factory=list, max_length=50)


class AnswerReview(BaseModel):
    action: Literal["save", "approve", "reject"]
    answer: str = Field(max_length=10000)
    actor: str = Field(default="local_user", min_length=1, max_length=100)
    comments: str = Field(default="", max_length=2000)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/documents/upload", status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    company: str | None = Form(default=None, max_length=200),
    reporting_period: str | None = Form(default=None, max_length=40),
):
    filename = Path(file.filename or "upload").name
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(415, f"Unsupported file type. Accepted: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    document_id = str(uuid.uuid4())
    target = database.UPLOAD_DIR / f"{document_id}{extension}"
    content = await file.read(20 * 1024 * 1024 + 1)
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "File exceeds the 20 MB limit")
    target.write_bytes(content)
    try:
        chunks = extract(target)
    except Exception as error:
        target.unlink(missing_ok=True)
        raise HTTPException(422, f"Document extraction failed: {error}") from error

    created_at = now()
    with database.db() as connection:
        connection.execute(
            """INSERT INTO documents(
                   id, filename, content_type, stored_path, status, company, reporting_period, created_at
               ) VALUES (?, ?, ?, ?, 'processed', ?, ?, ?)""",
            (
                document_id,
                filename,
                file.content_type or "application/octet-stream",
                str(target),
                company.strip() if company and company.strip() else None,
                reporting_period.strip() if reporting_period and reporting_period.strip() else None,
                created_at,
            ),
        )
        for source_ref, text in chunks:
            cleaned = text.strip()
            if not cleaned:
                continue
            connection.execute(
                """INSERT OR IGNORE INTO evidence(id, document_id, source_ref, content, content_hash, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (str(uuid.uuid4()), document_id, source_ref, cleaned[:20000], evidence_hash(cleaned), created_at),
            )
            evidence_row = connection.execute(
                """SELECT id FROM evidence
                   WHERE document_id=? AND source_ref=? AND content_hash=?""",
                (document_id, source_ref, evidence_hash(cleaned)),
            ).fetchone()
            for metric in extract_metrics(cleaned):
                connection.execute(
                    """INSERT INTO metric_records(
                           id, evidence_id, metric, value, unit, reporting_period, facility,
                           boundary, actual_estimated, confidence, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        str(uuid.uuid4()),
                        evidence_row["id"],
                        metric["metric"],
                        metric["value"],
                        metric["unit"],
                        metric["reporting_period"],
                        metric["facility"],
                        metric["boundary"],
                        metric["actual_estimated"],
                        metric["confidence"],
                        created_at,
                    ),
                )
    with database.db() as connection:
        evidence_count = connection.execute(
            "SELECT COUNT(*) AS count FROM evidence WHERE document_id=?", (document_id,)
        ).fetchone()["count"]
    return {
        "id": document_id,
        "filename": filename,
        "status": "processed",
        "company": company.strip() if company and company.strip() else None,
        "reporting_period": reporting_period.strip() if reporting_period and reporting_period.strip() else None,
        "evidence_count": evidence_count,
        "created_at": created_at,
        "limitations": [],
    }


@app.get("/api/documents")
def list_documents():
    with database.db() as connection:
        rows = connection.execute(
            """SELECT d.id, d.filename, d.content_type, d.status, d.error, d.company,
                      d.reporting_period, d.created_at,
                      COUNT(e.id) AS evidence_count
               FROM documents d LEFT JOIN evidence e ON e.document_id=d.id
               GROUP BY d.id ORDER BY d.created_at DESC"""
        ).fetchall()
    return [dict(row) for row in rows]


@app.delete("/api/documents/{document_id}", status_code=204)
def delete_document(document_id: str):
    with database.db() as connection:
        row = connection.execute("SELECT stored_path FROM documents WHERE id=?", (document_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Document not found")
        evidence_ids = [
            item["id"]
            for item in connection.execute("SELECT id FROM evidence WHERE document_id=?", (document_id,)).fetchall()
        ]
        if evidence_ids:
            answer_rows = connection.execute("SELECT evidence_ids FROM answers").fetchall()
            report_rows = connection.execute("SELECT content_json FROM reports").fetchall()
            workflow_rows = connection.execute("SELECT state_json FROM workflows").fetchall()
            cited = set()
            for answer in answer_rows:
                cited.update(json.loads(answer["evidence_ids"]))
            for report in report_rows:
                report_content = json.loads(report["content_json"])
                for answer in report_content.get("answers", []):
                    cited.update(answer.get("evidence_ids", []))
            selected = {
                selected_id
                for workflow in workflow_rows
                for selected_id in json.loads(workflow["state_json"]).get("document_ids", [])
            }
            if cited.intersection(evidence_ids) or document_id in selected:
                raise HTTPException(409, "Document is referenced by a persisted workflow and cannot be deleted.")
            placeholders = ",".join("?" for _ in evidence_ids)
            connection.execute(
                f"DELETE FROM metric_records WHERE evidence_id IN ({placeholders})",
                evidence_ids,
            )
        connection.execute("DELETE FROM evidence WHERE document_id=?", (document_id,))
        connection.execute("DELETE FROM documents WHERE id=?", (document_id,))
    stored_path = Path(row["stored_path"]) if row["stored_path"] else None
    if stored_path and stored_path.is_file():
        stored_path.unlink(missing_ok=True)
    return Response(status_code=204)


@app.post("/api/questionnaires", status_code=201)
def create_questionnaire(payload: QuestionnaireCreate):
    cleaned_questions = [question.strip() for question in payload.questions if question.strip()]
    if not payload.name.strip() or not cleaned_questions:
        raise HTTPException(422, "Provide a questionnaire name and at least one non-empty question.")
    questionnaire_id = str(uuid.uuid4())
    with database.db() as connection:
        connection.execute(
            "INSERT INTO questionnaires(id, name, created_at) VALUES (?, ?, ?)",
            (questionnaire_id, payload.name.strip(), now()),
        )
        for position, question in enumerate(cleaned_questions):
            connection.execute(
                "INSERT INTO questions(id, questionnaire_id, question, position) VALUES (?, ?, ?, ?)",
                (str(uuid.uuid4()), questionnaire_id, question, position),
            )
    return {"id": questionnaire_id, "name": payload.name.strip(), "question_count": len(cleaned_questions)}


@app.post("/api/questionnaires/upload", status_code=201)
async def upload_questionnaire(file: UploadFile = File(...)):
    filename = Path(file.filename or "questionnaire").name
    suffix = Path(filename).suffix.lower()
    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, "Questionnaire exceeds the 5 MB limit")
    try:
        if suffix == ".csv":
            rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
        elif suffix in {".xlsx", ".xlsm"}:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            rows = list(workbook.active.iter_rows(values_only=True))
            workbook.close()
        else:
            raise HTTPException(415, "Questionnaires must be CSV or XLSX")
    except (UnicodeDecodeError, ValueError) as error:
        raise HTTPException(422, f"Could not read questionnaire: {error}") from error
    questions = []
    for row in rows:
        cell = next((str(value).strip() for value in row if value is not None and str(value).strip()), "")
        if cell and cell.casefold() not in {"question", "questions"}:
            questions.append(cell)
    if not questions:
        raise HTTPException(422, "No questionnaire questions found")
    return create_questionnaire(QuestionnaireCreate(name=filename, questions=questions))


@app.get("/api/questionnaires")
def list_questionnaires():
    with database.db() as connection:
        rows = connection.execute(
            """SELECT q.id, q.name, q.created_at, COUNT(questions.id) AS question_count
               FROM questionnaires q LEFT JOIN questions ON questions.questionnaire_id=q.id
               GROUP BY q.id ORDER BY q.created_at DESC"""
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/questionnaires/{questionnaire_id}/answers")
def questionnaire_answers(questionnaire_id: str):
    with database.db() as connection:
        questionnaire = connection.execute(
            "SELECT id, name FROM questionnaires WHERE id=?", (questionnaire_id,)
        ).fetchone()
        if not questionnaire:
            raise HTTPException(404, "Questionnaire not found")
        rows = connection.execute(
            """SELECT w.id AS workflow_id, w.status AS workflow_status, a.id, a.question_id,
                      q.question, a.answer, a.evidence_ids, a.confidence, a.status, a.verification,
                      a.reporting_period, a.unit
               FROM workflows w JOIN answers a ON a.workflow_id=w.id
               JOIN questions q ON q.id=a.question_id
               WHERE w.questionnaire_id=? ORDER BY w.updated_at DESC, q.position""",
            (questionnaire_id,),
        ).fetchall()
        results = []
        for row in rows:
            answer = dict(row, evidence_ids=json.loads(row["evidence_ids"]))
            answer["evidence_refs"] = _evidence_references(connection, answer["evidence_ids"])
            results.append(answer)
    return results


def _evidence_references(connection, evidence_ids):
    if not evidence_ids:
        return []
    placeholders = ",".join("?" for _ in evidence_ids)
    rows = connection.execute(
        f"""SELECT e.id, d.filename, e.source_ref, d.company, d.reporting_period
            FROM evidence e JOIN documents d ON d.id=e.document_id
            WHERE e.id IN ({placeholders})""",
        evidence_ids,
    ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/answers/{answer_id}/review")
def review_answer(answer_id: str, payload: AnswerReview):
    with database.db() as connection:
        row = connection.execute("SELECT * FROM answers WHERE id=?", (answer_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Answer not found")
        evidence_ids = json.loads(row["evidence_ids"])
        if payload.action == "approve":
            if not evidence_ids:
                raise HTTPException(422, "An answer needs supporting evidence before it can be approved.")
            placeholders = ",".join("?" for _ in evidence_ids)
            sources = connection.execute(
                f"SELECT id, content FROM evidence WHERE id IN ({placeholders})", evidence_ids
            ).fetchall()
            if len(sources) != len(evidence_ids):
                raise HTTPException(422, "One or more cited evidence records no longer exist.")
            from .agents import _numeric_tokens

            source_values = set().union(*(_numeric_tokens(source["content"]) for source in sources))
            if _numeric_tokens(payload.answer) - source_values:
                raise HTTPException(422, "Answer includes numeric values not present in the cited evidence.")
            status = "approved"
        elif payload.action == "reject":
            status = "rejected"
        else:
            status = "needs_review"
        connection.execute(
            "UPDATE answers SET answer=?, status=?, verification=? WHERE id=?",
            (
                payload.answer,
                status,
                f"Human action: {payload.action}",
                answer_id,
            ),
        )
        connection.execute(
            """INSERT INTO approval_history(entity_type, entity_id, actor, action, comments, created_at)
               VALUES ('answer', ?, ?, ?, ?, ?)""",
            (answer_id, payload.actor, payload.action, payload.comments, now()),
        )
    return {"id": answer_id, "status": status, "answer": payload.answer}


@app.post("/api/workflows/start")
async def start_workflow(payload: WorkflowStart):
    workflow_id = str(uuid.uuid4())
    created_at = now()
    with database.db() as connection:
        questionnaire = connection.execute(
            "SELECT id FROM questionnaires WHERE id=?", (payload.questionnaire_id,)
        ).fetchone()
        if not questionnaire:
            raise HTTPException(404, "Questionnaire not found")
        if not connection.execute(
            "SELECT 1 FROM questions WHERE questionnaire_id=? LIMIT 1", (payload.questionnaire_id,)
        ).fetchone():
            raise HTTPException(422, "Questionnaire has no questions")
        if payload.document_ids:
            placeholders = ",".join("?" for _ in payload.document_ids)
            documents = connection.execute(
                f"SELECT id, company, reporting_period FROM documents WHERE id IN ({placeholders})",
                payload.document_ids,
            ).fetchall()
            if len(documents) != len(set(payload.document_ids)):
                raise HTTPException(404, "One or more selected documents were not found")
            normalized_company = (payload.company or "").strip().casefold()
            normalized_period = (payload.reporting_period or "").strip().casefold()
            if normalized_company and any(
                (document["company"] or "").strip().casefold() != normalized_company
                for document in documents
            ):
                raise HTTPException(
                    422,
                    "Every selected document must have matching company metadata before applying a company filter.",
                )
            if normalized_period and any(
                (document["reporting_period"] or "").strip().casefold() != normalized_period
                for document in documents
            ):
                raise HTTPException(
                    422,
                    "Every selected document must have matching reporting-period metadata before applying a period filter.",
                )
        _validate_workflow_calculations(connection, payload)
        state = {
            "objective": payload.objective,
            "questionnaire_id": payload.questionnaire_id,
            "document_ids": payload.document_ids,
            "company": (payload.company or "").strip(),
            "reporting_period": (payload.reporting_period or "").strip(),
            "calculation_inputs": [
                {
                    **calculation.model_dump(),
                    "reporting_period": calculation.reporting_period
                    or (payload.reporting_period or "").strip()
                    or None,
                }
                for calculation in payload.calculation_inputs
            ],
            "completed_agents": [],
        }
        connection.execute(
            """INSERT INTO workflows(
                   id, objective, questionnaire_id, company, reporting_period,
                   status, checkpoint, state_json, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, 'queued', 'created', ?, ?, ?)""",
            (
                workflow_id,
                payload.objective,
                payload.questionnaire_id,
                state["company"] or None,
                state["reporting_period"] or None,
                database.json_value(state),
                created_at,
                created_at,
            ),
        )
    try:
        result = await execute(workflow_id)
    except Exception as error:
        return {"id": workflow_id, "status": "failed", "error": str(error)}
    return {"id": workflow_id, "status": "completed", "report": result.get("report")}


@app.get("/api/workflows")
def list_workflows():
    with database.db() as connection:
        rows = connection.execute(
            """SELECT w.id, w.objective, w.questionnaire_id, w.status, w.checkpoint, w.error,
                      w.created_at, w.updated_at,
                      (SELECT r.id FROM reports r WHERE r.workflow_id=w.id ORDER BY r.created_at DESC LIMIT 1) AS report_id
               FROM workflows w ORDER BY w.created_at DESC LIMIT 100"""
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/workflows/{workflow_id}")
def get_workflow(workflow_id: str):
    with database.db() as connection:
        row = connection.execute("SELECT * FROM workflows WHERE id=?", (workflow_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Workflow not found")
        runs = connection.execute(
            """SELECT agent_id, status, started_at, ended_at, duration_ms, error, retry_count,
                      logs, output_json
               FROM agent_runs WHERE workflow_id=? ORDER BY id""",
            (workflow_id,),
        ).fetchall()
        answers = connection.execute(
            "SELECT * FROM answers WHERE workflow_id=?", (workflow_id,)
        ).fetchall()
        conflicts = connection.execute(
            "SELECT * FROM conflicts WHERE workflow_id=?", (workflow_id,)
        ).fetchall()
        answer_results = []
        for item in answers:
            answer = dict(item, evidence_ids=json.loads(item["evidence_ids"]))
            answer["evidence_refs"] = _evidence_references(connection, answer["evidence_ids"])
            answer_results.append(answer)
    result = dict(row)
    result["state"] = json.loads(result.pop("state_json"))
    result["agent_runs"] = []
    for item in runs:
        run = dict(item)
        run["output"] = json.loads(run.pop("output_json"))
        result["agent_runs"].append(run)
    result["answers"] = answer_results
    result["conflicts"] = [
        dict(item, evidence_ids=json.loads(item["evidence_ids"])) for item in conflicts
    ]
    return result


@app.post("/api/workflows/{workflow_id}/resume")
async def resume_workflow(workflow_id: str):
    with database.db() as connection:
        row = connection.execute("SELECT status FROM workflows WHERE id=?", (workflow_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Workflow not found")
        if row["status"] not in {"failed", "running"}:
            raise HTTPException(409, "Only failed or interrupted workflows can be resumed")
    try:
        result = await execute(workflow_id, resume=True)
    except Exception as error:
        return {"id": workflow_id, "status": "failed", "error": str(error)}
    return {"id": workflow_id, "status": "completed", "report": result.get("report")}


@app.get("/api/workflows/{workflow_id}/llm-calls")
def workflow_llm_calls(workflow_id: str):
    with database.db() as connection:
        if not connection.execute("SELECT 1 FROM workflows WHERE id=?", (workflow_id,)).fetchone():
            raise HTTPException(404, "Workflow not found")
        rows = connection.execute(
            """SELECT provider, model, input_tokens, output_tokens, latency_ms, estimated_cost, created_at
               FROM llm_calls WHERE workflow_id=? ORDER BY id""",
            (workflow_id,),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/agents")
def list_agents():
    from .agents import REGISTRY

    return [
        {
            "id": item.id,
            "name": item.name,
            "description": item.description,
            "input_schema": item.input_schema,
            "output_schema": item.output_schema,
            "tools": item.tools,
        }
        for item in REGISTRY.values()
    ]


@app.get("/api/agents/{agent_id}")
def get_agent(agent_id: str):
    from .agents import REGISTRY

    item = REGISTRY.get(agent_id)
    if not item:
        raise HTTPException(404, "Agent not found")
    return {
        "id": item.id,
        "name": item.name,
        "description": item.description,
        "input_schema": item.input_schema,
        "output_schema": item.output_schema,
        "tools": item.tools,
    }


@app.get("/api/agents/{agent_id}/logs")
def get_agent_logs(agent_id: str):
    from .agents import REGISTRY

    if agent_id not in REGISTRY:
        raise HTTPException(404, "Agent not found")
    with database.db() as connection:
        rows = connection.execute(
            """SELECT workflow_id, status, started_at, ended_at, duration_ms, retry_count,
                      error, logs, output_json
               FROM agent_runs WHERE agent_id=? ORDER BY id DESC LIMIT 100""",
            (agent_id,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["output"] = json.loads(item.pop("output_json"))
        result.append(item)
    return result


@app.get("/api/evidence")
def list_evidence(document_id: str | None = None):
    with database.db() as connection:
        if document_id:
            rows = connection.execute(
                """SELECT e.id, e.document_id, d.filename, d.company, d.reporting_period,
                          e.source_ref, e.content, e.created_at
                   FROM evidence e JOIN documents d ON d.id=e.document_id
                   WHERE e.document_id=? ORDER BY e.created_at DESC""",
                (document_id,),
            ).fetchall()
        else:
            rows = connection.execute(
                """SELECT e.id, e.document_id, d.filename, d.company, d.reporting_period,
                          e.source_ref, e.content, e.created_at
                   FROM evidence e JOIN documents d ON d.id=e.document_id
                   ORDER BY e.created_at DESC LIMIT 500"""
            ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/metrics")
def list_metrics(document_id: str | None = None):
    with database.db() as connection:
        if document_id:
            rows = connection.execute(
                """SELECT m.id, m.evidence_id, d.filename, e.source_ref, m.metric, m.value, m.unit,
                          m.reporting_period, m.facility, m.boundary, m.actual_estimated,
                          m.confidence, m.created_at
                   FROM metric_records m JOIN evidence e ON e.id=m.evidence_id
                   JOIN documents d ON d.id=e.document_id
                   WHERE d.id=? ORDER BY m.created_at DESC""",
                (document_id,),
            ).fetchall()
        else:
            rows = connection.execute(
                """SELECT m.id, m.evidence_id, d.filename, e.source_ref, m.metric, m.value, m.unit,
                          m.reporting_period, m.facility, m.boundary, m.actual_estimated,
                          m.confidence, m.created_at
                   FROM metric_records m JOIN evidence e ON e.id=m.evidence_id
                   JOIN documents d ON d.id=e.document_id
                   ORDER BY m.created_at DESC LIMIT 1000"""
            ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/calculations", status_code=201)
def calculate(payload: CalculationInput):
    if payload.calculation_type == "scope_3" and not payload.scope_3_category:
        raise HTTPException(422, "Scope 3 calculations require a category.")
    if payload.calculation_type == "intensity":
        if payload.denominator_value is None or not payload.denominator_unit:
            raise HTTPException(422, "Intensity calculations require a positive denominator and its unit.")
        try:
            result, formula, result_unit = calculate_intensity(
                payload.input_value,
                payload.input_unit,
                payload.denominator_value,
                payload.denominator_unit,
                payload.output_unit,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        factor_source = payload.factor_source or "not_applicable"
        factor_version = payload.factor_version or "not_applicable"
    else:
        if payload.emission_factor is None or not payload.factor_source or not payload.factor_version:
            raise HTTPException(422, "Emission calculations require a sourced, versioned emission factor.")
        factor_input_unit = payload.factor_input_unit or payload.input_unit
        try:
            result, formula = calculate_emissions(
                payload.input_value,
                payload.input_unit,
                payload.emission_factor,
                factor_input_unit,
                payload.output_unit,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        result_unit = payload.output_unit
        factor_source = payload.factor_source
        factor_version = payload.factor_version
    if payload.evidence_ids:
        placeholders = ",".join("?" for _ in payload.evidence_ids)
        with database.db() as connection:
            count = connection.execute(
                f"SELECT COUNT(*) AS count FROM evidence WHERE id IN ({placeholders})",
                payload.evidence_ids,
            ).fetchone()["count"]
        if count != len(set(payload.evidence_ids)):
            raise HTTPException(422, "One or more calculation evidence IDs do not exist.")
    calculation_id = str(uuid.uuid4())
    inputs = {
        "value": payload.input_value,
        "unit": payload.input_unit,
        "emission_factor": payload.emission_factor,
        "factor_input_unit": payload.factor_input_unit or payload.input_unit,
        "calculation_type": payload.calculation_type,
        "scope_3_category": payload.scope_3_category,
        "actual_estimated": payload.actual_estimated,
        "boundary": payload.boundary,
        "reporting_period": payload.reporting_period,
        "denominator_value": payload.denominator_value,
        "denominator_unit": payload.denominator_unit,
        "evidence_ids": payload.evidence_ids,
    }
    with database.db() as connection:
        connection.execute(
            """INSERT INTO calculations(id, workflow_id, metric, inputs_json, formula, result, unit,
                                        factor_source, factor_version, created_at)
               VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                calculation_id,
                payload.metric,
                database.json_value(inputs),
                formula,
                result,
                result_unit,
                factor_source,
                factor_version,
                now(),
            ),
        )
    return {
        **inputs,
        "id": calculation_id,
        "metric": payload.metric,
        "result": result,
        "unit": result_unit,
        "factor_source": factor_source,
        "factor_version": factor_version,
        "formula": formula,
    }


@app.get("/api/calculations")
def list_calculations():
    with database.db() as connection:
        rows = connection.execute("SELECT * FROM calculations ORDER BY created_at DESC").fetchall()
    return [dict(row, inputs=json.loads(row["inputs_json"])) for row in rows]


@app.get("/api/conflicts")
def list_conflicts():
    with database.db() as connection:
        rows = connection.execute(
            "SELECT * FROM conflicts ORDER BY status, id"
        ).fetchall()
    return [dict(row, evidence_ids=json.loads(row["evidence_ids"])) for row in rows]


@app.post("/api/conflicts/{conflict_id}/resolve")
def resolve_conflict(conflict_id: str):
    with database.db() as connection:
        cursor = connection.execute(
            "UPDATE conflicts SET status='reviewed' WHERE id=? AND status='needs_review'",
            (conflict_id,),
        )
        if cursor.rowcount == 0:
            raise HTTPException(404, "Open conflict not found")
        connection.execute(
            """INSERT INTO approval_history(entity_type, entity_id, actor, action, created_at)
               VALUES ('conflict', ?, 'local_user', 'marked_reviewed', ?)""",
            (conflict_id, now()),
        )
    return {"id": conflict_id, "status": "reviewed"}


@app.get("/api/monitoring")
def monitoring():
    with database.db() as connection:
        calls = connection.execute(
            """SELECT COUNT(*) AS call_count, COALESCE(SUM(input_tokens), 0) AS input_tokens,
                      COALESCE(SUM(output_tokens), 0) AS output_tokens,
                      COALESCE(AVG(latency_ms), 0) AS average_latency_ms,
                      COALESCE(SUM(estimated_cost), 0) AS estimated_cost
               FROM llm_calls"""
        ).fetchone()
        failures = connection.execute(
            "SELECT COUNT(*) AS failed_agent_runs FROM agent_runs WHERE status='failed'"
        ).fetchone()
        daily = connection.execute(
            """SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS call_count,
                      COALESCE(AVG(latency_ms), 0) AS average_latency_ms,
                      COALESCE(SUM(estimated_cost), 0) AS estimated_cost
               FROM llm_calls GROUP BY substr(created_at, 1, 10)
               ORDER BY day DESC LIMIT 30"""
        ).fetchall()
        agent_stats = connection.execute(
            """SELECT agent_id, COUNT(*) AS total_runs,
                      SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed_runs,
                      COALESCE(AVG(duration_ms), 0) AS average_duration_ms
               FROM agent_runs GROUP BY agent_id ORDER BY agent_id"""
        ).fetchall()
    return {
        **dict(calls),
        **dict(failures),
        "daily": [dict(row) for row in reversed(daily)],
        "agent_stats": [dict(row) for row in agent_stats],
    }


@app.get("/api/approvals")
def approval_history(entity_id: str | None = None):
    with database.db() as connection:
        if entity_id:
            rows = connection.execute(
                """SELECT entity_type, entity_id, actor, action, comments, created_at
                   FROM approval_history WHERE entity_id=? ORDER BY id DESC""",
                (entity_id,),
            ).fetchall()
        else:
            rows = connection.execute(
                """SELECT entity_type, entity_id, actor, action, comments, created_at
                   FROM approval_history ORDER BY id DESC LIMIT 200"""
            ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/reports")
def list_reports():
    with database.db() as connection:
        rows = connection.execute(
            "SELECT id, workflow_id, created_at FROM reports ORDER BY created_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/reports/{report_id}/download")
def download_report(report_id: str, format: str = "json"):
    with database.db() as connection:
        row = connection.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Report not found")
    content = json.loads(row["content_json"])
    if format == "json":
        return content
    if format == "pdf":
        pdf = pymupdf.open()
        page = pdf.new_page()
        y = 55
        lines = [
            "ESG QUESTIONNAIRE REPORT",
            "",
            f"Objective: {content['objective']}",
            f"Company: {content.get('company') or 'Not specified'}",
            f"Reporting period: {content.get('reporting_period') or 'Not specified'}",
            f"Generated: {content['generated_at']}",
            f"Evidence records: {content['evidence_count']}",
            "",
        ]
        for answer in content["answers"]:
            lines.extend(
                [
                    f"Question: {answer['question']}",
                    f"Answer: {answer['answer'] or 'No evidence-backed answer'}",
                    f"Status: {answer['status']} | Confidence: {answer['confidence']}",
                    f"Evidence IDs: {', '.join(answer['evidence_ids']) or 'None'}",
                    "Evidence references: "
                    + (
                        "; ".join(
                            f"{item.get('filename') or 'Source'} - {item.get('source_ref') or 'reference unavailable'}"
                            for item in answer.get("evidence_refs", [])
                        )
                        or "None"
                    ),
                    f"Verification: {answer['verification']}",
                    "",
                ]
            )
        for calculation in content.get("calculations", []):
            lines.extend(
                [
                    f"Calculation: {calculation['metric']}",
                    f"Result: {calculation['result']} {calculation['unit']}",
                    f"Formula: {calculation['formula']}",
                    f"Factor: {calculation['factor_source']} ({calculation['factor_version']})",
                    f"Verification: {calculation['verification_status']} - {calculation['verification']}",
                    "Evidence references: "
                    + (
                        "; ".join(
                            f"{item.get('filename') or 'Source'} - {item.get('source_ref') or 'reference unavailable'}"
                            for item in calculation.get("evidence_refs", [])
                        )
                        or "None"
                    ),
                    "",
                ]
            )
        for line in lines:
            wrapped = textwrap.wrap(line, width=88) or [""]
            for item in wrapped:
                if y > 780:
                    page = pdf.new_page()
                    y = 55
                page.insert_text((48, y), item.encode("latin-1", "replace").decode("latin-1"), fontsize=10)
                y += 15
        output = pdf.tobytes()
        pdf.close()
        return Response(
            output,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="esg-report-{report_id}.pdf"'},
        )
    if format != "xlsx":
        raise HTTPException(400, "Supported report formats: json, xlsx, pdf")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Questionnaire"
    sheet.append(
        [
            "Question",
            "Answer",
            "Confidence",
            "Status",
            "Evidence IDs",
            "Evidence references",
            "Verification",
        ]
    )
    for answer in content["answers"]:
        sheet.append(
            [
                answer["question"],
                answer["answer"],
                answer["confidence"],
                answer["status"],
                ", ".join(answer["evidence_ids"]),
                "; ".join(
                    f"{item.get('filename') or 'Source'}: {item.get('source_ref') or 'reference unavailable'}"
                    for item in answer.get("evidence_refs", [])
                ),
                answer["verification"],
            ]
        )
    if content.get("calculations"):
        calculation_sheet = workbook.create_sheet("Calculations")
        calculation_sheet.append(
            [
                "Metric",
                "Result",
                "Unit",
                "Formula",
                "Factor source",
                "Factor version",
                "Verification status",
                "Verification",
                "Reporting period",
                "Actual/estimated",
                "Boundary",
                "Evidence references",
            ]
        )
        for calculation in content["calculations"]:
            calculation_sheet.append(
                [
                    calculation["metric"],
                    calculation["result"],
                    calculation["unit"],
                    calculation["formula"],
                    calculation["factor_source"],
                    calculation["factor_version"],
                    calculation["verification_status"],
                    calculation["verification"],
                    calculation.get("reporting_period"),
                    calculation.get("actual_estimated"),
                    calculation.get("boundary"),
                    "; ".join(
                        f"{item.get('filename') or 'Source'}: {item.get('source_ref') or 'reference unavailable'}"
                        for item in calculation.get("evidence_refs", [])
                    ),
                ]
            )
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="esg-report-{report_id}.xlsx"'},
    )
