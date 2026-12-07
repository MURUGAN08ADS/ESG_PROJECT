from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    workflow_id: str = ""
    objective: str = ""
    questionnaire_id: str = ""
    company: str | None = None
    reporting_period: str | None = None
    questions: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    completed_agents: list[str] = Field(default_factory=list)


class OrchestratorOutput(BaseModel):
    orchestration: dict[str, Any]


class PlannerOutput(BaseModel):
    plan: list[str]


class ResearchOutput(BaseModel):
    research: dict[str, Any]
    coverage_gaps: list[dict[str, str]]


class WebSearchOutput(BaseModel):
    public_urls: list[str]
    web_search_results: list[dict[str, str]]
    web_search_status: str


class WebScrapingOutput(BaseModel):
    web_evidence: list[dict[str, str]]
    web_errors: list[dict[str, str]]


class DocumentExtractionOutput(BaseModel):
    extraction_summary: dict[str, int]


class RagOutput(BaseModel):
    retrieved: dict[str, list[dict[str, Any]]]


class MappingOutput(BaseModel):
    answers: list[dict[str, Any]]
    llm_calls: list[dict[str, Any]]


class CalculationOutput(BaseModel):
    calculation_note: str
    calculation_results: list[dict[str, Any]]


class ComplianceOutput(BaseModel):
    compliance_findings: list[dict[str, str]]


class VerificationOutput(BaseModel):
    answers: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    calculation_results: list[dict[str, Any]]


class ReportOutput(BaseModel):
    report: dict[str, Any]
