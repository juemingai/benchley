"""Benchley 单模型执行器。并发、依赖与独占顺序沿用 testing-anthropic-messages-compat。"""

from __future__ import annotations

import copy
import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .. import protocols, retention, transport
from ..store import scrubber
from .cases import (
    CASES,
    DEFAULT_MAX_TOKENS,
    NEGATIVE,
    PROBE,
    Case,
    Dependency,
    SkipCase,
    detect_family,
    dimension,
)
from .checks import FAIL, PASS, SKIP, WARN, RunResult, judge, resolve_kind


def _suite():
    # 超大上下文不属于默认套件，不能因为选择了“全部”就自动产生百万 token 花费。
    return [c for c in CASES if "huge" not in c.tags]


def catalog(protocol: str) -> list[dict]:
    return [
        {
            "key": c.key,
            "id": c.cid,
            "title": (
                "流式工具调用参数拼装" if c.key == "stream_tool" and protocol != "anthropic" else c.title
            ),
            "group": c.group,
            "dimension": dimension(c.group, c.key),
            "param": c.param,
            "applicable": protocols.applicable(protocol, c.key),
            "severity": c.severity,
            "reference": c.reference,
        }
        for c in _suite()
    ]


class _Context:
    """每条用例独享请求记录。同一模型内共享连接池和已完成的依赖结果。"""

    cache_rounds = 20
    perf_rounds = 5
    channel_rounds = 12
    cache_ttl_wait = 360
    concurrency_levels = (10, 20)

    def __init__(self, config, model, result, results, client, cancelled):
        self.config = config
        self.protocol = config["protocol"]
        self.model = model
        self.family = detect_family(model)
        self.result = result
        self.results = results
        self.client = client
        self.cancelled = cancelled
        self.attempts = {}
        self.dependency = Dependency()
        self.clean = scrubber(config)
        self.remaining = retention.MAX_CASE_BYTES
        self.usage = _usage([])
        self._round = 0
        self._lock = threading.Lock()

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while (remaining := end - time.monotonic()) > 0:
            if self.cancelled():
                raise SkipCase("任务已停止")
            time.sleep(min(remaining, 0.25))

    def send(self, body, method="POST", path="/v1/messages", headers=None, retry=True, raw_body=None):
        """统一单轮、多轮与并发的传输路径，逐次保留最终请求和实际收到的数据。"""
        case = self.result.case
        if isinstance(body, dict) and method == "POST":
            body = dict(body)
            if not case.no_model:
                body.setdefault("model", self.model)
            if path == "/v1/messages":
                # stream_wrong_type 故意指定非法值，invalid_json_body 走 raw_body。
                body.setdefault("stream", True)
        with self._lock:
            self._round += 1
            number = self._round
        for index in range(4):
            if self.cancelled():
                raise SkipCase("任务已停止")
            res = transport.do_request(
                self.config,
                method,
                path,
                body=body,
                headers=headers,
                raw_body=raw_body,
                key=case.key,
                negative=self.result.kind == NEGATIVE,
                client=self.client,
                cancelled=self.cancelled,
                for_scoring=True,
            )
            res.update(round=number, retry=index)
            # 本轮完整数据仅供判分。重试、并发和多轮请求共用同一个保存预算。
            saved = retention.preview(res, self.clean) if self.remaining else None
            size = retention.json_size(saved) if saved else 0
            with self._lock:
                _usage([res], self.usage)
                if saved is None or size > self.remaining:
                    saved = retention.summary(res)
                    self.remaining = 0
                else:
                    self.remaining -= size
                self.attempts[number, index] = saved
            if not retry or res["status"] not in (429, 529) or index == 3:
                return res
            del res, saved
            self.wait(2 ** (index + 1) + random.random())

    def record_round(self, response, label, note=""):
        """多轮用例只需上一轮用于追问或首轮失败判定，历史轮次与重试共用脱敏前的预览。"""
        with self._lock:
            saved = self.attempts[response["round"], response["retry"]]
            if not saved.get("summary_only"):
                saved.update(label=label, note=_preview(note))
            self.dependency.observe(response)
            r = self.result
            r.round_count += 1
            r.status_code = response["status"]
            r.body = response["body"]
            if r.round_count == 1 and r.status_code != 200:
                r.transport_error = response["error"]
                r.raw_text = response["raw_text"][:160]
                r.retries = response["retry"]


def _single(ctx, r):
    c = r.case
    body = c.body(ctx) if callable(c.body) else copy.deepcopy(c.body)
    path = c.path(ctx) if callable(c.path) else c.path
    if body is not None and c.method == "POST" and not c.no_defaults:
        body.setdefault("max_tokens", DEFAULT_MAX_TOKENS)
    res = ctx.send(body, c.method, path, headers=c.headers, raw_body=c.raw_body)
    ctx.dependency.observe(res)
    r.request = res["request"]
    r.status_code = res["status"]
    r.retries = res["retry"]
    r.headers = res["headers"]
    r.ttfb_ms = res["ttfb_ms"]
    r.ttft_ms = res["first_text_ms"]
    r.transport_error = res["error"]
    r.stream_error = res["stream_error"]
    r.raw_text = res["raw_text"]
    r.events = res["events"]
    r.body = res["body"]
    judge(ctx, r)


def _custom(ctx, r):
    r.case.custom(ctx, r)
    if r.round_count == 1 and r.status_code != 200 and not r.issues:
        judge(ctx, r)
        return
    levels = {lvl for lvl, _ in r.issues}
    r.verdict = FAIL if "fail" in levels else WARN if "warn" in levels else PASS


def _usage(attempts, counts=None):
    # 零是上游明确报告的数值。未提供用量的请求不能据此显示为免费。
    counts = counts or dict.fromkeys(
        ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )
    for a in attempts:
        body = a["body"]
        usage = body.get("usage") if isinstance(body, dict) else None
        if isinstance(usage, dict):
            for key in counts:
                n = usage.get(key)
                if type(n) is int and n >= 0:
                    counts[key] = (counts[key] or 0) + n
    return counts


def _preview(text: str) -> str:
    return text if len(text) <= 300 else text[:299] + "…"


def _record(r, attempts, usage):
    # 对外状态沿用技能的四类结论，另外区分协议不适用。保留原细分判定。
    unrecognized = bool(r.case.rule and r.kind == PROBE)
    if r.verdict == "NA":
        status = "na"
    elif r.verdict == SKIP or r.case.reference or unrecognized:
        status = "skipped"
    elif r.verdict in (PASS, WARN):
        status = "passed"
    elif r.transport_error or any("校验异常" in msg for _, msg in r.issues):
        status = "error"
    else:
        status = "failed"
    note = next(
        (msg for level in ("fail", "warn", "info") for lvl, msg in r.issues if lvl == level), r.expect
    )
    if unrecognized and status == "skipped":
        note = "未识别型号，仅记录探测结果，不计入通过率。" + note
    elif r.case.reference and status == "skipped":
        note = "仅供参考，不计入通过率。" + note
    record = {
        "status": status,
        "note": _preview(note),
        "duration_ms": r.latency_ms,
        **usage,
        "attempts": attempts,
        "metrics": r.metrics,
        "detail_rows": r.detail_rows,
        "issues": [{"level": level, "message": reason} for level, reason in r.issues],
        "expected": _preview(r.expect),
        "verdict": r.verdict,
        "kind": r.kind,
        "severity": r.case.severity,
        "reference": r.case.reference,
    }
    # 某些诊断会引用上游字段。不要让超长字段绕过尝试记录的预算，或在脱敏时被整份复制。
    for key in ("metrics", "detail_rows", "issues"):
        if retention.exceeds_budget(record[key]):
            record[key] = {} if key == "metrics" else []
            record["truncated"] = True
    return record


def _execute(ctx):
    r = ctx.result
    r.kind, r.expect = resolve_kind(ctx, r.case)
    if ctx.protocol != "anthropic" and r.case.key == "stream_tool":
        r.expect = "工具参数增量拼接完整且 city=广州"
    start = time.monotonic()
    try:
        if not protocols.applicable(ctx.protocol, r.case.key):
            r.verdict = "NA"
            r.issues.append(("info", "当前上游格式没有等价的测试方式，不计入通过率。"))
        elif r.case.custom:
            _custom(ctx, r)
        else:
            _single(ctx, r)
    except SkipCase as exc:
        r.verdict = SKIP
        r.issues.append(("info", str(exc)))
    except Exception as exc:
        # 个别用例输入或第三方响应异常不能使整个模型的其他用例丢失。
        r.verdict = FAIL
        r.transport_error = f"用例执行异常 {type(exc).__name__}：{exc}"
        r.issues.append(("fail", r.transport_error))
    r.latency_ms = round((time.monotonic() - start) * 1000)
    attempts = [ctx.attempts[k] for k in sorted(ctx.attempts)]
    if r.case.custom:
        # 多轮专项会自行统计业务指标，任何一轮断流都不能据此误判为成功。
        for a in attempts:
            # token_audit 的计数接口不可用时只标记跳过，不误报模型生成失败。
            if not a["stream"]:
                continue
            problem = a["stream_error"] or a["error"]
            if problem:
                r.verdict = FAIL
                r.stream_error = a["stream_error"] or r.stream_error
                r.transport_error = a["error"] or r.transport_error
                r.issues.append(("fail", f"第 {a['round']} 次请求未完成，{problem}"))
    ctx.dependency.complete(r)
    return _record(r, attempts, ctx.usage)


def evaluate(
    config: dict,
    model: str,
    on_start: Callable[[str], None],
    on_finish: Callable[[str, dict], None],
    cancelled: Callable[[], bool],
) -> None:
    """同步评测一个模型。回调串行执行，调用方负责脱敏并逐条持久化。"""
    suite = _suite()
    results: dict[str, Dependency] = {}
    lock = threading.Lock()
    with transport.make_client() as client:

        def run(case: Case):
            if cancelled():
                return
            with lock:
                if cancelled():
                    return
                on_start(case.key)
            result = RunResult(case=case)
            ctx = _Context(config, model, result, results, client, cancelled)
            record = _execute(ctx)
            dependency = ctx.dependency
            del ctx, result  # 释放判分用的完整响应，再等待串行落盘。
            with lock:
                try:
                    on_finish(case.key, record)
                except Exception:
                    # 不重用原响应或异常文本，避免再次触发脱敏错误或泄漏凭据。
                    failure = {
                        "status": "error",
                        "note": "用例详情脱敏或保存失败，未保留请求内容。",
                        "storage_error": True,
                        "requests": len(record["attempts"]),
                        "attempts": [],
                    }
                    try:
                        on_finish(case.key, failure)
                    except Exception:
                        logging.error("无法保存用例 %s 的错误摘要", case.key)
                results[case.key] = dependency

        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="benchley-case") as pool:
            list(pool.map(run, (c for c in suite if not c.after and not c.exclusive)))
        for c in suite:
            if c.after and not c.exclusive:
                run(c)
        for c in suite:
            if c.exclusive:
                run(c)
