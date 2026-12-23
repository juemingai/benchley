"""解读过程中复测可疑用例。凭据只在本次解读期间留在内存中，不写入数据库。"""

import threading

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..engine import rerun, rerunnable
from ..provider import Provider, list_models
from ..store import scrubber

MAX_RETESTS = 8
PER_CASE = 2
_PUBLIC = ("provider", "website", "base_url", "protocol", "auth", "effort")


class Credentials(BaseModel):
    """用户为复测重新填写的凭据。其余配置沿用任务记录，不能借此改变请求地址。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    api_key: str = Field(min_length=1, max_length=4096, repr=False)
    headers: dict[str, str] = Field(default_factory=dict, max_length=30, repr=False)


class Retester:
    def __init__(self, task: dict, credentials: Credentials):
        config = task["config"]
        if {h.lower() for h in credentials.headers} != {h.lower() for h in config["header_names"]}:
            raise ValueError("请填写创建任务时使用的全部自定义请求头")
        if any("[已隐藏]" in text for text in (config["base_url"], *task["models"])):
            raise ValueError("任务的接口地址或模型名称已脱敏，无法复测")
        try:
            self.provider = Provider(
                **{k: config[k] for k in _PUBLIC if k in config},
                api_key=credentials.api_key,
                headers=credentials.headers,
            )
        except ValidationError as error:
            # 默认的错误文本会带上输入值，其中有凭据。
            message = error.errors()[0]["msg"].removeprefix("Value error, ")
            raise ValueError(f"复测配置无效：{message}") from None
        self.config = self.provider.model_dump() | {"stream": config.get("stream", True), "repeat": 1}
        self.clean = scrubber(self.config)
        self.models = task["models"]
        self.records: dict[str, list[dict]] = {}
        self._lock = threading.Lock()
        self._stopped = threading.Event()

    def probe(self):
        try:
            list_models(self.provider, probe=True)
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            raise ValueError(f"复测无法连接被测平台（HTTP {status}），请检查 API Key") from None
        except (httpx.HTTPError, ValueError):
            raise ValueError("复测无法连接被测平台，请检查网络和 API Key") from None

    def refusal(self, ref: str, row: dict) -> str | None:
        """不能复测时返回原因。"""
        if not rerunnable(self.config["protocol"], row["key"]):
            return "该用例依赖整轮测试的数据或需要长时间等待，不能单独复测。"
        if len(self.records.get(ref, [])) >= PER_CASE:
            return f"每条用例最多复测 {PER_CASE} 次，请依据已有结果下结论。"
        if sum(map(len, self.records.values())) >= MAX_RETESTS:
            return f"本次解读最多复测 {MAX_RETESTS} 次，已用完。"
        return None

    def run(self, ref: str, row: dict) -> dict | None:
        """逐个执行，避免并发复测相互干扰。解读已结束时返回 None。"""
        with self._lock:
            if self._stopped.is_set() or self.refusal(ref, row):
                return None
            record = self.clean(
                rerun(self.config, self.models[row["model"]], row["key"], self._stopped.is_set)
            )
            if self._stopped.is_set():
                return None
            self.records.setdefault(ref, []).append(record)
            return record

    def stop(self):
        self._stopped.set()
