"""「报告解读」文本模型的配置校验与存储。规则参考 FlowCanvas 的文本模型接入。"""

import json
import re
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..crypto import Vault
from ..provider import Provider, clean_url
from ..store import Store

Format = Literal["anthropic", "chat", "responses", "gemini"]
Level = Literal["low", "medium", "high", "xhigh", "max"]
GEMINI_URL = "https://generativelanguage.googleapis.com"


class ModelSetting(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=256)
    context_window: int = Field(default=256_000, gt=0, le=100_000_000)
    max_output_tokens: int = Field(default=128_000, gt=0, le=10_000_000)
    reasoning_levels: list[Level] = Field(default_factory=list, max_length=5)

    @field_validator("id")
    @classmethod
    def valid_id(cls, value):
        # Gemini 的模型 ID 会拼进请求路径，不允许借此改写路径或查询参数。
        if re.search(r"[\s?#\x00-\x1f]", value) or ".." in value:
            raise ValueError("模型名称不能包含空白字符、?、# 或 ..")
        return value

    @model_validator(mode="after")
    def output_fits(self):
        if self.max_output_tokens > self.context_window:
            raise ValueError("最大输出 Token 不能超过上下文窗口")
        return self


class Header(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=128)
    value: str = Field(default="", max_length=4096, repr=False)


class Connection(BaseModel):
    """拉取模型、测试连接所需的字段。id 表示正在编辑的已保存供应商。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: int | None = None
    format: Format
    base_url: str = Field(default="", max_length=1024)
    auth: Literal["bearer", "x-api-key"] = "bearer"
    api_key: str = Field(default="", max_length=4096, repr=False)
    headers: list[Header] = Field(default_factory=list, max_length=30, repr=False)

    @field_validator("api_key")
    @classmethod
    def valid_key(cls, value):
        return Provider.valid_key(value) if value else value

    @model_validator(mode="after")
    def valid_address(self):
        if not self.base_url:
            if self.format != "gemini":
                raise ValueError("请填写接口地址")
            self.base_url = GEMINI_URL
        url = clean_url(self.base_url).rstrip("/")
        self.base_url = re.sub(r"/(messages|chat/completions|responses|models)$", "", url)
        names = [h.name.lower() for h in self.headers]
        if len(set(names)) != len(names) or {"x-goog-api-key", "anthropic-version"} & set(names):
            raise ValueError("请求头重复、格式错误或占用了认证和传输字段")
        return self


class ProviderInput(Connection):
    id: None = None
    name: str = Field(default="", max_length=100)
    models: list[ModelSetting] = Field(min_length=1, max_length=50)

    @field_validator("models")
    @classmethod
    def unique_models(cls, models):
        if len({m.id for m in models}) != len(models):
            raise ValueError("模型名称重复")
        return models


class Choice(BaseModel):
    """报告解读使用的模型。"""

    model_config = ConfigDict(extra="forbid")
    provider_id: int
    model_id: str = Field(min_length=1, max_length=256)
    reasoning: Level | None = None


@dataclass
class Reader:
    """一次解读所需的完整配置，含明文凭据，不得持久化或返回给前端。"""

    format: str
    base_url: str
    auth: str
    model: ModelSetting
    provider_name: str
    reasoning: str | None = None
    api_key: str = field(default="", repr=False)
    headers: dict = field(default_factory=dict, repr=False)


def origin(url: str) -> tuple:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc.lower()


class ProviderStore:
    def __init__(self, store: Store):
        self.store = store
        self.vault = Vault(store.root)
        with store.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS text_providers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, format TEXT, base_url TEXT,
                    auth TEXT, api_key BLOB, headers BLOB, models TEXT, enabled INTEGER DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT);
            """)

    def _row(self, pid: int):
        with self.store.db() as db:
            row = db.execute("SELECT * FROM text_providers WHERE id=?", (pid,)).fetchone()
        if not row:
            raise LookupError("模型供应商不存在")
        return row

    def _headers(self, blob) -> dict:
        return json.loads(self.vault.decrypt(blob)) if blob else {}

    @staticmethod
    def public(row, header_names) -> dict:
        return {
            **{k: row[k] for k in ("id", "name", "format", "base_url", "auth")},
            "enabled": bool(row["enabled"]),
            "header_names": header_names,
            "models": json.loads(row["models"]),
        }

    def list(self) -> list[dict]:
        with self.store.db() as db:
            rows = db.execute("SELECT * FROM text_providers ORDER BY id").fetchall()
        result = []
        for row in rows:
            try:
                names = list(self._headers(row["headers"]))
            except ValueError:
                names = []  # 加密密钥变更后仍要能打开设置页重新填写。
            result.append(self.public(row, names))
        return result

    def credentials(self, data: Connection) -> tuple[str, dict]:
        """合并表单与已保存的凭据。地址或格式变更后不沿用，避免把密钥发到别处。"""
        saved_key, saved = "", {}
        if data.id is not None:
            row = self._row(data.id)
            if row["format"] == data.format and origin(row["base_url"]) == origin(data.base_url):
                wanted = not data.api_key or any(not h.value for h in data.headers)
                if wanted:
                    saved_key = self.vault.decrypt(row["api_key"])
                    saved = {k.lower(): v for k, v in self._headers(row["headers"]).items()}
        key = data.api_key or saved_key
        if not key:
            raise ValueError("请填写 API Key（修改接口地址或格式后需要重新填写）")
        headers = {}
        for header in data.headers:
            value = header.value or saved.get(header.name.lower())
            if not value:
                raise ValueError(f"请填写请求头 {header.name} 的值")
            headers[header.name] = value
        return key, Provider.valid_headers(headers)

    def save(self, data: ProviderInput, pid: int | None = None) -> dict:
        key, headers = self.credentials(data.model_copy(update={"id": pid}))
        values = (
            data.name or urlsplit(data.base_url).hostname,
            data.format,
            data.base_url,
            data.auth,
            self.vault.encrypt(key),
            self.vault.encrypt(json.dumps(headers)) if headers else None,
            json.dumps([m.model_dump() for m in data.models], ensure_ascii=False),
        )
        with self.store.db() as db:
            if pid is None:
                pid = db.execute(
                    "INSERT INTO text_providers(name,format,base_url,auth,api_key,headers,models)"
                    " VALUES(?,?,?,?,?,?,?)",
                    values,
                ).lastrowid
            else:
                db.execute(
                    "UPDATE text_providers SET name=?,format=?,base_url=?,auth=?,api_key=?,headers=?,"
                    "models=? WHERE id=?",
                    (*values, pid),
                )
        return self.public(self._row(pid), list(headers))

    def delete(self, pid: int):
        with self.store.db() as db:
            db.execute("DELETE FROM text_providers WHERE id=?", (pid,))

    def toggle(self, pid: int):
        self._row(pid)
        with self.store.db() as db:
            db.execute("UPDATE text_providers SET enabled=1-enabled WHERE id=?", (pid,))

    def set_choice(self, choice: Choice):
        self._resolve(choice)
        with self.store.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO app_settings(key,value) VALUES('reader',?)",
                (choice.model_dump_json(),),
            )

    def _resolve(self, choice: Choice):
        row = self._row(choice.provider_id)
        if not row["enabled"]:
            raise ValueError("所选模型供应商已停用")
        for item in json.loads(row["models"]):
            if item["id"] == choice.model_id:
                model = ModelSetting(**item)
                if choice.reasoning and choice.reasoning not in model.reasoning_levels:
                    raise ValueError("该模型未配置所选推理等级")
                return row, model
        raise ValueError("所选模型不存在，请重新选择")

    def choice(self) -> dict | None:
        """已保存且仍然有效的解读模型。未保存时取第一个启用供应商的首个模型。"""
        with self.store.db() as db:
            row = db.execute("SELECT value FROM app_settings WHERE key='reader'").fetchone()
        if row:
            try:
                choice = Choice.model_validate_json(row["value"])
                self._resolve(choice)
                return choice.model_dump()
            except (LookupError, ValueError):
                pass
        for provider in self.list():
            if provider["enabled"]:
                return Choice(provider_id=provider["id"], model_id=provider["models"][0]["id"]).model_dump()
        return None

    def reader(self) -> Reader:
        choice = self.choice()
        if not choice:
            raise ValueError("请先在设置中接入并启用报告解读模型")
        row, model = self._resolve(Choice(**choice))
        return Reader(
            format=row["format"],
            base_url=row["base_url"],
            auth=row["auth"],
            model=model,
            provider_name=row["name"],
            reasoning=choice["reasoning"],
            api_key=self.vault.decrypt(row["api_key"]),
            headers=self._headers(row["headers"]),
        )
