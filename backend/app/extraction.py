import hashlib
import math
import re
from collections import Counter
from pathlib import Path

import pymupdf
from docx import Document
from openpyxl import load_workbook


SUPPORTED_EXTENSIONS = {".pdf", ".xlsx", ".xlsm", ".docx", ".txt", ".csv"}
METRIC_PATTERN = re.compile(
    r"^\s*(?P<metric>[A-Za-z][A-Za-z0-9 /&()_-]{1,79}?)"
    r"\s*(?:[:=]\s*|\b(?:was|were|is|are)\s+)"
    r"(?P<value>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<unit>t\s*CO2e|kg\s*CO2e|kWh|MWh|GWh|MJ|GJ|m3|m³|litres?|liters?|tonnes?|kg|%)?",
    re.IGNORECASE,
)
TABLE_METRIC_PATTERN = re.compile(
    r"^\s*(?P<metric>.+?)\s*\|\s*FY(?P<period>(?:19|20)?\d{2})\s*[:=]\s*"
    r"(?P<value>\d[\d,]*(?:\.\d+)?%?)"
    r"(?:\s+(?P<unit>[A-Za-z][A-Za-z0-9 %$/.-]*))?\s*$",
    re.IGNORECASE,
)


def extract(path: Path):
    extension = path.suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {extension}")

    if extension == ".pdf":
        with pymupdf.open(path) as pdf:
            pages = []
            for index, page in enumerate(pdf):
                text = page.get_text("text").strip()
                if not text:
                    try:
                        import pytesseract
                        from PIL import Image
                    except ImportError as error:
                        raise RuntimeError("Scanned PDF requires pytesseract and Pillow") from error
                    pixmap = page.get_pixmap(dpi=180, alpha=False)
                    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                    try:
                        text = pytesseract.image_to_string(image).strip()
                    except pytesseract.TesseractNotFoundError as error:
                        raise RuntimeError(
                            "Scanned PDF requires the Tesseract system binary; see README setup."
                        ) from error
                if text:
                    pages.append((f"page:{index + 1}", text))
                pages.extend(_extract_pdf_table_rows(page, index + 1))
            return pages
    if extension in {".xlsx", ".xlsm"}:
        return _extract_workbook(path)
    if extension == ".docx":
        document = Document(path)
        parts = [(f"paragraph:{index + 1}", paragraph.text) for index, paragraph in enumerate(document.paragraphs)]
        for table_index, table in enumerate(document.tables, start=1):
            for row_index, row in enumerate(table.rows, start=1):
                parts.append(
                    (f"table:{table_index}/row:{row_index}", " | ".join(cell.text for cell in row.cells))
                )
        return [(reference, text) for reference, text in parts if text.strip()]

    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return [(f"line:{index + 1}", line) for index, line in enumerate(text.splitlines()) if line.strip()]


def _extract_workbook(path: Path):
    formulas = load_workbook(path, data_only=False, read_only=False)
    values = load_workbook(path, data_only=True, read_only=False)
    chunks = []
    try:
        for formula_sheet in formulas.worksheets:
            value_sheet = values[formula_sheet.title]
            state = "hidden" if formula_sheet.sheet_state != "visible" else "visible"
            for row in formula_sheet.iter_rows():
                populated = []
                for cell in row:
                    if cell.value is None:
                        continue
                    value = cell.value
                    if isinstance(value, str) and value.startswith("="):
                        cached = value_sheet[cell.coordinate].value
                        populated.append(f"{cell.coordinate}={cached!r} (formula: {value})")
                    else:
                        populated.append(f"{cell.coordinate}={value!r}")
                if populated:
                    chunks.append(
                        (f"sheet:{formula_sheet.title}/row:{row[0].row} ({state})", " | ".join(populated))
                    )
            for merged in formula_sheet.merged_cells.ranges:
                chunks.append((f"sheet:{formula_sheet.title}/merged", f"Merged cells: {merged}"))
    finally:
        formulas.close()
        values.close()
    return chunks


def evidence_hash(content: str):
    normalized = re.sub(r"\s+", " ", content).strip().casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _extract_pdf_table_rows(page, page_number):
    try:
        tables = page.find_tables().tables
    except (AttributeError, RuntimeError, ValueError):
        return []

    extracted = []
    for table_index, table in enumerate(tables, start=1):
        parent_label = ""
        period_by_column = {}
        table_unit = _pdf_table_unit(page, table)
        for row_index, row in enumerate(table.extract(), start=1):
            cells = [str(cell or "").strip() for cell in row]
            if not cells:
                continue
            labels = [
                _clean_table_label(line)
                for line in cells[0].splitlines()
                if line.strip()
            ]
            labels = [label for label in labels if label]
            column_values = []
            for column_index, cell in enumerate(cells[1:], start=1):
                lines = [line.strip() for line in cell.splitlines() if line.strip()]
                period = next(
                    (
                        match.group(0).upper()
                        for line in lines
                        if (match := re.search(r"\bFY(?:19|20)?\d{2}\b", line, re.IGNORECASE))
                    ),
                    None,
                )
                if period:
                    period_by_column[column_index] = _normalize_period(period)
                values = [
                    line.replace(",", "")
                    for line in lines
                    if re.fullmatch(r"\d[\d,]*(?:\.\d+)?%?", line)
                ]
                if values:
                    column_values.append(
                        (period or period_by_column.get(column_index), column_index, values)
                    )

            if not labels:
                continue
            if not column_values:
                parent_label = labels[0]
                continue

            for label_index, label in enumerate(labels):
                metric_label = (
                    f"{parent_label} - {label}"
                    if parent_label and label.casefold() in {"location-based", "market-based"}
                    else label
                )
                unit = _table_metric_unit(metric_label, table_unit)
                for period, column_index, values in column_values:
                    if not period:
                        continue
                    if len(labels) > 1:
                        if label_index >= len(values):
                            continue
                        value = values[label_index]
                    elif len(values) == 1:
                        value = values[0]
                    elif label_index < len(values):
                        value = values[label_index]
                    else:
                        continue
                    reference = f"page:{page_number}/table:{table_index}/row:{row_index}/column:{column_index}"
                    unit_suffix = f" {unit}" if unit and not value.endswith("%") else ""
                    extracted.append(
                        (reference, f"{metric_label} | {period}: {value}{unit_suffix}")
                    )
            if not all(
                label.casefold() in {"location-based", "market-based"}
                for label in labels
            ):
                parent_label = ""
    return extracted


def _pdf_table_unit(page, table):
    bbox = getattr(table, "bbox", None)
    if not bbox:
        return None
    x0, y0, x1, _ = bbox
    captions = [
        block
        for block in page.get_text("blocks")
        if len(block) > 4
        and y0 - 100 <= block[3] <= y0 + 1
        and block[2] >= x0 - 20
        and block[0] <= x1 + 20
        and re.search(r"\bTable\s+\d+[A-Z]?\b", block[4], re.IGNORECASE)
    ]
    if not captions:
        return None
    caption = max(captions, key=lambda block: block[3])[4]
    if re.search(r"\bmtCO\s*(?:subscript\s*)?2\s*e\b", caption, re.IGNORECASE):
        return "mtCO2e"
    if re.search(r"\bmegaliters?\b", caption, re.IGNORECASE):
        return "megaliters"
    if re.search(r"\bMWh\b", caption, re.IGNORECASE):
        return "MWh"
    return None


def _table_metric_unit(metric, table_unit):
    normalized = metric.casefold()
    if "percentage" in normalized:
        return "%"
    if "normalized by revenue" in normalized:
        return "MWh per $M"
    if re.search(r"\brevenue\s*\(\$m\)", normalized):
        return "USD millions"
    explicit_unit = re.search(r"\(([^()]+)\)", metric)
    if explicit_unit and re.search(
        r"\b(?:mtCO2e|MWh|GWh|kWh|megaliters?)\b",
        explicit_unit.group(1),
        re.IGNORECASE,
    ):
        return explicit_unit.group(1).strip()
    return table_unit


def _clean_table_label(label):
    label = re.sub(r"\s+Note\s+\d+\b.*$", "", label, flags=re.IGNORECASE)
    label = re.sub(r"(?<=[A-Za-z)])\d+(?:,\d+)*$", "", label)
    return re.sub(r"\s+", " ", label).strip(" .")


def _normalize_period(value):
    digits = re.sub(r"\D", "", value)
    if len(digits) == 2:
        digits = f"20{digits}"
    return f"FY{digits}"


def extract_metrics(content: str):
    results = []
    for line in content.splitlines():
        table_match = TABLE_METRIC_PATTERN.search(line)
        if table_match:
            results.append(
                {
                    "metric": table_match.group("metric").strip(),
                    "value": table_match.group("value").replace(",", "").rstrip("%"),
                    "unit": table_match.group("unit")
                    or ("%" if table_match.group("value").endswith("%") else None),
                    "reporting_period": _normalize_period(
                        f"FY{table_match.group('period')}"
                    ),
                    "facility": None,
                    "boundary": None,
                    "actual_estimated": None,
                    "confidence": 0.8 if table_match.group("unit") else 0.65,
                }
            )
            continue
        match = METRIC_PATTERN.search(line.strip())
        if not match:
            continue
        metric = match.group("metric").strip(" :-=")
        if not metric or re.fullmatch(r"[A-Z]{1,3}\d+", metric):
            continue
        year = re.search(r"\b(?:FY\s*)?((?:19|20)\d{2})\b", line, re.IGNORECASE)
        basis = re.search(r"\b(estimated|estimate|projected|modeled|modelled|actual)\b", line, re.IGNORECASE)
        facility = re.search(r"\b(?:facility|site)\s*[:=]\s*([^;,]+)", line, re.IGNORECASE)
        boundary = re.search(
            r"\b(?:organizational|operational)\s+boundary\s*[:=]\s*([^;,]+)",
            line,
            re.IGNORECASE,
        )
        raw_unit = match.group("unit")
        unit = raw_unit.strip() if raw_unit else None
        results.append(
            {
                "metric": metric,
                "value": match.group("value").replace(",", ""),
                "unit": unit,
                "reporting_period": year.group(1) if year else None,
                "facility": facility.group(1).strip() if facility else None,
                "boundary": boundary.group(1).strip() if boundary else None,
                "actual_estimated": (
                    "estimated"
                    if basis and basis.group(1).casefold() != "actual"
                    else "actual"
                    if basis
                    else None
                ),
                "confidence": 0.8 if unit else 0.65,
            }
        )
    return results


def retrieve(question: str, evidence: list[dict], limit: int = 5):
    query_tokens = set(re.findall(r"[a-z0-9]+", question.casefold()))
    if not query_tokens:
        return []
    tokenized = [
        re.findall(r"[a-z0-9]+", item["content"].casefold())
        for item in evidence
    ]
    average_length = sum(map(len, tokenized)) / max(1, len(tokenized))
    document_frequencies = Counter(
        token for tokens in tokenized for token in set(tokens)
    )
    scored = []
    for item, tokens in zip(evidence, tokenized):
        frequencies = Counter(tokens)
        score = 0.0
        for token in query_tokens:
            frequency = frequencies[token]
            if not frequency:
                continue
            document_frequency = document_frequencies[token]
            inverse_frequency = math.log(
                1 + (len(evidence) - document_frequency + 0.5) / (document_frequency + 0.5)
            )
            denominator = frequency + 1.5 * (0.25 + 0.75 * len(tokens) / max(1, average_length))
            score += inverse_frequency * frequency * 2.5 / denominator
        if score:
            scored.append((score, item))
    scored.sort(key=lambda result: result[0], reverse=True)
    return [item for _, item in scored[:limit]]
