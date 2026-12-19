"""改编自 testing-anthropic-messages-compat 的请求、模型规则与判定逻辑。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .cases import NEGATIVE, POSITIVE, PROBE, Case, SkipCase, _strip_provider_prefix, model_rule

# 官方错误响应中 HTTP 状态码与 error.type 的对应关系
ERROR_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    429: "rate_limit_error",
}
STOP_REASONS = {
    "end_turn",
    "max_tokens",
    "stop_sequence",
    "tool_use",
    "pause_turn",
    "compaction",
    "refusal",
    "model_context_window_exceeded",
}

PASS, WARN, FAIL, UNSUPPORTED, SKIP = "PASS", "WARN", "FAIL", "UNSUPPORTED", "SKIP"


@dataclass
class RunResult:
    case: Case
    kind: str = ""  # 实际生效的用例类型（按模型规则解析后）
    expect: str = ""
    request: dict = field(default_factory=dict)
    stream_error: str | None = None
    status_code: int | None = None
    latency_ms: int | None = None
    ttfb_ms: int | None = None  # 流式首包：收到第一行 SSE 的时间
    ttft_ms: int | None = None  # 流式首字：收到第一个 text_delta 的时间
    raw_text: str = ""
    body: dict | None = None
    events: list = field(default_factory=list)
    headers: dict = field(default_factory=dict)
    transport_error: str | None = None
    retries: int = 0
    rounds: list = field(default_factory=list)  # 多轮用例的逐轮记录
    metrics: dict = field(default_factory=dict)
    detail_rows: list = field(default_factory=list)  # 专项明细表（如并发阶梯各档结果），报告中渲染为表格
    verdict: str = ""
    issues: list = field(default_factory=list)


def resolve_kind(ctx, case: Case) -> tuple[str, str]:
    """按当前型号给出单一预期。原始 expect 中的状态码仍由 expect_status 读取。"""
    text = case.expect
    if case.rule:
        supported = model_rule(ctx.family, case.rule)
        if supported is False:
            return NEGATIVE, f"按 {ctx.family} 规则，「{case.title}」应在流开始前返回 HTTP 4xx"
        if supported is None:
            return (
                PROBE,
                f"暂无适用的型号规则，探测是否接受「{case.title}」。若接受，{text.removeprefix('200，')}",
            )
        return (
            POSITIVE,
            f"按 {ctx.family} 规则，「{case.title}」应返回 HTTP 200，{text.removeprefix('200，')}",
        )
    if case.kind == NEGATIVE:
        code = expect_status(case) or "4xx"
        text = f"在流开始前拒绝「{case.title}」，返回 HTTP {code}"
        if case.lenient:
            text += "（若接受，记录为偏差）"
    elif text.startswith("200"):
        text = "HTTP " + text
    return case.kind, text


def error_shape_issue(r: RunResult):
    b = r.body if isinstance(r.body, dict) else {}
    err = b.get("error")
    if not (
        b.get("type") == "error"
        and isinstance(err, dict)
        and isinstance(err.get("message"), str)
        and isinstance(err.get("type"), str)
    ):
        return ("warn", '错误响应体不符合 Anthropic 格式 {"type": "error", "error": {"type", "message"}}')
    want = ERROR_TYPES.get(r.status_code)
    if want and err["type"] != want:
        return ("warn", f"HTTP {r.status_code} 的 error.type={err['type']!r}，预期为 {want!r}")
    return None


def expect_status(c: Case) -> int | None:
    """负向用例的官方状态码：显式 expect_status 优先，其次取 expect 开头的 3 位状态码（如 "400…"）。"""
    if c.expect_status:
        return c.expect_status
    m = re.match(r"(\d{3})", c.expect or "")
    return int(m.group(1)) if m else None


def error_message(r: RunResult) -> str:
    if isinstance(r.body, dict) and isinstance(r.body.get("error"), dict):
        return str(r.body["error"].get("message", ""))[:160]
    return (r.raw_text or "")[:160].replace("\n", " ")


def _has_cache_control(obj) -> bool:
    return "cache_control" in json.dumps(obj or {}, ensure_ascii=False)


def common_checks(ctx, r: RunResult) -> list:
    b = r.body
    if not isinstance(b, dict):
        return [("fail", "200 响应不是合法 JSON 对象")]
    issues = []
    if b.get("type") != "message":
        issues.append(("warn", f"type={b.get('type')!r}，应为 'message'"))
    if ctx.protocol == "anthropic" and not str(b.get("id", "")).startswith("msg_"):
        issues.append(("warn", f"id={b.get('id')!r}，官方格式以 msg_ 开头"))
    if b.get("role") != "assistant":
        issues.append(("warn", f"role={b.get('role')!r}，应为 'assistant'"))
    if not isinstance(b.get("content"), list):
        issues.append(("fail", "缺少 content 数组"))
    sr = b.get("stop_reason")
    if sr is None:
        issues.append(("warn", "组装完成的响应没有 stop_reason"))
    elif sr not in STOP_REASONS:
        issues.append(("warn", f"stop_reason={sr!r} 不在官方取值范围内"))
    elif sr == "refusal":
        cat = (b.get("stop_details") or {}).get("category")
        issues.append(
            ("warn", f"模型拒答（stop_reason=refusal，category={cat!r}），需人工确认提示词是否触发安全分类器")
        )
    usage = b.get("usage")
    if not isinstance(usage, dict) or not all(k in usage for k in ("input_tokens", "output_tokens")):
        issues.append(("warn", "usage 缺失或缺少 input_tokens/output_tokens"))
    else:
        if ctx.protocol == "anthropic" and not all(
            k in usage for k in ("cache_creation_input_tokens", "cache_read_input_tokens")
        ):
            issues.append(("warn", "usage 缺少 cache_creation_input_tokens/cache_read_input_tokens"))
        foreign = [k for k in ("prompt_tokens", "completion_tokens", "total_tokens") if k in usage]
        if foreign and ctx.protocol == "anthropic":
            issues.append(
                ("info", f"usage 混入了 OpenAI 风格字段 {foreign}（不影响官方 SDK，但说明平台做过协议转换）")
            )
        cached = (usage.get("cache_creation_input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
        sent = r.request.get("body") if isinstance(r.request.get("body"), dict) else None
        if ctx.protocol == "anthropic" and sent is not None and cached and not _has_cache_control(sent):
            issues.append(
                (
                    "info",
                    f"平台疑似注入：请求未设置 cache_control，但 usage 出现缓存读写 {cached} tokens"
                    "（平台可能注入并缓存了隐藏系统提示词）",
                )
            )
    model = str(b.get("model", ""))
    want, got = _strip_provider_prefix(ctx.model), _strip_provider_prefix(model)  # Bedrock 回显的型号不带前缀
    if not r.case.no_model and ctx.model and model and got != want:
        level = "info" if want in got else "warn"
        issues.append((level, f"响应 model={model!r} 与请求 {ctx.model!r} 不一致"))
    return issues


def stream_checks(r: RunResult) -> list:
    """协议层已校验事件配对、完整性和结束标志。补充原生流的字段偏差。"""
    issues = []
    last = next((e for e in reversed(r.events) if e.get("type") == "message_delta"), {})
    if not (last.get("delta") or {}).get("stop_reason"):
        issues.append(("warn", "message_delta 中没有 stop_reason"))
    if (last.get("usage") or {}).get("output_tokens") is None:
        issues.append(("warn", "message_delta.usage 缺少 output_tokens"))
    timing = [
        f"{name} {value} ms"
        for name, value in (("首包", r.ttfb_ms), ("首字", r.ttft_ms))
        if value is not None
    ]
    issues.append(("info", "，".join([f"共 {len(r.events)} 个事件", *timing])))
    return issues


def judge(ctx, r: RunResult):
    c, code, kind = r.case, r.status_code, r.kind
    if code is None or r.transport_error:
        r.verdict = FAIL
        r.issues.append(("fail", f"请求未完成：{r.transport_error}"))
        return
    if code in (429, 529):
        r.verdict = FAIL
        r.issues.append(("fail", f"重试 {r.retries} 次后仍被限流或过载（{code}）"))
        return
    if code and code >= 500:
        r.verdict = FAIL
        r.issues.append(("fail", f"服务端错误 {code}：{error_message(r)}（不支持的参数应返回 4xx）"))
        return

    if kind == NEGATIVE:
        if 400 <= code < 500:
            r.issues.append(("info", f"已拒绝 {code}：{error_message(r)}"))
            shape = error_shape_issue(r) if ctx.protocol == "anthropic" else None
            if shape:
                r.issues.append(shape)
            want = expect_status(c)
            if want and code != want:
                r.issues.append(("warn", f"状态码 {code}，官方为 {want}"))
        elif r.stream_error:
            r.issues.append(("fail", f"预期流开始前返回 HTTP 4xx，实际 HTTP {code}，{r.stream_error}"))
        elif c.rule:
            r.issues.append(
                (
                    "fail",
                    f"官方对该模型会返回 400，平台却返回 HTTP {code}：参数可能被静默忽略，"
                    "或请求被路由到了其他型号",
                )
            )
        else:
            level = "warn" if c.lenient else "fail"
            r.issues.append((level, f"非法请求被接受（HTTP {code}），平台未做参数校验"))
    else:
        if 400 <= code < 500 and c.accept_4xx:
            r.issues.append(("info", f"明确拒绝 {code}：{error_message(r)}（符合边界预期）"))
            shape = error_shape_issue(r) if ctx.protocol == "anthropic" else None
            if shape:
                r.issues.append(shape)
        elif 400 <= code < 500:
            r.verdict = UNSUPPORTED
            r.issues.append(("info", f"HTTP {code}：{error_message(r)}"))
            shape = error_shape_issue(r) if ctx.protocol == "anthropic" else None
            if shape:
                r.issues.append(shape)
            return
        elif code != 200:
            r.issues.append(("fail", f"非预期状态码 {code}"))
        else:  # 用例自身的校验放在最前，报告“说明”列优先展示它
            if c.check and isinstance(r.body, dict):
                try:
                    r.issues += c.check(r, ctx)
                except SkipCase as e:
                    r.issues.append(("warn", str(e)))
                except Exception as e:
                    r.issues.append(("fail", f"校验异常 {type(e).__name__}: {e}"))
            if r.stream_error:
                r.issues.append(("fail", r.stream_error))
            elif c.response_obj and ctx.protocol == "anthropic":
                r.issues += stream_checks(r)
            if not isinstance(r.body, dict):
                r.issues.append(("fail", "无法解析响应对象"))
            if c.response_obj and r.body is not None:
                r.issues += common_checks(ctx, r)
    levels = {lvl for lvl, _ in r.issues}
    r.verdict = FAIL if "fail" in levels else WARN if "warn" in levels else PASS
