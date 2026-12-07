import inspect
import json
import time
import uuid
from typing import Any, TypedDict

import httpx
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from . import database
from .agents import REGISTRY, utc_now
from .extraction import evidence_hash
from .providers import ProviderError


class WorkflowState(TypedDict, total=False):
    workflow_id: str
    objective: str
    company: str
    reporting_period: str
    questionnaire_id: str
    document_ids: list[str]
    questions: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    completed_agents: list[str]
    answers: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    compliance_findings: list[dict[str, Any]]
    llm_calls: list[dict[str, Any]]
    plan: list[str]
    public_urls: list[str]
    web_evidence: list[dict[str, Any]]
    web_errors: list[dict[str, str]]
    retrieved: dict[str, list[dict[str, Any]]]
    research: dict[str, Any]
    calculation_note: str
    calculation_inputs: list[dict[str, Any]]
    calculation_results: list[dict[str, Any]]
    report: dict[str, Any]
    orchestration: dict[str, Any]
    research: dict[str, Any]
    coverage_gaps: list[dict[str, str]]
    web_search_results: list[dict[str, str]]
    web_search_status: str
    extraction_summary: dict[str, int]


PIPELINE = [
    "orchestrator",
    "planner",
    "research",
    "web_search",
    "web_scraping",
    "document_extraction",
    "rag",
    "esg_mapping",
    "calculation",
    "compliance",
    "verification",
    "report_generation",
]


def build_workflow_graph(workflow_id: str, checkpointer):
    builder = StateGraph(WorkflowState)
    for agent_id in PIPELINE:
        builder.add_node(
            agent_id,
            _agent_node(agent_id, workflow_id),
            retry_policy=RetryPolicy(
                initial_interval=0.25,
                backoff_factor=2,
                max_interval=2,
                max_attempts=3,
                jitter=False,
                retry_on=_is_retryable,
            ),
        )
    builder.add_edge(START, PIPELINE[0])
    for current, following in zip(PIPELINE, PIPELINE[1:]):
        builder.add_edge(current, following)
    builder.add_edge(PIPELINE[-1], END)
    return builder.compile(checkpointer=checkpointer)


def _is_retryable(error):
    if isinstance(error, (httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code == 429 or error.response.status_code >= 500
    return isinstance(error, ProviderError) and error.retryable


def _persist_state(connection, workflow_id, state, checkpoint, status, error=None):
    connection.execute(
        "UPDATE workflows SET state_json=?, checkpoint=?, status=?, error=?, updated_at=? WHERE id=?",
        (database.json_value(state), checkpoint, status, error, utc_now(), workflow_id),
    )


def _evidence_for(connection, document_ids, company=None, reporting_period=None):
    if not document_ids:
        return []
    placeholders = ",".join("?" for _ in document_ids)
    rows = connection.execute(
        f"""SELECT DISTINCT e.id, e.source_ref, e.content, e.content_hash, d.filename
                    , d.company, d.reporting_period
            FROM evidence e JOIN documents d ON d.id=e.document_id
            WHERE e.document_id IN ({placeholders})
              AND (? IS NULL OR lower(d.company)=lower(?))
              AND (? IS NULL OR lower(d.reporting_period)=lower(?))
            ORDER BY d.created_at, e.source_ref""",
        [
            *document_ids,
            company or None,
            company or None,
            reporting_period or None,
            reporting_period or None,
        ],
    ).fetchall()
    unique = {}
    for row in rows:
        item = dict(row)
        digest = item.pop("content_hash")
        if digest in unique:
            unique[digest].setdefault("duplicate_sources", []).append(item["source_ref"])
        else:
            item["duplicate_sources"] = []
            unique[digest] = item
    items = list(unique.values())
    if items:
        evidence_ids = [item["id"] for item in items]
        evidence_placeholders = ",".join("?" for _ in evidence_ids)
        metric_rows = connection.execute(
            f"""SELECT evidence_id, metric, value, unit, reporting_period, facility,
                       boundary, actual_estimated, confidence
                FROM metric_records WHERE evidence_id IN ({evidence_placeholders})""",
            evidence_ids,
        ).fetchall()
        metrics_by_evidence = {}
        for metric in metric_rows:
            metrics_by_evidence.setdefault(metric["evidence_id"], []).append(
                {
                    "metric": metric["metric"],
                    "value": metric["value"],
                    "unit": metric["unit"],
                    "reporting_period": metric["reporting_period"],
                    "facility": metric["facility"],
                    "boundary": metric["boundary"],
                    "actual_estimated": metric["actual_estimated"],
                    "confidence": metric["confidence"],
                }
            )
        for item in items:
            item["metrics"] = metrics_by_evidence.get(item["id"], [])
    return items


async def execute(workflow_id: str, resume: bool = False):
    with database.db() as connection:
        workflow = connection.execute("SELECT * FROM workflows WHERE id=?", (workflow_id,)).fetchone()
        if not workflow:
            raise KeyError("Workflow not found")
        state = json.loads(workflow["state_json"] or "{}")
        if not resume:
            state = {
                "workflow_id": workflow_id,
                "objective": workflow["objective"],
                "questionnaire_id": workflow["questionnaire_id"],
                "company": workflow["company"] or "",
                "reporting_period": workflow["reporting_period"] or "",
                "document_ids": state.get("document_ids", []),
                "calculation_inputs": state.get("calculation_inputs", []),
                "completed_agents": [],
                "answers": [],
                "conflicts": [],
                "compliance_findings": [],
            }
            questions = connection.execute(
                "SELECT id, question, position FROM questions WHERE questionnaire_id=? ORDER BY position",
                (workflow["questionnaire_id"],),
            ).fetchall()
            state["questions"] = [dict(row) for row in questions]
            state["evidence"] = _evidence_for(
                connection,
                state.get("document_ids", []),
                state.get("company"),
                state.get("reporting_period"),
            )
            _persist_state(connection, workflow_id, state, "created", "running")

    config = {"configurable": {"thread_id": workflow_id}}
    try:
        async with AsyncSqliteSaver.from_conn_string(
            str(database.CHECKPOINT_DATABASE_PATH)
        ) as checkpointer:
            graph = build_workflow_graph(workflow_id, checkpointer)
            if resume:
                snapshot = await graph.aget_state(config)
                if not snapshot.values:
                    completed = state.get("completed_agents", [])
                    last_completed = completed[-1] if completed else None
                    if last_completed is not None and last_completed not in PIPELINE:
                        raise RuntimeError(
                            f"Cannot migrate legacy checkpoint after unknown agent: {last_completed}"
                        )
                    await graph.aupdate_state(
                        config,
                        state,
                        as_node=last_completed,
                    )
                    snapshot = await graph.aget_state(config)
                state = await graph.ainvoke(None, config) if snapshot.next else snapshot.values
            else:
                state = await graph.ainvoke(state, config)
        with database.db() as connection:
            _save_answers(connection, workflow_id, state)
            _save_conflicts(connection, workflow_id, state)
            if state.get("report"):
                report_id = str(uuid.uuid4())
                connection.execute(
                    "INSERT INTO reports(id, workflow_id, content_json, created_at) VALUES (?, ?, ?, ?)",
                    (report_id, workflow_id, database.json_value(state["report"]), utc_now()),
                )
                state["report_id"] = report_id
            _persist_state(connection, workflow_id, state, "complete", "completed")
        return state
    except Exception as error:
        with database.db() as connection:
            connection.execute(
                "UPDATE workflows SET status='failed', error=?, updated_at=? WHERE id=?",
                (str(error), utc_now(), workflow_id),
            )
        raise


def _agent_node(agent_id: str, workflow_id: str):
    async def run(state: WorkflowState):
        agent = REGISTRY[agent_id]
        started = time.monotonic()
        with database.db() as connection:
            prior = connection.execute(
                "SELECT COUNT(*) AS count FROM agent_runs WHERE workflow_id=? AND agent_id=?",
                (workflow_id, agent_id),
            ).fetchone()["count"]
            cursor = connection.execute(
                """INSERT INTO agent_runs(workflow_id, agent_id, status, started_at, retry_count, logs)
                   VALUES (?, ?, 'running', ?, ?, '')""",
                (workflow_id, agent_id, utc_now(), max(0, prior)),
            )
            run_id = cursor.lastrowid

        try:
            agent.input_model.model_validate(state)
            result = agent.runner(dict(state))
            output = await result if inspect.isawaitable(result) else result
            if not isinstance(output, dict):
                raise TypeError(f"Agent {agent_id} must return workflow state as a dictionary.")
            agent.output_model.model_validate(
                {
                    field_name: output[field_name]
                    for field_name in agent.output_model.model_fields
                    if field_name in output
                }
            )
            if agent_id == "web_scraping":
                _persist_web_evidence(output)
            if agent_id == "calculation":
                _persist_calculation_results(workflow_id, output)
            if agent_id == "verification":
                _persist_calculation_verification(workflow_id, output)
            output["completed_agents"] = [*state.get("completed_agents", []), agent_id]
            duration = int((time.monotonic() - started) * 1000)
            run_status = "completed"
            if agent_id == "web_search" and output.get("web_search_status") == "skipped":
                run_status = "skipped"
            elif agent_id == "web_scraping" and not output.get("web_evidence") and not output.get("web_errors"):
                run_status = "skipped"
            elif agent_id == "verification" and any(
                answer.get("status") == "needs_review"
                for answer in output.get("answers", [])
            ):
                run_status = "awaiting_review"
            with database.db() as connection:
                for call in output.get("llm_calls", []):
                    connection.execute(
                        """INSERT INTO llm_calls(workflow_id, provider, model, input_tokens, output_tokens,
                                                 latency_ms, estimated_cost, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            workflow_id,
                            call.get("provider", ""),
                            call["model"],
                            call.get("input_tokens"),
                            call.get("output_tokens"),
                            call["latency_ms"],
                            call.get("estimated_cost"),
                            utc_now(),
                        ),
                    )
                output_summary = _agent_output_summary(agent_id, output)
                output.pop("llm_calls", None)
                _persist_state(connection, workflow_id, output, agent_id, "running")
                connection.execute(
                    """UPDATE agent_runs
                       SET status=?, ended_at=?, duration_ms=?, logs=?, output_json=?
                       WHERE id=?""",
                    (
                        run_status,
                        utc_now(),
                        duration,
                        f"{agent.name} {run_status}",
                        database.json_value(output_summary),
                        run_id,
                    ),
                )
            return output
        except Exception as error:
            with database.db() as connection:
                connection.execute(
                    "UPDATE agent_runs SET status='failed', ended_at=?, duration_ms=?, error=?, logs=? WHERE id=?",
                    (
                        utc_now(),
                        int((time.monotonic() - started) * 1000),
                        str(error),
                        f"{agent.name} failed",
                        run_id,
                    ),
                )
                _persist_state(connection, workflow_id, state, agent_id, "failed", str(error))
            raise

    return run


def _agent_output_summary(agent_id, state):
    if agent_id == "orchestrator":
        return state.get("orchestration", {})
    if agent_id == "planner":
        return {"planned_task_count": len(state.get("plan", []))}
    if agent_id == "research":
        return {
            **state.get("research", {}),
            "coverage_gaps": state.get("coverage_gaps", []),
        }
    if agent_id == "web_search":
        return {
            "status": state.get("web_search_status", "unknown"),
            "result_count": len(state.get("web_search_results", [])),
            "url_count": len(state.get("public_urls", [])),
        }
    if agent_id == "web_scraping":
        return {
            "retrieved_count": len(state.get("web_evidence", [])),
            "error_count": len(state.get("web_errors", [])),
        }
    if agent_id == "document_extraction":
        return state.get("extraction_summary", {})
    if agent_id == "rag":
        return {
            "question_candidate_counts": {
                question_id: len(items)
                for question_id, items in state.get("retrieved", {}).items()
            }
        }
    if agent_id == "esg_mapping":
        answers = state.get("answers", [])
        return {
            "answer_count": len(answers),
            "supported_answer_count": sum(bool(item.get("answer")) for item in answers),
            "llm_call_count": len(state.get("llm_calls", [])),
        }
    if agent_id == "calculation":
        calculations = state.get("calculation_results", [])
        return {
            "note": state.get("calculation_note", ""),
            "calculation_count": len(calculations),
            "calculations": [
                {
                    "id": item.get("calculation_id"),
                    "metric": item["metric"],
                    "result": item["result"],
                    "unit": item["unit"],
                    "status": item["verification_status"],
                }
                for item in calculations
            ],
        }
    if agent_id == "compliance":
        findings = state.get("compliance_findings", [])
        return {"finding_count": len(findings)}
    if agent_id == "verification":
        answers = state.get("answers", [])
        calculations = state.get("calculation_results", [])
        return {
            "conflict_count": len(state.get("conflicts", [])),
            "awaiting_review_count": sum(
                item.get("status") == "needs_review" for item in answers
            ),
            "verified_calculation_count": sum(
                item.get("verification_status") == "verified" for item in calculations
            ),
            "calculation_review_count": sum(
                item.get("verification_status") == "needs_review" for item in calculations
            ),
        }
    if agent_id == "report_generation":
        report = state.get("report", {})
        return {
            "answer_count": len(report.get("answers", [])),
            "evidence_count": report.get("evidence_count", 0),
        }
    return {}


def _save_answers(connection, workflow_id, state):
    connection.execute("DELETE FROM answers WHERE workflow_id=?", (workflow_id,))
    evidence_by_id = {item["id"]: item for item in state["evidence"]}
    for answer in state.get("answers", []):
        answer_id = str(uuid.uuid4())
        connection.execute(
            """INSERT INTO answers(
                   id, workflow_id, question_id, answer, evidence_ids, confidence, status,
                   verification, reporting_period, unit
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                answer_id,
                workflow_id,
                answer["question_id"],
                answer["answer"],
                database.json_value(answer["evidence_ids"]),
                answer["confidence"],
                answer["status"],
                answer["verification"],
                answer.get("reporting_period"),
                answer.get("unit"),
            ),
        )
        answer["id"] = answer_id
        answer["evidence"] = [evidence_by_id[item] for item in answer["evidence_ids"] if item in evidence_by_id]


def _save_conflicts(connection, workflow_id, state):
    connection.execute("DELETE FROM conflicts WHERE workflow_id=?", (workflow_id,))
    for conflict in state.get("conflicts", []):
        connection.execute(
            """INSERT INTO conflicts(id, workflow_id, question_id, evidence_ids, reason)
               VALUES (?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                workflow_id,
                conflict["question_id"],
                database.json_value(conflict["evidence_ids"]),
                conflict["reason"],
            ),
        )


def _persist_web_evidence(state):
    seen_hashes = {evidence_hash(item["content"]) for item in state["evidence"]}
    with database.db() as connection:
        for item in state.get("web_evidence", []):
            source_ref = item["url"]
            content = item["content"]
            content_hash = evidence_hash(content)
            existing = connection.execute(
                "SELECT id FROM evidence WHERE source_ref=? AND content_hash=?",
                (source_ref, content_hash),
            ).fetchone()
            if existing:
                continue
            document_id = str(uuid.uuid4())
            evidence_id = str(uuid.uuid4())
            connection.execute(
                """INSERT INTO documents(
                       id, filename, content_type, stored_path, status, company, reporting_period, created_at
                   ) VALUES (?, ?, 'text/html', '', 'web_source', ?, ?, ?)""",
                (
                    document_id,
                    source_ref,
                    state.get("company"),
                    state.get("reporting_period"),
                    item["retrieved_at"],
                ),
            )
            connection.execute(
                """INSERT INTO evidence(id, document_id, source_ref, content, content_hash, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (evidence_id, document_id, source_ref, content, content_hash, item["retrieved_at"]),
            )
            if content_hash not in seen_hashes:
                state["evidence"].append(
                    {
                        "id": evidence_id,
                        "document_id": document_id,
                        "filename": source_ref,
                        "source_ref": source_ref,
                        "content": content,
                        "company": state.get("company"),
                        "reporting_period": state.get("reporting_period"),
                        "retrieved_at": item["retrieved_at"],
                    }
                )
                seen_hashes.add(content_hash)


def _persist_calculation_results(workflow_id, state):
    calculations = state.get("calculation_results", [])
    if not calculations:
        return
    with database.db() as connection:
        for index, calculation in enumerate(calculations):
            calculation_id = str(
                uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"esg-calculation:{workflow_id}:{index}",
                )
            )
            calculation["calculation_id"] = calculation_id
            connection.execute(
                """INSERT OR IGNORE INTO calculations(
                       id, workflow_id, metric, inputs_json, formula, result, unit,
                       factor_source, factor_version, status, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    calculation_id,
                    workflow_id,
                    calculation["metric"],
                    database.json_value(calculation["inputs"]),
                    calculation["formula"],
                    calculation["result"],
                    calculation["unit"],
                    calculation["factor_source"],
                    calculation["factor_version"],
                    calculation["verification_status"],
                    utc_now(),
                ),
            )


def _persist_calculation_verification(workflow_id, state):
    calculations = state.get("calculation_results", [])
    if not calculations:
        return
    with database.db() as connection:
        for calculation in calculations:
            calculation_id = calculation.get("calculation_id")
            if calculation_id:
                connection.execute(
                    "UPDATE calculations SET status=? WHERE id=? AND workflow_id=?",
                    (
                        calculation["verification_status"],
                        calculation_id,
                        workflow_id,
                    ),
                )
