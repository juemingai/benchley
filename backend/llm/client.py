"""把解读模型配置转换为 Pydantic AI 模型，并读取上游模型列表。"""

import json
import re

import httpx
import httpx2
import pydantic_ai
from pydantic_ai.models import Model

from ..response import ResponseTooLarge, iter_response_bytes
from ..transport import make_client

# 服务日志不需要首次运行的推广横幅。
pydantic_ai.BANNER_ENABLED = False

# SDK 可能从环境变量带出本机凭据，发送前一律清除，只使用设置页填写的值。
_STRIPPED = ("authorization", "x-api-key", "x-goog-api-key", "openai-organization", "openai-project")
_MAX_OUTPUT_CAP = 32_768
_MAX_LIST_BYTES = 8_000_000


def api_base(format: str, url: str) -> str:
    """各 SDK 需要的根地址。Anthropic 和 Gemini 自行拼接版本号，OpenAI 兼容地址需要带上。"""
    if format == "anthropic":
        return re.sub(r"/v1$", "", url)
    if format == "gemini":
        return re.sub(r"/v1(beta)?$", "", url)
    return url if re.search(r"/v\d+[a-z]*$", url) else url + "/v1"


def auth_headers(format: str, auth: str, key: str, extra: dict) -> dict:
    if format == "gemini":
        headers = {"x-goog-api-key": key}
    elif format == "anthropic" and auth == "x-api-key":
        headers = {"x-api-key": key}
    else:
        headers = {"authorization": "Bearer " + key}
    return {**extra, **headers}


class _SSEWithoutComments(httpx2.AsyncByteStream):
    """去掉 SSE 注释行。中转站常用它保活，但 google-genai 会把它当作 JSON 解析而失败。"""

    def __init__(self, inner):
        self.inner = inner

    async def __aiter__(self):
        pending = b""
        async for chunk in self.inner:
            *lines, pending = (pending + chunk).split(b"\n")
            kept = b"".join(line + b"\n" for line in lines if not line.startswith(b":"))
            if kept:
                yield kept
        if pending and not pending.startswith(b":"):
            yield pending

    async def aclose(self):
        await self.inner.aclose()


class _GeminiTransport(httpx2.AsyncBaseTransport):
    def __init__(self, inner: httpx2.AsyncBaseTransport):
        self.inner = inner

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        if response.headers.get("content-type", "").startswith("text/event-stream"):
            response.stream = _SSEWithoutComments(response.stream)
        return response

    async def aclose(self):
        await self.inner.aclose()


def make_http_client(reader, transport: httpx2.AsyncBaseTransport | None = None) -> httpx2.AsyncClient:
    """解读请求专用的客户端。SDK 不会关闭外部传入的客户端，由调用方负责。"""
    headers = auth_headers(reader.format, reader.auth, reader.api_key, reader.headers)

    async def authorize(request):
        for name in _STRIPPED:
            request.headers.pop(name, None)
        request.headers.update(headers)
        if reader.format == "gemini":
            request.headers["accept-encoding"] = "identity"  # 过滤注释行需要未压缩的响应

    if reader.format == "gemini":
        transport = _GeminiTransport(transport or httpx2.AsyncHTTPTransport(trust_env=False))
    return httpx2.AsyncClient(
        timeout=httpx2.Timeout(600, connect=10),
        trust_env=False,
        follow_redirects=False,
        event_hooks={"request": [authorize]},
        transport=transport,
    )


def build_model(reader, client: httpx2.AsyncClient) -> Model:
    base, key, name = api_base(reader.format, reader.base_url), reader.api_key, reader.model.id
    if reader.format == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        return AnthropicModel(
            name, provider=AnthropicProvider(base_url=base, api_key=key, http_client=client)
        )
    if reader.format == "gemini":
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider

        return GoogleModel(name, provider=GoogleProvider(base_url=base, api_key=key, http_client=client))
    from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    cls = OpenAIResponsesModel if reader.format == "responses" else OpenAIChatModel
    return cls(name, provider=OpenAIProvider(base_url=base, api_key=key, http_client=client))


def model_settings(reader) -> dict:
    settings: dict = {"max_tokens": min(reader.model.max_output_tokens, _MAX_OUTPUT_CAP)}
    if reader.reasoning:
        if reader.format in ("chat", "responses"):
            # 通用的 thinking 设置对未收录的型号会被忽略，OpenAI 兼容格式直接传原生参数。
            settings["openai_reasoning_effort"] = reader.reasoning
        else:
            settings["thinking"] = reader.reasoning
    if reader.format == "anthropic":
        # 解读会多次往返，缓存重复的指令和历史，减少费用。其他格式由服务端自动缓存。
        for name in ("instructions", "tool_definitions", "messages"):
            settings[f"anthropic_cache_{name}"] = True
    if reader.format == "responses":
        # 中转站大多不认识缓存诊断字段。
        settings["openai_prompt_cache_diagnostics"] = False
    return settings


def list_models(format: str, base_url: str, auth: str, key: str, extra: dict) -> list[str]:
    base = api_base(format, base_url)
    path = {"anthropic": "/v1/models", "gemini": "/v1beta/models"}.get(format, "/models")
    headers = {**auth_headers(format, auth, key, extra), "accept-encoding": "identity"}
    if format == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    params = {"pageSize": "1000"} if format == "gemini" else {"limit": "100"}
    data = bytearray()
    try:
        with make_client(timeout=15) as client:
            with client.stream("GET", base + path, params=params, headers=headers) as response:
                response.raise_for_status()
                for chunk in iter_response_bytes(response, _MAX_LIST_BYTES):
                    data.extend(chunk)
        payload = json.loads(data)
        if format == "gemini":
            ids = [
                item["name"].removeprefix("models/")
                for item in payload["models"]
                if "generateContent" in item.get("supportedGenerationMethods", ["generateContent"])
            ]
        else:
            ids = [item["id"] for item in payload["data"]]
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        reason = {
            401: "认证失败，请检查 API Key 和认证字段",
            403: "没有访问模型列表的权限",
            404: "未找到模型列表接口，请检查接口地址",
        }.get(status, "上游请求失败")
        raise ValueError(f"{reason}（HTTP {status}）") from None
    except httpx.HTTPError:
        raise ValueError("连接失败，请检查接口地址、网络和证书") from None
    except (ResponseTooLarge, KeyError, TypeError, AttributeError, json.JSONDecodeError, RecursionError):
        raise ValueError("上游未返回有效的模型列表，请检查接口地址") from None
    return list(dict.fromkeys(i for i in ids if isinstance(i, str) and 0 < len(i) <= 256))
