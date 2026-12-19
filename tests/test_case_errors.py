import json

import httpx
import pytest

from backend import engine, main, store
from backend.adapters.stream import MAX_JSON_DEPTH, JSONDepthError, read_json
from tests.mock_provider import messages
from tests.test_engine import CONFIG, MODEL, run, stream
from tests.test_retention import sse


def test_json_depth_counts_containers_including_empty_ones():
    payload = '{"a":' * (MAX_JSON_DEPTH - 1) + "[]" + "}" * (MAX_JSON_DEPTH - 1)
    assert read_json(payload)
    with pytest.raises(JSONDepthError, match="128"):
        read_json("[0," + payload + "]")
    with pytest.raises(JSONDepthError):
        read_json("[" * 1500 + "]" * 1500)


@pytest.mark.parametrize("is_stream", [False, True])
def test_deep_json_is_a_case_error(monkeypatch, is_stream):
    data = "[" * 129 + "]" * 129

    def handle(req):
        if is_stream:
            return httpx.Response(
                200, text=f"data: {data}\n\n", headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(400, text=data, headers={"content-type": "application/json"})

    key = "basic_string" if is_stream else "max_tokens_negative"
    result = run(monkeypatch, {key}, handle)[key]
    assert result["status"] == "error" and "128" in result["note"]
    assert not result["attempts"][0]["events"] and result["attempts"][0]["body"] is None


@pytest.mark.parametrize("failure", ["scrub", "detail"])
def test_bad_case_does_not_interrupt_later_cases_or_models(monkeypatch, tmp_path, failure):
    keys = {"basic_string", "content_text_blocks"}
    cases = [c for c in engine.CASES if c.key in keys]
    monkeypatch.setattr(engine, "CASES", cases)
    monkeypatch.setattr(
        engine.transport,
        "make_client",
        lambda: httpx.Client(transport=httpx.MockTransport(lambda req: stream(req.url.path))),
    )
    db = store.Store(tmp_path)
    models = [MODEL, MODEL + "-2"]
    tid = db.create({}, models, engine.catalog("anthropic"))
    if failure == "scrub":

        def scrub(config):
            def clean(record):
                if "索引" in json.dumps(record["attempts"][0]["request"], ensure_ascii=False):
                    raise RecursionError(CONFIG["api_key"])
                return record

            return clean

        monkeypatch.setattr(main, "scrubber", scrub)
    else:
        replace = store.os.replace

        def write(src, dst):
            if dst.name.endswith("-0.json.gz"):
                raise OSError(CONFIG["api_key"])
            replace(src, dst)

        monkeypatch.setattr(store.os, "replace", write)
    main.run_task(tmp_path, tid, CONFIG, models)
    task = db.snapshot(tid)
    assert task["status"] == "completed"
    for i in range(2):
        rows = task["cases"][i * 2 : i * 2 + 2]
        assert [row["status"] for row in rows] == ["error", "passed"]
        assert rows[0]["requests"] == 1
        error = db.detail(tid, i, 0)
        assert error["status"] == "error" and error["attempts"] == []
        assert "保存失败" in error["note"] and CONFIG["api_key"] not in json.dumps(error)
        assert db.detail(tid, i, 1)["attempts"]
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_numbers_never_replace_valid_detail(tmp_path, number):
    db = store.Store(tmp_path)
    tid = db.create({}, [MODEL], [{}])
    db.update_case(tid, 0, 0, {"status": "passed"})
    with pytest.raises(ValueError):
        db.update_case(tid, 0, 0, {"status": "failed", "metrics": {"bad": number}})
    assert db.detail(tid, 0, 0) == {"status": "passed"}
    assert not list(tmp_path.rglob("*.tmp"))


def test_overflowing_float_usage_is_not_added_to_metrics(monkeypatch):
    def handle(_):
        data = list(messages(MODEL, "ok", "demo"))
        data[0]["message"]["usage"].update(input_tokens=1e308, cache_read_input_tokens=1e308)
        return sse(data)

    result = run(monkeypatch, {"cache_5m"}, handle)["cache_5m"]
    assert result["input_tokens"] is None and result["cache_read_input_tokens"] is None
    assert result["metrics"]["Σ总输入 tokens(含种子轮)"] == 0
    json.dumps(result, allow_nan=False)
