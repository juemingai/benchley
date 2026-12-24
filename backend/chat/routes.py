import asyncio
import json
import time

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .probe import Credentials
from .service import Busy, ChatService

router = APIRouter(prefix="/api")
_TEXT = Field(min_length=1, max_length=20_000)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    credentials: Credentials | None = None


class NewChat(Input):
    text: str = Field(default="", max_length=20_000)  # 为空时生成解读报告


class Message(Input):
    text: str = _TEXT


class Decision(Input):
    calls: list[str] = Field(min_length=1, max_length=50)
    approved: bool
    remember: bool = False


class Mode(BaseModel):
    auto: bool


def service(request: Request) -> ChatService:
    return request.app.state.chats


def attempt(action, *args):
    try:
        return action(*args)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    except (Busy, ValueError) as error:
        raise HTTPException(409, str(error)) from None


def snapshot(request: Request, cid: str) -> dict:
    if not (chat := service(request).snapshot(cid)):
        raise HTTPException(404, "会话不存在")
    return chat


@router.get("/tasks/{tid}/chats")
def listing(tid: str, request: Request):
    if request.app.state.store.task_state(tid) is None:
        raise HTTPException(404, "任务不存在")
    return service(request).of_task(tid)


# 以下操作会启动后台任务，需在事件循环中执行。


@router.post("/tasks/{tid}/chats", status_code=201)
async def create(tid: str, data: NewChat, request: Request):
    return snapshot(request, attempt(service(request).create, tid, data.text, data.credentials))


@router.post("/chats/{cid}/messages", status_code=202)
async def send(cid: str, data: Message, request: Request):
    attempt(service(request).send, cid, data.text, data.credentials)
    return snapshot(request, cid)


@router.post("/chats/{cid}/decision", status_code=202)
async def decide(cid: str, data: Decision, request: Request):
    attempt(service(request).decide, cid, data.calls, data.approved, data.remember, data.credentials)
    return snapshot(request, cid)


@router.post("/chats/{cid}/stop", status_code=202)
async def stop(cid: str, request: Request):
    attempt(service(request).stop, cid)
    return snapshot(request, cid)


@router.post("/chats/{cid}/mode")
async def mode(cid: str, data: Mode, request: Request):
    attempt(service(request).set_auto, cid, data.auto)
    return snapshot(request, cid)


@router.get("/chats/{cid}")
def read(cid: str, request: Request):
    return snapshot(request, cid)


@router.get("/chats/{cid}/probes/{number}")
def probe(cid: str, number: int, request: Request):
    if not (record := service(request).chats.probe(cid, number)):
        raise HTTPException(404, "没有这条复测记录")
    return record


@router.get("/chats/{cid}/events")
async def events(cid: str, request: Request, since: int = -1):
    """推送变化的消息。断线重连时按版本号补齐。"""
    chats = service(request)
    state = await asyncio.to_thread(chats.snapshot, cid)
    if state is None:
        raise HTTPException(404, "会话不存在")
    last = request.headers.get("last-event-id", "")
    if len(last) <= 19 and last.isdecimal():
        since = int(last)
    if state["status"] != "running" and since >= state["version"]:
        return Response(status_code=204)  # 让 EventSource 停止重连

    async def stream(version):
        heartbeat = time.monotonic()
        while not await request.is_disconnected():
            update = await asyncio.to_thread(chats.snapshot, cid, version)
            if update:
                version = update["version"]
                yield f"id: {version}\ndata: {json.dumps(update, ensure_ascii=False)}\n\n"
                if update["status"] != "running":
                    break
                heartbeat = time.monotonic()
            elif time.monotonic() - heartbeat > 12:
                yield ": keepalive\n\n"
                heartbeat = time.monotonic()
            await asyncio.sleep(0.15)

    return StreamingResponse(
        stream(since), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )
