"""解读模型配置：加密存储、凭据沿用规则、同源限制和模型构造。"""

import asyncio
import stat

import httpx2
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.llm.client import api_base, build_model, make_http_client, model_settings
from backend.llm.config import ModelSetting, Reader
from tests.mock_provider import MODELS, TOKEN, serve


@pytest.fixture(scope="module")
def upstream():
    with serve() as url:
        yield url


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCHLEY_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BENCHLEY_SECRET_KEY", raising=False)


@pytest.fixture
def client():
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        yield client


def form(upstream, **changes):
    return {
        "name": "解读服务",
        "format": "anthropic",
        "base_url": upstream + "/v1",
        "api_key": TOKEN,
        "headers": [{"name": "X-Extra", "value": "header-secret"}],
        "models": [{"id": MODELS[0], "reasoning_levels": ["high"]}],
    } | changes


def test_save_encrypts_and_never_returns_secrets(client, upstream, tmp_path):
    created = client.post("/api/settings/models", json=form(upstream))
    assert created.status_code == 201, created.text
    listed = client.get("/api/settings/models")
    for text in (created.text, listed.text):
        assert TOKEN not in text and "header-secret" not in text
    assert listed.json()["providers"][0]["header_names"] == ["X-Extra"]
    assert listed.json()["reader"] == {"provider_id": 1, "model_id": MODELS[0], "reasoning": None}
    for path in tmp_path.glob("benchley.db*"):
        data = path.read_bytes()
        assert TOKEN.encode() not in data and b"header-secret" not in data
    assert stat.S_IMODE((tmp_path / ".secret_key").stat().st_mode) == 0o600


def test_saved_credentials_stay_with_their_address(client, upstream):
    client.post("/api/settings/models", json=form(upstream))
    blank = form(upstream, id=1, api_key="", headers=[{"name": "X-Extra", "value": ""}])
    probe = {k: v for k, v in blank.items() if k not in ("name", "models")}
    assert client.post("/api/settings/models/test", json=probe).status_code == 200
    fetched = client.post("/api/settings/models/fetch", json=probe)
    assert fetched.json()["models"] == list(MODELS)
    moved = probe | {"base_url": upstream.replace("127.0.0.1", "localhost")}
    for body in (moved, probe | {"format": "chat"}):
        response = client.post("/api/settings/models/test", json=body)
        assert response.status_code == 400 and "重新填写" in response.json()["detail"]
    del blank["id"]
    assert client.post("/api/settings/models/1", json=blank).status_code == 200


def test_validation_and_cross_origin(client, upstream):
    for changes in (
        {"models": []},
        {"models": [{"id": "a b"}]},
        {"models": [{"id": "m", "context_window": 10, "max_output_tokens": 20}]},
        {"base_url": "https://user:pass@example.com"},
        {"headers": [{"name": "Authorization", "value": "x"}]},
    ):
        response = client.post("/api/settings/models", json=form(upstream, **changes))
        assert response.status_code in (400, 422), changes
        assert TOKEN not in response.text
    blocked = client.post("/api/settings/models", json=form(upstream), headers={"Origin": "http://evil.test"})
    assert blocked.status_code == 403


def test_toggle_reader_and_delete(client, upstream):
    client.post("/api/settings/models", json=form(upstream))
    choice = {"provider_id": 1, "model_id": MODELS[0], "reasoning": "high"}
    assert client.post("/api/settings/reader", json=choice).status_code == 200
    assert client.post("/api/settings/reader", json=choice | {"reasoning": "max"}).status_code == 400
    client.post("/api/settings/models/1/toggle", json={})
    assert client.get("/api/settings/models").json()["reader"] is None
    client.post("/api/settings/models/1/delete", json={})
    assert client.get("/api/settings/models").json()["providers"] == []


@pytest.mark.parametrize(
    ("format", "url", "expected"),
    [
        ("anthropic", "https://a.test/v1", "https://a.test"),
        ("chat", "https://a.test", "https://a.test/v1"),
        ("responses", "https://a.test/api/v3", "https://a.test/api/v3"),
        ("gemini", "https://a.test/v1beta", "https://a.test"),
    ],
)
def test_api_base(format, url, expected):
    assert api_base(format, url) == expected


@pytest.mark.parametrize(
    ("format", "auth", "header"),
    [
        ("anthropic", "x-api-key", "x-api-key"),
        ("anthropic", "bearer", "authorization"),
        ("chat", "bearer", "authorization"),
        ("responses", "bearer", "authorization"),
        ("gemini", "bearer", "x-goog-api-key"),
    ],
)
def test_requests_carry_only_configured_credentials(format, auth, header, monkeypatch):
    from pydantic_ai import Agent

    for name in ("ANTHROPIC_AUTH_TOKEN", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"):
        monkeypatch.setenv(name, "from-environment")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx2.Response(400, json={"error": {"message": "stop"}})

    reader = Reader(format, "https://a.test", auth, ModelSetting(id="m"), "p", "high", "my-key", {"X-E": "1"})

    async def run():
        with pytest.raises(Exception):  # noqa: B017
            await Agent(build_model(reader, make_http_client(reader, httpx2.MockTransport(handler)))).run(
                "hi", model_settings=model_settings(reader)
            )

    asyncio.run(run())
    sent = seen[0].headers
    assert sent[header].endswith("my-key") and sent["x-e"] == "1"
    assert [h for h in ("authorization", "x-api-key", "x-goog-api-key") if h in sent] == [header]
    assert "from-environment" not in str(dict(sent))
    assert format == "anthropic" or "high" in seen[0].content.decode().lower()


@pytest.mark.parametrize("chunk_size", [1, 7, 4096])
def test_gemini_stream_survives_keepalive_comments(chunk_size):
    from pydantic_ai import Agent

    event = '{"candidates":[{"content":{"role":"model","parts":[{"text":"ok"}]},"finishReason":"STOP"}]}'
    data = f": keep-alive\n\n:\r\n\r\ndata: {event}\n\n:\n\n".encode()

    async def body():
        for i in range(0, len(data), chunk_size):
            yield data[i : i + chunk_size]

    transport = httpx2.MockTransport(
        lambda _: httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body())
    )
    reader = Reader("gemini", "https://a.test", "bearer", ModelSetting(id="m"), "p", None, "k")

    async def drain(ctx, events):
        async for _ in events:
            pass

    async def run():
        async with make_http_client(reader, transport) as client:
            return await Agent(build_model(reader, client)).run("hi", event_stream_handler=drain)

    assert asyncio.run(run()).output == "ok"
