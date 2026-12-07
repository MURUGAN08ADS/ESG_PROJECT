from app.evaluation import evaluate_answers, extraction_accuracy


def test_evaluation_reports_measured_ratios_and_empty_denominators():
    extraction = extraction_accuracy(
        [{"source": "report.pdf", "field": "Scope 1", "value": "1250 tCO2e"}],
        [{"source": "report.pdf", "field": "Scope 1", "value": "1,250 tCO2e"}],
    )
    assert extraction == {"correct": 1, "total": 1, "accuracy": 1.0}
    empty = extraction_accuracy([], [])
    assert empty["accuracy"] is None


def test_answer_evaluation_requires_valid_evidence_and_passed_verification():
    metrics = evaluate_answers(
        [{"question": "Scope 1?", "answer": "100 tCO2e"}],
        [
            {
                "question": "Scope 1?",
                "answer": "100 tCO2e",
                "evidence_ids": ["ev-1"],
                "status": "draft",
            },
            {
                "question": "Scope 2?",
                "answer": "",
                "evidence_ids": ["missing"],
                "status": "needs_review",
            },
        ],
        {"ev-1"},
    )
    assert metrics["auto_fill_accuracy"]["accuracy"] == 1
    assert metrics["evidence_coverage"]["accuracy"] == 0.5
    assert metrics["validation_pass_rate"]["accuracy"] == 0.5
