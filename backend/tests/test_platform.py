import asyncio
import io
import json
from dataclasses import replace
from uuid import uuid4

import pytest
import httpx
from fastapi.testclient import TestClient
from docx import Document
from openpyxl import Workbook, load_workbook
import pymupdf

from app import database
from app.extraction import _extract_pdf_table_rows, extract, extract_metrics
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "esg.sqlite3")
    monkeypatch.setattr(database, "UPLOAD_DIR", tmp_path / "uploads")
    database.initialize()
    with TestClient(app) as test_client:
        yield test_client


def test_upload_questionnaire_run_and_export_are_evidence_backed(client, monkeypatch):
    from app import agents

    async def map_answer(question, evidence):
        assert question.startswith("What were Scope 1")
        return {
            "answer": "1,250 tCO2e",
            "evidence_ids": [evidence[0]["id"]],
            "confidence": 0.95,
        }

    monkeypatch.setattr(agents, "map_answer", map_answer)
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("emissions.txt", b"Scope 1 emissions were 1,250 tCO2e for FY2025.", "text/plain")},
    )
    assert upload.status_code == 201
    document = upload.json()
    extracted_metrics = client.get("/api/metrics").json()
    assert extracted_metrics[0]["metric"] == "Scope 1 emissions"
    assert extracted_metrics[0]["value"] == "1250"
    assert extracted_metrics[0]["reporting_period"] == "2025"

    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "FY2025", "questions": ["What were Scope 1 emissions for FY2025?"]},
    )
    assert questionnaire.status_code == 201
    result = client.post(
        "/api/workflows/start",
        json={
            "objective": "Prepare the FY2025 report",
            "questionnaire_id": questionnaire.json()["id"],
            "document_ids": [document["id"]],
        },
    )
    assert result.status_code == 200
    assert result.json()["status"] == "completed", result.json()
    workflow_id = result.json()["id"]
    detail = client.get(f"/api/workflows/{workflow_id}").json()
    assert len(detail["agent_runs"]) == 12
    assert all(
        run["status"] in {"completed", "skipped", "awaiting_review"}
        for run in detail["agent_runs"]
    )
    run_by_agent = {run["agent_id"]: run for run in detail["agent_runs"]}
    assert run_by_agent["web_search"]["status"] == "skipped"
    assert run_by_agent["web_scraping"]["status"] == "skipped"
    assert run_by_agent["planner"]["output"]["planned_task_count"] == 4
    assert run_by_agent["document_extraction"]["output"]["evidence_count"] == 1
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    async def read_checkpoint():
        async with AsyncSqliteSaver.from_conn_string(str(database.CHECKPOINT_DATABASE_PATH)) as saver:
            return await saver.aget_tuple({"configurable": {"thread_id": workflow_id}})

    checkpoint = asyncio.run(read_checkpoint())
    assert checkpoint is not None
    assert checkpoint.checkpoint["channel_values"]["completed_agents"][-1] == "report_generation"
    assert detail["answers"][0]["answer"] == "1,250 tCO2e"
    assert detail["answers"][0]["status"] == "draft"
    assert detail["answers"][0]["evidence_ids"]
    report_id = detail["state"]["report_id"]
    report = client.get(f"/api/reports/{report_id}/download?format=json")
    assert report.json()["reporting_period"] is None
    assert report.json()["answers"][0]["evidence_refs"][0]["source_ref"] == "line:1"

    assert client.get(f"/api/reports/{report_id}/download?format=json").status_code == 200
    xlsx = client.get(f"/api/reports/{report_id}/download?format=xlsx")
    assert xlsx.status_code == 200
    assert xlsx.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    pdf = client.get(f"/api/reports/{report_id}/download?format=pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"

    answer_id = detail["answers"][0]["id"]
    approved = client.post(
        f"/api/answers/{answer_id}/review",
        json={"action": "approve", "answer": "1,250 tCO2e"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert client.get("/api/approvals").json()[0]["action"] == "approve"


def test_missing_hosted_provider_leaves_answer_blank(client, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("report.txt", b"Energy consumption was 500 kWh.", "text/plain")},
    )
    form = client.post(
        "/api/questionnaires",
        json={"name": "Energy", "questions": ["What was energy consumption?"]},
    ).json()
    run = client.post(
        "/api/workflows/start",
        json={
            "objective": "Prepare the report",
            "questionnaire_id": form["id"],
            "document_ids": [upload.json()["id"]],
        },
    )
    answer = client.get(f"/api/workflows/{run.json()['id']}").json()["answers"][0]
    assert answer["answer"] == ""
    assert answer["evidence_ids"] == []
    assert answer["status"] == "unanswered"


def test_identical_document_copies_are_not_separate_evidence(client, monkeypatch):
    from app import agents

    evidence_counts = []

    async def map_answer(question, evidence):
        evidence_counts.append(len(evidence))
        return {
            "answer": "500 kWh",
            "evidence_ids": [evidence[0]["id"]],
            "confidence": 0.9,
        }

    monkeypatch.setattr(agents, "map_answer", map_answer)
    contents = b"Electricity consumption: 500 kWh in FY2025."
    first = client.post(
        "/api/documents/upload",
        files={"file": ("source-a.txt", contents, "text/plain")},
    ).json()
    second = client.post(
        "/api/documents/upload",
        files={"file": ("source-b.txt", contents, "text/plain")},
    ).json()
    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Energy", "questions": ["What was electricity consumption?"]},
    ).json()
    run = client.post(
        "/api/workflows/start",
        json={
            "objective": "Prepare the FY2025 report",
            "questionnaire_id": questionnaire["id"],
            "document_ids": [first["id"], second["id"]],
        },
    )
    assert run.json()["status"] == "completed"
    assert evidence_counts == [1]


def test_calculation_is_deterministic_and_factor_is_recorded(client):
    response = client.post(
        "/api/calculations",
        json={
            "metric": "Diesel emissions",
            "input_value": 50000,
            "input_unit": "litre",
            "emission_factor": 0.00268,
            "output_unit": "tCO2e",
            "factor_source": "Test factor source",
            "factor_version": "2025.1",
        },
    )
    assert response.status_code == 201
    assert response.json()["result"] == pytest.approx(134)
    stored = client.get("/api/calculations").json()[0]
    assert stored["factor_source"] == "Test factor source"
    assert stored["factor_version"] == "2025.1"


def test_calculation_converts_units_and_rejects_incompatible_units(client):
    converted = client.post(
        "/api/calculations",
        json={
            "metric": "Diesel emissions",
            "input_value": 1000,
            "input_unit": "kg",
            "factor_input_unit": "tonne",
            "emission_factor": 2,
            "output_unit": "tCO2e",
            "factor_source": "Verified factor",
            "factor_version": "2025",
        },
    )
    assert converted.status_code == 201
    assert converted.json()["result"] == pytest.approx(2)
    assert "converted to 1.0 tonne" in converted.json()["formula"]

    incompatible = client.post(
        "/api/calculations",
        json={
            "metric": "Invalid conversion",
            "input_value": 1,
            "input_unit": "kg",
            "factor_input_unit": "liter",
            "emission_factor": 1,
            "output_unit": "tCO2e",
            "factor_source": "Source",
            "factor_version": "2025",
        },
    )
    assert incompatible.status_code == 422


def test_intensity_calculation_uses_emissions_and_denominator_units(client):
    response = client.post(
        "/api/calculations",
        json={
            "metric": "Emissions intensity",
            "input_value": 1000,
            "input_unit": "kgCO2e",
            "output_unit": "tCO2e",
            "calculation_type": "intensity",
            "denominator_value": 1000000,
            "denominator_unit": "USD",
        },
    )
    assert response.status_code == 201
    assert response.json()["result"] == pytest.approx(0.000001)
    assert response.json()["unit"] == "tCO2e / USD"


def test_workflow_calculates_verifies_and_reports_cited_emissions(client):
    document = client.post(
        "/api/documents/upload",
        data={"company": "Acme", "reporting_period": "FY2025"},
        files={
            "file": (
                "energy.txt",
                b"Electricity consumption was 1000 kWh; purchased goods totalled 500 kg; intensity numerator was 2 tCO2e and revenue was 1 USD for FY2025.",
                "text/plain",
            )
        },
    ).json()
    evidence = client.get(
        "/api/evidence", params={"document_id": document["id"]}
    ).json()
    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Emissions", "questions": ["What was electricity use?"]},
    ).json()

    run = client.post(
        "/api/workflows/start",
        json={
            "objective": "Calculate FY2025 Scope 2 emissions",
            "questionnaire_id": questionnaire["id"],
            "document_ids": [document["id"]],
            "company": "Acme",
            "reporting_period": "FY2025",
            "calculation_inputs": [
                {
                    "metric": "Scope 2 electricity emissions",
                    "calculation_type": "scope_2",
                    "input_value": 1000,
                    "input_unit": "kWh",
                    "emission_factor": 2,
                    "factor_input_unit": "MWh",
                    "output_unit": "tCO2e",
                    "factor_source": "Documented test factor",
                    "factor_version": "2025.1",
                    "actual_estimated": "actual",
                    "reporting_period": "FY2025",
                    "evidence_ids": [evidence[0]["id"]],
                },
                {
                    "metric": "Scope 3 purchased goods emissions",
                    "calculation_type": "scope_3",
                    "scope_3_category": "Category 1",
                    "input_value": 500,
                    "input_unit": "kg",
                    "emission_factor": 0.001,
                    "factor_input_unit": "kg",
                    "output_unit": "tCO2e",
                    "factor_source": "Documented test factor",
                    "factor_version": "2025.1",
                    "actual_estimated": "estimated",
                    "reporting_period": "FY2025",
                    "evidence_ids": [evidence[0]["id"]],
                },
                {
                    "metric": "Emissions intensity",
                    "calculation_type": "intensity",
                    "input_value": 2,
                    "input_unit": "tCO2e",
                    "output_unit": "tCO2e",
                    "denominator_value": 1,
                    "denominator_unit": "USD",
                    "reporting_period": "FY2025",
                    "evidence_ids": [evidence[0]["id"]],
                },
            ],
        },
    )

    assert run.status_code == 200, run.text
    detail = client.get(f"/api/workflows/{run.json()['id']}").json()
    calculation = detail["state"]["calculation_results"][0]
    assert calculation["result"] == pytest.approx(2)
    assert calculation["verification_status"] == "verified"
    assert calculation["evidence_refs"][0]["source_ref"] == "line:1"
    calculations = detail["state"]["calculation_results"]
    assert [item["verification_status"] for item in calculations] == ["verified"] * 3
    assert calculations[1]["result"] == pytest.approx(0.5)
    assert calculations[1]["inputs"]["scope_3_category"] == "Category 1"
    assert calculations[2]["result"] == pytest.approx(2)
    assert calculations[2]["unit"] == "tCO2e / USD"
    assert detail["state"]["report"]["calculations"][0]["result"] == pytest.approx(2)

    from app.agents import _verify_calculations
    from app.workflow import _persist_calculation_results

    tampered = dict(calculation, result=calculation["result"] + 1)
    replay_state = {
        "evidence": detail["state"]["evidence"],
        "reporting_period": "FY2025",
        "calculation_results": [tampered],
    }
    _verify_calculations(replay_state)
    assert tampered["verification_status"] == "needs_review"
    _persist_calculation_results(run.json()["id"], detail["state"])

    stored = client.get("/api/calculations").json()
    assert sum(item["workflow_id"] == run.json()["id"] for item in stored) == 3
    workflow_calculation = next(
        item
        for item in stored
        if item["workflow_id"] == run.json()["id"]
        and item["metric"] == "Scope 2 electricity emissions"
    )
    assert workflow_calculation["status"] == "verified"
    assert workflow_calculation["factor_source"] == "Documented test factor"
    report_id = detail["state"]["report_id"]
    exported = client.get(f"/api/reports/{report_id}/download?format=xlsx")
    assert exported.status_code == 200
    workbook = load_workbook(io.BytesIO(exported.content), data_only=True)
    assert "Calculations" in workbook.sheetnames
    assert workbook["Calculations"]["A2"].value == "Scope 2 electricity emissions"


def test_workflow_rejects_calculation_inputs_without_selected_source_evidence(client):
    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Emissions", "questions": ["What were emissions?"]},
    ).json()
    response = client.post(
        "/api/workflows/start",
        json={
            "objective": "Calculate emissions",
            "questionnaire_id": questionnaire["id"],
            "calculation_inputs": [
                {
                    "metric": "Scope 1 emissions",
                    "input_value": 100,
                    "input_unit": "litre",
                    "emission_factor": 0.002,
                    "factor_source": "Documented source",
                    "factor_version": "2025",
                }
            ],
        },
    )
    assert response.status_code == 422
    assert "selected source documents" in response.json()["detail"]


def test_workflow_rejects_unsourced_factors_and_numeric_inputs(client):
    document = client.post(
        "/api/documents/upload",
        data={"company": "Acme", "reporting_period": "FY2025"},
        files={
            "file": (
                "energy.txt",
                b"Electricity consumption was 1000 kWh for FY2025.",
                "text/plain",
            )
        },
    ).json()
    evidence = client.get(
        "/api/evidence", params={"document_id": document["id"]}
    ).json()
    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Emissions", "questions": ["What were emissions?"]},
    ).json()
    base_input = {
        "metric": "Scope 2 electricity emissions",
        "input_value": 1000,
        "input_unit": "kWh",
        "output_unit": "tCO2e",
        "reporting_period": "FY2025",
        "evidence_ids": [evidence[0]["id"]],
    }
    request = {
        "objective": "Calculate FY2025 emissions",
        "questionnaire_id": questionnaire["id"],
        "document_ids": [document["id"]],
        "company": "Acme",
        "reporting_period": "FY2025",
    }
    missing_factor = client.post(
        "/api/workflows/start",
        json={**request, "calculation_inputs": [base_input]},
    )
    assert missing_factor.status_code == 422
    assert "sourced, versioned emission factor" in missing_factor.json()["detail"]

    unsupported_value = client.post(
        "/api/workflows/start",
        json={
            **request,
            "calculation_inputs": [
                {
                    **base_input,
                    "input_value": 1001,
                    "emission_factor": 2,
                    "factor_input_unit": "MWh",
                    "factor_source": "Documented test factor",
                    "factor_version": "2025.1",
                }
            ],
        },
    )
    assert unsupported_value.status_code == 422
    assert "not supported by its cited evidence" in unsupported_value.json()["detail"]


def test_workflow_requires_selected_document_metadata_to_match_filters(client):
    document = client.post(
        "/api/documents/upload",
        data={"company": "Acme", "reporting_period": "FY2025"},
        files={"file": ("source.txt", b"Water withdrawal was 400 cubic metres.", "text/plain")},
    )
    assert document.status_code == 201
    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Water", "questions": ["What was water withdrawal?"]},
    ).json()
    mismatch = client.post(
        "/api/workflows/start",
        json={
            "objective": "Prepare water disclosure",
            "questionnaire_id": questionnaire["id"],
            "document_ids": [document.json()["id"]],
            "company": "Other",
            "reporting_period": "FY2025",
        },
    )
    assert mismatch.status_code == 422
    matched = client.post(
        "/api/workflows/start",
        json={
            "objective": "Prepare water disclosure",
            "questionnaire_id": questionnaire["id"],
            "document_ids": [document.json()["id"]],
            "company": "Acme",
            "reporting_period": "FY2025",
        },
    )
    assert matched.status_code == 200
    detail = client.get(f"/api/workflows/{matched.json()['id']}").json()
    assert len(detail["state"]["evidence"]) == 1
    assert detail["state"]["evidence"][0]["company"] == "Acme"
    assert detail["state"]["evidence"][0]["reporting_period"] == "FY2025"


def test_agent_registry_has_twelve_components(client):
    response = client.get("/api/agents")
    assert response.status_code == 200
    assert len(response.json()) == 12
    assert len({agent["id"] for agent in response.json()}) == 12
    schemas = {agent["id"]: agent for agent in response.json()}
    assert "plan" in schemas["planner"]["output_schema"]["properties"]
    assert "coverage_gaps" in schemas["research"]["output_schema"]["properties"]
    assert schemas["planner"]["output_schema"] != schemas["research"]["output_schema"]


def test_excel_and_word_extraction_keep_source_references(tmp_path):
    workbook_path = tmp_path / "energy.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Utilities"
    workbook.create_sheet("Overview")
    sheet["A1"] = "Electricity"
    sheet["B1"] = "=50000+2000"
    sheet.sheet_state = "hidden"
    workbook.save(workbook_path)
    workbook.close()
    excel_chunks = extract(workbook_path)
    assert any("sheet:Utilities/row:1 (hidden)" == reference for reference, _ in excel_chunks)
    assert any("formula: =50000+2000" in text for _, text in excel_chunks)

    document_path = tmp_path / "safety.docx"
    document = Document()
    document.add_paragraph("Recordable incident rate: 1.2")
    document.save(document_path)
    word_chunks = extract(document_path)
    assert word_chunks == [("paragraph:1", "Recordable incident rate: 1.2")]

    pdf_path = tmp_path / "sustainability.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Energy use: 500 kWh")
    pdf.save(pdf_path)
    pdf.close()
    assert extract(pdf_path) == [("page:1", "Energy use: 500 kWh")]


def test_pdf_table_rows_normalize_periods_labels_and_scope_subcategories():
    class Table:
        bbox = (0, 100, 100, 200)

        def extract(self):
            return [
                ["Metric", "FY22", "FY23"],
                ["Scope 1", "100", "110"],
                ["Scope 2", None, None],
                ["Location-based", "200", "210"],
                ["Market-based", "180", "190"],
                ["Total emissions Note 1 200", None, "190"],
                ["Total water discharges2,3", None, "50"],
            ]

    class Page:
        def find_tables(self):
            return type("Tables", (), {"tables": [Table()]})()

        def get_text(self, kind):
            assert kind == "blocks"
            return [(0, 80, 100, 90, "Table 6 Energy use (MWh)")]

    rows = _extract_pdf_table_rows(Page(), 3)
    metrics = [extract_metrics(text)[0] for _, text in rows]
    assert metrics[0]["metric"] == "Scope 1"
    assert metrics[0]["unit"] == "MWh"
    assert metrics[0]["reporting_period"] == "FY2022"
    assert metrics[1]["value"] == "110"
    assert metrics[1]["reporting_period"] == "FY2023"
    assert {item["metric"] for item in metrics[2:6]} == {
        "Scope 2 - Location-based",
        "Scope 2 - Market-based",
    }
    assert metrics[6]["metric"] == "Total emissions"
    assert metrics[7]["metric"] == "Total water discharges"


def test_extraction_evaluation_matches_metrics_and_source_references():
    from app.evaluation import extraction_accuracy

    expected = [
        {
            "source": "Microsoft ESG report",
            "metric": "Scope 1",
            "value": "144,960",
            "reporting_period": "FY2023",
            "reference": "page:3/table:1/row:2/column:4",
        }
    ]
    extracted = [
        {
            "filename": "microsoft-esg-report.pdf",
            "metric": "Scope 1",
            "value": "144960",
            "reporting_period": "2023",
            "source_ref": "page:3/table:1/row:2/column:4",
        }
    ]
    assert extraction_accuracy(expected, extracted) == {
        "correct": 1,
        "total": 1,
        "accuracy": 1.0,
    }


def test_extraction_evaluation_file_reads_ground_truth_csv(tmp_path):
    from app.evaluation import evaluate_extraction_file

    source_path = tmp_path / "report.txt"
    source_path.write_text("Energy consumption was 500 MWh in FY2023.", encoding="utf-8")
    ground_truth_path = tmp_path / "ground-truth.csv"
    ground_truth_path.write_text(
        "source,metric,value,unit,reporting_period,reference\n"
        "Example report,Energy consumption,500,MWh,FY2023,line:1\n",
        encoding="utf-8",
    )
    assert evaluate_extraction_file(source_path, ground_truth_path) == {
        "correct": 1,
        "total": 1,
        "accuracy": 1.0,
    }


def test_brave_search_skips_without_key_and_parses_api_results(monkeypatch):
    from app import search

    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    assert asyncio.run(search.brave_search("Scope 1 emissions")) == []

    requests = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "web": {
                    "results": [
                        {"url": "https://example.com/report", "title": "Report", "description": "Data"},
                        {"title": "Missing URL"},
                    ]
                }
            }

    class Client:
        def __init__(self, **kwargs):
            assert kwargs == {"timeout": 20, "follow_redirects": False}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            requests.append((url, kwargs))
            return Response()

    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")
    monkeypatch.setattr(search.httpx, "AsyncClient", Client)
    results = asyncio.run(search.brave_search("Scope 1 emissions", limit=3))

    assert results == [
        {
            "url": "https://example.com/report",
            "title": "Report",
            "description": "Data",
        }
    ]
    assert requests[0][1]["params"] == {"q": "Scope 1 emissions", "count": 3}
    assert requests[0][1]["headers"]["X-Subscription-Token"] == "test-key"


def test_workflow_can_resume_failed_agent_from_checkpoint(client, monkeypatch):
    from app.agents import REGISTRY

    document = client.post(
        "/api/documents/upload",
        files={"file": ("source.txt", b"Water withdrawal was 400 cubic metres.", "text/plain")},
    ).json()
    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Water", "questions": ["What was water withdrawal?"]},
    ).json()
    original_runner = REGISTRY["esg_mapping"].runner

    async def fail_mapping(state):
        raise RuntimeError("temporary provider interruption")

    monkeypatch.setitem(
        REGISTRY,
        "esg_mapping",
        replace(REGISTRY["esg_mapping"], runner=fail_mapping),
    )
    run = client.post(
        "/api/workflows/start",
        json={
            "objective": "Prepare water disclosure",
            "questionnaire_id": questionnaire["id"],
            "document_ids": [document["id"]],
        },
    ).json()
    failed = client.get(f"/api/workflows/{run['id']}").json()
    assert failed["status"] == "failed"
    assert failed["checkpoint"] == "esg_mapping"
    assert failed["state"]["completed_agents"][-1] == "rag"

    monkeypatch.setitem(
        REGISTRY,
        "esg_mapping",
        replace(REGISTRY["esg_mapping"], runner=original_runner),
    )
    resumed = client.post(f"/api/workflows/{run['id']}/resume")
    assert resumed.json()["status"] == "completed"
    history = client.get(f"/api/workflows/{run['id']}").json()["agent_runs"]
    mapping_runs = [item for item in history if item["agent_id"] == "esg_mapping"]
    assert [item["status"] for item in mapping_runs] == ["failed", "completed"]
    assert mapping_runs[1]["retry_count"] == 1


def test_workflow_retries_transient_agent_failure(client, monkeypatch):
    from app.agents import REGISTRY

    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Emissions", "questions": ["What were Scope 1 emissions?"]},
    ).json()
    original_runner = REGISTRY["planner"].runner
    attempts = 0

    def fail_once(state):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("temporary connection failure")
        return original_runner(state)

    monkeypatch.setitem(
        REGISTRY,
        "planner",
        replace(REGISTRY["planner"], runner=fail_once),
    )
    run = client.post(
        "/api/workflows/start",
        json={
            "objective": "Prepare the report",
            "questionnaire_id": questionnaire["id"],
            "document_ids": [],
        },
    )

    assert run.status_code == 200, run.text
    assert run.json()["status"] == "completed"
    assert attempts == 2
    detail = client.get(f"/api/workflows/{run.json()['id']}").json()
    planner_runs = [
        item for item in detail["agent_runs"] if item["agent_id"] == "planner"
    ]
    assert [item["status"] for item in planner_runs] == ["failed", "completed"]
    assert planner_runs[-1]["retry_count"] == 1


def test_legacy_state_machine_checkpoint_migrates_to_langgraph(client):
    document = client.post(
        "/api/documents/upload",
        files={"file": ("source.txt", b"Water withdrawal was 400 cubic metres.", "text/plain")},
    ).json()
    questionnaire = client.post(
        "/api/questionnaires",
        json={"name": "Water", "questions": ["What was water withdrawal?"]},
    ).json()
    with database.db() as connection:
        question = connection.execute(
            "SELECT id, question, position FROM questions WHERE questionnaire_id=?",
            (questionnaire["id"],),
        ).fetchone()
        evidence = connection.execute(
            "SELECT id, source_ref, content, content_hash FROM evidence WHERE document_id=?",
            (document["id"],),
        ).fetchone()
        state = {
            "workflow_id": str(uuid4()),
            "objective": "Prepare water disclosure",
            "questionnaire_id": questionnaire["id"],
            "document_ids": [document["id"]],
            "questions": [dict(question)],
            "evidence": [dict(evidence)],
            "completed_agents": ["orchestrator", "planner"],
            "answers": [],
            "conflicts": [],
            "compliance_findings": [],
            "plan": ["Legacy saved plan"],
        }
        workflow_id = state["workflow_id"]
        connection.execute(
            """INSERT INTO workflows(
                   id, objective, questionnaire_id, status, checkpoint, state_json, created_at, updated_at
               ) VALUES (?, ?, ?, 'failed', 'planner', ?, '2026-01-01', '2026-01-01')""",
            (
                workflow_id,
                state["objective"],
                questionnaire["id"],
                json.dumps(state),
            ),
        )

    resumed = client.post(f"/api/workflows/{workflow_id}/resume")
    assert resumed.json()["status"] == "completed", resumed.json()
    detail = client.get(f"/api/workflows/{workflow_id}").json()
    assert detail["state"]["completed_agents"][-1] == "report_generation"
    assert detail["state"]["plan"] == ["Legacy saved plan"]
    assert all(
        run["agent_id"] not in {"orchestrator", "planner"}
        for run in detail["agent_runs"]
    )


def test_conflict_verifier_flags_different_source_values():
    from app.agents import REGISTRY

    state = {
        "evidence": [
            {
                "id": "a",
                "content": "Electricity consumption: 50,000 kWh",
                "metrics": [
                    {
                        "metric": "Electricity consumption",
                        "value": "50000",
                        "unit": "kWh",
                        "reporting_period": "2025",
                        "facility": None,
                    }
                ],
            },
            {
                "id": "b",
                "content": "Electricity consumption: 55,000 kWh",
                "metrics": [
                    {
                        "metric": "Electricity consumption",
                        "value": "55000",
                        "unit": "kWh",
                        "reporting_period": "2025",
                        "facility": None,
                    }
                ],
            },
        ],
        "answers": [
            {
                "question_id": "q",
                "answer": "50,000 kWh",
                "evidence_ids": ["a"],
                "status": "draft",
            }
        ],
        "retrieved": {},
    }
    state["retrieved"] = {"q": state["evidence"]}
    REGISTRY["verification"].runner(state)
    assert state["answers"][0]["status"] == "needs_review"
    assert state["conflicts"][0]["evidence_ids"] == ["a", "b"]


def test_conflict_verifier_flags_unit_boundary_and_basis_mismatches():
    from app.agents import REGISTRY

    evidence = [
        {
            "id": "a",
            "content": "Scope 1 emissions were 50 tCO2e",
            "metrics": [
                {
                    "metric": "Scope 1 emissions",
                    "value": "50",
                    "unit": "tCO2e",
                    "reporting_period": "2025",
                    "boundary": "operational",
                    "actual_estimated": "actual",
                }
            ],
        },
        {
            "id": "b",
            "content": "Scope 1 emissions were estimated at 50,000 kgCO2e",
            "metrics": [
                {
                    "metric": "Scope 1 emissions",
                    "value": "50000",
                    "unit": "kgCO2e",
                    "reporting_period": "2025",
                    "boundary": "organizational",
                    "actual_estimated": "estimated",
                }
            ],
        },
    ]
    state = {
        "evidence": evidence,
        "answers": [
            {
                "question_id": "q",
                "answer": "50 tCO2e",
                "evidence_ids": ["a"],
                "status": "draft",
            }
        ],
        "retrieved": {"q": evidence},
    }
    REGISTRY["verification"].runner(state)
    assert state["answers"][0]["status"] == "needs_review"
    assert state["conflicts"][0]["evidence_ids"] == ["a", "b"]
