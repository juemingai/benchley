"""将三种协议的 SSE 与 JSON 响应转换为技能判定器使用的 Message，保留源事件。"""

import json
import re
from bisect import bisect_left
from copy import deepcopy

MAX_JSON_DEPTH = 128
MAX_TOOL_ARGUMENT_CHARS = 1024 * 1024


class JSONDepthError(ValueError):
    def __init__(self):
        super().__init__(f"上游 JSON 嵌套超过 {MAX_JSON_DEPTH} 层")


def read_json(payload):
    # Python 默认接受 NaN、无穷大和孤立代理字符。这些值无法作为标准 JSON
    # 存档或发送到浏览器，须在单次请求内报错，避免破坏整份报告。
    try:
        obj = json.loads(payload)
    except RecursionError:
        raise JSONDepthError() from None
    # 每层只保留一个迭代器，宽数组不会一次性把全部元素压栈。
    stack = [iter((obj,))]
    while stack:
        try:
            value = next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        if isinstance(value, (dict, list)):
            if len(stack) > MAX_JSON_DEPTH:
                raise JSONDepthError()
            stack.append(iter(value.values() if isinstance(value, dict) else value))
    json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return obj


def _frames(raw):
    name, parts = None, []
    start = 3 if raw.startswith(b"\xef\xbb\xbf") else 0
    for sep in re.finditer(rb"\r\n|\r|\n", raw):
        line = bytes(raw[start : sep.start()])
        start = sep.end()
        if line.startswith(b"event:"):
            name = line[6:].strip().decode()
        elif line.startswith(b"data:"):
            parts.append(line[5:].removeprefix(b" "))
        elif not line:
            if parts:
                yield start, name, b"\n".join(parts)
            name, parts = None, []
    if parts or raw[start:].strip():
        raise ValueError("SSE 最后一帧未完整结束")


def decode_stream(protocol, raw, ends, times, out):
    """以字节偏移匹配原始分块到达时间，不将本地解析耗时计作上游延迟。"""
    events = out["events"]
    done = False
    for offset, name, data in _frames(raw):
        if done:
            raise ValueError("[DONE] 后仍有数据")
        if data.strip() == b"[DONE]":
            done = True
            continue
        event = read_json(data)
        if not isinstance(event, dict):
            raise ValueError("事件数据不是对象")
        event["_event"] = name
        events.append(event)
        typ = event.get("type")
        if typ == "error" or name == "error" or event.get("error"):
            raise ValueError("流内 error 事件")
        if typ in {"response.failed", "response.incomplete", "response.cancelled"}:
            raise ValueError(f"响应未完成：{typ}")
        if name and name != "message" and typ and name != typ:
            raise ValueError(f"事件 {name} 与数据类型 {typ} 不一致")
        if protocol == "anthropic":
            delta = event.get("delta") if typ == "content_block_delta" else None
            text = (delta or {}).get("text")
        elif protocol == "chat":
            delta = (event.get("choices") or [{}])[0].get("delta") or {}
            text = delta.get("content")
            delta = text or delta.get("tool_calls") or delta.get("reasoning_content")
        else:
            delta = event.get("delta")
            text = delta if typ == "response.output_text.delta" else None
        if delta and out["first_token_ms"] is None:
            out["first_token_ms"] = times[bisect_left(ends, offset)]
        if text and out["first_text_ms"] is None:
            out["first_text_ms"] = times[bisect_left(ends, offset)]
    if not events:
        raise ValueError("缺少有效的 SSE 事件")
    if protocol == "chat" and not done:
        raise ValueError("流被截断，缺少 [DONE]")
    out["body"] = {"anthropic": _anthropic, "chat": _chat, "responses": _responses}[protocol](events)


def decode_body(protocol, body):
    """同步响应复用流式转换逻辑，将完整 JSON 视为唯一的终止事件。"""
    if not isinstance(body, dict):
        raise ValueError("响应不是 JSON 对象")
    if protocol == "anthropic":
        if not isinstance(body.get("content"), list):
            raise ValueError("响应缺少 content 数组")
        return body
    if protocol == "responses":
        return _responses([{"type": "response.completed", "response": body}])
    choice = body["choices"][0]
    message = choice["message"]
    calls = [{**call, "index": i} for i, call in enumerate(message.get("tool_calls") or [])]
    choice = {"delta": {**message, "tool_calls": calls}, "finish_reason": choice.get("finish_reason")}
    return _chat([{**body, "choices": [choice]}])


def _anthropic(events):
    # 基于 testing-anthropic-messages-compat 的 assemble_message。
    events = [e for e in events if e.get("type") != "ping"]
    if not events or events[0].get("type") != "message_start":
        raise ValueError("缺少 message_start")
    if events[-1].get("type") != "message_stop":
        raise ValueError("流被截断，缺少 message_stop")
    msg = deepcopy(events[0]["message"])
    blocks, partial, opened = {}, {}, set()
    saw_delta = False
    for event in events[1:-1]:
        typ, idx = event["type"], event.get("index")
        if typ in {"message_start", "message_stop"}:
            raise ValueError(f"{typ} 顺序错误")
        if typ == "content_block_start":
            if idx in blocks or saw_delta:
                raise ValueError("content_block_start 顺序错误")
            blocks[idx] = deepcopy(event["content_block"])
            opened.add(idx)
        elif typ == "content_block_delta":
            if idx not in opened:
                raise ValueError("未开始的内容块收到增量")
            block, delta = blocks[idx], event["delta"]
            kind = delta["type"]
            if kind in {"text_delta", "thinking_delta", "signature_delta", "compaction_delta"}:
                field = "content" if kind == "compaction_delta" else kind.removesuffix("_delta")
                block[field] = (block.get(field) or "") + delta[field]
            elif kind == "input_json_delta":
                partial.setdefault(idx, []).append(delta["partial_json"])
            elif kind == "citations_delta":
                block.setdefault("citations", []).append(delta["citation"])
        elif typ == "content_block_stop":
            if idx not in opened:
                raise ValueError("content_block_stop 缺少对应的内容块")
            opened.remove(idx)
            if idx in partial:
                blocks[idx]["input"] = read_json("".join(partial[idx]) or "{}")
        elif typ == "message_delta":
            saw_delta = True
            if opened:
                raise ValueError("缺少 content_block_stop")
            msg.update(event["delta"])
            msg.setdefault("usage", {}).update(
                {k: v for k, v in (event.get("usage") or {}).items() if v is not None}
            )
    if not saw_delta or opened:
        raise ValueError("缺少 message_delta 或内容块未结束")
    msg["content"] = [blocks[i] for i in sorted(blocks)]
    return msg


def _tool(call_id, name, arguments):
    args = read_json(arguments)
    if not call_id or not name or not isinstance(args, dict):
        raise ValueError("函数调用信息不完整")
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


def _message(metadata, blocks, usage, reason):
    return {
        "id": metadata.get("id"),
        "model": metadata.get("model"),
        "type": "message",
        "role": "assistant",
        "content": blocks,
        "stop_reason": reason,
        "usage": usage,
    }


def _chat(events):
    texts, calls, usage, reason = [], {}, {}, None
    for event in events:
        if event.get("usage"):
            tokens = event["usage"]
            usage = {
                "input_tokens": tokens.get("prompt_tokens"),
                "output_tokens": tokens.get("completion_tokens"),
            }
        if not event.get("choices"):
            continue
        if reason is not None:
            raise ValueError("finish_reason 后仍有输出")
        choice = event["choices"][0]
        delta, reason = choice.get("delta") or {}, choice.get("finish_reason")
        if delta.get("content"):
            texts.append(delta["content"])
        for part in delta.get("tool_calls") or []:
            call = calls.setdefault(part["index"], {"args": []})
            if part.get("id"):
                call["id"] = part["id"]
            func = part.get("function") or {}
            if func.get("name"):
                call["name"] = func["name"]
            call["args"].append(func.get("arguments") or "")
    if not reason:
        raise ValueError("缺少 finish_reason")
    blocks = [{"type": "text", "text": "".join(texts)}] if texts else []
    for _, call in sorted(calls.items()):
        blocks.append(_tool(call["id"], call["name"], "".join(call["args"])))
    stop = {
        "tool_calls": "tool_use",
        "length": "max_tokens",
        "stop": "end_turn",
        "content_filter": "refusal",
    }.get(reason, reason)
    return _message(events[0], blocks, usage, stop)


def _count_arguments(total, part):
    if not isinstance(part, str):
        raise ValueError("工具参数不是字符串")
    total += len(part)
    if total > MAX_TOOL_ARGUMENT_CHARS:
        raise ValueError(f"工具参数合计超过 {MAX_TOOL_ARGUMENT_CHARS} 个字符")
    return total


def _responses(events):
    if events[-1].get("type") != "response.completed":
        raise ValueError("流被截断，缺少 response.completed")
    final = events[-1]["response"]
    if final.get("status", "completed") != "completed" or final.get("error"):
        raise ValueError("response.completed 中的响应未成功")
    blocks, text, tools = [], [], {}
    argument_chars = 0
    for event in events[:-1]:
        typ = event.get("type")
        if typ == "response.completed":
            raise ValueError("重复的 response.completed")
        if typ == "response.output_text.delta":
            text.append(event["delta"])
        elif typ in ("response.output_item.added", "response.output_item.done") and (
            event["item"]["type"] == "function_call"
        ):
            idx, item = event["output_index"], event["item"]
            if idx in tools:
                # done 中的完整参数覆盖增量，避免同一调用计入两次。
                argument_chars -= sum(map(len, tools[idx][1]))
            initial = item.get("arguments", "")
            argument_chars = _count_arguments(argument_chars, initial)
            tools[idx] = (item, [initial])
        elif typ == "response.function_call_arguments.delta":
            argument_chars = _count_arguments(argument_chars, event["delta"])
            tools[event["output_index"]][1].append(event["delta"])
    # 标准响应带完整 output，部分兼容网关只返回增量和结束状态。
    argument_chars = 0
    for item in final.get("output") or []:
        if item["type"] == "message":
            for part in item["content"]:
                if part["type"] == "output_text":
                    blocks.append({"type": "text", "text": part["text"]})
        elif item["type"] == "function_call":
            argument_chars = _count_arguments(argument_chars, item["arguments"])
            blocks.append(_tool(item["call_id"], item["name"], item["arguments"]))
    if text and not any(b["type"] == "text" for b in blocks):
        blocks.append({"type": "text", "text": "".join(text)})
    if not any(b["type"] == "tool_use" for b in blocks):
        for call, parts in tools.values():
            blocks.append(_tool(call["call_id"], call["name"], "".join(parts)))
    reason = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
    return _message(final, blocks, final.get("usage") or {}, reason)
