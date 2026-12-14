"""Local entry point for the experimental question-and-answer coverage audit."""

from __future__ import annotations

import os
from collections import Counter

from ._semantic_http import AnthropicHTTP
from ._semantic_qa_v1 import CONTRACT, STATUSES, judge
from .semantic_matching import MATCHING_TIMEOUT_SECONDS


_IMPORTANCE = ("vital", "okay")
_KINDS = ("content", "premise", "constraint")
_VERDICTS = {None: "degraded", "heavy": "rewrite", "light": "rewrite", "none": "accept"}


def _normalize_requirements(requirements) -> list[dict]:
    if not isinstance(requirements, list):
        raise ValueError("requirements must be a list of strings or point objects.")
    rows = []
    for index, row in enumerate(requirements):
        if isinstance(row, str):
            text, importance, kind = row, "vital", "content"
        elif isinstance(row, dict):
            text, importance, kind = (row.get(name) for name in ("text", "importance", "kind"))
        else:
            raise ValueError(f"requirements[{index}] must be a string or a point object.")
        if not isinstance(text, str) or not text.strip() or importance not in _IMPORTANCE or kind not in _KINDS:
            raise ValueError(f"requirements[{index}] has invalid text, importance or kind.")
        rows.append({"id": str(index), "text": text, "importance": importance, "kind": kind})
    return rows


def _counters(results: list[dict]) -> dict:
    counts = {}
    for importance in _IMPORTANCE:
        statuses = Counter(row["status"] for row in results if row["importance"] == importance)
        total = statuses.total()
        counts[f"{importance}_total"] = total
        for status in STATUSES:
            counts[f"{importance}_{status}"] = statuses[status]
        counts[f"{importance}_coverage"] = (
            (statuses["fulfilled"] + 0.5 * statuses["partial"]) / total if total else None
        )
    return counts


def _drift_level(results: list[dict]) -> str | None:
    vital = [row for row in results if row["importance"] == "vital"]
    missing = [row for row in vital if row["status"] == "missing"]
    if any(row["kind"] in ("premise", "constraint") for row in missing):
        return "heavy"
    content_count = sum(row["kind"] == "content" for row in vital)
    if len(missing) >= 2 or (len(missing) == 1 and content_count == 1):
        return "heavy"
    if missing or any(row["status"] == "partial" for row in vital):
        return "light"
    if any(row["status"] == "unknown" for row in vital):
        return None
    return "none"


def _decision(judged: dict) -> tuple[str | None, str]:
    """A failed response cannot establish coverage, even with no vital points."""
    if judged["response_error"] is not None:
        return None, "degraded"
    drift = _drift_level(judged["results"])
    return drift, "rewrite" if judged.get("factual_error_count") else _VERDICTS[drift]


def run_qa_audit(question, answer, requirements, *, client=None) -> dict:
    """Audit one answer in one request, keeping the prior audit contract separate."""
    if not isinstance(question, str) or not isinstance(answer, str):
        raise ValueError("question and answer must be strings.")
    points = _normalize_requirements(requirements)
    if client is None:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if api_key:
            with AnthropicHTTP(api_key, timeout=MATCHING_TIMEOUT_SECONDS) as provider:
                judged = judge(provider, question, answer, points)
        else:
            judged = judge(None, question, answer, points)
    else:
        judged = judge(client, question, answer, points)

    drift, verdict = _decision(judged)
    counts = _counters(judged["results"])
    return {
        "contract": CONTRACT, "drift_rule": "v0.2", "drift_level": drift,
        "drift_level_is_lower_bound": drift == "light" and counts["vital_unknown"] > 0,
        "verdict": verdict, **counts, **judged,
    }
