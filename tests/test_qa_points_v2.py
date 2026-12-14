"""Offline checks for the local change to point importance."""

import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ugh_audit import _semantic_qa_points_v1 as generator
from ugh_audit import qa_points as v1
from ugh_audit import qa_points_v2 as v2


QUESTION = "集合場所と　持ち物を\n教えてください。"
POINT = {"text": "集合場所を示す", "kind": "content", "importance": "vital", "asked": "集合場所"}


def provider(payload):
    response = SimpleNamespace(
        model="claude-sonnet-4-6", stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=json.dumps(payload, ensure_ascii=False))],
    )
    return SimpleNamespace(messages=SimpleNamespace(create=Mock(return_value=response)))


def test_same_question_only_wire_request_and_distinct_local_contract():
    clients = [provider({"points": [POINT]}) for _ in range(2)]
    old = v1.generate_qa_points(QUESTION, client=clients[0])
    new = v2.generate_qa_points_v2(QUESTION, client=clients[1])
    for client in clients:
        client.messages.create.assert_called_once()
    assert clients[0].messages.create.call_args == clients[1].messages.create.call_args
    payload = clients[1].messages.create.call_args.kwargs
    assert json.loads(payload["messages"][0]["content"]) == {
        "contract": "qa_core_points_v1", "question": QUESTION,
    }
    assert hashlib.sha256(payload["system"].encode()).hexdigest() == generator.PROMPT_SHA256
    assert v2.PROMPT_SHA256 == "a811444f1ddd4af1ca98573ad38685bfcf5dd0b7adedcb6da1c5c5ecd3737325"
    assert new["contract"] == "qa_core_points_v2" and old["contract"] == "qa_core_points_v1"
    assert new == {**old, "elapsed_ms": new["elapsed_ms"], "contract": new["contract"]}


@pytest.mark.parametrize("anchor", ["", "\n 　", "集合時間", "場所と購入品"])
@pytest.mark.parametrize("kind", ["content", "constraint", "premise"])
def test_missing_anchor_retains_vital_point_and_usable_rule(anchor, kind):
    point = {**POINT, "asked": anchor, "kind": kind}
    result = v2.generate_qa_points_v2(QUESTION, client=provider({"points": [point]}))
    assert result["usable"] and result["reason"] is None
    assert result["points"] == [{**point, "asked": ""}]
    assert result["adjustments"] == [{"index": 0, "code": "vital_without_anchor_kept"}]
    assert json.loads(result["raw_response"])["points"] == [point]


@pytest.mark.parametrize("anchor", ["集合場所", "場 所 と持ち物", "持ち物を教えて"])
def test_whitespace_tolerant_anchor_is_unchanged(anchor):
    items = [{**POINT, "asked": anchor}]
    assert v2._check_points(QUESTION, items) == v1._check_points(QUESTION, items)


@pytest.mark.parametrize("anchor", ["", "  ", "別の語", "持ち物"])
def test_optional_point_is_unchanged_and_not_sufficient_alone(anchor):
    items = [{**POINT, "importance": "okay", "asked": anchor}]
    assert v2._check_points(QUESTION, items) == v1._check_points(QUESTION, items)
    result = v2.generate_qa_points_v2(QUESTION, client=provider({"points": items}))
    assert not result["usable"] and result["reason"] == "no_vital_point"


def test_discarded_rows_do_not_shift_raw_indices_or_change_guidelines():
    items = [None, POINT, {**POINT, "asked": "unmatched"},
             {**POINT, "text": "第二", "asked": "外" * 41},
             {**POINT, "text": "別", "asked": "外", "importance": "okay"},
             {"text": "無効"}, {**POINT, "text": "第三", "asked": ""}]
    items.extend({**POINT, "text": str(i) * 81} for i in range(5))
    original = deepcopy(items)
    a = v1._check_points(QUESTION, items)
    b = v2._check_points(QUESTION, items)
    assert items == original
    assert b["adjustments"] == [
        {"index": 3, "code": "vital_without_anchor_kept"},
        {"index": 4, "code": "okay_without_anchor"},
        {"index": 6, "code": "vital_without_anchor_kept"},
    ]
    assert [r["index"] for r in b["discarded_points"]] == [0, 2, 5]
    assert b["discarded_points"] == a["discarded_points"]
    assert a["guideline_violations"] == b["guideline_violations"] != []
    assert [i for i, pair in enumerate(zip(a["points"], b["points"])) if pair[0] != pair[1]] == [1, 3]
    assert [r["importance"] for r in b["points"][:4]] == ["vital", "vital", "okay", "vital"]


@pytest.mark.parametrize("payload", [{"points": []}, {"points": [None]}, {"points": {}}, {"results": []}])
def test_unusable_or_broken_outputs(payload):
    old = v1.generate_qa_points(QUESTION, client=provider(payload))
    new = v2.generate_qa_points_v2(QUESTION, client=provider(payload))
    assert not new["usable"]
    assert new == {**old, "elapsed_ms": new["elapsed_ms"], "contract": "qa_core_points_v2"}


def test_offline_unavailable(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = v2.generate_qa_points_v2(QUESTION)
    assert not result["api_called"] and not result["usable"]
    assert result["reason"] == "semantic_checker_unavailable"


@pytest.mark.parametrize("question", [None, 1, " \t\n"])
def test_validation_before_provider_access(question):
    client = provider({})
    with pytest.raises(ValueError):
        v2.generate_qa_points_v2(question, client=client)
    client.messages.create.assert_not_called()
