"""连接边界。所有上游请求都使用实际校验过的地址，保留 Host 和 TLS 主机名。"""

import hashlib
import ipaddress
import json
import os
import re
import socket
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator


class SafeTransport(httpx.HTTPTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        host = url.raw_host.decode()
        port = url.port or (443 if url.scheme == "https" else 80)
        allowed = {s.strip().lower() for s in os.getenv("BENCHLEY_ALLOWED_HOSTS", "").split(",")}
        if f"{host}:{port}" not in allowed:
            try:
                answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError:
                raise httpx.ConnectError("域名解析失败") from None
            ips = [ipaddress.ip_address(a[4][0]) for a in answers]
            if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
                raise httpx.ConnectError("内网地址未获允许，请检查 BENCHLEY_ALLOWED_HOSTS")
            ip = next((ip for ip in ips if ip.version == 4), ips[0])
            request.extensions["sni_hostname"] = host
            request.url = url.copy_with(host=str(ip))
        try:
            return super().handle_request(request)
        finally:
            request.url = url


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
            raise ValueError("请填写 HTTP 或 HTTPS 地址，地址中不能含凭据、查询参数或片段")
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            raise ValueError("无效的请求地址") from None
        if info.field_name == "website":
            return str(url)
        return re.sub(r"/v1(?:/(?:messages|chat/completions|responses|models))?$", "", str(url).rstrip("/"))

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
    from .transport import build_headers

    ids: dict[str, None] = {}
    params = {"limit": "1" if probe else "100"}
    with httpx.Client(transport=SafeTransport(), trust_env=False, timeout=15) as client:
        for _ in range(100):
            with client.stream(
                "GET",
                provider.base_url + "/v1/models",
                params=params,
                headers=build_headers(provider.model_dump()),
            ) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 8_000_000:
                        raise ValueError("模型列表过大，请检查请求地址")
            try:
                payload = json.loads(data)
                rows = payload["data"]
                if not isinstance(rows, list):
                    raise TypeError
                page = [item["id"] for item in rows]
                if any(not isinstance(x, str) or not x.strip() or len(x) > 256 for x in page):
                    raise TypeError
            except (KeyError, ValueError, TypeError):
                raise ValueError("上游未返回有效的模型列表，请检查请求地址") from None
            n = len(ids)
            ids.update(dict.fromkeys(page))
            if probe or not payload.get("has_more"):
                return list(ids)
            if len(ids) == n:
                break
            cursor = payload.get("last_id") or page[-1]
            params["after_id" if provider.protocol == "anthropic" else "after"] = cursor
    raise ValueError("模型列表分页异常，请检查上游接口")
