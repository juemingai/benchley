"""只约束保留的诊断数据。请求和判分使用完整的本轮响应。"""

import json

MAX_ATTEMPT_BYTES = 1024 * 1024
MAX_CASE_BYTES = 16 * 1024 * 1024
MAX_ERROR_CHARS = 1024


def json_size(value):
    # 与 Store 写入时的分隔符、字符编码一致。
    return len(json.dumps(value, ensure_ascii=False).encode())


def exceeds_budget(value):
    """按字段累计，避免整份序列化超长诊断或包含多次尝试的记录。"""
    remaining = MAX_CASE_BYTES
    for part in json.JSONEncoder(ensure_ascii=False).iterencode(value):
        if len(part) > remaining:
            return True
        remaining -= len(part.encode())
        if remaining < 0:
            return True
    return False


def _limit_errors(saved):
    for key in ("error", "stream_error"):
        if saved.get(key) and len(saved[key]) > MAX_ERROR_CHARS:
            saved[key] = saved[key][: MAX_ERROR_CHARS - 1] + "…"
            saved["truncated"] = True


def summary(attempt):
    keys = (
        "round",
        "retry",
        "status",
        "stream",
        "generation",
        "ttfb_ms",
        "first_token_ms",
        "first_text_ms",
        "latency_ms",
        "error",
        "stream_error",
        "raw_bytes",
    )
    saved = {k: attempt[k] for k in keys if k in attempt}
    _limit_errors(saved)
    return saved | {"summary_only": True, "truncated": True}


def preview(response, clean=None):
    """原文按 UTF-8 字节截断，事件只留完整前缀，避免解析结果再夹带一份超长原文。"""
    saved = response.copy()
    _limit_errors(saved)
    raw = response.get("raw_text", "")
    if len(raw) > MAX_ATTEMPT_BYTES or len(raw.encode()) > MAX_ATTEMPT_BYTES:
        if "raw_bytes" not in saved:
            saved["raw_bytes"] = len(raw.encode())
        # 上游回显的凭据可能正好跨越截断边界，先脱敏再截取。
        if clean:
            raw = clean(raw)
        saved["raw_text"] = raw[:MAX_ATTEMPT_BYTES].encode()[:MAX_ATTEMPT_BYTES].decode("utf-8", "ignore")
        saved["truncated"] = True
        saved["body"] = None
    elif json_size(response.get("body")) > MAX_ATTEMPT_BYTES:
        saved["body"] = None
        saved["truncated"] = True

    remaining = MAX_ATTEMPT_BYTES - 2  # 数组方括号
    for i, event in enumerate(response.get("events", [])):
        remaining -= json_size(event) + (2 if i else 0)
        if remaining < 0:
            saved["events"] = response["events"][:i]
            saved["truncated"] = True
            break
    return saved


def fit_detail(record):
    """计入脱敏替换、JSON 转义、轮次说明和统计字段，优先保留判定和每次尝试的摘要。"""
    if "attempts" not in record and not exceeds_budget(record):
        return record
    attempts = [preview(a) for a in record.get("attempts", [])]
    detail = {**record, "attempts": attempts}
    if not exceeds_budget(detail):
        return detail

    saved = [summary(a) for a in attempts]
    detail.update(attempts=saved, truncated=True)
    if exceeds_budget(detail):
        detail.update(metrics={}, detail_rows=[], issues=[])
    remaining = MAX_CASE_BYTES - json_size(detail)
    if remaining < 0:
        raise ValueError("用例摘要超过保存上限")
    for i, attempt in enumerate(attempts):
        remaining -= json_size(attempt) - json_size(saved[i])
        if remaining < 0:
            break
        saved[i] = attempt
    return detail
