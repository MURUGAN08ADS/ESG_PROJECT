from collections.abc import Awaitable, Callable
import ipaddress
import math
import os
import re
import socket
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel
from .calculations import (
    calculate_emissions,
    calculate_intensity,
    units_compatible,
)
from .agent_contracts import (
    AgentInput,
    CalculationOutput,
    ComplianceOutput,
    DocumentExtractionOutput,
    MappingOutput,
    OrchestratorOutput,
    PlannerOutput,
    RagOutput,
    ReportOutput,
    ResearchOutput,
    VerificationOutput,
    WebScrapingOutput,
    WebSearchOutput,
)

from .extraction import retrieve
from .providers import embed_texts, map_answer
from .search import brave_search


WorkflowState = dict[str, Any]
AgentRunner = Callable[[WorkflowState], WorkflowState | Awaitable[WorkflowState]]


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class PageTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.skip_depth += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if not self.skip_depth and data.strip():
            self.parts.append(data.strip())


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    tools: tuple[str, ...]
    runner: AgentRunner

    @property
    def input_schema(self):
        return self.input_model.model_json_schema()

    @property
    def output_schema(self):
        return self.output_model.model_json_schema()


def _orchestrate(state):
    state["orchestration"] = {
        "workflow_id": state["workflow_id"],
        "status": "running",
        "started_at": utc_now(),
    }
    return state


def _plan(state):
    question_count = len(state.get("questions", []))
    state["plan"] = [
        f"Review {question_count} questionnaire questions for the requested objective",
        "Use selected document evidence and permitted public sources",
        "Retrieve evidence for questions with disclosure coverage gaps",
        "Map, verify, review, and report only evidence-supported answers",
    ]
    return state


def _research(state):
    coverage_gaps = []
    for question in state.get("questions", []):
        matches = retrieve(question["question"], state.get("evidence", []), limit=1)
        if not matches:
            coverage_gaps.append(
                {"question_id": question["id"], "question": question["question"]}
            )
    state["research"] = {
        "question_count": len(state.get("questions", [])),
        "evidence_count": len(state.get("evidence", [])),
        "covered_question_count": len(state.get("questions", [])) - len(coverage_gaps),
        "coverage_gap_count": len(coverage_gaps),
    }
    state["coverage_gaps"] = coverage_gaps
    return state


async def _web_search(state):
    urls = re.findall(r"https?://[^\s,;)\]]+", state.get("objective", ""))
    results = []
    if os.getenv("BRAVE_SEARCH_API_KEY"):
        for gap in state.get("coverage_gaps", []):
            query_parts = [
                state.get("company"),
                state.get("reporting_period"),
                gap["question"],
            ]
            query = " ".join(part for part in query_parts if part)
            results.extend(await brave_search(query, limit=3))
    state["web_search_results"] = results
    state["public_urls"] = list(
        dict.fromkeys(
            [url.rstrip(".") for url in urls]
            + [item["url"] for item in results]
        )
    )
    state["web_search_status"] = (
        "completed"
        if results
        else "skipped"
        if not state.get("coverage_gaps") or not os.getenv("BRAVE_SEARCH_API_KEY")
        else "no_results"
    )
    return state


def _web_scrape(state):
    state["web_evidence"] = []
    state["web_errors"] = []
    for url in state.get("public_urls", []):
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            continue
        allowed_hosts = {
            host.strip().casefold()
            for host in os.getenv("WEB_ALLOWED_HOSTS", "").split(",")
            if host.strip()
        }
        try:
            addresses = {ipaddress.ip_address(result[4][0]) for result in socket.getaddrinfo(parsed.hostname, None)}
        except (socket.gaierror, ValueError):
            continue
        if not addresses or any(not address.is_global for address in addresses):
            continue
        if allowed_hosts and not any(
            parsed.hostname.casefold() == host or parsed.hostname.casefold().endswith(f".{host}")
            for host in allowed_hosts
        ):
            continue
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        robots = RobotFileParser()
        robots.set_url(robots_url)
        try:
            with httpx.Client(timeout=8, follow_redirects=False) as client:
                robots_response = client.get(robots_url)
                if robots_response.status_code == 200:
                    robots.parse(robots_response.text.splitlines())
                elif robots_response.status_code in {401, 403}:
                    continue
                if robots_response.status_code == 200 and not robots.can_fetch("ESGResearchBot", url):
                    continue
                time.sleep(0.5)
                response = client.get(url, headers={"User-Agent": "ESGResearchBot/1.0"})
                response.raise_for_status()
            parser = PageTextParser()
            parser.feed(response.text)
            text = " ".join(parser.parts)[:20000]
            if text:
                state["web_evidence"].append(
                    {"url": str(response.url), "retrieved_at": utc_now(), "content": text}
                )
        except httpx.HTTPError as error:
            state.setdefault("web_errors", []).append({"url": url, "error": str(error)})
    return state


def _document_extraction(state):
    state["extraction_summary"] = {
        "document_count": len(state.get("document_ids", [])),
        "evidence_count": len(state.get("evidence", [])),
        "metric_count": sum(
            len(item.get("metrics", [])) for item in state.get("evidence", [])
        ),
    }
    return state


async def _rag(state):
    state["retrieved"] = {}
    company = (state.get("company") or "").casefold().strip()
    period = (state.get("reporting_period") or "").casefold().strip()
    evidence = [
        item
        for item in state["evidence"]
        if (not company or (item.get("company") or "").casefold().strip() == company)
        and (
            not period
            or (item.get("reporting_period") or "").casefold().strip() == period
            or any(
                (metric.get("reporting_period") or "").casefold().strip() == period
                for metric in item.get("metrics", [])
            )
        )
    ]
    for question in state["questions"]:
        keyword_matches = retrieve(question["question"], evidence, limit=len(evidence))
        vectors = await embed_texts(
            [question["question"]] + [item["content"][:4000] for item in evidence]
        )
        if vectors and len(vectors) == len(evidence) + 1:
            query_vector = vectors[0]
            semantic_scores = [
                _cosine_similarity(query_vector, vector)
                for vector in vectors[1:]
            ]
            semantic_rank = {
                evidence[index]["id"]: rank
                for rank, index in enumerate(
                    sorted(range(len(evidence)), key=lambda index: semantic_scores[index], reverse=True),
                    start=1,
                )
            }
            keyword_rank = {
                item["id"]: rank for rank, item in enumerate(keyword_matches, start=1)
            }
            combined = sorted(
                evidence,
                key=lambda item: 1 / (60 + keyword_rank.get(item["id"], 100000))
                + 1 / (60 + semantic_rank.get(item["id"], 100000)),
                reverse=True,
            )
            state["retrieved"][question["id"]] = combined[:5]
        else:
            state["retrieved"][question["id"]] = keyword_matches[:5]
    return state


def _cosine_similarity(left, right):
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


async def _map_questions(state):
    answers = []
    state.setdefault("llm_calls", [])
    for question in state["questions"]:
        evidence = state.get("retrieved", {}).get(question["id"], [])
        question_text = question["question"]
        if state.get("reporting_period"):
            question_text = f"{question_text} (reporting period: {state['reporting_period']})"
        result = await map_answer(question_text, evidence) if evidence else None
        if result is None:
            reason = (
                "No relevant supporting evidence was retrieved."
                if not evidence
                else "Hosted LLM is not configured; evidence mapping was not attempted."
            )
            answers.append(
                {
                    "question_id": question["id"],
                    "question": question["question"],
                    "answer": "",
                    "evidence_ids": [],
                    "confidence": 0.0,
                    "status": "unanswered",
                    "verification": reason,
                    "reporting_period": state.get("reporting_period"),
                    "unit": None,
                }
            )
            continue
        usage = result.pop("_usage", {})
        if usage:
            state["llm_calls"].append(usage)
        valid_ids = {item["id"] for item in evidence}
        evidence_ids = list(dict.fromkeys(item for item in result.get("evidence_ids", []) if item in valid_ids))
        answer = str(result.get("answer", "")).strip()
        if not evidence_ids or not answer:
            answer, evidence_ids = "", []
        try:
            confidence = max(0.0, min(1.0, float(result.get("confidence", 0))))
        except (ValueError, TypeError):
            confidence = 0.0
        answers.append(
            {
                "question_id": question["id"],
                "question": question["question"],
                "answer": answer,
                "evidence_ids": evidence_ids,
                "confidence": confidence,
                "status": "draft" if answer else "unanswered",
                "verification": "Evidence references validated." if answer else "No supported evidence found.",
                "reporting_period": state.get("reporting_period"),
                "unit": _answer_unit(evidence, evidence_ids),
            }
        )
    state["answers"] = answers
    return state


def _answer_unit(evidence, evidence_ids):
    units = {
        metric.get("unit")
        for item in evidence
        if item.get("id") in evidence_ids
        for metric in item.get("metrics", [])
        if metric.get("unit")
    }
    return next(iter(units)) if len(units) == 1 else None


def _calculate(state):
    calculations = []
    evidence_by_id = {item["id"]: item for item in state.get("evidence", [])}
    for calculation in state.get("calculation_inputs", []):
        evidence_ids = list(dict.fromkeys(calculation.get("evidence_ids", [])))
        if not evidence_ids or any(item not in evidence_by_id for item in evidence_ids):
            raise ValueError(
                f"Calculation {calculation.get('metric', '')} requires valid selected evidence IDs."
            )
        calculation_type = calculation.get("calculation_type", "scope_1")
        if calculation_type == "intensity":
            result, formula, result_unit = calculate_intensity(
                calculation["input_value"],
                calculation["input_unit"],
                calculation["denominator_value"],
                calculation["denominator_unit"],
                calculation["output_unit"],
            )
            factor_source = calculation.get("factor_source") or "not_applicable"
            factor_version = calculation.get("factor_version") or "not_applicable"
        else:
            if calculation_type == "scope_3" and not calculation.get("scope_3_category"):
                raise ValueError("Scope 3 calculations require a category.")
            if (
                calculation.get("emission_factor") is None
                or not calculation.get("factor_source")
                or not calculation.get("factor_version")
            ):
                raise ValueError(
                    "Emission calculations require a sourced, versioned emission factor."
                )
            factor_input_unit = calculation.get("factor_input_unit") or calculation["input_unit"]
            result, formula = calculate_emissions(
                calculation["input_value"],
                calculation["input_unit"],
                calculation["emission_factor"],
                factor_input_unit,
                calculation["output_unit"],
            )
            result_unit = calculation["output_unit"]
            factor_source = calculation["factor_source"]
            factor_version = calculation["factor_version"]

        inputs = {
            "value": calculation["input_value"],
            "unit": calculation["input_unit"],
            "emission_factor": calculation.get("emission_factor"),
            "factor_input_unit": calculation.get("factor_input_unit")
            or calculation["input_unit"],
            "output_unit": calculation["output_unit"],
            "calculation_type": calculation_type,
            "scope_3_category": calculation.get("scope_3_category"),
            "actual_estimated": calculation.get("actual_estimated", "actual"),
            "boundary": calculation.get("boundary"),
            "reporting_period": calculation.get("reporting_period")
            or state.get("reporting_period"),
            "denominator_value": calculation.get("denominator_value"),
            "denominator_unit": calculation.get("denominator_unit"),
            "evidence_ids": evidence_ids,
        }
        calculations.append(
            {
                "metric": calculation["metric"],
                "inputs": inputs,
                "result": result,
                "unit": result_unit,
                "factor_source": factor_source,
                "factor_version": factor_version,
                "formula": formula,
                "evidence_ids": evidence_ids,
                "evidence_refs": [
                    {
                        "id": item_id,
                        "filename": evidence_by_id[item_id].get("filename"),
                        "source_ref": evidence_by_id[item_id].get("source_ref"),
                    }
                    for item_id in evidence_ids
                ],
                "reporting_period": inputs["reporting_period"],
                "actual_estimated": inputs["actual_estimated"],
                "boundary": inputs["boundary"],
                "verification_status": "pending",
                "verification": "Awaiting deterministic calculation verification.",
            }
        )
    state["calculation_results"] = calculations
    state["calculation_note"] = (
        f"Calculated {len(calculations)} workflow calculation(s) with supplied, versioned factors."
        if calculations
        else "No workflow calculation inputs were supplied."
    )
    return state


def _compliance(state):
    state["compliance_findings"] = [
        {
            "question_id": answer["question_id"],
            "status": "not_assessed" if answer["status"] == "unanswered" else "disclosure_found",
            "reason": (
                "No evidence-backed answer was found; applicability and materiality "
                "must be reviewed before determining compliance."
                if answer["status"] == "unanswered"
                else "Evidence-backed disclosure found; framework applicability not evaluated."
            ),
        }
        for answer in state["answers"]
    ]
    return state


def _numeric_tokens(text):
    return {match.replace(",", "") for match in re.findall(r"(?<!\w)\d[\d,]*(?:\.\d+)?", text)}


def _same_numeric_value(left, right):
    try:
        return float(str(left).replace(",", "")) == float(right)
    except (TypeError, ValueError):
        return False


def _period_digits(value):
    return re.sub(r"\D", "", str(value or ""))


def _calculation_source_matches(evidence, value, unit, calculation):
    period = calculation.get("reporting_period")
    basis = calculation.get("actual_estimated")
    boundary = calculation.get("boundary")
    for item in evidence:
        for metric in item.get("metrics", []):
            if not _same_numeric_value(metric.get("value"), value):
                continue
            metric_period = metric.get("reporting_period") or item.get("reporting_period")
            if period and metric_period and _period_digits(period) != _period_digits(metric_period):
                continue
            if metric.get("actual_estimated") and metric["actual_estimated"] != basis:
                continue
            if boundary and metric.get("boundary") and metric["boundary"] != boundary:
                continue
            if metric.get("unit") and units_compatible(metric["unit"], unit):
                return True
        if unit.casefold() in item.get("content", "").casefold():
            return True
    return False


def _verify_calculations(state):
    state.setdefault("calculation_results", [])
    evidence_by_id = {item["id"]: item for item in state.get("evidence", [])}
    for calculation in state.get("calculation_results", []):
        inputs = calculation["inputs"]
        cited = [
            evidence_by_id[item_id]
            for item_id in calculation.get("evidence_ids", [])
            if item_id in evidence_by_id
        ]
        reasons = []
        if len(cited) != len(set(calculation.get("evidence_ids", []))):
            reasons.append("One or more cited calculation evidence IDs are invalid.")
        measurements = [(inputs["value"], inputs["unit"])]
        if inputs.get("calculation_type") == "intensity":
            measurements.append((inputs["denominator_value"], inputs["denominator_unit"]))
        for value, unit in measurements:
            if cited and not _calculation_source_matches(cited, value, unit, inputs):
                reasons.append(
                    f"No cited source confirms input {value} {unit} for the selected period and boundary."
                )
        if inputs.get("reporting_period") and state.get("reporting_period"):
            if _period_digits(inputs["reporting_period"]) != _period_digits(state["reporting_period"]):
                reasons.append("Calculation reporting period does not match the workflow period.")
        try:
            if inputs.get("calculation_type") == "intensity":
                verified_result, _, verified_unit = calculate_intensity(
                    inputs["value"],
                    inputs["unit"],
                    inputs["denominator_value"],
                    inputs["denominator_unit"],
                    inputs["output_unit"],
                )
            else:
                verified_result, _ = calculate_emissions(
                    inputs["value"],
                    inputs["unit"],
                    inputs["emission_factor"],
                    inputs["factor_input_unit"],
                    calculation["unit"],
                )
                verified_unit = calculation["unit"]
            if not math.isclose(
                verified_result,
                calculation["result"],
                rel_tol=1e-12,
                abs_tol=1e-12,
            ) or verified_unit != calculation["unit"]:
                reasons.append("Stored calculation result does not reproduce from its recorded inputs.")
        except (KeyError, TypeError, ValueError) as error:
            reasons.append(f"Calculation could not be reproduced: {error}")
        calculation["verification_status"] = "needs_review" if reasons else "verified"
        calculation["verification"] = (
            "; ".join(dict.fromkeys(reasons))
            if reasons
            else "Calculation reproduced; cited inputs, units, and reporting period were verified."
        )


def _verify(state):
    evidence_by_id = {item["id"]: item for item in state["evidence"]}
    conflicts = []
    for answer in state.get("answers", []):
        cited = [evidence_by_id[item] for item in answer["evidence_ids"] if item in evidence_by_id]
        candidates = state.get("retrieved", {}).get(answer["question_id"], cited)
        metric_values = {}
        for item in candidates:
            for metric in item.get("metrics", []):
                key = (
                    metric["metric"].casefold().strip(),
                    metric.get("reporting_period"),
                    metric.get("facility"),
                )
                signature = (
                    str(metric["value"]),
                    (metric.get("unit") or "").casefold().strip(),
                    metric.get("facility"),
                    metric.get("boundary"),
                    metric.get("actual_estimated"),
                )
                metric_values.setdefault(key, {}).setdefault(signature, set()).add(item["id"])
        for signatures in metric_values.values():
            evidence_ids = sorted(
                {item_id for sources in signatures.values() for item_id in sources}
            )
            if len(signatures) > 1 and len(evidence_ids) > 1:
                conflicts.append(
                    {
                        "question_id": answer["question_id"],
                        "evidence_ids": evidence_ids,
                        "reason": "The same detected metric, period, unit, and facility have different source values; human review is required.",
                    }
                )
                answer["status"] = "needs_review"
                answer["verification"] = "Potential metric conflict detected; human review required."
        if answer["answer"] and len(cited) != len(answer["evidence_ids"]):
            answer["status"] = "needs_review"
            answer["verification"] = "One or more cited evidence records are missing."
        elif answer["answer"] and not cited:
            answer["status"] = "needs_review"
            answer["verification"] = "Answer has no valid supporting evidence."
        elif answer["answer"]:
            cited_values = set.union(*(_numeric_tokens(item["content"]) for item in cited)) if cited else set()
            if _numeric_tokens(answer["answer"]) - cited_values:
                answer["status"] = "needs_review"
                answer["verification"] = "Numeric answer values were not found in the cited source text."
    state["conflicts"] = conflicts
    _verify_calculations(state)
    return state


def _report(state):
    evidence_by_id = {item["id"]: item for item in state.get("evidence", [])}
    answers = []
    for answer in state["answers"]:
        evidence_refs = [
            {
                "id": item_id,
                "filename": evidence_by_id[item_id].get("filename"),
                "source_ref": evidence_by_id[item_id].get("source_ref"),
            }
            for item_id in answer.get("evidence_ids", [])
            if item_id in evidence_by_id
        ]
        answers.append({**answer, "evidence_refs": evidence_refs})
    state["report"] = {
        "objective": state["objective"],
        "company": state.get("company") or None,
        "reporting_period": state.get("reporting_period") or None,
        "answers": answers,
        "calculations": state.get("calculation_results", []),
        "conflicts": state["conflicts"],
        "compliance_findings": state["compliance_findings"],
        "calculation_note": state.get("calculation_note", ""),
        "evidence_count": len(state["evidence"]),
        "generated_at": utc_now(),
    }
    return state


def _registered_agents():
    specs = [
        ("orchestrator", "Orchestrator Agent", "Coordinates resumable workflow steps.", _orchestrate, OrchestratorOutput),
        ("planner", "Planner Agent", "Builds an execution plan from the objective and questionnaire.", _plan, PlannerOutput),
        ("research", "Research Agent", "Identifies question coverage gaps before external research.", _research, ResearchOutput),
        ("web_search", "Web Search Agent", "Searches Brave for uncovered questions and includes explicit URLs.", _web_search, WebSearchOutput),
        ("web_scraping", "Web Scraping Agent", "Fetches permitted public URLs and records retrieval metadata.", _web_scrape, WebScrapingOutput),
        ("document_extraction", "Document Extraction Agent", "Summarizes uploaded source-addressable evidence and metrics.", _document_extraction, DocumentExtractionOutput),
        ("esg_mapping", "ESG Mapping Agent", "Maps questionnaire questions to cited evidence.", _map_questions, MappingOutput),
        ("rag", "RAG Agent", "Ranks company- and period-filtered evidence candidates.", _rag, RagOutput),
        ("calculation", "Calculation Agent", "Documents deterministic calculation inputs and results.", _calculate, CalculationOutput),
        ("compliance", "Compliance Agent", "Separates missing disclosures from assessed non-compliance.", _compliance, ComplianceOutput),
        ("verification", "Verification Agent", "Validates evidence references and flags conflicts.", _verify, VerificationOutput),
        ("report_generation", "Report Generation Agent", "Builds an auditable workflow report.", _report, ReportOutput),
    ]
    return {
        agent_id: Agent(
            id=agent_id,
            name=name,
            description=description,
            input_model=AgentInput,
            output_model=output_model,
            tools=(),
            runner=runner,
        )
        for agent_id, name, description, runner, output_model in specs
    }


REGISTRY = _registered_agents()
