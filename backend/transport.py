"""单次 HTTP 尝试。引擎决定是否重试，且每一次都独立记录。"""

import json
import time
from contextlib import nullcontext

import httpx

from . import retention
from .adapters.stream import JSONDepthError, decode_body, decode_stream, read_json
from .protocols import PATHS, generation_body
from .response import iter_response_bytes

_KEEP_HEADERS = {"content-type", "request-id", "x-request-id", "retry-after", "cf-ray", "server", "via"}
_AUTH_HEADERS = {"x-api-key", "authorization"}
# 仅用于异常大或持续输出的上游。超限作为错误处理，不能把部分内容判为完成。
_MAX_RESPONSE_BYTES = 32 * 1024 * 1024


def make_client(*, timeout: float = 300) -> httpx.Client:
    return httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)


def build_headers(config: dict, extra: dict | None = None, stream: bool = False) -> dict:
    """先应用用户配置，再尊重鉴权、版本等专项用例的覆盖和删除操作。"""
    headers = {"content-type": "application/json", "user-agent": "Benchley/1.0"}
    if config["protocol"] == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    headers.update({k.lower(): v for k, v in config.get("headers", {}).items()})
    headers["x-api-key"] = config["api_key"]
    headers["authorization"] = "Bearer " + config["api_key"]
    if stream:
        headers["accept"] = "text/event-stream"
    for name, value in (extra or {}).items():
        if value is None:
            headers.pop(name.lower(), None)
        else:
            headers[name.lower()] = value
    if _AUTH_HEADERS.issubset(headers):
        headers.pop("authorization" if config["auth"] == "x-api-key" else "x-api-key")
    headers["accept-encoding"] = "identity"
    return headers


def do_request(
    config,
    method,
    path,
    body=None,
    headers=None,
    raw_body=None,
    *,
    key="",
    client=None,
    cancelled=None,
    timeout=300,
    negative=False,
    for_scoring=False,
):
    if path.split("?")[0] not in {"/v1/messages", "/v1/models", "/v1/messages/count_tokens"}:
        raise ValueError("未知的评测接口")
    protocol = config["protocol"]
    generation = path == "/v1/messages"
    # 故意发送的损坏 JSON 和非法 stream 值不校验响应格式。
    checked = generation and raw_body is None and key != "stream_wrong_type"
    stream = checked and body.get("stream", True) is True
    if path == "/v1/messages":
        path = PATHS[protocol]
        if raw_body is None:
            effort = "auto" if negative else config.get("effort", "auto")
            body = generation_body(protocol, body, key, effort)
    url = config["base_url"] + path
    outgoing = build_headers(config, headers, stream)
    secret_names = _AUTH_HEADERS.union(k.lower() for k in config.get("headers", {}))
    recorded = {k: "***" if k in secret_names else v for k, v in outgoing.items()}
    out = {
        "request": {
            "method": method,
            "path": path,
            "url": url,
            "headers": recorded,
            "body": raw_body if raw_body is not None else body,
        },
        "stream": stream,
        "generation": generation,
        "status": None,
        "headers": {},
        "body": None,
        "raw_text": "",
        "events": [],
        "ttfb_ms": None,
        "first_token_ms": None,
        "first_text_ms": None,
        "error": None,
        "stream_error": None,
    }
    content = raw_body
    if raw_body is None and body is not None:
        content = json.dumps(body, ensure_ascii=False).encode()
    raw = bytearray()
    ends, times = [], []
    start = time.monotonic()
    try:
        # 直接用 Request，避免把连接池中上一次响应设置的 Cookie 带给下一条用例。
        request = httpx.Request(
            method,
            url,
            headers=outgoing,
            content=content,
            extensions={"timeout": httpx.Timeout(timeout).as_dict()},
        )
        with make_client() if client is None else nullcontext(client) as http:
            resp = http.send(request, stream=True, follow_redirects=False)
            try:
                out["status"] = resp.status_code
                out["headers"] = {
                    k: v
                    for k, v in resp.headers.items()
                    if k in _KEEP_HEADERS or k.startswith("anthropic-ratelimit-")
                }
                for chunk in iter_response_bytes(resp, _MAX_RESPONSE_BYTES):
                    elapsed = time.monotonic() - start
                    now = int(elapsed * 1000)
                    raw.extend(chunk)
                    if times and now == times[-1]:
                        ends[-1] = len(raw)
                    else:
                        ends.append(len(raw))
                        times.append(now)
                    if cancelled and cancelled():
                        out["error"] = "任务已取消"
                        break
                    # HTTPX 的读取超时按单次等待计算，持续发送心跳也不得重置请求总时限。
                    if timeout is not None and elapsed >= timeout:
                        break
            finally:
                resp.close()
    except (httpx.HTTPError, OSError, ValueError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    elapsed = time.monotonic() - start
    out["latency_ms"] = int(elapsed * 1000)
    if out["error"] is None and timeout is not None and elapsed >= timeout:
        out["error"] = f"上游请求超时（总时限 {timeout:g} 秒），仅保留已接收部分"
    out["raw_bytes"] = len(raw)
    out["raw_text"] = raw.decode("utf-8", "replace")
    if times:
        out["ttfb_ms"] = times[0]
    is_sse = out["headers"].get("content-type", "").partition(";")[0].strip().lower() == "text/event-stream"
    malformed = (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError)
    if stream and out["status"] == 200 and is_sse:
        try:
            decode_stream(protocol, raw, ends, times, out)
        except JSONDepthError as exc:
            out["error"] = out["error"] or str(exc)
        except malformed as exc:
            out["stream_error"] = f"SSE 解析失败：{exc}"
    elif checked and not stream and out["status"] == 200:
        try:
            if is_sse:
                raise ValueError("stream=false 但服务商返回了 text/event-stream")
            out["body"] = decode_body(protocol, read_json(out["raw_text"]))
        except JSONDepthError as exc:
            out["error"] = out["error"] or str(exc)
        except malformed as exc:
            out["stream_error"] = f"响应解析失败：{exc}"
    else:
        if stream and out["status"] == 200:
            out["stream_error"] = "stream=true 但服务商未返回 text/event-stream"
        try:
            out["body"] = read_json(out["raw_text"])
        except JSONDepthError as exc:
            out["error"] = out["error"] or str(exc)
        except (ValueError, RecursionError):
            pass  # HTML 网关错误、非法请求等仍保留原始响应
    return out if for_scoring else retention.preview(out)
