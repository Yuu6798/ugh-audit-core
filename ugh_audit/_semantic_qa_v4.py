"""QA v4 allows a failed evidence quote to match as separate complete fragments."""

from __future__ import annotations

import hashlib
import re

from . import _semantic_qa_v1 as v1
from . import _semantic_qa_v3 as v3


CONTRACT = "qa_core_coverage_v4"
SYSTEM = v3.SYSTEM.replace(v3.CONTRACT, CONTRACT, 1)
PROMPT_SHA256 = hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()
OUTPUT_CONFIG = v3.OUTPUT_CONFIG
MAX_TOKENS = v3.MAX_TOKENS
_BOUNDARY = re.compile(r"(?<=[。！？!?\r\n])")


def _matches_by_sentence(quote: str, normalized_answer: str) -> bool:
    """Keep terminating punctuation. Ignore whitespace-only fragments before normalization."""
    pieces = [v1._IGNORED_QUOTE_CHARS.sub("", part)
              for part in _BOUNDARY.split(quote) if part.strip()]
    return len(pieces) >= 2 and all(len(p) >= 5 and p in normalized_answer for p in pieces)


def _reconcile_points(requirements: list[dict], items: list, answer: str) -> dict:
    """Only reconsider evidence rejected by the established whole-quote test."""
    points = v1._reconcile_points(requirements, items, answer)
    rejected = {
        row["id"]: row for row in points["results"]
        if row["unknown_source"] == "system" and row["reason"] == "invalid_evidence"
    }
    if not rejected:
        return points

    normalized_answer = v1._IGNORED_QUOTE_CHARS.sub("", answer)
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        row = rejected.get(item["id"])
        if row is None:
            continue
        # v1 has checked uniqueness, schema, status, reason and required evidence.
        # Keep original evidence positions for notices, including any removed blanks.
        evidence = []
        valid = True
        for index, quote in enumerate(item["evidence"]):
            if not quote.strip():
                continue
            evidence.append(quote)
            normalized = v1._IGNORED_QUOTE_CHARS.sub("", quote)
            if normalized and normalized in normalized_answer:
                continue
            if _matches_by_sentence(quote, normalized_answer):
                points["guideline_violations"].append({
                    "id": item["id"], "code": "evidence_matched_by_sentence", "evidence_index": index,
                })
            else:
                valid = False
        if valid:
            row.update(status=item["status"], reason=item["reason"], evidence=evidence,
                       unknown_source="model" if item["status"] == "unknown" else None)
    return points


def judge(client, question: str, answer: str, requirements: list[dict]) -> dict:
    """Reconcile both arrays from the same provider response."""
    request = {
        "contract": CONTRACT,
        "question": question,
        "answer": answer,
        "requirements": [{key: row[key] for key in ("id", "text", "kind")} for row in requirements],
    }
    metadata, value = v1.request_qa_json(
        client, request, system=SYSTEM, max_tokens=MAX_TOKENS, output_config=OUTPUT_CONFIG,
    )
    if (value is None or set(value) != {"results", "fact_checks"}
            or not isinstance(value["results"], list) or not isinstance(value["fact_checks"], list)):
        code = metadata["response_error"] or "invalid_output_schema"
        return {
            **v1._whole_failure(requirements, code, metadata),
            "factual_errors": [], "factual_error_count": 0, "factual_errors_discarded": [],
            "fact_checks_cleared": [], "fact_checks_discarded": [],
        }

    points = _reconcile_points(requirements, value["results"], answer)
    facts = v3._check_facts(value["fact_checks"], answer, points["guideline_violations"])
    return {**metadata, **points, **facts}
