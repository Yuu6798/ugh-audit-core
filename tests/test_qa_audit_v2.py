"""Offline coverage and factual-error contract tests with no live credentials."""

import hashlib
import json
from copy import deepcopy
from itertools import product
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ugh_audit import _semantic_qa_points_v1 as generator
from ugh_audit import _semantic_qa_v1 as v1
from ugh_audit import _semantic_qa_v2 as v2
from ugh_audit.qa_audit import run_qa_audit
from ugh_audit.qa_audit_v2 import run_qa_audit_v2


ANSWER = "通知は**赤**です。補足は青です。"
ERROR = {"quote": "補足は青", "correction": "補足は緑です。"}
POINT = {"text": "通知の色", "importance": "vital", "kind": "content"}


def row(status="fulfilled", identifier="0"):
    evidence = ["赤"] if status in ("fulfilled", "partial") else []
    return {"id": identifier, "status": status, "evidence": evidence, "reason": "点の確認"}


def provider(payload, *, stop="end_turn", model="claude-sonnet-4-6"):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    result = SimpleNamespace(
        model=model, stop_reason=stop, content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=12, output_tokens=34),
    )
    return SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=result)))


def audit(errors, *, status="fulfilled", answer=ANSWER):
    payload = {"results": [row(status)], "factual_errors": errors}
    client = provider(payload)
    output = run_qa_audit_v2("確認", answer, [POINT], client=client)
    client.messages.create.assert_called_once()
    assert json.loads(output["raw_response"]) == payload
    return output


@pytest.mark.parametrize("module,expected", [
    (v2, "90949e6be59158996024bf076805581c5ee5e5cad193c376470c57e0f4ad240f"),
    (v1, "c76d9814d9b06ed9c71dad314acdbc34fcd0c66469aa271a61ad114693d02455"),
    (generator, "a811444f1ddd4af1ca98573ad38685bfcf5dd0b7adedcb6da1c5c5ecd3737325"),
])
def test_exact_prompts(module, expected):
    assert module.PROMPT_SHA256 == hashlib.sha256(module.SYSTEM.encode("utf-8")).hexdigest() == expected


def test_one_request_with_both_arrays_does_not_change_v1_schema_or_input():
    old_schema = deepcopy(v1.OUTPUT_CONFIG)
    requirements = [{**POINT, "asked": "通知", "importance": "okay"}]
    before = deepcopy(requirements)
    client = provider({"results": [row()], "factual_errors": []})
    result = run_qa_audit_v2("確認", ANSWER, requirements, client=client)
    client.messages.create.assert_called_once()
    req = client.messages.create.call_args.kwargs
    assert req["system"] == v2.SYSTEM
    assert (req["model"], req["temperature"], req["max_tokens"]) == ("claude-sonnet-4-6", 0, 2048)
    message, = req["messages"]
    assert message["role"] == "user"
    assert json.loads(message["content"]) == {
        "contract": "qa_core_coverage_v2", "question": "確認", "answer": ANSWER,
        "requirements": [{"id": "0", "kind": POINT["kind"], "text": POINT["text"]}],
    }
    fmt = req["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    schema = fmt["schema"]
    assert set(schema["properties"]) == set(schema["required"]) == {"results", "factual_errors"}
    assert schema["additionalProperties"] is False
    assert schema["properties"]["results"] == old_schema["format"]["schema"]["properties"]["results"]
    assert schema["properties"]["factual_errors"] == {
        "type": "array", "items": {
            "type": "object", "properties": {"quote": {"type": "string"}, "correction": {"type": "string"}},
            "required": ["quote", "correction"], "additionalProperties": False,
        },
    }
    assert requirements == before and v1.OUTPUT_CONFIG == old_schema
    assert old_schema["format"]["schema"]["required"] == ["results"]
    assert set(old_schema["format"]["schema"]["properties"]) == {"results"}
    assert result["contract"] == "qa_core_coverage_v2" and result["drift_rule"] == "v0.2"
    assert result["usage"]["input_tokens"] == 12 and result["usage"]["output_tokens"] == 34


@pytest.mark.parametrize("status,errors,level,verdict", [
    ("fulfilled", [], "none", "accept"),
    ("fulfilled", [ERROR], "none", "rewrite"),
    ("partial", [], "light", "rewrite"),
    ("missing", [ERROR], "heavy", "rewrite"),
    ("unknown", [], None, "degraded"),
    ("unknown", [ERROR], None, "rewrite"),
])
def test_verdict_and_coverage_are_independent(status, errors, level, verdict):
    out = audit(errors, status=status)
    assert out["drift_level"] == level and out["verdict"] == verdict
    assert out["drift_level_is_lower_bound"] is False
    assert out["factual_errors"] == errors and out["factual_error_count"] == len(errors)
    assert out["factual_errors_discarded"] == []
    assert out["results"][0]["status"] == status


@pytest.mark.parametrize("bad,reason", [
    (None, "invalid_factual_error_schema"),
    ([], "invalid_factual_error_schema"),
    ({"quote": "赤"}, "invalid_factual_error_schema"),
    ({"correction": "訂正"}, "invalid_factual_error_schema"),
    ({**ERROR, "extra": "x"}, "invalid_factual_error_schema"),
    ({**ERROR, "quote": 1}, "invalid_factual_error_schema"),
    ({**ERROR, "correction": None}, "invalid_factual_error_schema"),
    ({**ERROR, "correction": " 　"}, "invalid_factual_error_schema"),
    ({**ERROR, "quote": ""}, "empty_quote"),
    ({**ERROR, "quote": " 　\t\n"}, "empty_quote"),
    ({**ERROR, "quote": "#** _~\x60"}, "empty_quote"),
    ({**ERROR, "quote": "回答にない"}, "quote_not_in_answer"),
    ({**ERROR, "quote": "補足、は青"}, "quote_not_in_answer"),
])
def test_discard_is_local_and_does_not_force_rewrite(bad, reason):
    out = audit([bad])
    assert out["verdict"] == "accept" and out["response_error"] is None
    assert out["factual_error_count"] == 0 and out["factual_errors"] == []
    assert out["factual_errors_discarded"] == [{"index": 0, "reason": reason}]


def test_ignored_characters_are_identical_to_evidence_and_original_order_is_kept():
    item = {"quote": "#通　知\nは~_赤\x60", "correction": "通知は白です。"}
    out = audit([item, {"quote": "", "correction": "説明"}, ERROR])
    assert out["factual_errors"] == [item, ERROR]
    assert out["factual_error_count"] == 2
    assert out["factual_errors_discarded"] == [{"index": 1, "reason": "empty_quote"}]


def test_warnings_do_not_truncate_valid_items():
    errors = [{"quote": "赤" * 81, "correction": "白" * 61}, ERROR,
              {"quote": "甲", "correction": "乙"}, {"quote": "丙", "correction": "丁"}]
    out = audit(errors, answer=ANSWER + "赤" * 81 + "甲丙")
    assert out["factual_errors"] == errors and out["factual_error_count"] == 4
    assert out["factual_errors_discarded"] == []
    assert out["guideline_violations"] == [
        {"code": "factual_error_count_over_guideline", "count": 4},
        {"index": 0, "code": "quote_length_over_guideline", "length": 81},
        {"index": 0, "code": "correction_length_over_guideline", "length": 61},
    ]


def test_at_limits_and_empty_evidence_cleanup():
    item = {"quote": "赤" * 80, "correction": "白" * 60}
    client = provider({"results": [{**row(), "evidence": ["", "赤"]}],
                       "factual_errors": [item, ERROR, {"quote": "通知", "correction": "案内"}]})
    out = run_qa_audit_v2("確認", ANSWER + "赤" * 80, [POINT], client=client)
    assert out["factual_error_count"] == 3
    assert out["results"][0]["evidence"] == ["赤"]
    assert out["guideline_violations"] == [{"id": "0", "code": "empty_evidence_removed", "evidence_index": 0}]


@pytest.mark.parametrize("payload", [
    {"results": [row()]}, {"factual_errors": [ERROR]},
    {"results": {}, "factual_errors": [ERROR]},
    {"results": [row()], "factual_errors": None},
    {"results": [row()], "factual_errors": {}},
    {"results": [row()], "factual_errors": [], "extra": []},
    ["results", "factual_errors"],
])
def test_invalid_whole_response(payload):
    out = run_qa_audit_v2("確認", ANSWER, ["一", "二"], client=provider(payload))
    assert out["response_error"] == "invalid_output_schema"
    assert out["verdict"] == "degraded" and out["drift_level"] is None
    assert out["factual_errors"] == out["factual_errors_discarded"] == []
    assert out["factual_error_count"] == 0
    assert out["vital_unknown"] == 2
    assert all(r["unknown_source"] == "system" for r in out["results"])


@pytest.mark.parametrize("statuses", list(product(v1.STATUSES, repeat=2)))
def test_v1_point_results_and_lower_bound_are_preserved(statuses):
    items = [row(status, str(i)) for i, status in enumerate(statuses)]
    args = ("確認", ANSWER, ["一", "二"])
    before = run_qa_audit(*args, client=provider({"results": items}))
    for errors in ([], [ERROR]):
        after = run_qa_audit_v2(*args, client=provider({"results": items, "factual_errors": errors}))
        for key in ("drift_level", "drift_level_is_lower_bound", "vital_coverage", "results", "drift_rule"):
            assert before[key] == after[key]
        assert after["verdict"] == ("rewrite" if errors else before["verdict"])


def test_invalid_point_cannot_suppress_separate_error():
    client = provider({"results": [{**row(), "evidence": ["存在しない"]}], "factual_errors": [ERROR]})
    out = run_qa_audit_v2("確認", ANSWER, [POINT], client=client)
    assert out["results"][0]["unknown_source"] == "system"
    assert out["drift_level"] is None and out["verdict"] == "rewrite"


def test_unavailable_provider_is_offline(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = run_qa_audit_v2("確認", ANSWER, [POINT])
    assert out["response_error"] == "semantic_checker_unavailable" and not out["api_called"]
    assert out["factual_error_count"] == 0 and out["verdict"] == "degraded"


@pytest.mark.parametrize("payload,options,reason", [
    ("{", {}, "invalid_json"),
    ('{"results":[],"factual_errors":[],"factual_errors":[]}', {}, "invalid_json"),
    ({"results": [row()], "factual_errors": [ERROR]}, {"stop": "max_tokens"}, "incomplete_or_refused"),
    ({"results": [row()], "factual_errors": [ERROR]}, {"model": "unknown"}, "model_mismatch"),
])
def test_unusable_payload_keeps_provider_metadata(payload, options, reason):
    out = run_qa_audit_v2("確認", ANSWER, [POINT], client=provider(payload, **options))
    assert out["response_error"] == reason and out["factual_error_count"] == 0
    assert out["verdict"] == "degraded" and out["usage"]["output_tokens"] == 34
    assert out["raw_response"]


@pytest.mark.parametrize("bad", [None, {}, [""], [{"text": "不明"}]])
def test_reject_invalid_input_before_call(bad):
    client = provider({})
    with pytest.raises(ValueError):
        run_qa_audit_v2("確認", ANSWER, bad, client=client)
    client.messages.create.assert_not_called()
