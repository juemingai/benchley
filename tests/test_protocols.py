import json
from types import SimpleNamespace

import httpx
import pytest

from backend.adapters.stream import decode_body
from backend.protocols import PATHS, applicable, generation_body
from backend.transport import build_headers, do_request
from tests.mock_provider import chat, complete, messages, responses

CONFIG = dict(
    base_url="https://example.invalid/base",
    auth="bearer",
    api_key="private",
    headers={"X-Route": "sensitive"},
    protocol="anthropic",
    effort="high",
)
BODY = {"model": "claude-test", "messages": [{"role": "user", "content": "测试"}], "max_tokens": 128}
SAMPLES = {"anthropic": messages, "chat": chat, "responses": responses}


def frames(events):
    yield b": keepalive\r\n\r\n"
    for event in events:
        data = json.dumps(event, ensure_ascii=False) if isinstance(event, dict) else event
        frame = f"data: {data}\r\n\r\n".encode()
        # 故意拆开 UTF-8 字符与 CRLF。
        for i in range(0, len(frame), 3):
            yield frame[i : i + 3]


def run(protocol, events):
    def handler(request):
        assert request.url == CONFIG["base_url"] + PATHS[protocol]
        assert request.headers["authorization"] == "Bearer private"
        assert request.headers["x-route"] == "sensitive"
        assert request.headers["accept"] == "text/event-stream"
        data = json.loads(request.content)
        assert data["stream"] is True
        assert data["model"] == BODY["model"]
        if protocol == "anthropic":
            assert request.headers["anthropic-version"] == "2023-06-01"
            assert data["output_config"]["effort"] == "high"
        elif protocol == "chat":
            assert data["reasoning_effort"] == "high"
            assert data["messages"] == BODY["messages"] and data["max_completion_tokens"] == 128
        else:
            assert data["reasoning"]["effort"] == "high"
            assert data["input"] == BODY["messages"] and data["max_output_tokens"] == 128
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream; charset=UTF-8"}, content=frames(events)
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return do_request(dict(CONFIG, protocol=protocol), "POST", "/v1/messages", BODY, client=client)


@pytest.mark.parametrize("protocol", PATHS)
def test_complete(protocol):
    events = list(SAMPLES[protocol]("claude-test", "一段中文", "1"))
    res = run(protocol, events)
    assert res["status"] == 200 and res["error"] is None and res["stream_error"] is None
    assert res["body"]["content"] == [{"type": "text", "text": "一段中文"}]
    assert res["body"]["usage"]["input_tokens"] == 21
    assert res["body"]["usage"]["output_tokens"] == 12
    assert res["ttfb_ms"] <= res["first_token_ms"] <= res["first_text_ms"] <= res["latency_ms"]
    assert res["raw_text"].encode() == b"".join(frames(events))
    assert "private" not in str(res) and "sensitive" not in str(res)
    assert "stream" not in BODY


@pytest.mark.parametrize("protocol", PATHS)
def test_broken_stream(protocol):
    events = list(SAMPLES[protocol]("claude-test", "一段中文", "1"))
    cut = run(protocol, events[:-1])
    assert cut["stream_error"]
    assert "一段中" in cut["raw_text"]
    for bad in ["{", {"type": "error", "error": {"message": "测试错误"}}]:
        res = run(protocol, [*events[:-1], bad, events[-1]])
        assert res["stream_error"] and res["status"] == 200 and res["raw_text"]


def test_chat_requires_reason_and_done():
    assert run("chat", [{"choices": [{"delta": {"content": "a"}}]}, "[DONE]"])["stream_error"]
    assert run("responses", [{"type": "response.incomplete"}])["stream_error"]


def test_native_tool_and_cache():
    start, *_, delta, stop = messages("claude-test", "", "1")
    start["message"]["usage"]["cache_read_input_tokens"] = 2034
    delta["delta"]["stop_reason"] = "tool_use"
    result = run(
        "anthropic",
        [
            start,
            {"type": "ping"},
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "tool_use", "id": "id", "name": "weather", "input": {}},
            },
            *[
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "input_json_delta", "partial_json": part},
                }
                for part in ['{"city":', '"深圳"}']
            ],
            {"type": "content_block_stop", "index": 0},
            delta,
            stop,
        ],
    )
    assert result["stream_error"] is None
    assert result["body"]["content"][0]["input"] == {"city": "深圳"}
    assert result["body"]["usage"]["cache_read_input_tokens"] == 2034
    assert result["first_token_ms"] is not None and result["first_text_ms"] is None


@pytest.mark.parametrize("protocol", ["chat", "responses"])
def test_function_round_trip(protocol):
    if protocol == "chat":
        events = [
            {"choices": [{"delta": {"tool_calls": [part]}, "finish_reason": reason}]}
            for part, reason in [
                ({"index": 0, "id": "call_1", "function": {"name": "weather", "arguments": "{"}}, None),
                ({"index": 0, "function": {"arguments": '"city":"北京"}'}}, "tool_calls"),
            ]
        ]
        events.append("[DONE]")
    else:
        events = [
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {"type": "function_call", "call_id": "call_1", "name": "weather", "arguments": ""},
            },
            {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '{"city":"北京"}'},
            {"type": "response.completed", "response": {"status": "completed"}},
        ]
    res = run(protocol, events)
    assert not res["stream_error"] and res["body"]["stop_reason"] == "tool_use"
    assert res["body"]["content"][0]["input"] == {"city": "北京"}
    payload = generation_body(
        protocol,
        {
            "tools": [{"name": "weather", "input_schema": {"type": "object"}}],
            "tool_choice": {"type": "auto", "disable_parallel_tool_use": True},
            "messages": [
                {"role": "assistant", "content": res["body"]["content"]},
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "26°C"}],
                },
            ],
        },
        "tool_roundtrip",
        "auto",
    )
    assert payload["parallel_tool_calls"] is False
    if protocol == "chat":
        assert payload["messages"][0]["tool_calls"][0]["id"] == "call_1"
        assert payload["messages"][1] == {"role": "tool", "tool_call_id": "call_1", "content": "26°C"}
    else:
        assert payload["input"][0]["type"] == "function_call"
        assert payload["input"][1] == {"type": "function_call_output", "call_id": "call_1", "output": "26°C"}


def test_non_sse_and_non_generation():
    def handler(request):
        if request.url.path.endswith("models"):
            return httpx.Response(200, json={"data": []})
        if request.content == b"{invalid":
            return httpx.Response(400, text="invalid json")
        data = json.loads(request.content)
        if request.url.path.endswith("count_tokens"):
            assert "stream" not in data
            return httpx.Response(200, json={"input_tokens": 128})
        if data.get("stream") == "yes":
            return httpx.Response(400, text="invalid stream")
        return httpx.Response(200, json={"message": "ignored stream"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert do_request(CONFIG, "POST", "/v1/messages", BODY, client=client)["stream_error"]
        assert do_request(CONFIG, "GET", "/v1/models", client=client)["body"] == {"data": []}
        count = do_request(CONFIG, "POST", "/v1/messages/count_tokens", BODY, client=client)
        assert count["body"] == {"input_tokens": 128} and not count["stream"]
        for kwargs in [
            dict(raw_body="{invalid", key="invalid_json_body"),
            dict(body={**BODY, "stream": "yes"}, key="stream_wrong_type"),
        ]:
            res = do_request(CONFIG, "POST", "/v1/messages", client=client, **kwargs)
            assert res["status"] == 400 and not res["stream_error"] and not res["stream"]


def test_headers_and_redirect():
    assert "authorization" not in build_headers(dict(CONFIG, auth="x-api-key"))
    assert "x-api-key" not in build_headers(CONFIG)
    assert build_headers(CONFIG, {"Authorization": None})["x-api-key"] == "private"
    assert "anthropic-version" not in build_headers(CONFIG, {"anthropic-version": None})

    def handler(request):
        assert request.url.host == "example.invalid" and "cookie" not in request.headers
        return httpx.Response(302, headers={"location": "https://other.invalid", "set-cookie": "test=1"})

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        for _ in range(2):
            assert do_request(CONFIG, "POST", "/v1/messages", BODY, client=client)["status"] == 302


@pytest.mark.parametrize("protocol", PATHS)
def test_protocol_specific_cases(protocol):
    assert applicable(protocol, "cache_5m") == (protocol == "anthropic")
    assert applicable(protocol, "tool_roundtrip")
    params = generation_body(protocol, {**BODY, "output_config": {"effort": "low"}}, "effort_low", "high")
    assert "low" in str(params) and "high" not in str(params)


@pytest.mark.parametrize("protocol", ["chat", "responses"])
def test_openai_multimodal_and_schema(protocol):
    text = {"type": "text", "text": "提取字段"}
    image = {"type": "image", "source": {"type": "base64", "data": "aXQ=", "media_type": "image/png"}}
    payload = generation_body(
        protocol,
        {
            "system": [text],
            "messages": [{"role": "user", "content": [text, image]}],
            "output_config": {"format": {"type": "json_schema", "schema": {"type": "object"}}},
        },
        "output_format_schema",
        "auto",
    )
    msgs = payload["messages" if protocol == "chat" else "input"]
    assert msgs[0]["role"] == "system" and msgs[0]["content"][0]["text"] == "提取字段"
    if protocol == "chat":
        assert msgs[1]["content"][1]["image_url"]["url"] == "data:image/png;base64,aXQ="
        assert payload["response_format"]["json_schema"]["strict"]
    else:
        assert msgs[1]["content"][1]["image_url"] == "data:image/png;base64,aXQ="
        assert payload["text"]["format"]["strict"]


@pytest.mark.parametrize("invalid", ['{"type":"ping","n":NaN}', r'{"type":"ping","s":"\ud800"}'])
def test_invalid_upstream_json_does_not_break_report(invalid):
    data = list(messages("claude-test", "一段中文", "1"))
    res = run("anthropic", [*data[:1], invalid, *data[1:]])
    assert res["stream_error"]
    json.dumps(res, ensure_ascii=False, allow_nan=False).encode()


def test_read_failure_preserves_partial_raw_data(monkeypatch):
    def broken():
        yield b'data: {"type":"ping"}\n\n'
        raise httpx.ReadError("socket interrupted")

    def handler(req):
        return httpx.Response(200, content=broken(), headers={"content-type": "text/event-stream"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = do_request(CONFIG, "POST", "/v1/messages", BODY, client=client)
        assert "socket interrupted" in result["error"]
        assert result["raw_text"] == 'data: {"type":"ping"}\n\n'
        monkeypatch.setattr("backend.transport._MAX_RESPONSE_BYTES", 10)
        result = do_request(CONFIG, "POST", "/v1/messages", BODY, client=client)
        assert "超过" in result["error"] and len(result["raw_text"]) == 10


@pytest.mark.parametrize("completed", [False, True])
def test_heartbeats_cannot_keep_a_request_open_forever(monkeypatch, completed):
    clock = 0
    monkeypatch.setattr("backend.transport.time", SimpleNamespace(monotonic=lambda: clock))
    prefix = b"".join(frames(messages("claude-test", "部分输出", "1"))) if completed else b""
    ping = b": keepalive\n\n"

    def chunks():
        nonlocal clock
        if prefix:
            yield prefix
        for _ in range(3):
            clock += 1
            yield ping
        pytest.fail("达到请求时限后仍在等待上游数据")

    def handler(req):
        return httpx.Response(200, content=chunks(), headers={"content-type": "text/event-stream"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = do_request(CONFIG, "POST", "/v1/messages", BODY, client=client, timeout=3)
    assert "超时" in result["error"]
    assert result["raw_text"].encode() == prefix + ping * 3
    assert result["latency_ms"] == 3000
    if completed:
        assert result["body"]["content"][0]["text"] == "部分输出"


@pytest.mark.parametrize("protocol", list(PATHS))
def test_sync_response_matches_stream(protocol):
    path = PATHS[protocol]

    def handle(request):
        data = json.loads(request.content)
        assert data["stream"] is False and "stream_options" not in data
        assert "accept" not in request.headers or "event-stream" not in request.headers["accept"]
        return httpx.Response(200, json=complete(path, "claude-test", "索引", "demo"))

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        res = do_request(
            dict(CONFIG, protocol=protocol), "POST", "/v1/messages", {**BODY, "stream": False}, client=client
        )
    assert res["generation"] and not res["stream"] and res["events"] == []
    assert res["error"] is None and res["stream_error"] is None
    body = res["body"]
    assert body["content"] == [{"type": "text", "text": "索引"}] and body["stop_reason"] == "end_turn"
    assert (body["usage"]["input_tokens"], body["usage"]["output_tokens"]) == (21, 12)


def test_sync_chat_tool_calls():
    call = {"id": "call_1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}}
    message = {"role": "assistant", "content": None, "tool_calls": [call]}
    body = decode_body("chat", {"id": "x", "choices": [{"message": message, "finish_reason": "tool_calls"}]})
    assert body["content"] == [{"type": "tool_use", "id": "call_1", "name": "f", "input": {"a": 1}}]
    assert body["stop_reason"] == "tool_use"


@pytest.mark.parametrize("protocol", list(PATHS))
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="data: {}\n\n", headers={"content-type": "text/event-stream"}),
        httpx.Response(200, json={"error": "ignored"}),
        httpx.Response(200, json=[]),
        httpx.Response(200, text="<html>"),
    ],
)
def test_malformed_sync_response(protocol, response):
    response = httpx.Response(200, headers=response.headers, content=response.content)
    with httpx.Client(transport=httpx.MockTransport(lambda _: response)) as client:
        res = do_request(
            dict(CONFIG, protocol=protocol), "POST", "/v1/messages", {**BODY, "stream": False}, client=client
        )
    assert res["stream_error"] and res["body"] is None and res["raw_text"]
