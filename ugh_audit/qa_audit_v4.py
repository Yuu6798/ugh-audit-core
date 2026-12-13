"""Local entry point for QA coverage with sentence matching for point evidence."""

from __future__ import annotations

import os
from contextlib import nullcontext

from ._semantic_http import AnthropicHTTP
from ._semantic_qa_v4 import CONTRACT, judge
from .qa_audit import _VERDICTS, _counters, _drift_level, _normalize_requirements
from .semantic_matching import MATCHING_TIMEOUT_SECONDS


def run_qa_audit_v4(question, answer, requirements, *, client=None) -> dict:
    """Use verified error quotes for the rewrite decision while preserving coverage drift."""
    if not isinstance(question, str) or not isinstance(answer, str):
        raise ValueError("question and answer must be strings.")
    points = _normalize_requirements(requirements)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip() if client is None else ""
    with (AnthropicHTTP(key, timeout=MATCHING_TIMEOUT_SECONDS) if key else nullcontext(client)) as provider:
        judged = judge(provider, question, answer, points)

    drift = _drift_level(judged["results"])
    counts = _counters(judged["results"])
    return {
        "contract": CONTRACT,
        "drift_rule": "v0.2",
        "drift_level": drift,
        "drift_level_is_lower_bound": drift == "light" and counts["vital_unknown"] > 0,
        "verdict": "rewrite" if judged["factual_error_count"] else _VERDICTS[drift],
        **counts,
        **judged,
    }
