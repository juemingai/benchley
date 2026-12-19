"""模型列表总预算及与生成请求共用的解压边界。"""

import gzip
import json
import zlib

import httpx
import pytest

from backend import provider, transport
from backend.response import iter_response_bytes

CONFIG = provider.Provider(provider="测试", api_key="local-only", base_url="https://mock.invalid")


def page(*ids, more=True):
    return json.dumps({"data": [{"id": i} for i in ids], "has_more": more}).encode()


def listing(monkeypatch, handler, *, probe=False):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(provider, "make_client", lambda timeout: client)
    return provider.list_models(CONFIG, probe=probe)


def test_model_id_budget_deduplicates_and_stops_in_page(monkeypatch):
    def handle(request):
        cursor = request.url.params.get("after_id")
        if cursor is None:
            return httpx.Response(200, content=page("0", "1"))
        assert cursor == "1"
        return httpx.Response(200, content=page(*(str(i) for i in range(1, 2002))))

    assert listing(monkeypatch, handle) == [str(i) for i in range(2000)]


@pytest.mark.parametrize("excess,expected", [(0, ["a", "b"]), (1, ["a"])])
def test_model_pages_share_decoded_byte_budget(monkeypatch, excess, expected):
    pages = [page("a") + b" " * 100, page("b") + b" " * 100]
    monkeypatch.setattr(provider, "_MAX_MODEL_LIST_BYTES", sum(map(len, pages)) - excess)

    def handle(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, content=iter([gzip.compress(pages.pop(0))])
        )

    assert listing(monkeypatch, handle) == expected
    assert not pages


@pytest.mark.parametrize(
    "encoding,compress",
    [("gzip", gzip.compress), ("deflate", zlib.compress), ("deflate", lambda b: zlib.compress(b, wbits=-15))],
)
def test_model_probe_compressed_split_stream(monkeypatch, encoding, compress):
    payload = page("a") + b" " * 200_000
    monkeypatch.setattr(provider, "_MAX_MODEL_PAGE_BYTES", len(payload))

    def handle(request):
        assert request.headers["accept-encoding"] == "identity"
        assert request.url.params["limit"] == "1"
        wire = compress(payload)
        return httpx.Response(200, headers={"Content-Encoding": encoding}, content=iter([wire[:1], wire[1:]]))

    assert listing(monkeypatch, handle, probe=True) == ["a"]


def test_model_page_exceeds_limit_during_decompression(monkeypatch):
    monkeypatch.setattr(provider, "_MAX_MODEL_PAGE_BYTES", 100)

    def chunks():
        yield gzip.compress(page("a") + b" " * 2000)
        pytest.fail("解压超限后仍在读取上游")

    def handle(request):
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=chunks())

    with pytest.raises(ValueError, match="模型列表过大"):
        listing(monkeypatch, handle)


def test_truncated_gzip_cannot_pass_as_complete_json(monkeypatch):
    def handle(request):
        wire = gzip.compress(page("a", more=False))[:-1]
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=iter([wire]))

    with pytest.raises(ValueError, match="压缩响应不完整"):
        listing(monkeypatch, handle)


def test_raw_deflate_drains_pending_output_at_block_boundary():
    data = b"X" * 65_537
    wire = zlib.compress(data, wbits=-15)
    response = httpx.Response(200, headers={"Content-Encoding": "deflate"}, content=iter([wire]))
    assert b"".join(iter_response_bytes(response, len(data))) == data


@pytest.mark.parametrize("encoding", ["gzip, gzip", "unknown"])
def test_reject_unsupported_encoding_before_read(monkeypatch, encoding):
    def chunks():
        pytest.fail("不支持的编码不应读取响应体")
        yield b""

    def handle(request):
        return httpx.Response(200, headers={"Content-Encoding": encoding}, content=chunks())

    with pytest.raises(ValueError, match="不支持"):
        listing(monkeypatch, handle)


def test_generation_limits_compressed_response(monkeypatch):
    monkeypatch.setattr(transport, "_MAX_RESPONSE_BYTES", 123)

    def chunks():
        yield gzip.compress(b"x" * 2000)
        pytest.fail("生成响应解压超限后仍在读取上游")

    def handle(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=chunks())

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = transport.do_request(CONFIG.model_dump(), "POST", "/v1/messages", {}, client=client)
    assert "超过 123 字节" in result["error"]
    assert result["raw_text"] == "x" * 123


def test_generation_accepts_compressed_sse_despite_identity():
    from tests.test_engine import stream

    def handle(request):
        assert request.headers["accept-encoding"] == "identity"
        data = gzip.compress(stream(request.url.path, "索引").content)
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip", "Content-Type": "text/event-stream"},
            content=iter([data[:8], data[8:]]),
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = transport.do_request(CONFIG.model_dump(), "POST", "/v1/messages", {}, client=client)
    assert result["error"] is None and result["stream_error"] is None
    assert result["body"]["content"][0]["text"] == "索引"
    assert result["raw_bytes"] == len(result["raw_text"].encode())
