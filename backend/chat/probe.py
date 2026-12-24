"""向被测平台复测用例或发送自定义请求。凭据由浏览器随请求提供，只在当前一轮运行的内存中使用。"""

import json
import threading

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..engine import rerun, rerunnable
from ..protocols import generation_body
from ..provider import Provider
from ..store import scrubber
from ..transport import do_request

AUTO_LIMIT = 10  # 自动允许时每轮最多执行的次数，超出后恢复逐次确认
MAX_BODY = 256 * 1024
_PUBLIC = ("provider", "website", "base_url", "protocol", "auth", "effort")


class Credentials(BaseModel):
    """创建任务时使用的凭据。其余配置沿用任务记录，不能借此改变请求地址。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    api_key: str = Field(min_length=1, max_length=4096, repr=False)
    headers: dict[str, str] = Field(default_factory=dict, max_length=30, repr=False)


def prepare(protocol: str, model: str, body: dict, headers: dict[str, str]) -> dict:
    """校验自定义请求并返回实际发送的内容，供用户确认。模型不能指定地址、路径或认证信息。"""
    allowed = {"anthropic-beta", "anthropic-version"} if protocol == "anthropic" else set()
    extra = {k.lower(): v for k, v in headers.items()}
    if refused := sorted(set(extra) - allowed):
        raise ValueError(f"不能设置这些请求头：{refused}。可用：{sorted(allowed) or '无'}")
    if any(not v.isascii() or not v.isprintable() for v in extra.values()):
        raise ValueError("请求头的值只能是可打印的 ASCII 字符")
    try:
        sent = generation_body(protocol, {**body, "model": model}, "", "auto")
        size = len(json.dumps(sent, ensure_ascii=False, allow_nan=False).encode())
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as error:
        raise ValueError(f"body 不是有效的 Messages 请求（{type(error).__name__}: {error}）") from None
    if size > MAX_BODY:
        raise ValueError(f"请求体超过 {MAX_BODY // 1024} KB")
    return {"model": model, "body": sent, "headers": extra}


class Prober:
    def __init__(self, task: dict, credentials: Credentials):
        config = task["config"]
        if {h.lower() for h in credentials.headers} != {h.lower() for h in config.get("header_names", [])}:
            raise ValueError("请填写创建任务时使用的全部自定义请求头")
        if any("[已隐藏]" in text for text in (config["base_url"], *task["models"])):
            raise ValueError("任务的接口地址或模型名称已脱敏，无法复测")
        try:
            provider = Provider(
                **{k: config[k] for k in _PUBLIC if k in config},
                api_key=credentials.api_key,
                headers=credentials.headers,
            )
        except ValidationError as error:
            # 默认的错误文本会带上输入值，其中有凭据。
            message = error.errors()[0]["msg"].removeprefix("Value error, ")
            raise ValueError(f"复测配置无效：{message}") from None
        self.config = provider.model_dump() | {"stream": config.get("stream", True), "repeat": 1}
        self.clean = scrubber(self.config)
        self.models = task["models"]
        self.automatic = 0
        self._lock = threading.Lock()
        self._stopped = threading.Event()

    def _run(self, action) -> dict | None:
        """逐个执行，避免并发请求相互干扰。本轮已停止时返回 None。"""
        with self._lock:
            if self._stopped.is_set():
                return None
            record = self.clean(action())
            return None if self._stopped.is_set() else record

    def retest(self, row: dict) -> dict | None:
        model = self.models[row["model"]]
        return self._run(lambda: rerun(self.config, model, row["key"], self._stopped.is_set))

    def send(self, model: str, body: dict, headers: dict[str, str], label: str) -> dict | None:
        def action():
            # negative 表示原样发送，不附加任务级推理等级。
            attempt = do_request(
                self.config,
                "POST",
                "/v1/messages",
                {**body, "model": model},
                {k.lower(): v for k, v in headers.items()},
                cancelled=self._stopped.is_set,
                negative=True,
            )
            attempt |= {"round": 1, "retry": 0, "label": label}
            problem = attempt["error"] or attempt["stream_error"]
            note = f"HTTP {attempt['status']}，{attempt['latency_ms']} ms" if attempt["status"] else "没有收到响应"
            return {"note": note + (f"，{problem}" if problem else ""), "attempts": [attempt]}

        return self._run(action)

    def stop(self):
        self._stopped.set()


def refusal(protocol: str, row: dict) -> str | None:
    """用例不能单独复测时返回原因。"""
    if not rerunnable(protocol, row["key"]):
        return "该用例依赖整轮测试的数据或需要长时间等待，不能单独复测。"
    return None
