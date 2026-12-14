"""Offline v4 coverage regression and boundary tests."""

import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ugh_audit import _semantic_qa_points_v1 as gen
from ugh_audit import _semantic_qa_v1 as v1
from ugh_audit import _semantic_qa_v2 as v2
from ugh_audit import _semantic_qa_v3 as v3
from ugh_audit import _semantic_qa_v4 as v4
from ugh_audit.qa_audit_v3 import run_qa_audit_v3
from ugh_audit.qa_audit_v4 import run_qa_audit_v4


QUESTION = "色を教えてください。"
FIRST, LAST = "左側は赤。", "右側は青。"
ANSWER = FIRST + "中央は白。" + LAST
JOINED = FIRST + LAST
POINT = {"kind": "content", "text": "左右の色", "importance": "vital"}
CODE = "evidence_matched_by_sentence"


def row(*quotes, status="fulfilled", identifier="0"):
    return dict(id=identifier, status=status, reason="色を確認", evidence=list(quotes))


def provider(data):
    message = SimpleNamespace(
        model="claude-sonnet-4-6", stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=json.dumps(data, ensure_ascii=False))],
    )
    return SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=message)))


def audit(rows, *, answer=ANSWER, facts=None, points=None, fn=run_qa_audit_v4):
    data = {"results": rows, "fact_checks": facts or []}
    original = deepcopy(data)
    client = provider(data)
    result = fn(QUESTION, answer, points or [POINT], client=client)
    client.messages.create.assert_called_once()
    assert data == original == json.loads(result["raw_response"])
    return result


@pytest.mark.parametrize(("mod", "digest"), [
    (gen, "a811444f1ddd4af1ca98573ad38685bfcf5dd0b7adedcb6da1c5c5ecd3737325"),
    (v1, "c76d9814d9b06ed9c71dad314acdbc34fcd0c66469aa271a61ad114693d02455"),
    (v2, "90949e6be59158996024bf076805581c5ee5e5cad193c376470c57e0f4ad240f"),
    (v3, "b81287c45954459cbfb629907585aec34b8ea297af21f5091e2dd378cfb10955"),
    (v4, "8655df1c742caee51242113e0dea371252fbcb80a2457f3934219fb54d4dd01a"),
])
def test_prompts(mod, digest):
    assert mod.PROMPT_SHA256 == hashlib.sha256(mod.SYSTEM.encode()).hexdigest() == digest


def test_only_contract_name_changes_on_wire():
    clients = [provider({"results": [row(FIRST)], "fact_checks": []}) for _ in range(2)]
    for client, fn in zip(clients, (run_qa_audit_v3, run_qa_audit_v4)):
        fn(QUESTION, ANSWER, [POINT], client=client)
    old, new = [c.messages.create.call_args.kwargs for c in clients]
    assert json.loads(new["messages"][0]["content"])["contract"] == "qa_core_coverage_v4"
    assert v3.SYSTEM.replace(v3.CONTRACT, v4.CONTRACT) == new["system"] == v4.SYSTEM
    assert json.dumps(old).replace(v3.CONTRACT, v4.CONTRACT) == json.dumps(new)


@pytest.mark.parametrize("quote", [ANSWER, "左", "赤。中央", "左側 は**赤**。\n中央は白。", FIRST, LAST])
def test_direct_match_stays_first(quote):
    result = audit([row(quote)])
    assert result["contract"] == "qa_core_coverage_v4" and result["verdict"] == "accept"
    assert result["results"][0]["evidence"] == [quote] and not result["guideline_violations"]


@pytest.mark.parametrize("sep", ["。", "！", "？", "!", "?", "\n", "\r\n", "\r"])
@pytest.mark.parametrize("reverse", [False, True])
def test_match_each_fragment_with_order_independent_and_exact_punctuation(sep, reverse):
    a, b = "左側は赤色" + sep, "右側は青色" + sep
    quote = b + a if reverse else a + b
    answer = a + "中央は白。" + b
    old = audit([row(quote)], answer=answer, fn=run_qa_audit_v3)
    assert old["results"][0]["reason"] == "invalid_evidence"
    new = audit([row(quote)], answer=answer)
    assert new["results"][0]["evidence"] == [quote] and new["verdict"] == "accept"
    assert new["guideline_violations"] == [{"id": "0", "code": CODE, "evidence_index": 0}]


@pytest.mark.parametrize(("quote", "answer"), [
    (FIRST + "右側は紫。", ANSWER),
    ("左側は紫。" + LAST, ANSWER),
    ("左側は赤、右側は青。", ANSWER),
    ("左側は赤！" + LAST, ANSWER),
    ("左は赤。" + LAST, "左は赤。中央は白。" + LAST),
    ("左 は*赤*。" + LAST, "左は赤。中央は白。" + LAST),
    (FIRST + "右は青。", FIRST + "中央は白。右は青。"),
    ("左側は赤\n" + LAST, ANSWER),
    (FIRST + "___\n" + LAST, ANSWER),
    ("#*~_", ANSWER),
    (FIRST + "早朝は黒。" + LAST, ANSWER),
    ("右側は紫。", ANSWER),
])
def test_every_fragment_is_required(quote, answer):
    r = audit([row(quote)], answer=answer)
    assert r["results"][0]["reason"] == "invalid_evidence"
    assert r["results"][0]["unknown_source"] == "system" and r["verdict"] == "degraded"
    assert not r["guideline_violations"]


def test_raw_quote_position_blanks_and_markup_are_preserved():
    q = " #左側は**赤**。 \n \n 右_側~は青。"
    r = audit([row("  ", q)])
    assert r["results"][0]["evidence"] == [q]
    assert r["guideline_violations"] == [
        {"id": "0", "code": "empty_evidence_removed", "evidence_index": 0},
        {"id": "0", "code": CODE, "evidence_index": 1},
    ]


def test_all_quotes_need_to_match_individually():
    r = audit([row(FIRST, JOINED)])
    assert r["guideline_violations"] == [{"id": "0", "code": CODE, "evidence_index": 1}]
    r = audit([row(JOINED, LAST + FIRST)])
    assert r["verdict"] == "accept" and [w["evidence_index"] for w in r["guideline_violations"]] == [0, 1]
    r = audit([row(JOINED, "緑色です。")])
    assert r["results"][0]["reason"] == "invalid_evidence"
    assert r["verdict"] == "degraded"


@pytest.mark.parametrize(("status", "level", "verdict"), [
    ("fulfilled", "none", "accept"), ("partial", "light", "rewrite"),
    ("missing", "heavy", "rewrite"), ("unknown", None, "degraded"),
])
def test_restore_provider_status_without_reclassifying(status, level, verdict):
    r = audit([row(JOINED, status=status)])
    p = r["results"][0]
    assert p["status"] == status and p["reason"] == "色を確認"
    assert p["unknown_source"] == ("model" if status == "unknown" else None)
    assert (r["drift_level"], r["verdict"]) == (level, verdict)


def test_point_ids_and_original_diagnostics_survive_unordered_rows():
    r = audit([None, {"id": []}, row(JOINED, identifier="1"), row(FIRST, status="partial")],
              points=[POINT, {**POINT, "kind": "constraint"}])
    assert len(r["discarded_results"]) == 2
    assert r["guideline_violations"] == [{"id": "1", "code": CODE, "evidence_index": 0}]
    assert r["drift_level"] == "light" and not r["drift_level_is_lower_bound"]
    assert r["vital_fulfilled"] == r["vital_partial"] == 1


@pytest.mark.parametrize("rows", [
    [], [row()], [row(JOINED), row(JOINED)], [row(JOINED, identifier="2")],
    [row(JOINED, status="other")], [row(JOINED, 7)], [{**row(JOINED), "reason": ""}],
])
def test_other_failures_are_not_rescued(rows):
    old = audit(rows, fn=run_qa_audit_v3)
    new = audit(rows)
    assert new == {**old, "elapsed_ms": new["elapsed_ms"], "contract": v4.CONTRACT}
    assert new["verdict"] == "degraded"


def test_fact_checks_are_never_split():
    facts = [{"quote": q, "correct_fact": "色を確認", "judgment": j}
             for q, j in ((JOINED, "error"), (JOINED, "ok"), (FIRST, "error"), (LAST, "ok"))]
    facts.append({"judgment": "error"})
    a = audit([row(JOINED)], facts=facts, fn=run_qa_audit_v3)
    b = audit([row(JOINED)], facts=facts)
    for key in ("factual_error_count", "factual_errors", "factual_errors_discarded",
                "fact_checks_cleared", "fact_checks_discarded"):
        assert a[key] == b[key]
    assert not b["fact_checks_cleared"][0]["quote_in_answer"]
    assert b["factual_error_count"] == 1 and b["verdict"] == "rewrite"
    assert b["drift_level"] == "none"


@pytest.mark.parametrize("response", [{}, {"results": []}, {"results": [], "fact_checks": {}}])
def test_whole_failure_preserved(response):
    r = run_qa_audit_v4(QUESTION, ANSWER, [POINT], client=provider(response))
    assert r["response_error"] == "invalid_output_schema" and r["verdict"] == "degraded"
    assert not r["factual_errors"] and not r["fact_checks_cleared"]


def test_without_client_or_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = run_qa_audit_v4(QUESTION, ANSWER, [POINT])
    assert not result["api_called"] and result["response_error"] == "semantic_checker_unavailable"
