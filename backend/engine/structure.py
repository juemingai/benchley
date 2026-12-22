"""官方 Message 与 SSE 的结构检查，移植自 testing-anthropic-messages-compat。只依赖响应本身。"""

from __future__ import annotations

import json
import re

STOP_REASONS = {"end_turn", "max_tokens", "stop_sequence", "tool_use", "pause_turn", "compaction", "refusal",
                "model_context_window_exceeded"}
# content 块的必需字段（官方 Message 对象）；未列出的块类型只要求有 type
_BLOCK_FIELDS = {"text": ("text",), "thinking": ("thinking", "signature"), "redacted_thinking": ("data",),
                 "tool_use": ("id", "name", "input"), "server_tool_use": ("id", "name", "input")}


def message_structure_issues(b) -> list:
    """非流式 Message 的必需字段、usage 分项和 content 块字段。"""
    if not isinstance(b, dict):
        return [("fail", "200 响应不是合法 JSON 对象")]
    issues = []
    if b.get("type") != "message":
        issues.append(("fail", f"type={b.get('type')!r}，应为 'message'"))
    if not str(b.get("id", "")).startswith("msg_"):
        issues.append(("warn", f"id={b.get('id')!r}，官方格式以 msg_ 开头"))
    if b.get("role") != "assistant":
        issues.append(("fail", f"role={b.get('role')!r}，应为 'assistant'"))
    if not b.get("model"):
        issues.append(("fail", "缺少 model 字段"))
    if not isinstance(b.get("content"), list):
        issues.append(("fail", "缺少 content 数组"))
    sr = b.get("stop_reason")
    if sr is None:
        issues.append(("fail", "stop_reason 为空（非流式响应中应始终有值）"))
    elif sr not in STOP_REASONS:
        issues.append(("warn", f"stop_reason={sr!r} 不在官方取值范围内"))
    usage = b.get("usage")
    if not isinstance(usage, dict) or not all(k in usage for k in ("input_tokens", "output_tokens")):
        issues.append(("fail", "usage 缺失或缺少 input_tokens/output_tokens"))
    else:
        if not all(k in usage for k in ("cache_creation_input_tokens", "cache_read_input_tokens")):
            issues.append(("warn", "usage 缺少 cache_creation_input_tokens/cache_read_input_tokens"))
        foreign = [k for k in ("prompt_tokens", "completion_tokens", "total_tokens") if k in usage]
        if foreign:
            issues.append(("warn",
                           f"usage 混入了 OpenAI 风格字段 {foreign}（官方没有这些字段，说明平台做过协议转换）"))
        if not isinstance(usage.get("cache_creation"), dict):
            issues.append(("warn", "usage 缺少 cache_creation 对象（ephemeral_5m/1h_input_tokens 分项）"))
    if "stop_sequence" not in b:
        issues.append(("warn", "缺少 stop_sequence 键（官方未命中时为 null，但键始终存在）"))
    for blk in b.get("content") if isinstance(b.get("content"), list) else []:
        if not isinstance(blk, dict) or not blk.get("type"):
            issues.append(("fail", "content 中存在没有 type 的块"))
            continue
        lack = [f for f in _BLOCK_FIELDS.get(blk["type"], ()) if f not in blk]
        if lack:
            issues.append(("fail", f"{blk['type']} 块缺少字段 {lack}"))
    return issues


def sse_structure_issues(events: list, content_type: str, assembled) -> list:
    """流式响应（SSE）的结构检查：事件顺序、content_block 配对、message_delta 的 stop_reason 与 usage。
    另检查 message_start 携带的 Message 骨架与 content_block_start 的块类型。"""
    if "text/event-stream" not in (content_type or ""):
        return [("fail", f"stream=true 但 Content-Type 为 {content_type!r}，未返回 SSE")]
    ev = [e for e in events if e.get("type") != "ping"]
    if not ev:
        return [("fail", "SSE 流中没有可解析的事件")]
    issues = []
    errors = [e for e in ev if e.get("type") == "error"]
    if errors:
        issues.append(("fail", f"流中出现 error 事件：{json.dumps(errors[0].get('error'), ensure_ascii=False)[:160]}"))
    if ev[0].get("type") != "message_start":
        issues.append(("warn", f"首个事件为 {ev[0].get('type')!r}，应为 message_start"))
    if ev[-1].get("type") != "message_stop":
        issues.append(("fail", f"最后一个事件为 {ev[-1].get('type')!r}，缺少 message_stop（流被截断）"))
    mism = [e.get("type") for e in ev if e.get("_event") and e.get("_event") != e.get("type")]
    if mism:
        issues.append(("warn", f"event: 行与 data.type 不一致：{mism[:3]}"))
    started = {e.get("index") for e in ev if e.get("type") == "content_block_start"}
    stopped = {e.get("index") for e in ev if e.get("type") == "content_block_stop"}
    orphan = {e.get("index") for e in ev if e.get("type") == "content_block_delta"} - started
    if started != stopped:
        issues.append(("warn", f"content_block_start 与 content_block_stop 不配对：{sorted(started ^ stopped, key=str)}"))
    if orphan:
        issues.append(("warn", f"存在未先 start 的 content_block_delta，index={sorted(orphan, key=str)}"))
    deltas = [e for e in ev if e.get("type") == "message_delta"]
    if not deltas:
        issues.append(("fail", "缺少 message_delta 事件（stop_reason 与最终 usage 丢失）"))
    else:
        if not (deltas[-1].get("delta") or {}).get("stop_reason"):
            issues.append(("warn", "message_delta 中没有 stop_reason"))
        if (deltas[-1].get("usage") or {}).get("output_tokens") is None:
            issues.append(("warn", "message_delta.usage 缺少 output_tokens"))
    if assembled is None:
        issues.append(("fail", "无法从事件流还原出完整的 Message 对象"))
    start = next((e for e in ev if e.get("type") == "message_start"), None)
    msg = (start or {}).get("message") or {}
    lack = [f for f in ("id", "type", "role", "model", "content", "usage") if f not in msg]
    if start and lack:
        issues.append(("warn", f"message_start.message 缺少字段 {lack}"))
    if start and "input_tokens" not in (msg.get("usage") or {}):
        issues.append(("warn", "message_start.message.usage 缺少 input_tokens"))
    if any(not (e.get("content_block") or {}).get("type") for e in ev if e.get("type") == "content_block_start"):
        issues.append(("warn", "content_block_start 缺少 content_block.type"))
    usages = [msg.get("usage") or {}] + [d.get("usage") or {} for d in deltas]
    foreign = sorted({k for u in usages if isinstance(u, dict) for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                      if k in u})
    if foreign:
        issues.append(("warn", f"usage 混入了 OpenAI 风格字段 {foreign}（官方没有这些字段，说明平台做过协议转换）"))
    return issues


def normalize(msg: str) -> str:
    """汇总扫描时按问题类型合并：把引号内的具体取值与数字替换掉。"""
    msg = re.sub(r"(=|为 )('[^']*'|\"[^\"]*\"|[-\w.]+)", r"\1…", msg)
    return re.sub(r"\b\d+\b", "N", msg)


def scan(response: dict) -> set:
    """检查一次成功的生成响应，返回按类型合并的 (级别, 问题)。畸形字段只计为结构问题，不影响用例执行。"""
    try:
        if response["stream"]:
            content_type = response["headers"].get("content-type", "")
            issues = sse_structure_issues(response["events"], content_type, response["body"])
        else:
            issues = message_structure_issues(response["body"])
    except (TypeError, ValueError, AttributeError, KeyError):
        issues = [("fail", "响应字段类型不符合官方格式，无法完成结构检查")]
    return {(level, normalize(text)[:200]) for level, text in issues}
