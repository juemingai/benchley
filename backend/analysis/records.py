"""读取用例的脱敏记录，供解读模型查看任意一次请求、分段阅读和全文搜索。"""

import json
import zlib

from ..store import Store

_LONG = 1500  # 请求中的图片、长前缀等长文本只保留首尾
_SNIPPET = 90


def load(store: Store, tid: str, row: dict) -> dict | None:
    """详情缺失、过大或损坏时返回 None，只影响当前用例。"""
    if row.get("requests") is None:
        return None
    try:
        return store.detail(tid, row["model"], row["seq"])
    except (OSError, ValueError, EOFError, zlib.error):
        return None


def clip(value, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…（已截断）"


def page(text: str, offset: int, size: int) -> str:
    """分段返回，并写明如何读取余下内容。"""
    offset = max(0, offset)
    if offset >= len(text):
        return f"offset 超出范围，全文共 {len(text)} 字符。"
    part = text[offset : offset + size]
    end = offset + len(part)
    if offset == 0 and end == len(text):
        return part
    more = f"，继续阅读请把 offset 设为 {end}" if end < len(text) else "，已到结尾"
    return f"{part}\n[以上为第 {offset}~{end} 字符，共 {len(text)} 字符{more}]"


def _shorten(value):
    if isinstance(value, str):
        if len(value) <= _LONG:
            return value
        return f"{value[:800]}…（省略 {len(value) - 1000} 字符）…{value[-200:]}"
    if isinstance(value, dict):
        return {k: _shorten(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorten(v) for v in value]
    return value


def answer(attempt: dict) -> str:
    """响应的摘要：正文、工具调用和停止原因。"""
    body = attempt.get("body")
    if not isinstance(body, dict):
        return attempt.get("raw_text") or ""
    if body.get("type") != "message" or not isinstance(body.get("content"), list):
        return json.dumps(body, ensure_ascii=False)
    parts = []
    for block in body["content"]:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
        elif block.get("type") == "thinking":
            parts.append("[思考]")
        else:
            parts.append(f"[{block.get('type')} {json.dumps(block.get('input'), ensure_ascii=False)}]")
    return " ".join(parts) + f" ({body.get('stop_reason')})"


def judged(detail: dict) -> int | None:
    """默认展示的请求下标：先取得出结论的请求，其次是首个失败的请求，最后取最后一次。"""
    attempts = detail.get("attempts") or []
    for i, a in enumerate(attempts):
        if detail.get("attempt") and [a.get("round"), a.get("retry")] == detail["attempt"]:
            return i
    for i, a in enumerate(attempts):
        if a.get("error") or a.get("stream_error") or a.get("status") != 200:
            return i
    return len(attempts) - 1 if attempts else None


def overview(row: dict, detail: dict) -> str:
    """判定、指标和全部请求的一览。请求序号从 1 开始。"""
    attempts = detail.get("attempts") or []
    lines = [
        f"标题：{row['title']}；级别：{row.get('severity') or '—'}；状态：{detail.get('status') or row.get('status')}；"
        f"细分判定：{detail.get('verdict') or '—'}",
        f"预期：{detail.get('expected') or row.get('expected') or '—'}",
        "判定说明：",
        *[f"- [{i.get('level')}] {clip(i.get('message') or '', 1000)}" for i in detail.get("issues") or []],
    ]
    if detail.get("truncated"):
        lines.append("注意：该用例的部分记录因体积过大未保留。")
    for key, label in (("metrics", "指标"), ("detail_rows", "明细")):
        if detail.get(key):
            lines.append(f"{label}：" + clip(detail[key], 4000))
    default = judged(detail)
    lines.append(f"共 {len(attempts)} 次请求：")
    for i, a in enumerate(attempts):
        problem = a.get("error") or a.get("stream_error")
        lines.append(
            f"{i + 1}. {a.get('label') or '—'} | HTTP {a.get('status')} | {a.get('latency_ms')} ms"
            + (f" | 重试 {a['retry']}" if a.get("retry") else "")
            + (f" | 错误：{clip(problem, 200)}" if problem else "")
            + (f" | {clip(a['note'], 160)}" if a.get("note") else "")
            + f" | 响应：{clip(answer(a), 160)}"
            + (" ← 默认展示" if i == default else "")
        )
    return "\n".join(lines)


def exchange(attempt: dict, number: int) -> str:
    """一次请求的完整往返。流式响应同时给出还原后的消息和 SSE 原文。"""
    request = attempt.get("request") or {}
    lines = [f"## 第 {number} 次请求（{attempt.get('label') or '—'}）"]
    if attempt.get("summary_only"):
        lines.append("该次请求超出保存预算，只保留了摘要。")
    lines += [
        f"{request.get('method', '')} {request.get('path', '')}",
        "请求头：" + json.dumps(request.get("headers") or {}, ensure_ascii=False),
        "请求体：" + json.dumps(_shorten(request.get("body")), ensure_ascii=False),
        f"HTTP 状态：{attempt.get('status')}；总耗时：{attempt.get('latency_ms')} ms；"
        f"首字：{attempt.get('first_text_ms')} ms",
        "响应头：" + json.dumps(attempt.get("headers") or {}, ensure_ascii=False),
    ]
    for key, label in (("error", "请求错误"), ("stream_error", "流错误")):
        if attempt.get(key):
            lines.append(f"{label}：{attempt[key]}")
    if attempt.get("stream") and attempt.get("body") is not None:
        lines.append("还原后的消息：" + json.dumps(attempt["body"], ensure_ascii=False))
    lines.append("响应原文：" + (attempt.get("raw_text") or "（无）"))
    return "\n".join(lines)


def excerpt(row: dict, detail: dict | None, limit: int) -> str:
    """写入提示词的短节选。"""
    if not detail:
        return "没有可读取的详情。"
    attempts, default = detail.get("attempts") or [], judged(detail)
    parts = [
        f"标题：{row['title']}；状态：{row['status']}；预期：{row.get('expected') or '—'}",
        "判定：" + clip([i.get("message") for i in detail.get("issues") or []], limit // 4),
    ]
    if detail.get("metrics"):
        parts.append("指标：" + clip(detail["metrics"], limit // 4))
    if default is not None:
        a = attempts[default]
        parts.append(f"共 {len(attempts)} 次请求，以下为第 {default + 1} 次，HTTP {a.get('status')}")
        parts.append("响应原文：" + clip(a.get("raw_text") or a.get("error") or "（无）", limit // 3))
    return clip("\n".join(parts), limit)


def search(store: Store, tid: str, index: dict[str, dict], query: str, most: int = 40) -> str:
    """在全部请求与响应中查找文字，不区分大小写。每条用例最多列出 3 处。"""
    needle, lines, hits, cases = query.casefold(), [], 0, 0
    for ref, row in index.items():
        detail = load(store, tid, row)
        found = []
        for number, a in enumerate((detail or {}).get("attempts") or [], 1):
            request = a.get("request") or {}
            for label, value in (
                ("请求头", request.get("headers")),
                ("请求体", request.get("body")),
                ("响应头", a.get("headers")),
                ("响应", a.get("raw_text")),
                ("错误", a.get("error") or a.get("stream_error")),
            ):
                text = (
                    value
                    if isinstance(value, str)
                    else json.dumps(value, ensure_ascii=False)
                    if value
                    else ""
                )
                at = text.casefold().find(needle)
                if at >= 0:
                    start = max(0, at - _SNIPPET)
                    snippet = text[start : at + len(needle) + _SNIPPET].replace("\n", " ")
                    found.append(f"- {ref} 第 {number} 次请求 {label}：…{snippet}…")
        if found:
            cases += 1
            hits += len(found)
            lines += found[:3] + ([f"  （{ref} 另有 {len(found) - 3} 处）"] if len(found) > 3 else [])
    if not hits:
        return "没有找到匹配的内容。"
    shown = lines[:most]
    tail = [f"（其余 {len(lines) - most} 行未列出，请换用更具体的关键词）"] if len(lines) > most else []
    return "\n".join([f"{cases} 条用例中共有 {hits} 处匹配：", *shown, *tail])
