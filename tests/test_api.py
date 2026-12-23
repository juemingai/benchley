"""用本机模拟上游跑 API 和存储。限制用例集，避免启动真实子进程及缓存等待。"""

import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from backend import engine, main
from backend.engine.sections import DEFAULT_SECTIONS, PARAM
from tests.mock_provider import MODELS, TOKEN, serve

CHANNEL = "claude-subscription"


@pytest.fixture(scope="module")
def upstream():
    with serve() as url:
        yield url


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCHLEY_DATA_DIR", str(tmp_path))


@pytest.fixture
def config(upstream):
    return dict(
        provider="本地模拟",
        api_key=TOKEN,
        base_url=upstream + "/v1/",
        headers={"X-Provider-Key": "secret-demo-header"},
    )


def connect(client, config):
    response = client.post("/api/connect", json=config)
    assert response.status_code == 200, response.text
    return dict(config=config, token=response.json()["token"])


def run_inline(self, config, models, specs, options):
    tid = self.store.create(config.public() | options, models, specs)
    main.run_task(self.store.root, tid, config.model_dump() | options, models)
    return tid


def test_allowed_hosts(monkeypatch):
    monkeypatch.setenv("BENCHLEY_ALLOWED_HOSTS", " benchley.example.com, , example.org,")
    assert main.allowed_hosts() == ["benchley.example.com", "example.org"]
    monkeypatch.setenv("BENCHLEY_ALLOWED_HOSTS", "")
    assert main.allowed_hosts() == main.DEFAULT_ALLOWED_HOSTS


def test_host_guard():
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        for host in ("127.0.0.1:8000", "localhost:5173", "[::1]:8000"):
            assert client.get("/api/health", headers={"Host": host}).status_code == 200
        for host in ("foreign.invalid", "localhost.invalid:8000", "[::2]:8000", "testserver"):
            headers = {"Host": host, "Origin": f"http://{host}"}
            assert client.get("/api/tasks", headers=headers).status_code == 400
            assert client.post("/api/connect", headers=headers, json={}).status_code == 400


@pytest.mark.parametrize(
    "base_url,origin",
    [
        ("http://localhost:5173", "http://localhost:5173"),
        ("http://[::1]:8000", "http://[::1]:8000"),
        ("https://localhost", "https://LOCALHOST:443"),
        ("http://localhost", "http://localhost"),
    ],
)
def test_same_origin_post(base_url, origin):
    with TestClient(main.app, base_url=base_url) as client:
        # 空配置会进入参数校验，无需请求上游。
        assert client.post("/api/connect", headers={"Origin": origin}, json={}).status_code == 422


def test_cross_origin_post():
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        path = "/api/tasks/missing/stop"
        for origin in (
            "https://127.0.0.1:8000",
            "http://localhost:8000",
            "http://127.0.0.1",
            "http://127.0.0.1:8001",
            "http://127.0.0.1:8000/",
            "null",
            "",
        ):
            assert client.post(path, headers={"Origin": origin}, json={}).status_code == 403
        duplicate = [("Origin", "http://127.0.0.1:8000"), ("Origin", "http://foreign.invalid")]
        assert client.post(path, headers=duplicate, json={}).status_code == 403
        assert client.post(path, json={}).status_code == 404
        assert client.post(path, content="{}").status_code == 415


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
@pytest.mark.parametrize("auth", ["bearer", "x-api-key"])
@pytest.mark.parametrize(
    "protocol,path",
    [
        ("anthropic", "/v1/messages"),
        ("chat", "/v1/chat/completions"),
        ("responses", "/v1/responses"),
    ],
)
def test_flow(config, host, auth, protocol, path, streaming, monkeypatch):
    config["base_url"] = config["base_url"].replace("127.0.0.1", host)
    config.update(protocol=protocol, auth=auth)
    monkeypatch.setattr(main.Workers, "start", run_inline)
    monkeypatch.setattr(engine, "CASES", [c for c in engine.CASES if c.key == "basic_string"])
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        session = connect(client, config)
        payload = dict(session, models=list(MODELS), sections=[PARAM], stream=streaming, channel=CHANNEL)
        assert client.post("/api/tasks", json=payload).status_code == 400
        listing = client.post("/api/models", json=session).json()
        assert listing["models"] == list(MODELS)
        assert {c["id"]: c["models"] for c in listing["channels"]} == {
            "aws-bedrock": [],
            "claude-subscription": ["claude-opus-5-6"],
        }
        assert {s["name"]: s["total"] for s in listing["sections"] if s["total"]} == {PARAM: 1}
        for invalid in (["missing"], [MODELS[0]] * 2):
            assert client.post("/api/tasks", json=payload | {"models": invalid}).status_code == 400
        create = client.post("/api/tasks", json=payload)
        assert create.status_code == 201
        assert client.post("/api/tasks", json=payload).status_code == 409

        task = "/api/tasks/" + create.json()["id"]
        snapshot = client.get(task).json()
        assert snapshot["status"] == "completed"
        assert [case["status"] for case in snapshot["cases"]] == ["passed", "failed", "failed", "passed"]
        assert "attempts" not in snapshot["cases"][0]
        history = client.get("/api/tasks").json()
        assert history[0]["done"] == history[0]["total"] == 4
        assert "api_key" not in history[0]["config"]
        assert "headers" not in history[0]["config"]
        result = client.get(task + "/cases/0/0").json()
        assert result["output_tokens"] == 12
        request = result["attempts"][0]["request"]
        assert request["path"] == path and request["body"]["stream"] is streaming
        assert ("authorization" in request["headers"]) == (auth == "bearer")
        assert ("x-api-key" in request["headers"]) == (auth == "x-api-key")
        assert "x-provider-key" in request["headers"]
        assert history[0]["config"]["stream"] is streaming
        assert "索引" in client.get(task + "/cases/1/0").json()["attempts"][0]["raw_text"]
        assert "非流式响应" in client.get(task + "/cases/2/0").json()["attempts"][0]["raw_text"]
        for secret in (TOKEN, *config["headers"].values()):
            assert secret not in json.dumps([history, snapshot, result])


@pytest.mark.parametrize(
    "invalid",
    [
        {"provider": " "},
        {"base_url": "file:///tmp/test"},
        {"base_url": "https://example.org/v1?"},
        {"base_url": "https://example.org/v1#"},
        {"api_key": ""},
        {"headers": {"Authorization": "forbidden"}},
        {"headers": {"X-Key": "a", "x-key": "b"}},
        {"base_url": f"http://user:{TOKEN}@127.0.0.1"},
        {"protocol": "gemini"},
        {"effort": "unknown"},
    ],
)
def test_invalid_config(config, invalid):
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        response = client.post("/api/connect", json=config | invalid)
        assert response.status_code == 422
        assert TOKEN not in response.text
        assert "secret-demo-header" not in response.text


def test_connection_guard(config):
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        denied = client.post("/api/connect", json=dict(config, api_key="invalid-test-key"))
        assert denied.status_code == 502 and "401" in denied.text
        assert "invalid-test-key" not in denied.text
        session = connect(client, config)
        for change in ({"api_key": "other"}, {"base_url": "http://127.0.0.1"}, {"headers": {}}):
            changed = dict(session, config=config | change)
            assert client.post("/api/models", json=changed).status_code == 409
            assert client.post("/api/tasks", json=dict(changed, models=[MODELS[0]], channel=CHANNEL)).status_code == 409
        main.app.state.connections[session["token"]]["expires"] = 0
        assert client.post("/api/models", json=session).status_code == 409


def test_details_and_sse_after_restart(config):
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        store = main.app.state.store
        tid = store.create(main.Provider(**config).public(), [MODELS[0]], main.catalog("anthropic")[:3])
        task = f"/api/tasks/{tid}"
        store.update_case(tid, 0, 0)
        result = dict(
            status="passed",
            note="通过",
            attempts=[{"raw_text": "完整响应"}],
            cache_read_input_tokens=42,
            cache_creation_input_tokens=12,
        )
        store.update_case(tid, 0, 0, result)
        store.update_case(tid, 0, 1)
        snapshot = client.get(task).json()
        assert snapshot["status"] == "running"
        assert [c["status"] for c in snapshot["cases"]] == ["passed", "running", "waiting"]
        assert snapshot["cases"][0]["cache_read_input_tokens"] == 42
        assert snapshot["cases"][0]["cache_creation_input_tokens"] == 12
        assert client.get(task + "/cases/0/0").json() == result
        assert client.get(task + "/cases/0/1").status_code == 404

    with TestClient(main.app, base_url="http://127.0.0.1:8000") as restarted:
        saved = restarted.get(task).json()
        assert saved["status"] == "interrupted"
        assert [c["status"] for c in saved["cases"]] == ["passed", "interrupted", "interrupted"]
        assert restarted.get(task + "/cases/0/0").json() == result
        # 仅补发断线后发生变化的两条用例，避免传输历史原文。
        stream = restarted.get(task + "/events", headers={"Last-Event-ID": str(snapshot["version"])})
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert stream.headers["cache-control"] == "no-store"
        assert stream.text.startswith(f"id: {saved['version']}\ndata: ")
        delta = json.loads(stream.text.split("data: ", 1)[1])
        assert delta["cases"] == saved["cases"][1:]
        assert delta["status"] == "interrupted"
        assert "完整响应" not in stream.text


def test_sse_stops_on_missing_or_fully_synced_task(config):
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/tasks/missing/events").status_code == 404
        store = main.app.state.store
        tid = store.create(main.Provider(**config).public(), [MODELS[0]], main.catalog("anthropic")[:1])
        store.update_case(tid, 0, 0, dict(status="passed"))
        store.finish(tid, "completed")
        path = f"/api/tasks/{tid}/events"
        # 仍有未读更新时下发终态，收到终态后浏览器重连应立即结束。
        response = client.get(path)
        snapshot = json.loads(response.text.split("data: ", 1)[1])
        assert snapshot["status"] == "completed"
        version = snapshot["version"]
        assert client.get(path, headers={"Last-Event-ID": str(version)}).status_code == 204
        assert client.get(path, params={"since": version}).status_code == 204
        assert client.get(path, params={"since": version + 1}).status_code == 204


def test_scrub_header_values_without_changing_results():
    clean = main.scrubber(
        dict(
            api_key="secret/key",
            headers={"X-Flag": "1", "X-Group": "a", "X-Status": "passed", "X-Type": "positive"},
        )
    )
    enums = dict(status="passed", severity="P1", kind="positive", verdict="PASS")
    response = '{"X-Flag":"1","text":"data 1","count":21}'
    result = clean(
        dict(
            **enums,
            note="data 1，首字时间 12 ms",
            attempts=[
                {
                    "request": {
                        "path": "/v1/messages",
                        "headers": {"X-Flag": "1", "x-GROUP": "a", "Authorization": "Bearer secret/key"},
                    },
                    "body": json.loads(response),
                    "raw_text": response,
                    "error": "X-Group: a, X-Flag=1, secret%2Fkey",
                }
            ],
        )
    )
    assert {key: result[key] for key in enums} == enums
    assert result["note"] == "data 1，首字时间 12 ms"
    attempt = result["attempts"][0]
    assert attempt["request"]["path"] == "/v1/messages"
    assert set(attempt["request"]["headers"].values()) == {"***"}
    for body in (attempt["body"], json.loads(attempt["raw_text"])):
        assert body["X-Flag"] != "1"
        assert body["text"] == "data 1" and body["count"] == 21
    assert attempt["error"] == "X-Group: [已隐藏], X-Flag=[已隐藏], [已隐藏]"


def test_stop_preserves_completed_cases(config):
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        workers = main.app.state.workers
        tid = workers.store.create(
            main.Provider(**config).public(), [MODELS[0]], main.catalog("anthropic")[:2]
        )
        workers.store.update_case(tid, 0, 0, dict(status="passed", attempts=[]))
        workers.store.update_case(tid, 0, 1)
        process = Mock()
        workers.jobs[tid] = process
        task = f"/api/tasks/{tid}"
        assert client.post(task + "/stop", json={}).json()["status"] == "cancelled"
        process.terminate.assert_called_once()
        workers.monitor(tid, process)
        saved = client.get(task).json()
        assert saved["status"] == "cancelled"
        assert [c["status"] for c in saved["cases"]] == ["passed", "interrupted"]
        assert client.get(task + "/cases/0/0").json()["status"] == "passed"


def test_redacted_attempts_and_worker_failure(config, tmp_path, monkeypatch):
    raw = "长请求" * 500
    specs = main.catalog("anthropic")

    def interrupted(cfg, model, start, complete, cancelled):
        start(specs[0]["key"])
        echo = cfg["api_key"] + cfg["headers"]["X-Provider-Key"]
        attempts = [dict(round=i, request={"body": raw}, raw_text=echo) for i in range(10)]
        complete(specs[0]["key"], dict(status="passed", note=echo, attempts=attempts))
        raise RuntimeError(echo)

    monkeypatch.setattr(main, "evaluate", interrupted)
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        provider = main.Provider(**config)
        tid = main.app.state.store.create(provider.public(), [MODELS[0]], specs)
        main.run_task(tmp_path, tid, provider.model_dump(), [MODELS[0]])
        task = client.get(f"/api/tasks/{tid}").json()
        assert task["status"] == "failed"
        assert task["cases"][0]["requests"] == 10
        result = client.get(f"/api/tasks/{tid}/cases/0/0").json()
        assert [a["round"] for a in result["attempts"]] == list(range(10))
        assert result["attempts"][0]["request"]["body"] == raw
        for secret in (TOKEN, *config["headers"].values()):
            assert secret not in json.dumps([task, result])
            assert secret.encode() not in (tmp_path / "benchley.db").read_bytes()


def test_task_options(config, monkeypatch):
    started = {}

    def start(self, config, models, specs, options):
        started.update(specs=specs, options=options)
        return "0" * 32

    monkeypatch.setattr(main.Workers, "start", start)
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        session = connect(client, config)
        sections = client.post("/api/models", json=session).json()["sections"]
        assert [s["name"] for s in sections if s["default"]] == list(DEFAULT_SECTIONS)
        assert all(s["description"] and s["applicable"] for s in sections)
        payload = dict(session, models=[MODELS[0]], channel=CHANNEL)
        for invalid in (
            {"channel": None},
            {"channel": "vertex"},
            {"sections": []},
            {"sections": ["未知"]},
            {"sections": [PARAM] * 2},
            {"repeat": 2},
        ):
            assert client.post("/api/tasks", json=payload | invalid).status_code == 422
        assert client.post("/api/tasks", json=dict(session, models=[MODELS[0]])).status_code == 422
        # 不传选项时采用七大板块、同步、1 轮。
        assert client.post("/api/tasks", json=payload).status_code == 201
        assert started["options"] == dict(sections=list(DEFAULT_SECTIONS), stream=False, repeat=1, channel=CHANNEL)
        assert len(started["specs"]) == 43


def test_inapplicable_sections_are_rejected(config):
    config["protocol"] = "chat"
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        session = connect(client, config)
        client.post("/api/models", json=session)
        payload = dict(session, models=[MODELS[0]], sections=["缓存命中率"], channel=CHANNEL)
        response = client.post("/api/tasks", json=payload)
        assert response.status_code == 400 and "不适用" in response.text


def test_selected_sections_keep_case_indices(config, tmp_path, monkeypatch):
    """只选部分项目时，结果仍写入对应的用例行。"""
    monkeypatch.setattr(main.Workers, "start", run_inline)
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        session = connect(client, config)
        client.post("/api/models", json=session)
        payload = dict(session, models=[MODELS[0]], sections=["渠道真伪"], channel=CHANNEL)
        task = "/api/tasks/" + client.post("/api/tasks", json=payload).json()["id"]
        rows = client.get(task).json()["cases"]
        assert {r["dimension"] for r in rows} == {"渠道真伪"}
        assert [r["key"] for r in rows if r["requests"] == 12] == ["multi_channel"]
        assert all(r["status"] in {"passed", "failed", "skipped"} for r in rows)
        # 同步响应只计入总耗时，不产生首包和首字数据。
        latencies = next(r["latencies"] for r in rows if r["key"] == "multi_channel")
        assert all(ttfb is None and text is None and total is not None for ttfb, text, total in latencies)
