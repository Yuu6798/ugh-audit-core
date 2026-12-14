"""Offline protocol and validation checks for question-only point generation."""

import hashlib
import json
from types import SimpleNamespace

import pytest

from ugh_audit import _semantic_qa_points_v1 as generator
from ugh_audit.qa_audit import run_qa_audit
from ugh_audit.qa_points import generate_qa_points


QUESTION = "移転の　理由と\n時期は？"
MODEL = "claude-sonnet-4-6"
PROMPT_SHA = "a811444f1ddd4af1ca98573ad38685bfcf5dd0b7adedcb6da1c5c5ecd3737325"
POINT = {"text": "移転の理由を述べる", "kind": "content", "importance": "vital", "asked": "移転の理由"}


class Client:
    def __init__(self, points=(), *, raw=None, model=MODEL, stop="end_turn", error=None):
        self.raw = json.dumps({"points": list(points)}, ensure_ascii=False) if raw is None else raw
        self.model = model
        self.stop = stop
        self.error = error
        self.calls = []
        self.messages = self

    def create(self, **request):
        self.calls.append(request)
        if self.error:
            raise self.error
        return SimpleNamespace(
            model=self.model, stop_reason=self.stop,
            content=[SimpleNamespace(type="text", text=self.raw)],
            usage=SimpleNamespace(input_tokens=50, output_tokens=32),
        )


def test_generator_prompt_matches_version_02_digest():
    assert generator.PROMPT_SHA256 == hashlib.sha256(generator.SYSTEM.encode("utf-8")).hexdigest() == PROMPT_SHA


def test_only_the_question_is_sent_and_generated_points_are_accepted_by_audit():
    client = Client([POINT])
    result = generate_qa_points(QUESTION, client=client)
    request, = client.calls
    assert request["model"] == MODEL and request["temperature"] == 0 and request["max_tokens"] == 1024
    assert hashlib.sha256(request["system"].encode()).hexdigest() == PROMPT_SHA
    message, = request["messages"]
    assert message["role"] == "user"
    assert json.loads(message["content"]) == {"contract": "qa_core_points_v1", "question": QUESTION}
    schema = request["output_config"]["format"]["schema"]
    assert schema["required"] == ["points"] and schema["additionalProperties"] is False
    items = schema["properties"]["points"]["items"]
    assert set(items["required"]) == set(POINT) and items["additionalProperties"] is False
    assert result["contract"] == "qa_core_points_v1"
    assert result["usable"] and result["reason"] is None and result["points"] == [POINT]
    assert result["raw_response"] == client.raw and result["usage"]["output_tokens"] == 32
    audit_client = Client(raw=json.dumps({"results": [
        {"id": "0", "status": "fulfilled", "evidence": ["手狭"], "reason": "説明がある"}
    ]}))
    audit = run_qa_audit(QUESTION, "手狭になったため。", result["points"], client=audit_client)
    assert audit["verdict"] == "accept"
    assert result["points"] == [POINT]


def test_no_reuse_for_repeated_question():
    client = Client([POINT])
    generate_qa_points(QUESTION, client=client)
    client.raw = '{"points":[]}'
    assert not generate_qa_points(QUESTION, client=client)["usable"]
    assert len(client.calls) == 2


@pytest.mark.parametrize("bad", [
    None, 3, ["bad"], {"text": "only"}, {**POINT, "extra": 1},
    {**POINT, "text": ""}, {**POINT, "text": "　 \n"}, {**POINT, "text": None},
    {**POINT, "kind": "invented"}, {**POINT, "importance": "other"}, {**POINT, "asked": 4},
])
def test_invalid_points_do_not_invalidate_neighbors(bad):
    result = generate_qa_points(QUESTION, client=Client([bad, POINT]))
    assert result["points"] == [POINT] and result["usable"]
    assert result["discarded_points"] == [{"index": 0, "reason": "invalid_point_schema", "point": bad}]


def test_duplicate_text_discards_only_the_later_point():
    duplicate = {**POINT, "kind": "constraint", "asked": "理由"}
    result = generate_qa_points(QUESTION, client=Client([POINT, duplicate]))
    assert result["points"] == [POINT]
    assert result["discarded_points"] == [{"index": 1, "reason": "duplicate_text", "point": duplicate}]


@pytest.mark.parametrize("asked", ["", "　\n\t", "場所", "**理由**"])
def test_unanchored_vital_point_is_retained_as_optional(asked):
    result = generate_qa_points(QUESTION, client=Client([{**POINT, "asked": asked}]))
    assert result["points"] == [{**POINT, "importance": "okay", "asked": ""}]
    assert result["adjustments"] == [{"index": 0, "code": "vital_without_anchor"}]
    assert result["reason"] == "no_vital_point" and not result["usable"]


def test_unanchored_optional_point_loses_only_its_anchor():
    optional = {**POINT, "importance": "okay", "asked": "場所", "text": "最寄り駅"}
    result = generate_qa_points(QUESTION, client=Client([POINT, optional]))
    assert result["usable"] and result["points"] == [POINT, {**optional, "asked": ""}]
    assert result["adjustments"] == [{"index": 1, "code": "okay_without_anchor"}]


def test_anchors_are_compared_ignoring_only_whitespace():
    point = {**POINT, "asked": " 移転の理由と\t時　期"}
    result = generate_qa_points(QUESTION, client=Client([point]))
    assert result["points"] == [point] and result["adjustments"] == []


def test_no_vital_after_invalid_and_duplicate_items():
    optional = {**POINT, "importance": "okay", "asked": ""}
    result = generate_qa_points(QUESTION, client=Client([optional, POINT, {}]))
    assert not result["usable"] and result["reason"] == "no_vital_point"
    assert result["points"] == [optional] and not result["adjustments"]


def test_guideline_violations_do_not_discard_points():
    question = "理" * 41
    points = [{**POINT, "asked": question, "text": "あ" * 81 + str(i),
               "importance": "vital" if i < 5 else "okay", "kind": "premise" if i < 2 else "content"}
              for i in range(8)]
    result = generate_qa_points(question, client=Client(points))
    assert result["usable"] and result["points"] == points
    assert {row["code"] for row in result["guideline_violations"]} == {
        "text_length_over_guideline", "asked_length_over_guideline", "points_count_over_guideline",
        "vital_count_over_guideline", "okay_count_over_guideline", "premise_count_over_guideline",
    }


@pytest.mark.parametrize("options,code", [
    ({"error": TimeoutError()}, "api_error"), ({"model": "other"}, "model_mismatch"),
    ({"stop": "max_tokens"}, "incomplete_or_refused"), ({"raw": "!"}, "invalid_json"),
    ({"raw": '{"points":[],"points":[]}'}, "invalid_json"), ({"raw": "[]"}, "invalid_output_schema"),
    ({"raw": '{"points":{}}'}, "invalid_output_schema"),
    ({"raw": '{"points":[],"extra":0}'}, "invalid_output_schema"),
])
def test_whole_failure_returns_no_points_and_preserves_error(options, code):
    client = Client([POINT], **options)
    result = generate_qa_points(QUESTION, client=client)
    assert len(client.calls) == 1 and result["api_called"]
    assert result["points"] == [] and not result["usable"]
    assert result["reason"] == result["response_error"] == code
    if "error" not in options:
        assert result["raw_response"] == client.raw


def test_missing_credential_returns_unavailable(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = generate_qa_points(QUESTION)
    assert not result["usable"] and not result["api_called"]
    assert result["reason"] == "semantic_checker_unavailable" and not result["points"]


@pytest.mark.parametrize("question", [None, 3, "", "  \n　"])
def test_invalid_question_never_calls_provider(question):
    client = Client()
    with pytest.raises(ValueError):
        generate_qa_points(question, client=client)
    assert not client.calls
