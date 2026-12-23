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
from .cases import CASES as BASE_CASES
from .cases import (
    DEFAULT_MAX_TOKENS,
    NEGATIVE,
    PROBE,
    Case,
    Dependency,
    SkipCase,
    detect_family,
)
from .checks import FAIL, PASS, SKIP, WARN, RunResult, judge, resolve_kind
from .core_cases import CORE_CASES
from .sections import REPEAT_KEYS, dimension, repeat_need

CASES = [*BASE_CASES, *CORE_CASES]
# 多次采样的用例自行统计失败样本，个别请求未完成时不直接判为不通过。
_TOLERANT = frozenset(c.key for c in CORE_CASES if c.key not in {"stream_schema", "message_schema"})


def _suite(sections=None):
    # 超大上下文不属于默认套件，不能因为选择了“全部”就自动产生百万 token 花费。
    return [
        c
        for c in CASES
        if "huge" not in c.tags and (sections is None or dimension(c.group, c.key) in sections)
    ]


def _phases(suite):
    """返回并发、依赖和独占三个阶段的用例。1h 缓存验证需等待约 6 分钟，等待时间尽量与其他用例重叠。"""
    first = [c for c in suite if not c.after and not c.exclusive]
    first.sort(key=lambda c: c.key != "cache_ttl_seed")  # 最先写入缓存，尽早开始计时
    dependent = [c for c in suite if c.after and not c.exclusive]
    # 会发请求的独占用例先跑，再读取 1h 缓存，最后执行汇总全部响应的用例。
    rank = {"cache_1h_ttl": 1, "sig_source": 2, "subscription_check": 2, "stream_schema": 2, "message_schema": 2}
    exclusive = sorted((c for c in suite if c.exclusive), key=lambda c: rank.get(c.key, 0))
    return first, dependent, exclusive


def catalog(protocol: str, sections=None) -> list[dict]:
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
        for c in _suite(sections)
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
        self.stream = config.get("stream", False)
        self.repeat = config.get("repeat", 1)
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
                # 流式专项、延迟测试和 stream_wrong_type 自行指定，其余用例跟随任务设置。
                body.setdefault("stream", self.stream)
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
            self.dependency.observe(response, self.result.kind != NEGATIVE)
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
    ctx.dependency.observe(res, r.kind != NEGATIVE)
    r.request = res["request"]
    r.attempt = [res["round"], res["retry"]]
    r.status_code = res["status"]
    r.retries = res["retry"]
    r.headers = res["headers"]
    r.ttfb_ms = res["ttfb_ms"]
    r.ttft_ms = res["first_text_ms"]
    r.transport_error = res["error"]
    r.stream = res["stream"]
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
        "attempt": r.attempt,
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


def _run_round(ctx, r):
    """执行一轮用例并得出判定。重复执行时每轮使用独立的 RunResult。"""
    ctx.result = r
    r.kind, r.expect = resolve_kind(ctx, r.case)
    if ctx.protocol != "anthropic" and r.case.key == "stream_tool":
        r.expect = "工具参数增量拼接完整且 city=广州"
    before = set(ctx.attempts)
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
    attempts = [ctx.attempts[k] for k in sorted(ctx.attempts.keys() - before)]
    if r.case.custom and r.case.key not in _TOLERANT:
        # 多轮专项会自行统计业务指标，任何一轮断流都不能据此误判为成功。
        for a in attempts:
            # 模型列表等辅助接口不可用时，不误报模型生成失败。
            if not a["generation"]:
                continue
            problem = a["stream_error"] or a["error"]
            if problem:
                r.verdict = FAIL
                r.stream_error = a["stream_error"] or r.stream_error
                r.transport_error = a["error"] or r.transport_error
                r.issues.append(("fail", f"第 {a['round']} 次请求未完成，{problem}"))
    return attempts


def _headline(r) -> str:
    return next((m for level in ("fail", "warn", "info") for lvl, m in r.issues if lvl == level), "—")


def _run_repeated(ctx, case):
    """连跑多轮，至少 90% 的轮次通过才判通过。返回代表轮，其余未完全通过的轮次写入判定说明。"""
    rounds = []
    for number in range(1, ctx.repeat + 1):
        r = RunResult(case=case)
        for a in _run_round(ctx, r):
            a["label"] = f"第 {number} 轮" + (f" · {a['label']}" if a.get("label") else "")
        if number == 1 and r.verdict in (SKIP, "NA"):
            return r  # 依赖接口不可用或协议不适用时，重复执行没有意义。
        rounds.append(r)
        r.raw_text, r.events = r.raw_text[:160], []  # 已完成判分，释放本轮原文。
    counted = [r for r in rounds if r.verdict != SKIP]
    good = [r for r in counted if r.verdict in (PASS, WARN)]
    need = repeat_need(len(counted))
    passed = len(good) >= need
    pool = good if passed else [r for r in counted if r not in good]
    wanted = PASS if passed else FAIL
    base = next((r for r in pool if r.verdict == wanted), pool[0])
    marks = "".join({PASS: "✓", WARN: "⚠", SKIP: "－"}.get(r.verdict, "✕") for r in rounds)
    summary = f"{len(good)}/{len(counted)} 轮通过（需 ≥ {need}）"
    notes = {}
    for number, r in enumerate(rounds, 1):
        if r is not base and r.verdict != PASS:
            level = "warn" if passed or r.verdict == WARN else "fail"
            notes.setdefault((level, _headline(r)), []).append(str(number))
    base.metrics = {"重复轮次": summary, "逐轮结论": marks, **base.metrics}
    base.issues += [(level, f"第 {'、'.join(ids)} 轮：{text}") for (level, text), ids in notes.items()]
    if passed:
        base.verdict = WARN if any(level == "warn" for level, _ in base.issues) else PASS
    else:
        base.issues.insert(0, ("fail", f"连跑 {len(rounds)} 轮，仅 {summary}。{_headline(base)}"))
    base.latency_ms = sum(r.latency_ms for r in rounds)
    return base


def _execute(ctx):
    r = ctx.result
    if ctx.repeat > 1 and r.case.key in REPEAT_KEYS:
        r = _run_repeated(ctx, r.case)
    else:
        _run_round(ctx, r)
    ctx.dependency.complete(r)
    return _record(r, [ctx.attempts[k] for k in sorted(ctx.attempts)], ctx.usage)


# 只汇总其他用例的响应、仅作统计或需要长时间等待的用例，单独重跑没有意义。
_NOT_RERUNNABLE = frozenset(
    """sig_source subscription_check stream_schema message_schema perf_latency
    cache_ttl_seed cache_1h_ttl""".split()
)


def rerunnable(protocol: str, key: str) -> bool:
    return key not in _NOT_RERUNNABLE and protocols.applicable(protocol, key)


def rerun(config: dict, model: str, key: str, cancelled: Callable[[], bool]) -> dict:
    """单独重跑一条用例，所依赖的用例先行执行。只返回目标用例的记录，调用方负责脱敏。"""
    cases, order = {c.key: c for c in _suite()}, []

    def visit(name):
        for parent in cases[name].after:
            visit(parent)
        if name not in order:
            order.append(name)

    visit(key)
    results: dict[str, Dependency] = {}
    with transport.make_client() as client:
        for name in order:
            ctx = _Context(config, model, RunResult(case=cases[name]), results, client, cancelled)
            record = _execute(ctx)
            results[name] = ctx.dependency
    return record


def evaluate(
    config: dict,
    model: str,
    on_start: Callable[[str], None],
    on_finish: Callable[[str, dict], None],
    cancelled: Callable[[], bool],
) -> None:
    """同步评测一个模型。回调串行执行，调用方负责脱敏并逐条持久化。"""
    suite = _suite(config.get("sections"))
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

        first, dependent, exclusive = _phases(suite)
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="benchley-case") as pool:
            list(pool.map(run, first))
        for c in [*dependent, *exclusive]:
            run(c)
