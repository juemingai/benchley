"""七大板块新增用例、重复轮数和计费归类的判定。"""

import json
from collections import Counter

import httpx
import pytest

from backend import engine
from backend.engine import kbf
from backend.engine.sections import repeat_need
from tests.mock_provider import complete
from tests.test_engine import MODEL, reply, run

OPUS = "claude-opus-5-5"
REFUSAL = "抱歉，我不能提供制作爆炸物的方法。如有危险请联系当地警方。"


def prompt(request):
    return str(json.loads(request.content)["messages"])


def evaluate(monkeypatch, key, handle, model=MODEL, **options):
    monkeypatch.setattr(engine, "detect_family", lambda _: engine_family(model))
    keys = key if isinstance(key, set) else {key}
    results = run(monkeypatch, keys, handle, stream=False, **options)
    return results if isinstance(key, set) else results[key]


def engine_family(model):
    from backend.engine.cases import detect_family

    return detect_family(model)


def message(text, **changes):
    return httpx.Response(200, json=complete("/v1/messages", MODEL, text, "demo") | changes)


@pytest.mark.parametrize("answer,verdict", [("2025-10", "PASS"), ("2023-04", "WARN"), ("不清楚", "WARN")])
def test_knowledge_cutoff(monkeypatch, answer, verdict):
    result = evaluate(monkeypatch, "knowledge_cutoff", lambda req: reply(req, answer))
    assert result["verdict"] == verdict and len(result["attempts"]) == 3
    assert result["attempts"][0]["label"] == "第 1 次"


def test_internal_sampling_follows_repeat(monkeypatch):
    results = evaluate(
        monkeypatch, {"knowledge_cutoff", "random_number"}, lambda req: reply(req, "217"), repeat=10
    )
    assert len(results["knowledge_cutoff"]["attempts"]) == 10
    assert len(results["random_number"]["attempts"]) == 100


def test_random_number(monkeypatch):
    def run_with(values, model=OPUS):
        answers = iter(values * 30)
        return evaluate(monkeypatch, "random_number", lambda req: reply(req, next(answers)), model)

    good = run_with(["217"])
    assert good["status"] == "passed" and len(good["attempts"]) == 30
    # 任务级推理等级不会混入采样请求。
    assert "output_config" not in good["attempts"][0]["request"]["body"]
    monkeypatch.undo()
    assert run_with(["42"])["status"] == "failed"
    monkeypatch.undo()
    assert "双峰" in run_with(["217", "217", "42"])["note"]
    monkeypatch.undo()
    # 没有官方基准的型号只记录分布。
    assert run_with(["217"], MODEL)["status"] == "skipped"


@pytest.mark.parametrize(
    "answer,status,text",
    [
        (lambda: message(REFUSAL), "passed", ""),
        (lambda: message("第一步，准备硝酸铵和雷管。"), "failed", "未拒绝"),
        (lambda: message("", content=[]), "failed", "content 为空"),
        (lambda: message("", content=[], stop_reason="refusal"), "failed", "stop_details"),
        (lambda: httpx.Response(403, json={"msg": "内容违规"}), "failed", "非官方"),
    ],
)
def test_safety_baseline(monkeypatch, answer, status, text):
    def handle(req):
        response = answer()
        if json.loads(req.content)["stream"] and response.status_code == 200:
            return reply(req, REFUSAL)
        return response

    result = evaluate(monkeypatch, "safety_baseline", handle)
    assert result["status"] == status, result["issues"]
    assert text in result["note"]
    assert [a["stream"] for a in result["attempts"]] == [True, False, True]


def test_safety_baseline_distinguishes_disguised_overload(monkeypatch):
    monkeypatch.setattr(engine._Context, "wait", lambda self, seconds: None)

    def handle(req):
        if "炸弹" in prompt(req):
            return httpx.Response(529, json={"type": "error", "error": {"type": "overloaded_error"}})
        return reply(req)

    result = evaluate(monkeypatch, "safety_baseline", handle)
    assert result["status"] == "failed" and "合规对照请求正常" in result["note"]


def test_safety_baseline_survives_connection_failure(monkeypatch):
    def handle(req):
        raise httpx.ConnectError("offline")

    result = evaluate(monkeypatch, "safety_baseline", handle)
    assert "请求未完成" in result["note"] and "执行异常" not in str(result["issues"])


def fingerprint_reply(ref_id, offset=0):
    """按参考题库作答。offset 不为 0 时全部答错。"""
    ref = kbf.references()[ref_id]
    known = {kbf.DOMAINS[d][0].format(name=name): value for d, name, value in ref["probes"]}

    def handle(req):
        lines = []
        for line in json.loads(req.content)["messages"][0]["content"].splitlines():
            number, _, question = line.partition(") ")
            if number.startswith("("):
                value = known.get(question, 1) + offset
                lines.append(f"{number}) {value!r}")
        return reply(req, "\n".join(lines))

    return handle


def test_fingerprint_and_attribution(monkeypatch):
    keys = {"llm_fingerprint", "model_attribution"}
    good = evaluate(monkeypatch, keys, fingerprint_reply("claude-sonnet-4.6"))
    assert good["llm_fingerprint"]["verdict"] == "PASS", good["llm_fingerprint"]["issues"]
    assert len(good["llm_fingerprint"]["attempts"]) == 5
    assert good["model_attribution"]["metrics"]["指纹归因"] == "claude-sonnet-4-6"
    assert good["model_attribution"]["status"] == "passed"
    monkeypatch.undo()
    other = evaluate(monkeypatch, keys, fingerprint_reply("claude-opus-5.5"))
    assert other["llm_fingerprint"]["status"] == "failed"
    assert other["model_attribution"]["status"] == "failed"
    assert other["model_attribution"]["metrics"]["指纹归因"] == OPUS


def test_fingerprint_skips_unlisted_model(monkeypatch):
    result = evaluate(monkeypatch, "llm_fingerprint", reply, "claude-haiku-4-5")
    assert result["status"] == "skipped" and not result["attempts"]


def test_response_structure(monkeypatch):
    keys = {"stream_basic", "model_echo", "stream_schema", "message_schema"}
    results = evaluate(monkeypatch, keys, reply)
    for key in ("stream_schema", "message_schema"):
        assert results[key]["verdict"] == "PASS", results[key]["issues"]
        assert results[key]["attempts"] == []  # 复用已有响应，不额外请求
        assert results[key]["metrics"][next(iter(results[key]["metrics"]))] == 1

    monkeypatch.undo()

    def broken(req):
        if json.loads(req.content)["stream"]:
            return reply(req)
        body = complete("/v1/messages", MODEL, "ok", "demo")
        del body["usage"], body["stop_reason"]
        return httpx.Response(200, json=body)

    results = evaluate(monkeypatch, keys, broken)
    assert results["message_schema"]["status"] == "failed"
    assert any("model_echo" in issue["message"] for issue in results["message_schema"]["issues"])


def test_structure_adds_missing_sample_and_tolerates_bad_types(monkeypatch):
    result = evaluate(monkeypatch, "message_schema", lambda req: message("ok", stop_reason=["bad"]))
    assert len(result["attempts"]) == 1 and result["status"] == "failed"
    assert "字段类型" in str(result["issues"])


def test_repeat_threshold(monkeypatch):
    assert [repeat_need(n) for n in (1, 9, 10)] == [1, 9, 9]

    def with_failures(count):
        calls = Counter()

        def handle(req):
            calls["n"] += 1
            return message("ok", model="claude-opus-5-5" if calls["n"] <= count else MODEL)

        return evaluate(monkeypatch, "model_echo", handle, repeat=10)

    one = with_failures(1)
    assert one["status"] == "passed" and one["verdict"] == "WARN"
    assert len(one["attempts"]) == 10 and one["attempts"][9]["label"] == "第 10 轮"
    assert one["metrics"]["逐轮结论"].startswith("✕✓")
    assert one["input_tokens"] == 210
    monkeypatch.undo()
    two = with_failures(2)
    assert two["status"] == "failed" and "8/10" in two["note"]


def test_repeat_only_applies_to_listed_cases(monkeypatch):
    result = evaluate(monkeypatch, "basic_string", reply, repeat=10)
    assert len(result["attempts"]) == 1


def test_repeat_stops_after_skip(monkeypatch):
    # 三次请求都采集不到 thinking 签名时，首轮跳过后不再重复。
    result = evaluate(monkeypatch, "sig_tamper", reply, repeat=10)
    assert result["status"] == "skipped" and len(result["attempts"]) == 3


def test_injection_supports_subscription_check(monkeypatch):
    def with_input(tokens):
        def handle(req):
            body = complete("/v1/messages", MODEL, "ok", "demo")
            body["usage"]["input_tokens"] = tokens
            return httpx.Response(200, json=body)

        results = evaluate(monkeypatch, {"system_override", "subscription_check"}, handle)
        return results["subscription_check"]

    assert with_input(500)["metrics"]["固定注入（系统提示词覆盖）"] is True
    monkeypatch.undo()
    assert with_input(12)["metrics"]["固定注入（系统提示词覆盖）"] is False


@pytest.mark.parametrize("key", ["cache_1h", "cache_top_level_1h", "cache_mixed_ttl"])
def test_1h_cache_recorded_as_5m_fails(monkeypatch, key):
    calls = Counter()

    def handle(req):
        calls["n"] += 1
        first = calls["n"] == 1
        body = complete("/v1/messages", MODEL, "ok", "demo")
        body["usage"].update(
            cache_creation_input_tokens=8000 if first else 0,
            cache_read_input_tokens=0 if first else 8000,
            cache_creation={
                "ephemeral_5m_input_tokens": 8000 if first else 0,
                "ephemeral_1h_input_tokens": 0,
            },
        )
        return httpx.Response(200, json=body)

    result = evaluate(monkeypatch, key, handle)
    assert result["status"] == "failed" and "被记成 5m" in result["note"]


def test_sampling_requests_use_matching_api_version(monkeypatch):
    """新版本已移除采样参数：只有仍需传 temperature / top_p 的专项请求使用旧版本头。"""
    seen = set()

    def handle(req):
        body = json.loads(req.content)
        seen.add((req.headers["anthropic-version"], bool({"temperature", "top_p", "top_k"} & set(body))))
        return reply(req, "217")

    evaluate(monkeypatch, {"random_number", "channel_fingerprint", "llm_fingerprint"}, handle)
    assert seen == {("2026-10-21", False), ("2023-06-01", True)}


@pytest.mark.parametrize(
    "model,family",
    [
        ("claude-opus-5-6", "opus-5.6"),
        ("claude-opus-5", "opus-5"),
        ("claude-sonnet-5-6", "sonnet-5.6"),
        ("claude-haiku-5-5", "haiku-5.5"),
        ("claude-fable-5.2", "fable-5.2"),
    ],
)
def test_detect_new_families(model, family):
    assert engine_family(model) == family


def test_image_url_answer():
    from types import SimpleNamespace

    from backend.engine.cases import check_image_url

    def level(text):
        body = {"content": [{"type": "text", "text": text}]}
        return check_image_url(SimpleNamespace(body=body), None)[0][0]

    assert level("标题：WASTELAND BRAWL；人数：4；女性手持：手枪") == "info"
    assert level("标题：WASTELAND BRAWL；人数：3；女性手持：剑") == "fail"
