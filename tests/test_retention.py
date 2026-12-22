import gzip
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import engine, main, retention, store, transport
from tests.mock_provider import messages
from tests.test_engine import CONFIG, MODEL, run, stream


def sse(events, **headers):
    data = "".join("data: " + json.dumps(e, ensure_ascii=False) + "\n\n" for e in events)
    return httpx.Response(200, content=data, headers={"content-type": "text/event-stream", **headers})


def test_attempt_preview_is_byte_bounded_but_judge_sees_the_tail(monkeypatch):
    text = "界" * (retention.MAX_ATTEMPT_BYTES // 3) + "索引"
    size = len(stream("/v1/messages", text).content)
    result = run(monkeypatch, {"basic_string"}, lambda req: stream(req.url.path, text))["basic_string"]
    assert result["status"] == "passed"
    assert result["input_tokens"] == 21
    attempt = result["attempts"][0]
    assert attempt["truncated"] and attempt["raw_bytes"] == size
    assert "索引" not in attempt["raw_text"] and "�" not in attempt["raw_text"]
    assert len(attempt["raw_text"].encode()) <= retention.MAX_ATTEMPT_BYTES
    assert attempt["events"] and retention.json_size(attempt["events"]) <= retention.MAX_ATTEMPT_BYTES
    assert attempt["body"] is None


def test_transport_limits_saved_event_prefix_without_changing_stream_check(monkeypatch):
    monkeypatch.setattr(retention, "MAX_ATTEMPT_BYTES", 64)
    with httpx.Client(transport=httpx.MockTransport(lambda req: stream(req.url.path))) as client:
        saved = transport.do_request(CONFIG, "POST", "/v1/messages", {}, client=client)
    assert saved["events"] == [] and saved["truncated"]
    assert len(saved["raw_text"].encode()) == 64
    result = run(monkeypatch, {"stream_basic"}, lambda req: stream(req.url.path))["stream_basic"]
    assert result["status"] == "passed" and result["attempts"][0]["events"] == []


def test_budget_covers_retries_and_preserves_usage(monkeypatch):
    monkeypatch.setattr(retention, "MAX_CASE_BYTES", 4096)
    monkeypatch.setattr(engine._Context, "wait", lambda self, seconds: None)
    statuses = iter([429, 529, 200])

    def handle(req):
        code = next(statuses)
        return stream(req.url.path) if code == 200 else httpx.Response(code, text="a" * 1800)

    result = run(monkeypatch, {"basic_string"}, handle)["basic_string"]
    first, *tail = result["attempts"]
    assert first["raw_text"] == "a" * 1800
    assert result["status"] == "passed" and result["output_tokens"] == 12
    assert [a["status"] for a in tail] == [529, 200]
    for a in tail:
        assert a["summary_only"] and a["truncated"] and a["raw_bytes"]
        assert {"raw_text", "events", "request", "headers", "body"}.isdisjoint(a)


def test_concurrent_rounds_share_budget_and_keep_errors(monkeypatch):
    monkeypatch.setattr(retention, "MAX_CASE_BYTES", 12 * 1024)
    result = run(monkeypatch, {"perf_concurrency"}, lambda req: stream(req.url.path, cut=True))
    row = result["perf_concurrency"]
    assert row["status"] == "failed" and len(row["attempts"]) == 10
    assert any(a.get("summary_only") for a in row["attempts"])
    assert all(a["stream_error"] for a in row["attempts"])
    assert retention.json_size(retention.fit_detail(row)) <= retention.MAX_CASE_BYTES


def test_dependency_keeps_only_channel_evidence(monkeypatch):
    monkeypatch.setattr(retention, "MAX_ATTEMPT_BYTES", 16)

    def handle(req):
        data = list(messages(MODEL, "索引", "demo"))
        data[0]["message"]["unused"] = "large unused field"
        data[1]["content_block"] = {"type": "thinking", "thinking": "", "signature": "sample"}
        return sse(data, **{"anthropic-ratelimit-unified-5h": "1"})

    def inspect(ctx, r):
        src = ctx.results["basic_string"]
        assert not hasattr(src, "body") and not hasattr(src, "rounds")
        assert not src.content and "large unused field" not in repr(src)
        assert src.id_formats and src.signatures and src.header_samples == 1
        assert src.subscription_headers == {"anthropic-ratelimit-unified-5h"}

    case = next(c for c in engine.CASES if c.key == "sig_source")
    monkeypatch.setattr(case, "custom", inspect)
    result = run(monkeypatch, {"basic_string", "sig_source"}, handle)
    assert result["sig_source"]["verdict"] == "PASS", result["sig_source"]["issues"]


def test_cache_ttl_uses_seed_count_even_if_attempts_are_summaries(monkeypatch):
    monkeypatch.setattr(retention, "MAX_CASE_BYTES", 4096)
    monkeypatch.setattr(engine._Context, "wait", lambda self, seconds: None)
    counts = iter([(2000, 0), (2000, 0), (0, 2000), (2000, 0)])

    def handle(req):
        write, read = next(counts)
        data = list(messages(MODEL, "ok", "demo"))
        data[0]["message"]["usage"].update(
            cache_creation_input_tokens=write,
            cache_read_input_tokens=read,
            cache_creation=dict(ephemeral_1h_input_tokens=write, ephemeral_5m_input_tokens=0),
        )
        return sse(data)

    result = run(monkeypatch, {"cache_ttl_seed", "cache_1h_ttl"}, handle)["cache_1h_ttl"]
    assert result["verdict"] == "PASS", result["issues"]
    assert result["metrics"]["1h 种子写入 tokens"] == 2000
    assert all(a["summary_only"] for a in result["attempts"])


def test_redaction_and_json_escaping_are_inside_save_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(retention, "MAX_CASE_BYTES", 4096)
    monkeypatch.setattr(retention, "MAX_ATTEMPT_BYTES", 1024)
    db = store.Store(tmp_path)
    tid = db.create({}, [MODEL], [{}])
    attempts = [dict(round=i, raw_text="\x00" * 500, status=200) for i in range(3)]
    db.update_case(tid, 0, 0, dict(status="passed", attempts=attempts))
    assert len(gzip.decompress(db.file(tid, 0, 0).read_bytes())) <= retention.MAX_CASE_BYTES
    saved = db.detail(tid, 0, 0)["attempts"]
    assert len(saved) == 3 and saved[0]["raw_text"] and saved[-1]["summary_only"]
    clean = store.scrubber(CONFIG)
    sample = {"raw_text": "a" * 1019 + CONFIG["api_key"]}
    assert "local" not in retention.preview(sample, clean)["raw_text"]
    sample = {"raw_text": CONFIG["api_key"] * 100}
    db.update_case(tid, 0, 0, clean(dict(status="passed", attempts=[sample])))
    attempt = db.detail(tid, 0, 0)["attempts"][0]
    assert attempt["truncated"] and len(attempt["raw_text"].encode()) <= retention.MAX_ATTEMPT_BYTES


def test_old_detail_rejects_expanded_data_before_json(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCHLEY_DATA_DIR", str(tmp_path))
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        db = main.app.state.store
        tid = db.create({}, [MODEL], [{}])
        db.update_case(tid, 0, 0, dict(status="passed"))
        path = db.file(tid, 0, 0)
        original = path.read_bytes()
        monkeypatch.setattr(store, "MAX_DETAIL_BYTES", len(gzip.decompress(original)))
        assert db.detail(tid, 0, 0)["status"] == "passed"
        path.write_bytes(original + gzip.compress(b"x" * 200_000))
        with pytest.raises(store.DetailTooLarge):
            db.detail(tid, 0, 0)
        response = client.get(f"/api/tasks/{tid}/cases/0/0")
        assert response.status_code == 413 and "解压后超过" in response.json()["detail"]


def test_json_budget_counts_encoded_characters_and_escapes(monkeypatch):
    data = {"message": "界\n🙂", "values": [1, 2, {"k": '"'}]}
    exact = retention.json_size(data)
    monkeypatch.setattr(retention, "MAX_CASE_BYTES", exact)
    assert not retention.exceeds_budget(data)
    monkeypatch.setattr(retention, "MAX_CASE_BYTES", exact - 1)
    assert retention.exceeds_budget(data)
