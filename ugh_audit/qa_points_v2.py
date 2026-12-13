"""Question-only points with preserved importance for absent question anchors."""

from __future__ import annotations

import os
from contextlib import nullcontext

from . import qa_points as v1
from ._semantic_http import AnthropicHTTP
from ._semantic_qa_points_v1 import PROMPT_SHA256 as PROMPT_SHA256, generate
from .semantic_matching import MATCHING_TIMEOUT_SECONDS


CONTRACT = "qa_core_points_v2"


def _check_points(question: str, items: list) -> dict:
    """Retain v1 validation and raw indices, changing only the missing vital anchor rule."""
    checked = v1._check_points(question, items)
    discarded = {r["index"] for r in checked["discarded_points"]}
    indices = (i for i in range(len(items)) if i not in discarded)
    by_index = dict(zip(indices, checked["points"], strict=True))
    for note in checked["adjustments"]:
        if note["code"] == "vital_without_anchor":
            # v1 already cleared the unsupported anchor on a copy of the point.
            by_index[note["index"]]["importance"] = "vital"
            note["code"] = "vital_without_anchor_kept"
    return checked


def generate_qa_points_v2(question, *, client=None) -> dict:
    """Use the unchanged v1 generation request and apply v2 validation locally."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be a nonempty string.")
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip() if client is None else ""
    with (AnthropicHTTP(key, timeout=MATCHING_TIMEOUT_SECONDS) if key else nullcontext(client)) as provider:
        metadata, items = generate(provider, question)
    checked = _check_points(question, items)
    reason = metadata["response_error"]
    if not reason and not any(p["importance"] == "vital" for p in checked["points"]):
        reason = "no_vital_point"
    return {"contract": CONTRACT, "usable": reason is None, "reason": reason, **checked, **metadata}
