"""解读任务的存储与后台执行。"""

import asyncio
import json
import logging
import time

from pydantic_ai import exceptions

from ..llm.client import build_model, make_http_client, model_settings
from ..llm.config import ProviderStore
from ..store import Store, scrubber
from .agent import INSTRUCTIONS, LIMITS, Deps, build_agent
from .evidence import build
from .retest import Credentials, Retester

TIMEOUT = 1800
MAX_RUNNING = 2


class Busy(RuntimeError):
    pass


def upstream_message(error: Exception) -> str:
    """上游错误响应里的说明文字。只取 message 字段，不带请求内容。"""
    body = getattr(error, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    message = body.get("message") if isinstance(body, dict) else None
    if body is None and isinstance(error, exceptions.ModelAPIError):
        message = error.message  # 没有 HTTP 错误响应时，说明来自 SDK（超时、解析失败等）。
    return message.strip() if isinstance(message, str) else ""


def explain(error: Exception) -> str:
    """面向用户的中文错误说明。调用方负责脱敏。"""
    if isinstance(error, (TimeoutError, exceptions.RunTimedOut)):
        return f"解读超过 {TIMEOUT // 60} 分钟未完成，请重试或更换模型"
    if isinstance(error, exceptions.UsageLimitExceeded):
        return "解读步骤超出上限，请重试或更换模型"
    if isinstance(error, exceptions.UnexpectedModelBehavior):
        return "模型多次未返回符合要求的解读，请确认它支持工具调用，或更换模型"
    status = getattr(error, "status_code", None)
    if status:
        reason = {
            401: "认证失败，请检查 API Key 和认证字段",
            403: "没有调用该模型的权限",
            404: "找不到模型或接口，请检查模型名称和接口地址",
            429: "请求受到限流，请稍后重试",
        }.get(status, "模型服务拒绝了请求，请检查 API 格式、模型名称和推理等级")
        return f"{reason}（HTTP {status}）"
    if isinstance(error, exceptions.ModelAPIError):
        return "与模型服务通信失败，请检查接口地址、网络和 API 格式"
    if isinstance(error, ValueError):
        return str(error)
    return f"解读失败（{type(error).__name__}）"


class AnalysisService:
    def __init__(self, store: Store, providers: ProviderStore):
        self.store = store
        self.providers = providers
        self.jobs: dict[str, asyncio.Task] = {}
        with store.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS analyses (
                task TEXT PRIMARY KEY, status TEXT, progress TEXT DEFAULT '', error TEXT DEFAULT '',
                model TEXT, updated REAL, content TEXT
            )""")
            db.execute(
                "UPDATE analyses SET status='failed',error='服务重启，解读已中断' WHERE status='running'"
            )

    def get(self, tid: str) -> dict:
        with self.store.db() as db:
            row = db.execute("SELECT * FROM analyses WHERE task=?", (tid,)).fetchone()
        if not row:
            return {"status": "none", "progress": "", "error": "", "model": "", "result": None}
        return {
            **{k: row[k] for k in ("status", "progress", "error", "model", "updated")},
            "result": json.loads(row["content"]) if row["content"] else None,
        }

    def _update(self, tid: str, **values):
        columns = ",".join(f"{k}=?" for k in values)
        with self.store.db() as db:
            db.execute(
                f"UPDATE analyses SET {columns},updated=? WHERE task=?", (*values.values(), time.time(), tid)
            )

    def start(self, tid: str, credentials: Credentials | None = None):
        """需在事件循环中调用。提供 credentials 时允许模型复测可疑用例。"""
        task = self.store.snapshot(tid)
        if not task:
            raise LookupError("任务不存在")
        if task["status"] == "running":
            raise ValueError("测试尚未结束，请在任务结束后生成解读")
        if not any(r["status"] in ("passed", "failed", "error") for r in task["cases"]):
            raise ValueError("该任务没有可解读的用例结果")
        if tid in self.jobs:
            raise Busy("该任务正在生成解读")
        if len(self.jobs) >= MAX_RUNNING:
            raise Busy("已有两个解读正在生成，请稍后再试")
        reader = self.providers.reader()
        retester = Retester(task, credentials) if credentials else None
        with self.store.db() as db:
            # 保留上一次的解读内容，新结果生成成功后才覆盖。
            db.execute(
                """INSERT INTO analyses(task,status,progress,error,updated) VALUES(?,'running',?,'',?)
                ON CONFLICT(task) DO UPDATE SET status='running',progress=excluded.progress,
                error='',updated=excluded.updated""",
                (tid, "正在整理测试结果", time.time()),
            )
        job = asyncio.create_task(self._run(task, reader, retester))
        self.jobs[tid] = job
        job.add_done_callback(lambda _: self.jobs.pop(tid, None))

    async def _run(self, task: dict, reader, retester: Retester | None):
        tid = task["id"]
        own = scrubber({"api_key": reader.api_key, "headers": reader.headers})

        def clean(value):
            return retester.clean(own(value)) if retester else own(value)

        try:
            content = await asyncio.wait_for(self._interpret(task, reader, retester), TIMEOUT + 60)
            self._update(
                tid,
                status="completed",
                progress="",
                model=clean(f"{reader.provider_name} · {reader.model.id}"),
                content=json.dumps(clean(content), ensure_ascii=False),
            )
        except asyncio.CancelledError:
            self._update(tid, status="failed", progress="", error="服务关闭，解读已中断")
            raise
        except Exception as error:
            # 先脱敏再截断，避免截断后的半段密钥匹配不到。
            detail = clean(upstream_message(error))[:300]
            message = clean(explain(error)) + (f"。详情：{detail}" if detail else "")
            logging.warning("任务 %s 解读失败（%s）：%s", tid, type(error).__name__, message)
            self._update(tid, status="failed", progress="", error=message)
        finally:
            if retester:
                retester.stop()  # 复测在工作线程中执行，取消协程不会让它停下

    async def _interpret(self, task: dict, reader, retester: Retester | None) -> dict:
        tid = task["id"]
        if retester:
            await asyncio.to_thread(retester.probe)
        # 按一个字符约一个 Token 保守估算，扣除输出、指令和工具定义。
        window = reader.model.context_window - model_settings(reader)["max_tokens"]
        budget = max(window - len(INSTRUCTIONS) - 4_000, 8_000)
        evidence = await asyncio.to_thread(build, self.store, task, budget // 2, budget)
        index = evidence.index
        deps = Deps(
            self.store,
            tid,
            evidence,
            lambda text: self._update(tid, progress=text),
            page=min(12_000, max(budget // 12, 2_000)),
            room=budget - len(evidence.prompt),
            retester=retester,
        )
        self._update(tid, progress="模型正在分析测试结果")

        async def drain(ctx, events):
            # 使用流式请求，避免长时间生成时被网关判为超时。
            async for _ in events:
                pass

        async with make_http_client(reader) as client:
            result = await build_agent(window, bool(retester)).run(
                evidence.prompt,
                model=build_model(reader, client),
                model_settings=model_settings(reader),
                deps=deps,
                usage_limits=LIMITS,
                timeout=TIMEOUT,
                event_stream_handler=drain,
            )
        output = result.output
        cited = dict.fromkeys(
            ref
            for points in (output.replacement, output.risks, output.usable, output.advice)
            for p in points
            for ref in p.refs
        )
        retests = [
            {"ref": ref, "before": index[ref]["status"], **{k: r.get(k) for k in ("status", "note")}}
            for ref, records in (retester.records if retester else {}).items()
            for r in records
        ]
        keys = ("model", "seq", "key", "id", "title", "status", "severity", "dimension", "expected", "note")
        return {
            **output.model_dump(),
            "cases": {
                ref: {k: index[ref].get(k) for k in keys} for ref in [*cited, *(r["ref"] for r in retests)]
            },
            "review": {
                "read": [ref for ref in index if ref in deps.reviewed],
                "unread": [ref for ref in evidence.must_read if ref not in deps.reviewed],
                "retests": retests,
            },
            "partial": task["status"] != "completed",
        }

    async def shutdown(self):
        jobs = list(self.jobs.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
