"""Generate and validate the points explicitly requested by a question."""

from __future__ import annotations

import os
from collections import Counter

from ._semantic_http import AnthropicHTTP
from ._semantic_qa_points_v1 import CONTRACT, IMPORTANCE, KINDS, POINT_FIELDS, generate
from .semantic_matching import MATCHING_TIMEOUT_SECONDS


def _valid_point(point) -> bool:
    return (
        isinstance(point, dict) and point.keys() == POINT_FIELDS.keys()
        and isinstance(point["text"], str) and bool(point["text"].strip())
        and point["importance"] in IMPORTANCE and point["kind"] in KINDS
        and isinstance(point["asked"], str)
    )


def _check_points(question: str, items: list) -> dict:
    question_text = "".join(question.split())
    seen = set()
    points, discarded, adjustments, guidelines = [], [], [], []
    counts = Counter()
    for index, item in enumerate(items):
        if not _valid_point(item):
            discarded.append({"index": index, "reason": "invalid_point_schema", "point": item})
            continue

        # Record size guidelines on the original output, before anchor correction.
        for field, limit in (("text", 80), ("asked", 40)):
            length = len(item[field])
            if length > limit:
                guidelines.append({"index": index, "code": f"{field}_length_over_guideline", "length": length})
        counts["points"] += 1
        counts[item["importance"]] += 1
        counts[item["kind"]] += 1
        for name, limit in (("points", 6), ("vital", 4), ("okay", 2), ("premise", 1)):
            if name in ("points", item["importance"], item["kind"]) and counts[name] > limit:
                guidelines.append({"index": index, "code": f"{name}_count_over_guideline", "count": counts[name]})

        if item["text"] in seen:
            discarded.append({"index": index, "reason": "duplicate_text", "point": item})
            continue
        seen.add(item["text"])
        point = item.copy()
        anchor = "".join(item["asked"].split())
        if not anchor or anchor not in question_text:
            if item["importance"] == "vital":
                point["importance"] = "okay"
                adjustments.append({"index": index, "code": "vital_without_anchor"})
            elif item["asked"]:
                adjustments.append({"index": index, "code": "okay_without_anchor"})
            point["asked"] = ""
        points.append(point)

    return {
        "points": points, "discarded_points": discarded, "adjustments": adjustments,
        "guideline_violations": guidelines,
    }


def generate_qa_points(question, *, client=None) -> dict:
    """Generate a fresh point list, with no answer context or automatic fallback."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be a nonempty string.")
    if client is None:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if api_key:
            with AnthropicHTTP(api_key, timeout=MATCHING_TIMEOUT_SECONDS) as provider:
                metadata, items = generate(provider, question)
        else:
            metadata, items = generate(None, question)
    else:
        metadata, items = generate(client, question)

    checked = _check_points(question, items)
    reason = metadata["response_error"]
    if not reason and not any(point["importance"] == "vital" for point in checked["points"]):
        reason = "no_vital_point"
    return {"contract": CONTRACT, "usable": reason is None, "reason": reason, **checked, **metadata}
