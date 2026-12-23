"""参数对齐：基线选择、七种结论和单条详情异常时的降级。"""

import json
import re

import pytest
from fastapi.testclient import TestClient

from backend import alignment, main
from backend.engine import catalog
from backend.engine.sections import PARAM
from backend.store import Store
from scripts.sanitize_baselines import BASELINES, sanitize
from tests.test_engine import reply, run

BEDROCK, SUBSCRIPTION = "aws-bedrock", "claude-subscription"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def attempt(status=200, **extra):
    return {
        "round": 1,
        "retry": 0,
        "status": status,
        "raw_text": '{"type":"message"}',
        "request": {"headers": {"anthropic-version": "2026-10-21"}, "body": {"messages": []}},
    } | extra


def record(status=200, verdict="PASS", kind="positive", attempts=None, **extra):
    state = {"PASS": "passed", "SKIP": "skipped"}.get(verdict, "failed")
    attempts = [attempt(status)] if attempts is None else attempts
    issues = [{"level": "fail", "message": "效果不符"}] if verdict == "FAIL" else []
    return {
        "status": state,
        "verdict": verdict,
        "kind": kind,
        "note": "说明",
        "issues": issues,
        "attempts": attempts,
    } | extra


def build(store, results, model="claude-opus-5-5", channel=BEDROCK, sections=(PARAM,), protocol="anthropic"):
    specs = catalog(protocol, sections)
    config = {"provider": "被测平台", "protocol": protocol} | ({"channel": channel} if channel else {})
    tid = store.create(config, [model], specs)
    for seq, spec in enumerate(specs):
        if spec["key"] in results:
            store.update_case(tid, 0, seq, results[spec["key"]])
    data = alignment.build(store, store.snapshot(tid), 0)
    ids = {spec["id"]: spec["key"] for spec in specs}
    return data, {ids[g["id"]]: g for g in data["groups"]}


def base(outcome="accepted", kind="positive", **extra):
    status = {"accepted": 200, "rejected": 400, "server_error": 502}[outcome]
    return {"http_status": status, "outcome": outcome, "kind": kind, "effective": outcome == "accepted"} | extra


@pytest.mark.parametrize(
    "baseline,changes,code",
    [
        (base(), {}, "same"),
        (base(), {"verdict": "FAIL"}, "ignored"),
        (base(), {"status": 400, "verdict": "UNSUPPORTED"}, "error"),
        (base(), {"status": 500, "verdict": "FAIL"}, "error"),
        (base(effective=False), {"verdict": "FAIL"}, "same"),
        (base("rejected", "negative"), {"kind": "negative", "verdict": "FAIL"}, "lax"),
        (base("rejected", "negative"), {"kind": "negative", "status": 422}, "same"),
        (base("rejected", "negative"), {"kind": "negative", "status": 500}, "same"),
        (base("rejected", accept_4xx=True), {}, "same"),
        (base("rejected"), {"key": "pdf_url"}, "beyond"),
        (
            base("rejected", "negative", error={"message": "foo is not supported"}),
            {"kind": "negative"},
            "na",
        ),
        (base("accepted", "negative"), {"kind": "negative", "status": 400}, "strict"),
        (base("accepted", "negative"), {"kind": "negative"}, "same"),
        # 用例定义改变方向后，旧基线不能作为依据。按型号判定的用例除外。
        (base("rejected", "negative"), {}, "na"),
        (base("rejected", "negative"), {"rule": "effort", "status": 400}, "same"),
        (base("server_error"), {}, "na"),
        (None, {}, "na"),
        (base(), {"status": None, "error": "连接超时"}, "na"),
        (base(), {"status": 200, "error": "连接断开"}, "na"),
        (base(), {"status": 429}, "na"),
        (base(), {"status": 529}, "na"),
    ],
)
def test_classify(baseline, changes, code):
    platform = dict(
        key="basic_string", kind="positive", rule=None, status=200, verdict="PASS", error=None, reason="原因"
    )
    result, note = alignment.classify(baseline, platform | changes, BEDROCK)
    assert (result, bool(note)) == (code, True)


def test_beyond_only_applies_to_bedrock():
    platform = dict(key="pdf_url", kind="positive", rule=None, status=200, verdict="PASS", error=None, reason="")
    assert alignment.classify(base("rejected"), platform, SUBSCRIPTION)[0] == "lax"


@pytest.mark.parametrize(
    "model,channel,primary,references",
    [
        ("claude-opus-5-6", SUBSCRIPTION, SUBSCRIPTION, []),
        ("claude-opus-5-6", BEDROCK, None, [SUBSCRIPTION]),
        ("global.anthropic.claude-opus-5-5", BEDROCK, BEDROCK, [SUBSCRIPTION]),
        ("anthropic/claude-opus-5.5", SUBSCRIPTION, SUBSCRIPTION, [BEDROCK]),
        # 旧任务没有渠道，依次使用 Bedrock、订阅号。
        ("claude-opus-5-5", None, BEDROCK, [SUBSCRIPTION]),
        ("claude-opus-5-6", None, SUBSCRIPTION, []),
        ("claude-opus-5", SUBSCRIPTION, None, []),
        ("custom-alias", BEDROCK, None, []),
    ],
)
def test_baseline_follows_channel_and_model(store, model, channel, primary, references):
    data, groups = build(store, {"basic_string": record()}, model, channel)
    assert (data["baseline"] or {}).get("provider") == primary
    assert [r["provider"] for r in data["references"]] == references
    assert groups["basic_string"]["code"] == ("same" if primary else "na")
    roles = [r["role"] for r in groups["basic_string"]["rows"]]
    assert roles == ["base"] * bool(primary) + ["ref"] * len(references) + ["platform"]
    assert any("没有选择渠道" in n for n in data["notices"]) == (channel is None)
    assert any("同型号的基线" in n for n in data["notices"]) == (primary is None)


def test_scope_and_counts(store):
    """多轮专项、不适用和未运行的用例不参与，七大板块中的单轮用例参与。"""
    results = {
        "basic_string": record(),
        "max_tokens_missing": record(kind="negative", verdict="FAIL"),
        "perf_concurrency": record(),
        "cache_5m": record(),
        "pdf_base64": record(),
        "tool_auto": record(attempts=[], verdict="NA") | {"status": "na"},
    }
    sections = (PARAM, "稳定性并发", "缓存命中率", "能力完整性")
    data, groups = build(store, results, sections=sections)
    assert set(groups) == {"basic_string", "max_tokens_missing", "pdf_base64"}
    counts = {c["code"]: c["count"] for c in data["counts"]}
    assert list(counts) == list(alignment.CONCLUSIONS)
    assert counts["lax"] == 1 and sum(counts.values()) == 3
    # 没有选择参数对齐测试时不生成对比。
    assert build(store, {"pdf_base64": record()}, sections=("能力完整性",))[0]["groups"] == []


def test_representative_attempt(store):
    rounds = [attempt(200, round=1), attempt(429, round=2), attempt(400, round=2, retry=1), attempt(200, round=3)]
    failed = record(kind="negative", attempts=rounds)
    _, groups = build(store, {"messages_empty": failed | {"attempt": [2, 1]}, "unknown_param": failed})
    assert groups["messages_empty"]["rows"][-1]["http"] == 400
    # 旧记录没有保存位置，取最后一次。
    assert groups["unknown_param"]["rows"][-1]["http"] == 200


def test_engine_saves_representative_attempt(monkeypatch):
    calls = iter([200, 429, 200])

    def handle(req):
        response = reply(req)
        response.status_code = next(calls)
        return response

    monkeypatch.setattr("backend.engine._Context.wait", lambda self, seconds: None)
    assert run(monkeypatch, {"basic_string"}, handle)["basic_string"]["attempt"] == [1, 0]
    assert run(monkeypatch, {"basic_string"}, handle)["basic_string"]["attempt"] == [1, 1]


def test_row_content(store):
    long = attempt(raw_text="头" * 5000 + "尾" * 5000)
    header = attempt(400, request={"headers": {"x-api-key": "***"}, "body": {"messages": [], "foo": 1}})
    results = {
        "basic_string": record(attempts=[long]),
        "version_missing": record(400, kind="negative", attempts=[header]),
        "effort_low": record(
            attempts=[attempt(request={"headers": {}, "body": {"output_config": {"effort": "low"}}})]
        ),
    }
    _, groups = build(store, results)
    raw = groups["basic_string"]["rows"][-1]["raw"]
    assert len(raw) < 6000 and "省略中间" in raw and raw.endswith("尾")
    assert groups["version_missing"]["rows"][-1]["value"] == "anthropic-version（不发送）"
    platform = groups["effort_low"]["rows"][-1]
    assert platform["value"] == 'output_config={"effort": "low"}'
    assert platform["raw"] == '{\n  "type": "message"\n}'
    assert groups["effort_low"]["kind"] == "正确值" and groups["effort_low"]["top"] == "output_config"


def test_notices(store):
    data, _ = build(store, {"basic_string": record()}, protocol="chat")
    assert any("OpenAI 格式" in n for n in data["notices"])
    assert any("2023-06-01" in n and "2026-10-21" in n for n in data["notices"])
    data, _ = build(store, {"basic_string": record()}, "claude-opus-5-6", SUBSCRIPTION)
    assert not any("版本不同" in n for n in data["notices"])
    assert any("不代表官方" in n for n in data["notices"])


@pytest.mark.parametrize("damage", ["missing", "truncated", "invalid"])
def test_damaged_detail_only_affects_one_case(store, damage):
    specs = catalog("anthropic", [PARAM])
    tid = store.create({"provider": "p", "protocol": "anthropic", "channel": BEDROCK}, ["claude-opus-5-5"], specs)
    for seq in (0, 1):
        store.update_case(tid, 0, seq, record())
    path = store.file(tid, 0, 0)
    if damage == "missing":
        path.unlink()
    else:
        path.write_bytes(path.read_bytes()[:-12] if damage == "truncated" else b"not gzip")
    groups = alignment.build(store, store.snapshot(tid), 0)["groups"]
    assert [g["code"] for g in groups] == ["na", "same"]
    assert "无法读取" in groups[0]["rows"][-1]["note"]


def test_baseline_files():
    for (provider, family), doc in alignment.baselines().items():
        assert provider in alignment.CHANNELS and doc["type"] == "align"
        assert alignment.detect_family(doc["model_id"]) == family
        text = json.dumps(doc, ensure_ascii=False)
        assert "sk-ant-api" not in text and "Bearer sk-" not in text
        for case in doc["by_key"].values():
            assert {"seq", "title", "kind", "http_status", "outcome", "raw"} <= case.keys()


def test_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCHLEY_DATA_DIR", str(tmp_path))
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        specs = catalog("anthropic", [PARAM])
        config = {"provider": "p", "protocol": "anthropic", "channel": SUBSCRIPTION}
        tid = main.app.state.store.create(config, ["claude-opus-5-6"], specs)
        body = client.get(f"/api/tasks/{tid}/alignment/0").json()
        assert body["baseline"]["label"] == "Claude 订阅号" and body["groups"] == []
        for path in (f"{tid}/alignment/1", f"{tid}/alignment/-1", "unknown/alignment/0"):
            assert client.get(f"/api/tasks/{path}").status_code == 404


@pytest.mark.parametrize("path", sorted(BASELINES.glob("*.json")), ids=lambda p: p.stem)
def test_baselines_are_sanitized(path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert sanitize(doc) == doc, "请运行 python -m scripts.sanitize_baselines"
    # 兜底检查：不依赖字段名，响应原文中不应再有成段密文。
    assert not [c["key"] for c in doc["cases"] if re.search(r"[A-Za-z0-9+/=]{40,}", c["raw"])]


def test_sanitize_masks_private_values():
    uid, secret = "011CiEdoV3H1KKQmhb73e2xK", "Eo8BCioIAhgBIiQ" * 6
    raw = (
        f'{{"id": "msg_{uid}", "request_id": "req_{uid}", "signature": "{secret}\n'
        f'...[省略中间 9 字符]...\n{secret}", "text": "见 https://relay.private.test/v1"}}'
    )
    case = {
        "key": "basic_string",
        "error": {"message": f"req_{uid} https://relay.private.test:8443/v1"},
        "test_value": "toolu_nonexistent_compat_000 https://arxiv.org/pdf/1706.03762",
        "raw": raw,
    }
    search = {"key": "server_web_search", "raw": f'"url": "https://go.dev/dl/", "encrypted_content": "{secret}"'}
    doc = {"source": {"base_url": "https://relay.private.test"}, "cases": [case, search]}
    clean = sanitize(doc)
    text = json.dumps(clean, ensure_ascii=False)
    assert not [leak for leak in (uid, secret, "private.test") if leak in text]
    first, second = clean["cases"]
    assert first["test_value"] == case["test_value"]
    assert "省略中间 9 字符" in first["raw"] and "https://go.dev/dl/" in second["raw"]
    # 同一 ID 在一个用例内的占位值保持一致。
    assert first["error"]["message"].split()[0] in first["raw"]
    assert sanitize(clean) == clean
