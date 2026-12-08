"""Document conversion, PHI screening, and readability safeguards."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

_PATIENT_FIELD = re.compile(
    r"(?im)^\s*(?:patient[_ ]name|mrn|medical[_ ]record(?:[_ ]number)?|"
    r"date[_ ]of[_ ]birth|dob)\s*[:=]\s*\S+"
)
_NAMED_PATIENT = re.compile(
    r"\bpatient\s+(?:named\s+|called\s+)?[A-Z][a-z]+"
    r"(?:[-'][A-Z]?[a-z]+)?(?:\s+[A-Z][a-z]+)?\b"
)
_PATIENT_CLINICAL_DETAIL = re.compile(
    r"\bpatient\b.{0,120}\b(?:diagnos\w*|clinical\s+notes?|lab\s+results?|"
    r"medical\s+record|date\s+of\s+birth|\bDOB\b)\b|"
    r"\b(?:diagnos\w*|clinical\s+notes?|lab\s+results?|medical\s+record)"
    r"\b.{0,120}\bpatient\b",
    re.IGNORECASE | re.DOTALL,
)
_NUMBER = re.compile(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?%?(?![A-Za-z])")
_WORD = re.compile(r"\b[\w'-]+\b", re.UNICODE)


def contains_phi(text: str) -> bool:
    """Flag explicit patient identifiers or patient-linked clinical details."""
    return bool(
        _PATIENT_FIELD.search(text)
        or _NAMED_PATIENT.search(text)
        or _PATIENT_CLINICAL_DETAIL.search(text)
    )


def convert_pdf_to_markdown(pdf_path: str | Path) -> str:
    """Convert a PDF before any RFP agent reads its content."""
    from markitdown import MarkItDown

    converted = MarkItDown().convert(str(pdf_path)).text_content
    normalized = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", converted)
    return re.sub(r"[ \t]+", " ", normalized).strip()


def readability_metrics(markdown: str) -> dict[str, int | float | None]:
    """Estimate document size and reading complexity without storing the text."""
    import textstat

    words = _WORD.findall(markdown)
    word_count = len(words)
    metrics: dict[str, int | float | None] = {
        "word_count": word_count,
        "estimated_token_count": math.ceil(word_count * 1.35),
        "sentence_count": textstat.sentence_count(markdown),
    }
    for metric, measure in (
        ("flesch_reading_ease", textstat.flesch_reading_ease),
        ("flesch_kincaid_grade", textstat.flesch_kincaid_grade),
        ("gunning_fog", textstat.gunning_fog),
    ):
        try:
            value = float(measure(markdown)) if word_count else None
        except (ValueError, ZeroDivisionError):
            value = None
        metrics[metric] = round(value, 2) if value is not None else None
    return metrics


def has_only_source_numbers(values: Any, source: str) -> bool:
    """Reject agent output that introduces numeric facts absent from the source."""
    source_numbers = {
        token.replace(",", "").rstrip("%")
        for token in _NUMBER.findall(source)
    }
    output_numbers = {
        token.replace(",", "").rstrip("%")
        for token in _NUMBER.findall(str(values))
    }
    return output_numbers.issubset(source_numbers)
