"""Offline tests for explicit judgments and unchanged QA coverage decisions."""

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
from ugh_audit import _semantic_qa_v3 as v3
from ugh_audit.qa_audit_v2 import run_qa_audit_v2
from ugh_audit.qa_audit_v3 import run_qa_audit_v3


ANSWER = "表示は**緑**。欄外は青。"
POINT = {"kind": "content", "text": "表示の色", "importance": "vital"}
ERROR = {"quote": "欄外は青", "correct_fact": "欄外は白。", "judgment": "error"}
OK = {"quote": "表示は緑", "correct_fact": "表示は緑。", "judgment": "ok"}
REPORTED = {"quote": ERROR["quote"], "correction": ERROR["correct_fact"]}


def row(status="fulfilled", identifier="0"):
    return {"id": identifier, "evidence": ["緑"] if status in ("partial", "fulfilled") else [],
            "reason": "表示の確認", "status": status}


def provider(payload, **kwargs):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    attrs = {"model": "claude-sonnet-4-6", "stop_reason": "end_turn",
             "content": [SimpleNamespace(type="text", text=text)],
             "usage": SimpleNamespace(input_tokens=10, output_tokens=20)}
    return SimpleNamespace(messages=SimpleNamespace(
        create=Mock(return_value=SimpleNamespace(**{**attrs, **kwargs}))))


def audit(checks, *, status="fulfilled", answer=ANSWER):
    payload = {"results": [row(status)], "fact_checks": checks}
    client = provider(payload)
    out = run_qa_audit_v3("確認", answer, [POINT], client=client)
    client.messages.create.assert_called_once()
    assert json.loads(out["raw_response"]) == payload
    assert out["response_error"] is None
    assert out["factual_error_count"] == len(out["factual_errors"])
    assert sum(len(out[k]) for k in ("factual_errors", "factual_errors_discarded",
                                     "fact_checks_cleared", "fact_checks_discarded")) == len(checks)
    return out


@pytest.mark.parametrize("mod,digest", [
    (v1, "c76d9814d9b06ed9c71dad314acdbc34fcd0c66469aa271a61ad114693d02455"),
    (v2, "90949e6be59158996024bf076805581c5ee5e5cad193c376470c57e0f4ad240f"),
    (v3, "b81287c45954459cbfb629907585aec34b8ea297af21f5091e2dd378cfb10955"),
    (generator, "a811444f1ddd4af1ca98573ad38685bfcf5dd0b7adedcb6da1c5c5ecd3737325"),
])
def test_prompt_fingerprints(mod, digest):
    assert mod.PROMPT_SHA256 == hashlib.sha256(mod.SYSTEM.encode("utf-8")).hexdigest() == digest


def test_same_inputs_and_point_schema_as_v2_with_ordered_fact_check_fields():
    before = deepcopy((v1.OUTPUT_CONFIG, v2.OUTPUT_CONFIG))
    args = ("確認", ANSWER, [POINT, {**POINT, "asked": "確認", "importance": "okay"}])
    original = deepcopy(args)
    old = provider({"results": [], "factual_errors": []})
    new = provider({"results": [], "fact_checks": []})
    past = run_qa_audit_v2(*args, client=old)
    now = run_qa_audit_v3(*args, client=new)
    new.messages.create.assert_called_once()
    a, b = old.messages.create.call_args.kwargs, new.messages.create.call_args.kwargs
    assert set(now) == set(past) | {"fact_checks_cleared", "fact_checks_discarded"}
    assert now["contract"] == "qa_core_coverage_v3" and now["drift_rule"] == "v0.2"
    assert (b["model"], b["temperature"], b["max_tokens"]) == ("claude-sonnet-4-6", 0, 2048)
    assert b["system"] == v3.SYSTEM and len(v3.SYSTEM) == 2515
    assert len(a["messages"]) == len(b["messages"]) == 1
    assert a["messages"][0]["content"].replace("qa_core_coverage_v2", "qa_core_coverage_v3", 1) == (
        b["messages"][0]["content"])
    assert b["messages"][0]["role"] == "user"
    fmt = b["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    schema = fmt["schema"]
    assert schema["additionalProperties"] is False
    assert list(schema["properties"]) == schema["required"] == ["results", "fact_checks"]
    prior = a["output_config"]["format"]["schema"]
    assert prior["required"] == ["results", "factual_errors"]
    assert schema["properties"]["results"] == prior["properties"]["results"]
    assert schema["properties"]["results"] is not v1.OUTPUT_CONFIG["format"]["schema"]["properties"]["results"]
    field = schema["properties"]["fact_checks"]
    assert field["type"] == "array"
    item = field["items"]
    assert list(item["properties"]) == item["required"] == ["quote", "correct_fact", "judgment"]
    assert item["properties"] == {
        "quote": {"type": "string"}, "correct_fact": {"type": "string"},
        "judgment": {"type": "string", "enum": ["error", "ok"]},
    }
    assert item["additionalProperties"] is False
    assert original == args and before == (v1.OUTPUT_CONFIG, v2.OUTPUT_CONFIG)


@pytest.mark.parametrize("status,checks,level,verdict,expected", [
    ("fulfilled", [], "none", "accept", []),
    ("fulfilled", [OK], "none", "accept", []),
    ("fulfilled", [ERROR], "none", "rewrite", [REPORTED]),
    ("fulfilled", [OK, ERROR], "none", "rewrite", [REPORTED]),
    ("unknown", [], None, "degraded", []),
    ("unknown", [OK], None, "degraded", []),
    ("unknown", [ERROR], None, "rewrite", [REPORTED]),
    ("unknown", [{**ERROR, "quote": "なし"}], None, "degraded", []),
    ("partial", [OK], "light", "rewrite", []),
    ("missing", [OK], "heavy", "rewrite", []),
])
def test_explicit_judgment_and_coverage(status, checks, level, verdict, expected):
    out = audit(checks, status=status)
    assert (out["drift_level"], out["verdict"]) == (level, verdict)
    assert out["factual_errors"] == expected
    assert out["factual_error_count"] == len(expected)
    assert out["results"][0]["status"] == status


@pytest.mark.parametrize("quote,matched", [
    ("表示は緑", True), ("**表 示**は~緑#", True), ("欄外は青", True),
    ("欄外は黄", False), ("", False), (" 　\n", False), ("#_*\x60~", False),
])
def test_ok_is_retained_even_without_matching_text(quote, matched):
    out = audit([{**OK, "quote": quote}])
    cleared, = out["fact_checks_cleared"]
    assert cleared == {"quote": quote, "correct_fact": OK["correct_fact"], "quote_in_answer": matched}
    assert cleared["quote_in_answer"] is matched
    assert out["verdict"] == "accept" and out["factual_error_count"] == 0
    assert not out["fact_checks_discarded"] and not out["factual_errors_discarded"]


@pytest.mark.parametrize("bad", [
    None, [], 0, "ok", {}, {"quote": "緑", "judgment": "ok"},
    {"quote": "緑", "correct_fact": "緑"}, {"correct_fact": "緑", "judgment": "error"},
    {**OK, "judgment": "ERROR"}, {**OK, "judgment": "unknown"}, {**ERROR, "judgment": None},
    {**ERROR, "judgment": ["ok"]}, {**ERROR, "judgment": {}}, {**OK, "extra": 0},
    {**OK, "quote": False}, {**ERROR, "correct_fact": 5}, {**OK, "correct_fact": "　\n"},
])
def test_bad_check_is_discarded_in_its_own_channel(bad):
    out = audit([OK, bad])
    assert out["fact_checks_discarded"] == [{"index": 1, "reason": "invalid_fact_check_schema"}]
    assert not out["factual_errors_discarded"] and not out["factual_errors"]
    assert out["verdict"] == "accept" and len(out["fact_checks_cleared"]) == 1


@pytest.mark.parametrize("quote,reason", [
    ("", "empty_quote"), ("# \t*\x60_~", "empty_quote"), ("　", "empty_quote"),
    ("欄外、は青", "quote_not_in_answer"), ("不存在", "quote_not_in_answer"),
])
def test_unmatched_error_is_not_counted(quote, reason):
    out = audit([OK, {**ERROR, "quote": quote}])
    assert out["factual_errors_discarded"] == [{"index": 1, "reason": reason}]
    assert not out["fact_checks_discarded"] and not out["factual_errors"]
    assert out["verdict"] == "accept"


def test_partition_keeps_raw_positions_and_order_without_reinterpreting_judgments():
    error2 = {**OK, "judgment": "error", "quote": "#表　示は緑~"}
    out = audit([OK, ERROR, None, {**ERROR, "quote": "記載なし"}, error2])
    assert out["factual_error_count"] == 2 and out["verdict"] == "rewrite"
    assert out["factual_errors"] == [REPORTED, {"quote": error2["quote"], "correction": OK["correct_fact"]}]
    assert out["fact_checks_discarded"] == [{"index": 2, "reason": "invalid_fact_check_schema"}]
    assert out["factual_errors_discarded"] == [{"index": 3, "reason": "quote_not_in_answer"}]
    assert out["guideline_violations"] == []


@pytest.mark.parametrize("kind", ["error", "ok"])
@pytest.mark.parametrize("excess", [0, 1])
def test_count_and_length_limits_only_warn(kind, excess):
    item = {"quote": "緑" * (80 + excess), "correct_fact": "白" * (60 + excess), "judgment": kind}
    out = audit([item] + [OK] * (4 + excess), answer=ANSWER + item["quote"])
    assert out["factual_error_count"] == int(kind == "error")
    assert len(out["fact_checks_cleared"]) == 4 + excess + int(kind == "ok")
    assert out["guideline_violations"] == ([
        {"code": "fact_check_count_over_guideline", "count": 6},
        {"code": "quote_length_over_guideline", "index": 0, "length": 81},
        {"code": "correct_fact_length_over_guideline", "index": 0, "length": 61},
    ] if excess else [])


@pytest.mark.parametrize("payload,code", [
    ({"results": [row()]}, "invalid_output_schema"),
    ({"results": [], "factual_errors": []}, "invalid_output_schema"),
    ({"results": [row()], "fact_checks": {}}, "invalid_output_schema"),
    ({"results": [row()], "fact_checks": None}, "invalid_output_schema"),
    ({"results": None, "fact_checks": [ERROR]}, "invalid_output_schema"),
    ({"fact_checks": [ERROR]}, "invalid_output_schema"),
    ({"results": [], "fact_checks": [], "extra": 1}, "invalid_output_schema"),
    ([], "invalid_output_schema"), ("{", "invalid_json"),
    ('{"results":[],"fact_checks":[],"fact_checks":[]}', "invalid_json"),
])
def test_whole_failure_preserves_raw_and_marks_all_unknown(payload, code):
    out = run_qa_audit_v3("確認", ANSWER, ["一", "二"], client=provider(payload))
    assert out["response_error"] == code and out["raw_response"]
    assert out["vital_unknown"] == 2 and all(r["unknown_source"] == "system" for r in out["results"])
    assert out["verdict"] == "degraded" and out["factual_error_count"] == 0
    assert out["factual_errors"] == out["factual_errors_discarded"] == []
    assert out["fact_checks_cleared"] == out["fact_checks_discarded"] == []


@pytest.mark.parametrize("statuses", list(product(v1.STATUSES, repeat=2)))
def test_unchanged_point_results_and_lower_bound(statuses):
    items = [row(status, str(i)) for i, status in enumerate(statuses)]
    args = ("確認", ANSWER, ["一", "二"])
    v2_out = run_qa_audit_v2(*args, client=provider({"results": items, "factual_errors": []}))
    for checks in ([OK], [OK, ERROR]):
        v3_out = run_qa_audit_v3(*args, client=provider({"results": items, "fact_checks": checks}))
        for key in ("drift_level", "drift_level_is_lower_bound", "vital_coverage", "results", "drift_rule"):
            assert v2_out[key] == v3_out[key]
        assert v3_out["verdict"] == ("rewrite" if ERROR in checks else v2_out["verdict"])


def test_point_reconciliation_is_independent_of_fact_checks():
    items = [{**row(), "evidence": ["", "緑"]}, {**row(identifier="1"), "evidence": ["存在しない"]}]
    out = run_qa_audit_v3("確認", ANSWER, ["一", "二"],
                          client=provider({"results": items, "fact_checks": [ERROR]}))
    assert out["results"][0]["evidence"] == ["緑"]
    assert out["results"][1]["unknown_source"] == "system"
    assert out["guideline_violations"] == [{"id": "0", "code": "empty_evidence_removed", "evidence_index": 0}]
    assert out["drift_level"] is None and out["verdict"] == "rewrite"


def test_offline_unavailable(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = run_qa_audit_v3("確認", ANSWER, [POINT])
    assert not out["api_called"] and out["response_error"] == "semantic_checker_unavailable"
    assert out["verdict"] == "degraded" and not out["factual_error_count"]


@pytest.mark.parametrize("opts,code", [
    ({"stop_reason": "max_tokens"}, "incomplete_or_refused"), ({"content": []}, "invalid_content"),
    ({"model": "not-requested"}, "model_mismatch"),
])
def test_unusable_provider_response_retains_metadata(opts, code):
    out = run_qa_audit_v3("確認", ANSWER, [POINT],
                          client=provider({"results": [row()], "fact_checks": [ERROR]}, **opts))
    assert out["response_error"] == code and out["factual_error_count"] == 0
    assert out["verdict"] == "degraded" and out["usage"]["output_tokens"] == 20


@pytest.mark.parametrize("bad", [None, {}, [""], [{"text": "不明"}]])
def test_reject_invalid_input_before_call(bad):
    client = provider({})
    with pytest.raises(ValueError):
        run_qa_audit_v3("確認", ANSWER, bad, client=client)
    client.messages.create.assert_not_called()
