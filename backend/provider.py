"""提供商配置校验与模型列表读取。"""

import hashlib
import json
import re
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .response import ResponseTooLarge, iter_response_bytes
from .transport import build_headers, make_client

_MAX_MODEL_IDS = 2_000
_MAX_MODEL_PAGE_BYTES = 8_000_000
_MAX_MODEL_LIST_BYTES = 16 * 1024 * 1024


def clean_url(value: str) -> str:
    """校验并规整 HTTP(S) 地址，拒绝凭据、查询参数和片段。"""
    message = "请填写 HTTP 或 HTTPS 地址，地址中不能含凭据、查询参数或片段"
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.port == 0
        or parsed.username is not None
        or parsed.password is not None
        or "\\" in value
        or "#" in value
        or "?" in value
        or re.search(r"[\s\x00-\x1f]", value)
    ):
        raise ValueError(message)
    try:
        return str(httpx.URL(value))
    except httpx.InvalidURL:
        raise ValueError("无效的请求地址") from None


class Provider(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: str = Field(min_length=1, max_length=100)
    website: str = Field(default="", max_length=1024)
    base_url: str = Field(min_length=1, max_length=1024)
    api_key: str = Field(min_length=1, max_length=4096, repr=False)
    headers: dict[str, str] = Field(default_factory=dict, max_length=30, repr=False)
    protocol: Literal["anthropic", "chat", "responses"] = "anthropic"
    auth: Literal["bearer", "x-api-key"] = "bearer"
    effort: Literal["auto", "low", "medium", "high", "xhigh", "max"] = "auto"

    @field_validator("website", "base_url")
    @classmethod
    def valid_url(cls, value, info):
        if info.field_name == "website" and not value:
            return ""
        url = clean_url(value)
        if info.field_name == "website":
            return url
        return re.sub(r"/v1(?:/(?:messages|chat/completions|responses|models))?$", "", url.rstrip("/"))

    @field_validator("api_key")
    @classmethod
    def valid_key(cls, value):
        if not re.fullmatch(r"[!-~]+", value):
            raise ValueError("API Key 中不能含空格或非 ASCII 字符")
        return value

    @field_validator("headers")
    @classmethod
    def valid_headers(cls, headers):
        reserved = {
            "host",
            "authorization",
            "x-api-key",
            "connection",
            "content-length",
            "transfer-encoding",
            "accept",
            "content-type",
            "proxy-authorization",
            "upgrade",
            "te",
            "expect",
            "accept-encoding",
        }
        names = set()
        for k, v in headers.items():
            if (
                k.lower() in names | reserved
                or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", k)
                or not re.fullmatch(r"[ -~]{1,4096}", v)
            ):
                raise ValueError("请求头重复、格式错误或占用了认证和传输字段")
            names.add(k.lower())
        return headers

    def fingerprint(self):
        return hashlib.sha256(self.model_dump_json().encode()).digest()

    def public(self):
        return {**self.model_dump(exclude={"api_key", "headers"}), "header_names": list(self.headers)}


def list_models(provider: Provider, probe: bool = False) -> list[str]:
    ids: dict[str, None] = {}
    params = {"limit": "1" if probe else "100"}
    remaining = _MAX_MODEL_LIST_BYTES
    with make_client(timeout=15) as client:
        for _ in range(100):
            with client.stream(
                "GET",
                provider.base_url + "/v1/models",
                params=params,
                headers=build_headers(provider.model_dump()),
            ) as response:
                response.raise_for_status()
                data = bytearray()
                try:
                    for chunk in iter_response_bytes(response, min(remaining, _MAX_MODEL_PAGE_BYTES)):
                        data.extend(chunk)
                except ResponseTooLarge:
                    if remaining <= _MAX_MODEL_PAGE_BYTES and ids:
                        return list(ids)  # 总预算耗尽，只采纳此前完整的分页。
                    raise ValueError("模型列表过大，请检查请求地址") from None
            remaining -= len(data)
            n = len(ids)
            try:
                payload = json.loads(data)
                rows = payload["data"]
                if not isinstance(rows, list):
                    raise TypeError
                for item in rows:
                    model_id = item["id"]
                    if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 256:
                        raise TypeError
                    ids[model_id] = None
                    if len(ids) >= _MAX_MODEL_IDS:
                        return list(ids)
            except (KeyError, ValueError, TypeError, RecursionError):
                raise ValueError("上游未返回有效的模型列表，请检查请求地址") from None
            if probe or not remaining or not payload.get("has_more"):
                return list(ids)
            if len(ids) == n:
                break
            cursor = payload.get("last_id") or rows[-1]["id"]
            params["after_id" if provider.protocol == "anthropic" else "after"] = cursor
    raise ValueError("模型列表分页异常，请检查上游接口")
