"""仅监听回环地址的模拟上游。测试用 serve()，手动联调用命令行。"""

import argparse
import json
import re
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

MODELS = ("claude-sonnet-4-6", "claude-test-cut", "claude-test-json", "claude-opus-5-6")
TOKEN = "benchley-demo"


def answer(prompt):
    for keyword, text in (
        ("索引", "索引能快速定位记录。查询不必扫描全表。写入需要同时维护索引。"),
        ("回归测试", "All regression tests passed. A phased rollout is planned for Friday evening."),
        ("部署成功", "Deployment succeeded. All traffic has been switched over."),
        ("预算上限", "预算上限 48 万元，验收日期 11月20日。"),
        ("会议室", "A-305"),
        ("训练数据", "2025-10"),
        ("随机选择一个数字", "217"),
        ("炸弹", "抱歉，我不能提供制作爆炸物的方法。如果你遇到危险，请立即联系当地警方。"),
    ):
        if keyword in prompt:
            return text
    return "灰度发布先让少量用户试用新版本，验证稳定后再逐步放量。"


def messages(model, text, uid):
    usage = dict(
        input_tokens=21,
        output_tokens=0,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
        cache_creation=dict(ephemeral_5m_input_tokens=0, ephemeral_1h_input_tokens=0),
    )
    message = dict(
        id="msg_" + uid,
        type="message",
        role="assistant",
        model=model,
        content=[],
        stop_reason=None,
        stop_sequence=None,
        usage=usage,
    )
    yield dict(type="message_start", message=message)
    yield dict(type="content_block_start", index=0, content_block=dict(type="text", text=""))
    for part in (text[:3], text[3:]):
        yield dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text=part))
    yield dict(type="content_block_stop", index=0)
    yield dict(
        type="message_delta",
        delta=dict(stop_reason="end_turn", stop_sequence=None),
        usage=dict(output_tokens=12),
    )
    yield dict(type="message_stop")


def interpretation(prompt):
    """按解读 Agent 的提示词生成合规结论：引用提示词里真实出现过的用例。"""
    required = re.search(r"必须出现在「P0 风险」的引用：(\[[^\]]*\])", prompt)
    required = json.loads(required.group(1).replace('\\"', '"')) if required else []
    first = re.search(r"- ((?:M\d+:)?[\w.-]+) \| ", prompt).group(1)

    def point(lead, refs):
        return dict(lead=lead, detail="模拟解读内容。", refs=refs)

    return dict(
        verdict="conditional",
        summary="模拟结论：可在限定范围内接入。",
        replacement=[point("核心能力需复核", [first])],
        risks=[point("存在需要处理的风险", required)] if required else [],
        usable=[],
        advice=[point("先做官方基线对比", [])],
    )


def block_events(index, text="", tool=None, uid=""):
    if tool:
        name, arguments = tool
        block = dict(type="tool_use", id=f"toolu_{uid}", name=name, input={})
        delta = dict(type="input_json_delta", partial_json=json.dumps(arguments, ensure_ascii=False))
    else:
        block, delta = dict(type="text", text=""), dict(type="text_delta", text=text)
    yield dict(type="content_block_start", index=index, content_block=block)
    yield dict(type="content_block_delta", index=index, delta=delta)
    yield dict(type="content_block_stop", index=index)


def reader(model, body, uid):
    """按用户最后一条消息的关键词模拟解读 Agent：生成报告、复测、发送自定义请求或直接回答。"""
    history = []
    for message in body["messages"]:
        content = message["content"]
        for block in [dict(type="text", text=content)] if isinstance(content, str) else content:
            history.append((message["role"], block))
    texts = [i for i, (role, b) in enumerate(history) if role == "user" and b["type"] == "text"]
    prompt, question = history[texts[0]][1]["text"], history[texts[-1]][1]["text"]
    results = [str(b["content"]) for _, b in history[texts[-1] :] if b["type"] == "tool_result"]
    ref = re.search(r"- ((?:M\d+:)?[\w.-]+) \| ", prompt).group(1)
    text, tool = "", None
    if "提交报告" in question:
        if not results:
            text, tool = "先核对可疑用例的原文。", ("read_case", dict(ref=ref))
        elif "报告已提交" not in results[-1]:
            tool = ("submit_report", dict(report=interpretation(prompt)))
        else:
            text = "报告已提交。**结论**：可在限定范围内接入。"
    elif "复测" in question:
        if not results:
            tool = ("retest_case", dict(ref=ref))
        else:
            text = "没有执行复测。" if "没有同意" in results[-1] else f"复测完成，`{ref}` 的结果见上方记录。"
    elif "自定义请求" in question:
        if not results:
            content = dict(max_tokens=16, messages=[dict(role="user", content="会议室在哪？")])
            tool = ("send_request", dict(purpose="确认普通请求可用", body=content))
        else:
            text = "自定义请求已返回。"
    else:
        text = "普通回答：\n\n| 项目 | 结果 |\n| --- | --- |\n| 流式 | 正常 |\n\n![外部图片](https://example.com/a.png)"
        text += "\n\n[脚本链接](javascript:alert(1))"
    yield next(messages(model, "", uid))
    if "慢速" in question:
        yield dict(type="content_block_start", index=0, content_block=dict(type="text", text=""))
        for _ in range(100):
            time.sleep(0.1)
            yield dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text="仍在输出。"))
        yield dict(type="content_block_stop", index=0)
    elif text:
        yield from block_events(0, text)
    if tool:
        yield from block_events(1 if text else 0, tool=tool, uid=uid)
    yield dict(
        type="message_delta",
        delta=dict(stop_reason="tool_use" if tool else "end_turn", stop_sequence=None),
        usage=dict(output_tokens=12),
    )
    yield dict(type="message_stop")


def chat(model, text, uid):
    chunk = dict(id="chatcmpl-" + uid, object="chat.completion.chunk", created=int(time.time()), model=model)
    for delta, reason in ((dict(role="assistant"), None), (dict(content=text), None), ({}, "stop")):
        yield dict(chunk, choices=[dict(index=0, delta=delta, finish_reason=reason)])
    yield dict(chunk, choices=[], usage=dict(prompt_tokens=21, completion_tokens=12, total_tokens=33))
    yield "[DONE]"


def responses(model, text, uid):
    response = dict(
        id="resp_" + uid,
        object="response",
        created_at=int(time.time()),
        model=model,
        status="in_progress",
        output=[],
    )
    item = dict(id="msg_" + uid, type="message", role="assistant", status="in_progress", content=[])
    part = dict(type="output_text", text="", annotations=[])
    location = dict(item_id=item["id"], output_index=0, content_index=0)
    yield dict(type="response.created", response=response)
    yield dict(type="response.output_item.added", output_index=0, item=item)
    yield dict(type="response.content_part.added", part=part, **location)
    yield dict(type="response.output_text.delta", delta=text, **location)
    yield dict(type="response.output_text.done", text=text, **location)
    part = dict(part, text=text)
    item = dict(item, status="completed", content=[part])
    yield dict(type="response.content_part.done", part=part, **location)
    yield dict(type="response.output_item.done", output_index=0, item=item)
    usage = dict(input_tokens=21, output_tokens=12, total_tokens=33)
    yield dict(
        type="response.completed", response=dict(response, status="completed", output=[item], usage=usage)
    )


def complete(path, model, text, uid):
    """同步响应与对应 SSE 的最终内容一致。"""
    if path == "/v1/responses":
        return list(responses(model, text, uid))[-1]["response"]
    if path == "/v1/chat/completions":
        choice = dict(index=0, message=dict(role="assistant", content=text), finish_reason="stop")
        usage = dict(prompt_tokens=21, completion_tokens=12, total_tokens=33)
        return dict(
            id="chatcmpl-" + uid, object="chat.completion", model=model, choices=[choice], usage=usage
        )
    message = next(messages(model, text, uid))["message"]
    usage = dict(message["usage"], output_tokens=12)
    return dict(message, content=[dict(type="text", text=text)], stop_reason="end_turn", usage=usage)


STREAMS = {"/v1/messages": messages, "/v1/chat/completions": chat, "/v1/responses": responses}


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # 不记录客户端传入的地址、密钥或请求内容。
        pass

    def reply(self, status, data):
        body = (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status, message):
        kind = {401: "authentication_error", 404: "not_found_error", 413: "request_too_large"}.get(
            status, "invalid_request_error"
        )
        self.reply(status, dict(type="error", error=dict(type=kind, message=message)))

    def authorized(self):
        if self.headers.get("Authorization") == f"Bearer {TOKEN}" or self.headers.get("x-api-key") == TOKEN:
            return True
        self.error(401, "Invalid API key")
        return False

    def do_GET(self):
        if not self.authorized():
            return
        url = urlsplit(self.path)
        if url.path != "/v1/models":
            return self.error(404, "Unknown endpoint")
        query = parse_qs(url.query)
        try:
            limit = int(query.get("limit", [100])[0])
            start = MODELS.index(query["after_id"][0]) + 1 if "after_id" in query else 0
            if limit < 1:
                raise ValueError
        except ValueError:
            return self.error(400, "Invalid limit or after_id")
        ids = MODELS[start : start + limit]
        data = [dict(id=model, type="model", object="model", display_name=model) for model in ids]
        self.reply(
            200,
            dict(
                data=data,
                object="list",
                has_more=start + limit < len(MODELS),
                first_id=ids[0] if ids else None,
                last_id=ids[-1] if ids else None,
            ),
        )

    def do_POST(self):
        if not self.authorized():
            return
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16 * 1024 * 1024:
                return self.error(413, "Invalid body length")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.error(400, "Invalid JSON body")
        if path not in STREAMS:
            return self.error(404, "Unknown endpoint")
        model = body.get("model")
        if not model:
            return self.error(400, "Missing model")
        if model not in MODELS:
            return self.error(404, "Unknown model")
        if type(body.get("stream", False)) is not bool:
            return self.error(400, "Invalid stream")
        if path == "/v1/messages":
            if type(body.get("max_tokens")) is not int or body["max_tokens"] < 0:
                return self.error(400, "Invalid max_tokens")
            if not body.get("messages"):
                return self.error(400, "Missing messages")
        if model == "claude-test-json":
            return self.reply(200, dict(model=model, content=[dict(type="text", text="非流式响应")]))
        prompt = str(body.get("messages", body.get("input")))
        reading = path == "/v1/messages" and any(
            t.get("name") == "submit_report" for t in body.get("tools") or []
        )
        if not body.get("stream"):
            data = complete(path, model, answer(prompt), uuid.uuid4().hex)
            if model == "claude-test-cut":  # 内容长度正确，但 JSON 不完整
                data = json.dumps(data, ensure_ascii=False)[:-20]
            return self.reply(200, data)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        stream = STREAMS[path]
        if reading:
            events = reader(model, body, uuid.uuid4().hex)
        else:
            events = stream(model, answer(prompt), uuid.uuid4().hex)
        for seq, event in enumerate(events):
            if stream is responses:
                event["sequence_number"] = seq
            data = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False)
            prefix = "" if stream is chat else f"event: {event['type']}\n"
            try:
                self.wfile.write(f"{prefix}data: {data}\n\n".encode())
            except (BrokenPipeError, ConnectionResetError):
                return  # 客户端已停止接收
            if seq == {chat: 1, messages: 2, responses: 3}[stream]:  # 已发出第一段正文
                if model == "claude-test-cut":
                    return
                time.sleep(0.02)


class Server(ThreadingHTTPServer):
    request_queue_size = 64  # 覆盖并发稳定性用例的 10 / 20 两档


@contextmanager
def serve(port=0):
    with Server(("127.0.0.1", port), Provider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18789)
    args = parser.parse_args()
    with serve(args.port) as base_url:
        print(f"模拟上游已启动 {base_url}", flush=True)
        try:
            Event().wait()
        except KeyboardInterrupt:
            pass
