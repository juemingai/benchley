"""在内存里模拟 HTTP 传输，逐层检查原套件、流式协议、判定以及完整请求记录。"""

import json
from collections import Counter
from threading import Event

import httpx
import pytest

from backend import engine
from backend.engine.sections import DEFAULT_SECTIONS, PARAM, REPEAT_KEYS, SECTIONS
from tests.mock_provider import STREAMS, complete

MODEL = "claude-sonnet-4-6"
CONFIG = {
    "base_url": "https://mock.invalid",
    "api_key": "local-only",
    "auth": "bearer",
    "protocol": "anthropic",
    "headers": {},
    "effort": "auto",
    "stream": True,
}


def stream(path, text="索引 灰度 traffic regression", *, cut=False):
    events = list(STREAMS[path](MODEL, text, "test-id"))
    lines = []
    for e in events[:-1] if cut else events:
        if isinstance(e, dict) and "type" in e:
            lines.append(f"event: {e['type']}\n")
        data = e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)
        lines.append(f"data: {data}\n\n")
    return httpx.Response(200, content="".join(lines).encode(), headers={"Content-Type": "text/event-stream"})


def reply(request, text="索引 灰度 traffic regression"):
    """按请求中的 stream 返回 SSE 或完整 JSON。"""
    path = request.url.path
    if json.loads(request.content).get("stream") is True:
        return stream(path, text)
    return httpx.Response(200, json=complete(path, MODEL, text, "test-id"))


def run(monkeypatch, keys, handle, protocol="anthropic", stop=None, **options):
    cases = [c for c in engine.CASES if c.key in keys]
    assert len(cases) == len(keys)
    monkeypatch.setattr(engine, "CASES", cases)
    monkeypatch.setattr(
        engine.transport, "make_client", lambda: httpx.Client(transport=httpx.MockTransport(handle))
    )
    started = []
    results = {}

    def finish(key, result):
        assert key in started
        assert key not in results
        json.dumps(result, allow_nan=False)
        results[key] = result

    engine.evaluate(
        dict(CONFIG, protocol=protocol, **options), MODEL, started.append, finish, stop or (lambda: False)
    )
    assert Counter(started) == Counter(results.keys())
    if stop is None:
        assert set(results) == set(keys)
    return results


def test_unrecognized_model_records_probe_without_scoring(monkeypatch):
    monkeypatch.setattr(engine, "detect_family", lambda _: None)
    result = run(monkeypatch, {"effort_low"}, lambda req: stream(req.url.path))["effort_low"]
    assert result["status"] == "skipped"
    assert result["attempts"] and "仅记录" in result["note"]


def test_catalog():
    assert len(engine.CASES) == 168
    native = engine.catalog("anthropic")
    assert len(native) == len({c["id"] for c in native}) == len({c["key"] for c in native}) == 167
    assert all(c["applicable"] and c["key"] != "context_oversized" for c in native)
    counts = Counter(c["dimension"] for c in native)
    assert set(counts) == set(SECTIONS)
    assert counts[PARAM] == 124 and sum(counts[name] for name in DEFAULT_SECTIONS) == 43
    assert {c["key"] for c in engine.catalog("anthropic", [PARAM])} == {
        c["key"] for c in native if c["dimension"] == PARAM
    }
    assert REPEAT_KEYS <= {c["key"] for c in engine.catalog("anthropic", DEFAULT_SECTIONS)}
    for protocol, applicable in {"chat": 70, "responses": 71}.items():
        rows = engine.catalog(protocol)
        assert [c["id"] for c in rows] == [c["id"] for c in native]
        by_key = {c["key"]: c["applicable"] for c in rows}
        assert sum(by_key.values()) == applicable
        assert by_key["basic_string"] and not by_key["cache_5m"]


@pytest.mark.parametrize("protocol", ["anthropic", "chat", "responses"])
def test_generation_and_na(monkeypatch, protocol):
    def handle(request):
        assert json.loads(request.content)["stream"] is True
        return stream(request.url.path)

    results = run(monkeypatch, {"basic_string", "stream_basic", "cache_prewarm"}, handle, protocol)
    for name in ("basic_string", "stream_basic"):
        r = results[name]
        assert r["status"] == "passed", r["issues"]
        assert (r["input_tokens"], r["output_tokens"]) == (21, 12)
        assert len(r["attempts"]) == 1
        a = r["attempts"][0]
        assert a["round"] == 1 and a["retry"] == 0 and "data:" in a["raw_text"]
        assert a["events"] and a["request"]["body"]["stream"] is True
    if protocol != "anthropic":
        assert results["cache_prewarm"]["status"] == "na"
        assert results["cache_prewarm"]["attempts"] == []


def test_negative_and_auxiliary(monkeypatch):
    def handle(req):
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        return httpx.Response(
            400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}}
        )

    keys = {
        "stream_wrong_type",
        "invalid_json_body",
        "max_tokens_missing",
        "model_missing",
        "stream_invalid_param",
        "models_list",
    }
    results = run(monkeypatch, keys, handle)
    bodies = {k: r["attempts"][0]["request"]["body"] for k, r in results.items()}
    assert "model" not in bodies["model_missing"]
    assert "max_tokens" not in bodies["max_tokens_missing"]
    assert bodies["invalid_json_body"] == "{not valid json"
    assert bodies["stream_wrong_type"]["stream"] == "yes"
    assert bodies["stream_invalid_param"]["stream"] is True
    assert bodies["stream_invalid_param"]["max_tokens"] == -5
    assert all(r["status"] == "passed" for r in results.values())


def test_concurrency_records_every_call_and_detects_cut(monkeypatch):
    r = run(monkeypatch, {"perf_concurrency"}, lambda req: stream(req.url.path, cut=True))["perf_concurrency"]
    assert r["status"] == "failed"
    assert len(r["attempts"]) == 10  # 第一档全部失败时，原套件不再继续下一档。
    assert all(a["stream_error"] and a["raw_text"] for a in r["attempts"])


def test_all_rounds_and_latency(monkeypatch):
    def handle(req):
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        return reply(req)

    results = run(monkeypatch, {"perf_latency", "perf_concurrency", "cache_5m"}, handle)
    conc = results["perf_concurrency"]
    assert conc["status"] == "passed", conc["issues"]
    assert [a["round"] for a in conc["attempts"]] == list(range(1, 31))
    assert conc["input_tokens"] == 30 * 21
    latency = results["perf_latency"]
    assert len(latency["attempts"]) == 15
    assert sum(a["stream"] for a in latency["attempts"]) == 5
    assert sum(a["generation"] for a in latency["attempts"]) == 10
    cache = results["cache_5m"]
    assert len(cache["attempts"]) == 21
    assert len(cache["attempts"][0]["request"]["body"]["system"][0]["text"]) > 4000


@pytest.mark.parametrize(
    "failure,where", [(1, "服务端错误"), (2, "Session B 第 1 轮"), (4, "Session B 第 2 轮")]
)
def test_context_isolation_cannot_pass_after_http_failure(monkeypatch, failure, where):
    calls = 0

    def handle(req):
        nonlocal calls
        calls += 1
        if calls == failure:
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        # 正常轮次带回本会话编号，避免其他召回失败掩盖 HTTP 状态漏判。
        return stream(req.url.path, json.loads(req.content)["messages"][0]["content"])

    result = run(monkeypatch, {"context_isolation"}, handle)["context_isolation"]
    assert result["status"] == "failed"
    assert where in result["note"] and "503" in result["note"]
    assert result["attempts"][failure - 1]["status"] == 503
    if failure <= 2:
        assert calls == failure


def test_retry_each_attempt_and_missing_dependency(monkeypatch):
    monkeypatch.setattr(engine._Context, "wait", lambda self, seconds: None)
    statuses = iter([429, 529, 200])

    def handle(req):
        code = next(statuses)
        return stream(req.url.path) if code == 200 else httpx.Response(code, json={"type": "error"})

    results = run(monkeypatch, {"tool_auto", "tool_roundtrip"}, handle)
    attempts = results["tool_auto"]["attempts"]
    assert [a["status"] for a in attempts] == [429, 529, 200]
    assert [a["retry"] for a in attempts] == [0, 1, 2]
    assert results["tool_roundtrip"]["status"] == "skipped"
    assert not results["tool_roundtrip"]["attempts"]


def test_only_self_contained_cases_can_be_rerun():
    keys = {c.key for c in engine.CASES}
    assert engine._NOT_RERUNNABLE < keys
    assert engine.rerunnable("anthropic", "model_echo") and not engine.rerunnable("anthropic", "sig_source")
    assert not engine.rerunnable("chat", "sig_tamper")


def test_cancel_during_retry(monkeypatch):
    flag = Event()

    def handle(req):
        flag.set()
        return httpx.Response(429, json={"type": "error"})

    results = run(monkeypatch, {"basic_string", "perf_latency"}, handle, stop=flag.is_set)
    assert set(results) == {"basic_string"}
    assert len(results["basic_string"]["attempts"]) == 1


def test_reject_json_and_keep_network_error_distinct(monkeypatch):
    def handle(req):
        if "索引" in req.content.decode():
            return httpx.Response(200, json={"content": [{"type": "text", "text": "索引"}]})
        raise httpx.ReadTimeout("timeout")

    results = run(monkeypatch, {"basic_string", "content_text_blocks"}, handle)
    assert results["basic_string"]["status"] == "failed"
    assert results["content_text_blocks"]["status"] == "error"


def test_absent_usage_distinct_from_zero(monkeypatch):
    assert engine._usage([])["output_tokens"] is None
    sample = [{"body": {"usage": {"output_tokens": 0}}}]
    assert engine._usage(sample)["output_tokens"] == 0
    result = run(monkeypatch, {"max_tokens_negative"}, lambda req: httpx.Response(400, json={}))
    assert result["max_tokens_negative"]["input_tokens"] is None


def test_dependent_tool_roundtrip(monkeypatch):
    def handle(req):
        body = json.loads(req.content)
        assert body["stream"] is True
        if len(body["messages"]) > 1:
            result = body["messages"][-1]["content"][0]
            assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_demo"
            return stream(req.url.path, "深圳气温为 26 摄氏度")
        events = list(STREAMS[req.url.path](MODEL, "", "demo"))
        events[1]["content_block"] = {
            "type": "tool_use",
            "id": "toolu_demo",
            "name": "get_weather",
            "input": {},
        }
        events[2]["delta"] = {"type": "input_json_delta", "partial_json": '{"city":'}
        events[3]["delta"] = {"type": "input_json_delta", "partial_json": '"深圳"}'}
        events[-2]["delta"]["stop_reason"] = "tool_use"
        raw = "".join("data: " + json.dumps(e) + "\n\n" for e in events)
        return httpx.Response(200, content=raw, headers={"content-type": "text/event-stream"})

    results = run(monkeypatch, {"tool_auto", "tool_roundtrip"}, handle)
    assert [r["status"] for r in results.values()] == ["passed", "passed"]
    # 单独重跑时先执行所依赖的用例，只返回目标用例的记录。
    config = dict(CONFIG, protocol="anthropic", stream=True, repeat=1)
    record = engine.rerun(config, MODEL, "tool_roundtrip", lambda: False)
    assert record["status"] == "passed" and len(record["attempts"]) == 1
    assert engine.rerun(config, MODEL, "tool_roundtrip", lambda: True)["status"] == "skipped"


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("protocol", ["anthropic", "chat", "responses"])
def test_whole_suite_follows_response_mode(monkeypatch, protocol, streaming):
    # 固定回复故意不会答对所有题。检查每个用例可独立执行，所有请求都可追溯。
    def handle(req):
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        if req.content == b"{not valid json":
            return httpx.Response(400, json={"type": "error"})
        return reply(req)

    monkeypatch.setattr(engine._Context, "wait", lambda self, seconds: None)
    keys = {item["key"] for item in engine.catalog(protocol)}
    results = run(monkeypatch, keys, handle, protocol, stream=streaming)
    always = {c.key for c in engine.CASES if isinstance(c.body, dict) and c.body.get("stream") is True}
    for key, result in results.items():
        assert result["status"] != "error", (key, result["note"])
        for a in result["attempts"]:
            # 延迟、安全基线和结构校验同时使用两种方式，与任务设置无关。
            if key in {
                "invalid_json_body",
                "stream_wrong_type",
                "perf_latency",
                "safety_baseline",
                "stream_schema",
                "message_schema",
            }:
                continue
            if a["request"]["path"] in STREAMS:
                expected = streaming or key in always
                assert a["stream"] is expected and a["request"]["body"]["stream"] is expected, key


def test_expectations_are_readable_and_model_specific():
    from types import SimpleNamespace

    from backend.engine.checks import resolve_kind

    by_key = {c.key: c for c in engine.CASES}
    model = SimpleNamespace(family="sonnet-4.6")
    for case in by_key.values():
        _, expected = resolve_kind(model, case)
        assert any("一" <= char <= "龥" for char in expected), (case.key, expected)
    assert "HTTP 400" in resolve_kind(model, by_key["messages_empty"])[1]
    assert "HTTP 200" in resolve_kind(model, by_key["effort_low"])[1]
    assert "HTTP 4xx" in resolve_kind(model, by_key["effort_xhigh"])[1]
    assert "探测" in resolve_kind(SimpleNamespace(family=None), by_key["effort_xhigh"])[1]


def test_cache_wait_overlaps_other_cases():
    suite = engine._suite(DEFAULT_SECTIONS)
    first, dependent, exclusive = engine._phases(suite)
    assert first[0].key == "cache_ttl_seed"
    assert [c.key for c in exclusive] == [
        "perf_latency",
        "perf_concurrency",
        "multi_channel",
        "cache_1h_ttl",
        "sig_source",
        "subscription_check",
        "stream_schema",
        "message_schema",
    ]
    assert sorted(c.key for c in [*first, *dependent, *exclusive]) == sorted(c.key for c in suite)
