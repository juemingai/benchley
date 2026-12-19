from types import SimpleNamespace

import pytest

from backend.adapters import stream
from backend.engine import cases


def test_order_json_bounds_and_fences():
    spaces = " " * (cases.MAX_CHECK_CHARS + 1)
    for fence in ("", "```", "```json"):
        end = "```" if fence else ""
        assert cases._json_from_text(f'{fence}{spaces}{{"id": 1}}\n{end}') == {"id": 1}
    assert cases.check_order_json("```" + spaces + "x")[0][0] == "fail"
    with pytest.raises(ValueError, match="超出长度上限"):
        cases._json_from_text('"' + spaces + '"')


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("结论：** B**", "info"),
        ("结论：A。结论\n: B", "info"),
        ("结论： * * B", "fail"),
        ("结论：" + " " * 100_000 + "x", "fail"),
        ("解释" * 40_000 + "结论：" + " " * 100_000 + "**B" + "补充" * 40_000, "info"),
    ],
)
def test_puzzle_checks_whole_answer_in_bounded_runs(text, level):
    result = SimpleNamespace(body={"content": [{"type": "text", "text": text}]})
    assert cases.check_puzzle(result, None)[0][0] == level


def _call(idx, args="", event="added"):
    return {
        "type": "response.output_item." + event,
        "output_index": idx,
        "item": {"type": "function_call", "name": "lookup", "call_id": str(idx), "arguments": args},
    }


def _delta(idx, value):
    return {"type": "response.function_call_arguments.delta", "output_index": idx, "delta": value}


def test_responses_interleaved_arguments_and_complete_item():
    events = [
        _call(0, '{"name":"'),
        _call(1),
        _delta(1, '{"id":1}'),
        *[_delta(0, "云") for _ in range(2_000)],
        _call(1, '{"id":2}', "done"),
        _delta(0, '"}'),
        {"type": "response.completed", "response": {}},
    ]
    body = stream._responses(events)
    assert [b["input"] for b in body["content"]] == [{"name": "云" * 2_000}, {"id": 2}]
    assert events[0]["item"]["arguments"] == '{"name":"'


def test_responses_argument_budget_spans_calls_without_counting_replacements(monkeypatch):
    monkeypatch.setattr(stream, "MAX_TOOL_ARGUMENT_CHARS", 4)
    calls = [_call(0), _delta(0, "{}"), _call(0, "{}", "done"), _call(1, "{"), _delta(1, "}")]
    final = {"type": "response.completed", "response": {}}
    assert len(stream._responses([*calls, final])["content"]) == 2
    with pytest.raises(ValueError, match="工具参数合计超过"):
        stream._responses([*calls, _delta(1, " "), final])
    final["response"]["output"] = [_call(0, "{}")["item"], _call(1, "{ }")["item"]]
    with pytest.raises(ValueError, match="工具参数合计超过"):
        stream._responses([final])


@pytest.mark.parametrize("bad", [1e308, -1, True, "12", {}, None])
def test_invalid_usage_is_missing_and_zero_is_preserved(bad):
    usage = {
        "input_tokens": bad,
        "cache_read_input_tokens": bad,
        "cache_creation_input_tokens": 3,
        "output_tokens": 0,
        "cache_creation": {"ephemeral_1h_input_tokens": bad, "ephemeral_5m_input_tokens": 3},
    }
    counts = cases.usage_of({"usage": usage})
    assert counts == {"input": None, "read": None, "write": 3, "output": 0, "write_1h": None, "write_5m": 3}
    assert cases.total_input(counts) == 3
    assert cases.total_input(cases.usage_of({"usage": bad})) == 0
    assert cases.check_count_tokens(SimpleNamespace(body={"input_tokens": bad}), None)[0][0] == "fail"
