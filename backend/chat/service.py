"""会话的后台执行。每轮对话是一个任务，进度实时写入界面消息，关闭页面不会中断。"""

import asyncio
import logging
import threading
from dataclasses import replace

from pydantic_ai import CancellationToken, Conversation, DeferredToolRequests, ToolDenied, exceptions
from pydantic_ai import messages as m
from pydantic_ai.run import AgentRunResultEvent
from pydantic_ai_harness.compaction import is_pinned, pin

from ..analysis.evidence import build
from ..analysis.records import clip
from ..analysis.service import Reports, assemble
from ..llm.client import build_model, make_http_client, model_settings
from ..llm.config import ProviderStore
from ..store import Store, scrubber
from .agent import INSTRUCTIONS, LIMITS, Deps, Interpretation, build_agent
from .probe import Credentials, Prober
from .storage import ChatStore

TIMEOUT = 1800
MAX_RUNNING = 2
REPORT_PROMPT = "请解读本次测试，核对可疑用例后提交报告。"
_TOOL_RESERVE = 4_000  # 工具定义占用的 Token 数


class Busy(RuntimeError):
    pass


def upstream_message(error: BaseException) -> str:
    """上游错误响应里的说明文字。只取 message 字段，不带请求内容。"""
    body = getattr(error, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    message = body.get("message") if isinstance(body, dict) else None
    if body is None and isinstance(error, exceptions.ModelAPIError):
        message = error.message  # 没有 HTTP 错误响应时，说明来自 SDK（超时、解析失败等）。
    return message.strip() if isinstance(message, str) else ""


def explain(error: BaseException) -> str:
    """面向用户的中文错误说明。调用方负责脱敏。"""
    if isinstance(error, (TimeoutError, exceptions.RunTimedOut)):
        return f"本轮超过 {TIMEOUT // 60} 分钟未完成，请重试或更换模型"
    if isinstance(error, exceptions.UsageLimitExceeded):
        return "本轮步骤超出上限，可发送「继续」接着处理"
    if isinstance(error, exceptions.UnexpectedModelBehavior):
        return "模型多次未返回符合要求的内容，请确认它支持工具调用，或更换模型"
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
    return f"处理失败（{type(error).__name__}）"


class Turn:
    """运行中的一轮。界面消息先在内存中更新，每条结束后写入数据库。"""

    def __init__(self, chats: ChatStore, chat: dict, clean, prober: Prober | None):
        self.chats, self.cid, self.clean, self.prober = chats, chat["id"], clean, prober
        self.version = chat["version"]
        stored = chats.items(self.cid)
        self.next = max((i["seq"] for i in stored), default=-1) + 1
        # 等待授权的调用在本轮继续更新原来的消息。
        self.items = {i["seq"]: i for i in stored if i.get("state") == "waiting"}
        self.token = CancellationToken()
        self.stopped = False
        self._lock = threading.Lock()  # 工具在工作线程中执行
        self._parts: dict[int, dict] = {}
        self._raw: dict[int, str] = {}

    def put(self, item: dict, save: bool = True, **changes) -> dict:
        with self._lock:
            self.version += 1
            item = {**item, **changes, "version": self.version}
            if "seq" not in item:
                item["seq"] = self.next
                self.next += 1
            self.items[item["seq"]] = item
            if save:
                self.chats.write(self.cid, [item])
        return item

    def call(self, call_id: str) -> dict | None:
        return next((i for i in self.items.values() if i.get("call_id") == call_id), None)

    def update_call(self, call_id: str, **changes):
        if item := self.call(call_id):
            self.put(item, **changes)

    def on_event(self, event):
        match event:
            case m.PartStartEvent(index=index, part=m.TextPart() | m.ThinkingPart() as part):
                if index == 0:
                    self._parts.clear()
                self._raw[index] = part.content or ""
                kind = "text" if isinstance(part, m.TextPart) else "thinking"
                self._parts[index] = self.put({"kind": kind, "text": self.clean(self._raw[index])}, save=False)
            case m.PartStartEvent(index=0):
                self._parts.clear()
            case m.PartDeltaEvent(index=index, delta=m.TextPartDelta() | m.ThinkingPartDelta() as delta):
                if delta.content_delta and index in self._parts:
                    self._raw[index] += delta.content_delta
                    text = self.clean(self._raw[index])
                    self._parts[index] = self.put(self._parts[index], save=False, text=text)
            case m.PartEndEvent(index=index) if index in self._parts:
                item = self._parts[index]
                self._parts[index] = self.put(item, **({} if item["text"].strip() else {"deleted": True}))
            case m.ModelResponseRejectedEvent():
                # 被要求重试的回复不是最终内容，从界面撤回。
                for item in self._parts.values():
                    self.put(item, deleted=True)
                self._parts.clear()
            case m.FunctionToolCallEvent(part=part):
                if self.call(part.tool_call_id):
                    self.update_call(part.tool_call_id, state="running")
                else:
                    try:
                        args = part.args_as_dict()
                    except ValueError:
                        args = {}
                    if part.tool_name == "submit_report":
                        args = {}
                    self.put(
                        {"kind": "tool", "call_id": part.tool_call_id, "name": part.tool_name}
                        | {"args": self.clean(args), "state": "running"}
                    )
            case m.FunctionToolResultEvent(part=part):
                outcome = getattr(part, "outcome", "success")
                retried = isinstance(part, m.RetryPromptPart) or outcome == "retried"
                state = "failed" if retried or outcome in ("failed", "interrupted") else "done"
                if outcome == "denied":
                    state = "denied"
                content = part.content if isinstance(part.content, str) else str(part.content)
                self.update_call(part.tool_call_id, state=state, result=clip(self.clean(content), 4_000))


class ChatService:
    def __init__(self, store: Store, providers: ProviderStore, reports: Reports):
        self.store, self.providers, self.reports = store, providers, reports
        self.chats = ChatStore(store)
        self.turns: dict[str, Turn] = {}
        self.jobs: dict[str, asyncio.Task] = {}

    # 读取

    def of_task(self, tid: str) -> list[dict]:
        return self.chats.of_task(tid)

    def snapshot(self, cid: str, since: int = -1) -> dict | None:
        """返回 since 之后变化的消息。没有变化时返回 None。"""
        turn = self.turns.get(cid)
        live = [i for i in list(turn.items.values()) if i["version"] > since] if turn else []
        version = turn.version if turn else 0
        chat = self.chats.chat(cid)
        if not chat:
            return None
        items = {i["seq"]: i for i in self.chats.items(cid, since)}
        for item in live:
            if item["seq"] not in items or items[item["seq"]]["version"] < item["version"]:
                items[item["seq"]] = item
        version = max([version if turn else chat["version"], chat["version"], *(i["version"] for i in items.values())])
        if version <= since:
            return None
        public = {k: chat[k] for k in ("id", "task", "title", "created", "updated", "status", "auto", "model")}
        rows = [items[k] for k in sorted(items)]
        if since < 0:
            rows = [i for i in rows if not i.get("deleted")]
        return public | {"version": version, "items": rows}

    # 操作，均需在事件循环中调用

    def create(self, tid: str, text: str, credentials: Credentials | None = None) -> str:
        """text 为空时生成解读报告，否则作为普通对话的第一条消息。"""
        task = self._task(tid)
        ready = self._prepare(task, credentials)
        title = clip(" ".join(text.split()), 24).removesuffix("（已截断）") if text else "解读报告"
        cid = self.chats.create(tid, ready[2](title), "" if text else "report", False)
        self._begin(cid, task, ready, text or REPORT_PROMPT)
        return cid

    def send(self, cid: str, text: str, credentials: Credentials | None = None):
        chat = self._chat(cid)
        task = self._task(chat["task"])
        ready = self._prepare(task, credentials, cid)
        # 没有批准就发送新消息，等同于拒绝正在等待的操作。
        self._begin(cid, task, ready, text, False if chat["status"] == "waiting" else None)

    def decide(self, cid: str, calls: list[str], approved: bool, remember: bool, credentials: Credentials | None):
        chat = self._chat(cid)
        waiting = {i["call_id"] for i in self.chats.items(cid) if i.get("state") == "waiting"}
        # 只能对页面上看到的那批操作表态，防止批准了已变化的内容。
        if chat["status"] != "waiting" or set(calls) != waiting:
            raise Busy("等待确认的操作已变化，请刷新后重试")
        if approved and not credentials:
            raise ValueError("请填写被测平台的 API Key")
        task = self._task(chat["task"])
        ready = self._prepare(task, credentials, cid)
        if approved and remember:
            self.chats.write(cid, auto=True)
        self._begin(cid, task, ready, None, approved)

    def set_auto(self, cid: str, auto: bool):
        chat = self._chat(cid)
        if cid in self.jobs:
            raise Busy("请等待本轮结束后再修改")
        self.chats.write(cid, auto=auto, version=chat["version"] + 1)

    def stop(self, cid: str):
        self._chat(cid)
        if turn := self.turns.get(cid):
            turn.stopped = True
            turn.token.cancel()
            if turn.prober:
                turn.prober.stop()  # 复测在工作线程中执行，取消协程不会让它停下

    async def shutdown(self):
        jobs = list(self.jobs.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    # 执行

    def _chat(self, cid: str) -> dict:
        if not (chat := self.chats.chat(cid)):
            raise LookupError("会话不存在")
        return chat

    def _task(self, tid: str) -> dict:
        task = self.store.snapshot(tid)
        if not task:
            raise LookupError("任务不存在")
        if task["status"] == "running":
            raise ValueError("测试尚未结束，请在任务结束后再与 AI 对话")
        if not any(r["status"] in ("passed", "failed", "error") for r in task["cases"]):
            raise ValueError("该任务没有可解读的用例结果")
        return task

    def _prepare(self, task: dict, credentials: Credentials | None, cid: str = ""):
        if cid in self.jobs:
            raise Busy("请等待本轮结束，或先停止")
        if len(self.jobs) >= MAX_RUNNING:
            raise Busy("已有两个会话正在处理，请稍后再试")
        reader = self.providers.reader()
        prober = Prober(task, credentials) if credentials else None
        own = scrubber({"api_key": reader.api_key, "headers": reader.headers})
        return reader, prober, (lambda value: prober.clean(own(value))) if prober else own

    def _begin(self, cid: str, task: dict, ready, text: str | None, approved: bool | None = None):
        reader, prober, clean = ready
        text = clean(text) if text else None
        chat, history = self.chats.chat(cid), self.chats.history(cid)
        turn = Turn(self.chats, chat, clean, prober)
        results = None
        if approved is not None and history.deferred_tool_requests:
            pending = history.deferred_tool_requests
            verdict = True if approved else ToolDenied("用户没有同意这次操作，请改用已有数据，不要再次发起。")
            results = pending.build_results(approvals={c.tool_call_id: verdict for c in pending.approvals})
            for item in list(turn.items.values()):
                turn.put(item, state="running" if approved else "denied")
        if text:
            turn.put({"kind": "user", "text": text})
        # 先存下本轮输入，服务中断后上下文不会缺少这条消息。
        note = [m.ModelRequest(parts=[m.UserPromptPart(text)])] if text else []
        saved = Conversation(messages=[*history.messages, *note], conversation_id=cid)
        turn.version += 1
        self.chats.write(
            cid,
            status="running",
            version=turn.version,
            model=clean(f"{reader.provider_name} · {reader.model.id}"),
            history=self.chats.pack(saved, clean),
        )
        self.turns[cid] = turn
        job = asyncio.create_task(self._run(chat, task, reader, prober, turn, history, results, text))
        self.jobs[cid] = job

        job.add_done_callback(lambda _: self._release(cid, turn))

    def _release(self, cid: str, turn: Turn):
        """会话可以开始下一轮。此时可能已有新的一轮在运行，不能误删。"""
        if self.turns.get(cid) is turn:
            del self.turns[cid], self.jobs[cid]

    async def _run(self, chat, task, reader, prober, turn: Turn, history, results, text):
        cid, status, messages, pending = chat["id"], "idle", None, None
        try:
            deps, window = await asyncio.to_thread(self._deps, chat, task, reader, prober, turn)
        except Exception as error:
            self._finish(cid, turn, "failed", explain(error), {})
            return
        base = [m.ModelRequest(parts=[pin(deps.evidence.prompt)]), *_unpinned(history.messages)]
        failure = ""
        try:
            async with make_http_client(reader) as client:
                async with build_agent(window).run_stream_events(
                    text,
                    message_history=base,
                    deferred_tool_results=results,
                    conversation_id=cid,
                    model=build_model(reader, client),
                    model_settings=model_settings(reader),
                    deps=deps,
                    usage_limits=LIMITS,
                    timeout=TIMEOUT,
                    cancellation_token=turn.token,
                ) as events:
                    async for event in events:
                        if isinstance(event, AgentRunResultEvent):
                            messages = event.result.all_messages()
                            if isinstance(event.result.output, DeferredToolRequests):
                                pending = event.result.output
                        else:
                            turn.on_event(event)
            if pending:
                status = "waiting"
                for call in pending.approvals:
                    detail = turn.clean(pending.metadata.get(call.tool_call_id) or {})
                    turn.update_call(call.tool_call_id, state="waiting", detail=detail)
        except asyncio.CancelledError as error:
            if prober:
                prober.stop()
            if run := exceptions.RunCancelled.from_cancellation(error):
                messages = run.all_messages()
            state = self._state(deps, messages, cid, turn.clean)
            self._finish(cid, turn, "failed", "服务关闭，本轮已中断，可发送「继续」接着处理。", state)
            raise
        except Exception as error:
            if isinstance(error, exceptions.RunCancelled):
                messages = error.all_messages()
            elif conversation := getattr(error, "conversation", None):
                messages = conversation.messages
            if turn.stopped:
                deps.must_report = False
                turn.put({"kind": "notice", "text": "已停止"})
            else:
                status = "failed"
                # 先脱敏再截断，避免截断后的半段密钥匹配不到。
                detail = turn.clean(upstream_message(error))[:300]
                failure = turn.clean(explain(error)) + (f"。详情：{detail}" if detail else "")
                logging.warning("会话 %s 处理失败（%s）：%s", cid, type(error).__name__, failure)
        finally:
            if prober:
                prober.stop()
        self._finish(cid, turn, status, failure, self._state(deps, messages, cid, turn.clean, pending))

    def _state(self, deps: Deps, messages, cid: str, clean, pending=None) -> dict:
        values = {
            "goal": "report" if deps.must_report else "",
            "state": {"reviewed": sorted(deps.reviewed), "reminded": deps.reminded},
        }
        if messages is not None:
            # 测试结果每轮重新生成并置于开头，不重复保存。
            conversation = Conversation(messages=_unpinned(messages), conversation_id=cid)
            conversation.deferred_tool_requests = pending
            values["history"] = self.chats.pack(conversation, clean)
        return values

    def _finish(self, cid: str, turn: Turn, status: str, failure: str, values: dict):
        for item in list(turn.items.values()):
            if item.get("state") == "running":
                turn.put(item, state="failed")
        if failure:
            turn.put({"kind": "error", "text": failure})
        turn.version += 1
        self.chats.write(cid, list(turn.items.values()), status=status, version=turn.version, **values)
        self._release(cid, turn)

    def _deps(self, chat: dict, task: dict, reader, prober: Prober | None, turn: Turn):
        # 按一个字符约一个 Token 保守估算，扣除输出、指令和工具定义。
        window = reader.model.context_window - model_settings(reader)["max_tokens"]
        budget = max(window - len(INSTRUCTIONS) - _TOOL_RESERVE, 8_000)
        evidence = build(self.store, task, budget // 2, budget * 4 // 5)
        cid = chat["id"]

        def add_probe(call_id: str, record: dict) -> int:
            number = self.chats.add_probe(cid, record)
            turn.update_call(call_id, probe=number, note=record.get("note"), outcome=record.get("status"))
            return number

        def submit(report: Interpretation):
            output = report.model_dump()
            retests = [
                {k: p.get(k) for k in ("ref", "before", "status", "note")}
                for p in self.chats.probes(cid)
                if p["kind"] == "retest"
            ]
            content = assemble(task, output, evidence.index, evidence.must_read, deps.reviewed, retests)
            model = turn.clean(f"{reader.provider_name} · {reader.model.id}")
            self.reports.save(task["id"], cid, model, turn.clean(content))

        deps = Deps(
            self.store,
            task,
            evidence,
            add_probe,
            lambda number: self.chats.probe(cid, number),
            submit,
            page=min(12_000, max(budget // 12, 2_000)),
            room=budget - len(evidence.prompt),
            prober=prober,
            auto=chat["auto"],
            must_report=chat["goal"] == "report",
            reviewed=set(chat["state"].get("reviewed", [])),
            reminded=chat["state"].get("reminded", False),
        )
        return deps, window


def _unpinned(messages: list[m.ModelMessage]) -> list[m.ModelMessage]:
    kept = []
    for message in messages:
        if isinstance(message, m.ModelRequest) and any(is_pinned(p) for p in message.parts):
            parts = [p for p in message.parts if not is_pinned(p)]
            if not parts:
                continue
            message = replace(message, parts=parts)
        kept.append(message)
    return kept
