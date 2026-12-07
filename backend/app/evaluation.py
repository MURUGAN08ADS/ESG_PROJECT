import argparse
import csv
import re
from collections.abc import Iterable
from pathlib import Path

from .extraction import extract, extract_metrics


def _normalize(value):
    normalized = re.sub(r"\s+", " ", str(value or "")).strip().casefold()
    return re.sub(r"(?<=\d),(?=\d)", "", normalized)


def _ratio(correct: int, total: int):
    return {
        "correct": correct,
        "total": total,
        "accuracy": correct / total if total else None,
    }


def _period(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 2:
        return f"20{digits}"
    return digits


def _extraction_key(item):
    source = item.get("reference") or item.get("source_ref") or item.get("source")
    metric = item.get("metric") or item.get("field")
    return (
        _normalize(source),
        _normalize(metric),
        _period(item.get("reporting_period")),
    )


def extraction_accuracy(expected: Iterable[dict], extracted: Iterable[dict]):
    actual = {
        _extraction_key(item): {
            "value": _normalize(item.get("value")),
            "unit": _normalize(item.get("unit")),
        }
        for item in extracted
    }
    expected_items = list(expected)
    correct = sum(
        (actual_item := actual.get(_extraction_key(item))) is not None
        and actual_item["value"] == _normalize(item.get("value"))
        and (
            not item.get("unit")
            or actual_item["unit"] == _normalize(item.get("unit"))
        )
        for item in expected_items
    )
    return _ratio(correct, len(expected_items))


def evaluate_extraction_file(source_path: Path, ground_truth_path: Path):
    with ground_truth_path.open(encoding="utf-8-sig", newline="") as stream:
        expected = list(csv.DictReader(stream))
    extracted = []
    for source_ref, content in extract(source_path):
        extracted.extend(
            {**metric, "source_ref": source_ref}
            for metric in extract_metrics(content)
        )
    return extraction_accuracy(expected, extracted)


def evaluate_answers(expected_answers: Iterable[dict], answers: Iterable[dict], valid_evidence_ids: set[str]):
    answer_list = list(answers)
    expected_list = list(expected_answers)
    actual_by_question = {
        _normalize(item.get("question")): item for item in answer_list
    }
    correct = sum(
        _normalize(actual_by_question.get(_normalize(item.get("question")), {}).get("answer"))
        == _normalize(item.get("answer"))
        for item in expected_list
    )
    supported = sum(
        bool(item.get("answer"))
        and bool(item.get("evidence_ids"))
        and set(item.get("evidence_ids", [])).issubset(valid_evidence_ids)
        for item in answer_list
    )
    passed = sum(
        item.get("status") in {"draft", "approved"}
        and bool(item.get("evidence_ids"))
        and set(item.get("evidence_ids", [])).issubset(valid_evidence_ids)
        for item in answer_list
    )
    return {
        "auto_fill_accuracy": _ratio(correct, len(expected_list)),
        "evidence_coverage": _ratio(supported, len(answer_list)),
        "validation_pass_rate": _ratio(passed, len(answer_list)),
    }


def main():
    parser = argparse.ArgumentParser(description="Evaluate extraction against a ground-truth CSV.")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--ground-truth", required=True, type=Path)
    arguments = parser.parse_args()
    result = evaluate_extraction_file(arguments.source, arguments.ground_truth)
    accuracy = result["accuracy"]
    score = f"{accuracy:.1%}" if accuracy is not None else "n/a"
    print(f"Extraction accuracy: {result['correct']}/{result['total']} ({score})")


if __name__ == "__main__":
    main()
