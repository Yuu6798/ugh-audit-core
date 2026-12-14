"""Offline conformance tests for the separate QA coverage contract."""

import hashlib
import json
from types import SimpleNamespace

import pytest

from ugh_audit.qa_audit import run_qa_audit
from ugh_audit.qa_audit_v2 import run_qa_audit_v2
from ugh_audit.qa_audit_v3 import run_qa_audit_v3
from ugh_audit.qa_audit_v4 import run_qa_audit_v4


CONTRACT = "qa_core_coverage_v1"
MODEL = "claude-sonnet-4-6"
PROMPT_SHA256 = "c76d9814d9b06ed9c71dad314acdbc34fcd0c66469aa271a61ad114693d02455"
QUESTION = "編集前に、何を確認しますか。"
ANSWER = "承認を取得し、日付を記録します。"
KNOWN_QUOTE = "承認を取得"
REASON = "対象の点を確認しました。"


class FakeClient:
    def __init__(self, rows=(), *, raw=None, model=MODEL, stop_reason="end_turn", error=None):
        self.raw = json.dumps({"results": list(rows)}, ensure_ascii=False) if raw is None else raw
        self.calls = []
        self.error = error
        self.messages = SimpleNamespace(create=self.create)
        self.response = SimpleNamespace(
            model=model,
            stop_reason=stop_reason,
            content=[SimpleNamespace(type="text", text=self.raw)],
            usage=SimpleNamespace(input_tokens=123, output_tokens=37),
        )

    def create(self, **request):
        self.calls.append(request)
        if self.error:
            raise self.error
        return self.response


def requirement(text="確認する点", *, importance="vital", kind="content"):
    return {"text": text, "importance": importance, "kind": kind}


def judgment(point_id, status, evidence=None):
    if evidence is None:
        evidence = [KNOWN_QUOTE] if status in ("fulfilled", "partial") else []
    return {"id": str(point_id), "evidence": evidence, "reason": REASON, "status": status}


def run(client, points, *, answer=ANSWER):
    result = run_qa_audit(QUESTION, answer, points, client=client)
    assert len(client.calls) == 1
    return result


def assert_system_unknown(result, point, *, reason=None):
    row = result["results"][point]
    assert row["status"] == "unknown" and row["unknown_source"] == "system"
    assert isinstance(row["reason"], str) and row["reason"]
    if reason is not None:
        assert row["reason"] == reason


def test_one_structured_request_contains_question_and_all_points_and_exact_prompt():
    points = [
        "承認を確認する",
        requirement("前提を訂正する", importance="okay", kind="premise"),
        requirement("余分な例を出さない", kind="constraint"),
    ]
    client = FakeClient([judgment(0, "fulfilled"), judgment(1, "missing"), judgment(2, "fulfilled", [])])
    result = run(client, points)
    request, = client.calls
    assert request["model"] == MODEL and request["temperature"] == 0 and request["max_tokens"] == 2048
    assert hashlib.sha256(request["system"].encode("utf-8")).hexdigest() == PROMPT_SHA256
    message, = request["messages"]
    assert message["role"] == "user"
    assert json.loads(message["content"]) == {
        "contract": CONTRACT,
        "question": QUESTION,
        "answer": ANSWER,
        "requirements": [
            {"id": "0", "text": points[0], "kind": "content"},
            {"id": "1", "text": points[1]["text"], "kind": "premise"},
            {"id": "2", "text": points[2]["text"], "kind": "constraint"},
        ],
    }
    schema = request["output_config"]["format"]["schema"]
    assert schema["type"] == "object" and schema["required"] == ["results"]
    assert set(schema["properties"]) == {"results"}
    entries = schema["properties"]["results"]
    assert entries["type"] == "array"
    assert set(entries["items"]["required"]) == {"id", "evidence", "reason", "status"}
    assert set(entries["items"]["properties"]["status"]["enum"]) == {"fulfilled", "partial", "missing", "unknown"}
    assert result["contract"] == CONTRACT and result["drift_rule"] == "v0.2"
    assert result["raw_response"] == client.raw
    assert result["usage"]["input_tokens"] == 123 and result["usage"]["output_tokens"] == 37
    assert {"S", "delta_e", "ΔE", "quality_score", "legacy_metrics", "missing_kind", "C"}.isdisjoint(result)
    first, second, third = result["results"]
    assert (first["text"], first["importance"], first["kind"]) == (points[0], "vital", "content")
    assert (second["text"], second["importance"], second["kind"]) == (points[1]["text"], "okay", "premise")
    assert (third["text"], third["importance"], third["kind"]) == (points[2]["text"], "vital", "constraint")
    assert third["evidence"] == [] and third["status"] == "fulfilled"


def test_statuses_and_denominators_in_each_importance_group():
    statuses = ("fulfilled", "partial", "missing", "unknown")
    points = [requirement(f"{importance}-{status}", importance=importance)
              for importance in ("vital", "okay") for status in statuses]
    rows = [judgment(index, status) for index, status in enumerate(statuses * 2)]
    result = run(FakeClient(rows), points)
    assert [row["status"] for row in result["results"]] == list(statuses * 2)
    assert [row["unknown_source"] for row in result["results"]] == [None, None, None, "model"] * 2
    for importance in ("vital", "okay"):
        assert result[f"{importance}_total"] == 4
        assert result[f"{importance}_coverage"] == pytest.approx(0.375)
        for status in statuses:
            assert result[f"{importance}_{status}"] == 1
    assert result["drift_level"] == "light" and result["verdict"] == "rewrite"
    assert result["drift_level_is_lower_bound"] is True
    assert all("missing_kind" not in row for row in result["results"])


def test_quote_matches_after_stripping_only_markdown_and_unicode_whitespace():
    answer = "## **承認 _を_**\n　\x60取得\x60\t~~します~~。"
    quote = "#承 認を**取得**\u2003します"
    result = run(FakeClient([judgment(0, "fulfilled", [quote])]), ["承認を確かめる"], answer=answer)
    row, = result["results"]
    assert row["status"] == "fulfilled" and row["evidence"] == [quote]


@pytest.mark.parametrize(
    "kind,status,evidence,expected",
    [
        ("constraint", "fulfilled", [], "fulfilled"),
        ("content", "fulfilled", [], "unknown"),
        ("premise", "fulfilled", [], "unknown"),
        ("constraint", "partial", [], "unknown"),
        ("content", "partial", [], "unknown"),
        ("premise", "partial", [], "unknown"),
        ("constraint", "missing", [], "unknown"),
        ("constraint", "missing", [KNOWN_QUOTE], "missing"),
        ("content", "missing", [], "missing"),
        ("premise", "missing", [], "missing"),
        ("content", "fulfilled", ["＊＊"], "unknown"),
        ("content", "fulfilled", ["** \n　_\x60"], "unknown"),
        ("content", "fulfilled", ["承認を、取得"], "unknown"),
        ("content", "fulfilled", [KNOWN_QUOTE, "架空の引用"], "unknown"),
    ],
)
def test_evidence_rules(kind, status, evidence, expected):
    client = FakeClient([judgment(0, status, evidence), judgment(1, "fulfilled")])
    result = run(client, [requirement(kind=kind), requirement("有効な隣の点")])
    assert result["results"][0]["status"] == expected
    assert result["results"][1]["status"] == "fulfilled"
    if expected == "unknown":
        assert_system_unknown(result, 0)
        assert result["raw_response"] == client.raw


def test_missing_and_duplicate_result_id_only_invalidate_their_own_points():
    missing_id = judgment(2, "fulfilled")
    del missing_id["id"]
    client = FakeClient([judgment(0, "fulfilled"), judgment(1, "fulfilled"), judgment(1, "missing"),
                         missing_id, judgment(3, "partial"), judgment(99, "fulfilled")])
    result = run(client, [f"点 {index}" for index in range(4)])
    assert [row["status"] for row in result["results"]] == ["fulfilled", "unknown", "unknown", "partial"]
    assert_system_unknown(result, 1, reason="duplicate_result_id")
    assert_system_unknown(result, 2, reason="missing_result_id")
    assert any(row.get("id") == "99" for row in result["discarded_results"])
    assert result["raw_response"] == client.raw


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "accept"},
        {"status": 2},
        {"reason": None},
        {"evidence": KNOWN_QUOTE},
        {"evidence": [0]},
        {"extra": "not allowed"},
    ],
)
def test_malformed_row_only_invalidates_corresponding_point(overrides):
    client = FakeClient([judgment(0, "fulfilled"), {**judgment(1, "fulfilled"), **overrides}])
    result = run(client, ["有効な点", "形式が崩れた点"])
    assert result["results"][0]["status"] == "fulfilled"
    assert_system_unknown(result, 1)
    assert result["raw_response"] == client.raw


@pytest.mark.parametrize(
    "options,reason",
    [
        ({"error": OSError("offline simulated transport failure")}, "api_error"),
        ({"model": "wrong-model"}, "model_mismatch"),
        ({"stop_reason": "max_tokens"}, "incomplete_or_refused"),
        ({"raw": "{broken"}, "invalid_json"),
        ({"raw": '{"results":{}}'}, "invalid_output_schema"),
    ],
)
def test_whole_unusable_response_invalidates_all_points(options, reason):
    client = FakeClient([judgment(0, "fulfilled"), judgment(1, "fulfilled")], **options)
    result = run(client, [requirement("必須"), requirement("補足", importance="okay")])
    for point in range(2):
        assert_system_unknown(result, point, reason=reason)
    assert result["drift_level"] is None and result["verdict"] == "degraded"
    assert result["drift_level_is_lower_bound"] is False
    if "error" not in options:
        assert result["raw_response"] == client.raw
        assert result["usage"]["input_tokens"] == 123


@pytest.mark.parametrize("audit,extra", [
    (run_qa_audit, {}),
    (run_qa_audit_v2, {"factual_errors": []}),
    (run_qa_audit_v3, {"fact_checks": []}),
    (run_qa_audit_v4, {"fact_checks": []}),
])
@pytest.mark.parametrize("points", [
    pytest.param([], id="empty"),
    pytest.param([requirement(importance="okay")], id="okay-only"),
    pytest.param([requirement()], id="vital"),
])
@pytest.mark.parametrize("error", [
    None, "semantic_checker_unavailable", "api_error", "invalid_output_schema",
])
def test_whole_response_decision_across_versions(audit, extra, points, error, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    if error == "semantic_checker_unavailable":
        client = None
    elif error == "api_error":
        client = FakeClient(error=OSError("simulated failure"))
    elif error == "invalid_output_schema":
        client = FakeClient(raw="{}")
    else:
        rows = [judgment(i, "fulfilled") for i in range(len(points))]
        client = FakeClient(raw=json.dumps({"results": rows, **extra}))

    result = audit(QUESTION, ANSWER, points, client=client)
    assert result["response_error"] == error
    assert result["api_called"] is (client is not None)
    assert result["drift_level_is_lower_bound"] is False
    if error is None:
        assert result["verdict"] == "accept" and result["drift_level"] == "none"
    else:
        assert result["verdict"] == "degraded" and result["drift_level"] is None
        for i in range(len(points)):
            assert_system_unknown(result, i, reason=error)


def test_guideline_excess_leaves_valid_status_and_is_recorded():
    long_quote = "確" * 81
    long_reason = "由" * 61
    row = {**judgment(0, "fulfilled", [long_quote, "保管", "承認"]), "reason": long_reason}
    client = FakeClient([row])
    result = run(client, ["有効な要件"], answer=f"{long_quote}。承認を保管する。")
    assert result["results"][0]["status"] == "fulfilled"
    assert result["results"][0]["evidence"] == row["evidence"]
    assert result["results"][0]["reason"] == long_reason
    assert len({warning["code"] for warning in result["guideline_violations"] if warning["id"] == "0"}) >= 3


@pytest.mark.parametrize(
    "kinds_statuses,drift,verdict,lower_bound",
    [
        ([("premise", "missing"), ("content", "unknown")], "heavy", "rewrite", False),
        ([("constraint", "missing"), ("content", "unknown")], "heavy", "rewrite", False),
        ([("content", "missing"), ("content", "missing"), ("content", "unknown")], "heavy", "rewrite", False),
        ([("content", "missing"), ("constraint", "unknown")], "heavy", "rewrite", False),
        ([("content", "missing"), ("content", "unknown")], "light", "rewrite", True),
        ([("content", "partial"), ("content", "unknown")], "light", "rewrite", True),
        ([("content", "unknown")], None, "degraded", False),
        ([("premise", "missing"), ("content", "fulfilled")], "heavy", "rewrite", False),
        ([("constraint", "missing"), ("content", "fulfilled")], "heavy", "rewrite", False),
        ([("content", "missing"), ("content", "missing"), ("content", "fulfilled")], "heavy", "rewrite", False),
        ([("content", "missing"), ("premise", "fulfilled")], "heavy", "rewrite", False),
        ([("content", "missing"), ("content", "fulfilled")], "light", "rewrite", False),
        ([("content", "partial")], "light", "rewrite", False),
        ([("content", "fulfilled"), ("premise", "fulfilled")], "none", "accept", False),
    ],
)
def test_drift_rule_and_verdict(kinds_statuses, drift, verdict, lower_bound):
    points = [requirement(f"必須 {index}", kind=kind) for index, (kind, _) in enumerate(kinds_statuses)]
    rows = [judgment(index, status, [KNOWN_QUOTE] if kind == "constraint" and status == "missing" else None)
            for index, (kind, status) in enumerate(kinds_statuses)]
    result = run(FakeClient(rows), points)
    assert result["drift_level"] == drift and result["verdict"] == verdict
    assert result["drift_level_is_lower_bound"] is lower_bound
    assert result["okay_total"] == 0 and result["okay_coverage"] is None


@pytest.mark.parametrize("status,drift,lower_bound", [
    ("missing", "light", True),
    ("partial", "light", True),
    ("fulfilled", None, False),
    ("unknown", None, False),
])
@pytest.mark.parametrize("source", ["model", "system"])
def test_unresolved_vital_point_and_another_judgment(status, drift, lower_bound, source):
    first = judgment(0, "unknown") if source == "model" else judgment(0, "fulfilled", ["無い引用"])
    points = [requirement("未確定の点"), requirement("別の点")]
    result = run(FakeClient([first, judgment(1, status)]), points)
    assert result["results"][0]["unknown_source"] == source
    assert result["drift_level"] == drift
    assert result["drift_level_is_lower_bound"] is lower_bound
    assert result["verdict"] == ("rewrite" if drift else "degraded")


@pytest.mark.parametrize("kind,importance,lower_bound", [
    ("constraint", "vital", True),
    ("premise", "vital", True),
    ("content", "okay", False),
    ("constraint", "okay", False),
])
def test_only_unresolved_vital_points_make_light_a_lower_bound(kind, importance, lower_bound):
    points = [requirement("不足"), requirement("満たす"), requirement("保留", kind=kind, importance=importance)]
    rows = [judgment(0, "missing"), judgment(1, "fulfilled"), judgment(2, "unknown")]
    result = run(FakeClient(rows), points)
    assert result["drift_level"] == "light"
    assert result["drift_level_is_lower_bound"] is lower_bound


def test_okay_missing_partial_unknown_and_absent_vital_group_do_not_affect_drift():
    points = [requirement(f"補足 {i}", importance="okay", kind=kind)
              for i, kind in enumerate(("premise", "content", "constraint"))]
    client = FakeClient([judgment(0, "missing"), judgment(1, "partial"), judgment(2, "unknown")])
    result = run(client, points)
    assert result["vital_total"] == 0 and result["vital_coverage"] is None
    assert result["okay_total"] == 3 and result["okay_coverage"] == pytest.approx(1 / 6)
    assert result["drift_level"] == "none" and result["verdict"] == "accept"
    assert result["drift_level_is_lower_bound"] is False


@pytest.mark.parametrize("blank", ["", " 　\n\t"])
def test_empty_evidence_is_removed_and_original_response_is_preserved(blank):
    client = FakeClient([judgment(0, "fulfilled", [KNOWN_QUOTE, blank])])
    result = run(client, ["確認する"])
    assert result["results"][0]["evidence"] == [KNOWN_QUOTE]
    assert result["results"][0]["status"] == "fulfilled"
    assert result["raw_response"] == client.raw
    assert result["guideline_violations"] == [
        {"id": "0", "code": "empty_evidence_removed", "evidence_index": 1}
    ]


def test_removing_only_blanks_still_enforces_required_evidence():
    client = FakeClient([judgment(0, "fulfilled", ["", "　"]), judgment(1, "fulfilled", ["\n"])])
    result = run(client, ["中身", requirement(kind="constraint")])
    assert_system_unknown(result, 0, reason="missing_evidence")
    assert result["results"][1]["status"] == "fulfilled"
    assert result["results"][1]["evidence"] == []
    assert len(result["guideline_violations"]) == 3
