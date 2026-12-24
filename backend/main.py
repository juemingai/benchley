import asyncio
import json
import multiprocessing
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import alignment
from .analysis.routes import router as analysis_router
from .analysis.service import Reports
from .chat.routes import router as chat_router
from .chat.service import ChatService
from .engine import catalog, evaluate
from .engine.sections import DEFAULT_SECTIONS, SECTIONS, describe
from .llm.config import ProviderStore
from .llm.routes import router as settings_router
from .provider import Provider, list_models
from .scorecard import build as build_scorecard
from .store import DetailTooLarge, Store, scrubber


def run_task(root, tid, config, models):
    store = Store(root)
    clean = scrubber(config)
    try:
        indices = {c["key"]: i for i, c in enumerate(catalog(config["protocol"], config.get("sections")))}
        for index, model in enumerate(models):

            def start(key, index=index):
                store.update_case(tid, index, indices[key])

            def complete(key, result, index=index):
                if result.get("storage_error"):
                    store.record_error(tid, index, indices[key], result["note"], result["requests"])
                else:
                    store.update_case(tid, index, indices[key], clean(result))

            evaluate(config, model, start, complete, lambda: False)
        store.finish(tid, "completed")
    except Exception as exc:
        store.finish(tid, "failed", f"评测异常（{type(exc).__name__}），已保留完成的用例。")


class Workers:
    """单进程 Web 服务管理隔离的评测子进程，不把任务密钥放入命令行或数据库。"""

    def __init__(self, store: Store):
        self.store = store
        self.jobs = {}
        self.lock = threading.Lock()

    def start(self, config, models, specs, options):
        with self.lock:
            if len(self.jobs) >= 2:
                raise HTTPException(409, "已有两个任务运行中，请等待其中一个完成")
            clean = scrubber(config.model_dump())
            public = config.public() | options
            for key in ("provider", "website", "base_url", "header_names"):
                public[key] = clean(public[key])
            tid = self.store.create(public, clean(models), specs)
            process = multiprocessing.get_context("spawn").Process(
                target=run_task,
                args=(self.store.root, tid, config.model_dump() | options, models),
                daemon=True,
            )
            try:
                process.start()
            except Exception:
                self.store.finish(tid, "failed", "无法启动评测进程")
                raise HTTPException(500, "无法启动评测进程") from None
            self.jobs[tid] = process
            threading.Thread(target=self.monitor, args=(tid, process), daemon=True).start()
            return tid

    def monitor(self, tid, process):
        process.join()
        with self.lock:
            self.jobs.pop(tid, None)
            self.store.finish(tid, "interrupted", "评测进程已中断")

    def stop(self, tid, shutdown=False):
        with self.lock:
            process = self.jobs.get(tid)
            if process is not None:
                process.terminate()
                self.store.finish(
                    tid,
                    "interrupted" if shutdown else "cancelled",
                    "服务关闭，任务中断" if shutdown else "已停止评测",
                )


@asynccontextmanager
async def lifespan(app):
    store = Store(os.getenv("BENCHLEY_DATA_DIR", "./data"))
    store.recover()
    app.state.store = store
    app.state.workers = Workers(store)
    app.state.connections = {}
    app.state.lock = threading.Lock()
    app.state.providers = ProviderStore(store)
    app.state.reports = Reports(store)
    app.state.chats = ChatService(store, app.state.providers, app.state.reports)
    app.state.chats.chats.recover()
    yield
    await app.state.chats.shutdown()
    for tid in list(app.state.workers.jobs):
        app.state.workers.stop(tid, shutdown=True)


app = FastAPI(title="Benchley", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(settings_router)
app.include_router(analysis_router)
app.include_router(chat_router)
# 浏览器中存有被测平台的 Key，限制页面只能加载和连接本站资源。
CONTENT_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
DEFAULT_ALLOWED_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def allowed_hosts():
    hosts = os.getenv("BENCHLEY_ALLOWED_HOSTS", "").split(",")
    return [host.strip() for host in hosts if host.strip()] or DEFAULT_ALLOWED_HOSTS


def same_origin(request: Request, origin: str) -> bool:
    # 浏览器会在 Origin 中省略默认端口，反向代理转发的 Host 可能保留它。
    scheme = request.url.scheme
    default_port = ":443" if scheme == "https" else ":80"
    expected = f"{scheme}://{request.headers['host'].lower()}"
    try:
        if request.url.port is None:
            expected += default_port
    except ValueError:
        return False
    return origin.lower() in (expected, expected.removesuffix(default_port))


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exception):
    # FastAPI 默认会把输入值附在错误中，包括凭据。
    error = exception.errors()[0]
    message = error.get("msg", "")
    detail = (
        message.removeprefix("Value error, ")
        if message.startswith("Value error, ")
        else "请检查必填项及参数格式"
    )
    return JSONResponse({"detail": detail}, status_code=422)


@app.middleware("http")
async def api_headers(request: Request, call_next):
    if request.method == "POST":
        origins = request.headers.getlist("origin")
        if origins and (len(origins) != 1 or not same_origin(request, origins[0])):
            return JSONResponse({"detail": "不允许跨源请求"}, status_code=403)
        if not request.headers.get("content-type", "").startswith("application/json"):
            return JSONResponse({"detail": "请求需要使用 JSON"}, status_code=415)
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = CONTENT_POLICY
    return response


# 后注册的中间件先执行，确保同源校验只使用已验证的 Host。
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts(), www_redirect=False)


class Connected(BaseModel):
    config: Provider
    token: str = Field(max_length=128)


class NewTask(Connected):
    models: list[str] = Field(min_length=1, max_length=20)
    sections: list[str] = Field(default=list(DEFAULT_SECTIONS), max_length=len(SECTIONS))
    stream: bool = False
    repeat: Literal[1, 10] = 1
    channel: Literal["aws-bedrock", "claude-subscription"]

    @field_validator("sections")
    @classmethod
    def valid_sections(cls, value):
        if not value or len(set(value)) != len(value) or not set(value).issubset(SECTIONS):
            raise ValueError("请选择有效的测试项目")
        return [name for name in SECTIONS if name in value]

    def options(self):
        return self.model_dump(include={"sections", "stream", "repeat", "channel"})


def upstream(config, probe=False):
    try:
        return list_models(config, probe)
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        reason = {
            401: "认证失败，请检查 API Key 和认证字段",
            403: "没有访问模型列表的权限",
            404: "未找到 /v1/models，请检查请求地址",
            429: "请求受到限流，请稍后重试",
        }.get(status, "上游请求失败，请核对地址和配置")
        raise HTTPException(502, f"{reason}（HTTP {status}）") from None
    except httpx.TimeoutException:
        raise HTTPException(504, "连接超时，请检查网络或稍后重试") from None
    except httpx.HTTPError:
        raise HTTPException(502, "连接失败，请检查请求地址、网络和证书") from None
    except ValueError as e:
        raise HTTPException(502, str(e)) from None


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/connect")
def connect(config: Provider):
    upstream(config, probe=True)
    token = secrets.token_urlsafe()
    with app.state.lock:
        cache = app.state.connections
        while cache and (len(cache) >= 256 or cache[next(iter(cache))]["expires"] <= time.monotonic()):
            cache.pop(next(iter(cache)))
        cache[token] = {"expires": time.monotonic() + 1800, "config": config.fingerprint(), "ids": set()}
    return {"token": token}


def connection(data):
    entry = app.state.connections.get(data.token)
    if not entry or entry["expires"] <= time.monotonic() or entry["config"] != data.config.fingerprint():
        raise HTTPException(409, "连接已失效或配置已修改，请重新测试连接")
    return entry


@app.post("/api/models")
def models(data: Connected):
    entry = connection(data)
    ids = upstream(data.config)
    entry["ids"] = set(ids)
    specs = catalog(data.config.protocol)
    return {"models": ids, "sections": describe(specs), "channels": alignment.channels(ids)}


@app.post("/api/tasks", status_code=201)
def new_task(data: NewTask):
    with app.state.lock:
        ids = connection(data)["ids"]
        if len(set(data.models)) != len(data.models) or not ids.issuperset(data.models):
            raise HTTPException(400, "请从已获取的模型列表中选择不同的模型")
        specs = catalog(data.config.protocol, data.sections)
        if not any(c["applicable"] for c in specs):
            raise HTTPException(400, "所选测试项目不适用于当前上游格式，请调整选择")
        tid = app.state.workers.start(data.config, data.models, specs, data.options())
        app.state.connections.pop(data.token, None)
    return {"id": tid}


@app.get("/api/tasks")
def history():
    return app.state.store.history()


@app.get("/api/tasks/{tid}")
def task(tid: str):
    snapshot = app.state.store.snapshot(tid)
    if not snapshot:
        raise HTTPException(404, "任务不存在")
    return snapshot


@app.post("/api/tasks/{tid}/stop")
def stop(tid: str):
    app.state.workers.stop(tid)
    return task(tid)


@app.get("/api/tasks/{tid}/scorecard/{index}")
def scorecard(tid: str, index: int):
    snapshot = task(tid)
    if not 0 <= index < len(snapshot["models"]):
        raise HTTPException(404, "模型不存在")
    return build_scorecard(app.state.store, snapshot, index)


@app.get("/api/tasks/{tid}/alignment/{index}")
def aligned(tid: str, index: int):
    snapshot = task(tid)
    if not 0 <= index < len(snapshot["models"]):
        raise HTTPException(404, "模型不存在")
    return alignment.build(app.state.store, snapshot, index)


@app.get("/api/tasks/{tid}/cases/{index}/{seq}")
def detail(tid: str, index: int, seq: int):
    try:
        result = app.state.store.detail(tid, index, seq)
    except DetailTooLarge as exc:
        raise HTTPException(413, str(exc)) from None
    if result is None:
        raise HTTPException(404, "该用例尚无可用详情")
    return result


@app.get("/api/tasks/{tid}/events")
async def events(tid: str, request: Request, since: int = -1):
    # 断线重连利用版本号补齐期间发生的变更，不推送请求或响应原文。
    store = app.state.store
    state = await asyncio.to_thread(store.task_state, tid)
    if state is None:
        raise HTTPException(404, "任务不存在")
    last = request.headers.get("last-event-id", "")
    if len(last) <= 19 and last.isdecimal():
        since = int(last)
    if state["status"] != "running" and since >= state["version"]:
        # 客户端已收到最终状态。204 会让 EventSource 停止重连。
        return Response(status_code=204)
    if not -1 <= since <= state["version"]:
        since = -1

    async def stream(version):
        heartbeat = time.monotonic()
        while not await request.is_disconnected():
            snapshot = await asyncio.to_thread(store.snapshot, tid, version)
            if snapshot:
                version = snapshot["version"]
                yield f"id: {version}\ndata: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
                if snapshot["status"] != "running":
                    break
                heartbeat = time.monotonic()
            elif time.monotonic() - heartbeat > 12:
                yield ": keepalive\n\n"
                heartbeat = time.monotonic()
            await asyncio.sleep(0.45)

    return StreamingResponse(
        stream(since), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True), name="web")
