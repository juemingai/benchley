"""参数对齐：以所选渠道的实测基线为准，逐用例比较 HTTP 状态、参数是否生效和响应原文。

基线文件与判定规则沿用 testing-anthropic-messages-compat 的 baselines.py 和 param_align.py。
只纳入单次请求、参数明确的用例。缓存命中率、并发、渠道采样等多轮专项不参与。
"""

import json
import re
import zlib
from collections import Counter
from functools import lru_cache
from pathlib import Path

from .. import engine
from ..engine.cases import detect_family
from ..engine.sections import PARAM
from ..store import Store

RAW_LIMIT = 6000  # 响应原文的最大字符数，超出时省略中间部分
# 可选渠道。旧任务没有选择渠道，按此顺序取第一份同型号基线。
CHANNELS = {"aws-bedrock": "Amazon Bedrock", "claude-subscription": "Claude 订阅号"}

# 对齐结论: 代码 -> (名称, 颜色, 说明)
CONCLUSIONS = {
    "ignored": ("① 基线支持 · 平台 200 但未生效", "fail", "基线参数生效，平台返回 200 但效果校验不通过"),
    "error": ("② 基线支持 · 平台报错", "fail", "基线返回 200 且生效，平台返回 4xx 或 5xx"),
    "lax": ("③ 基线报错 · 平台 200", "fail", "基线返回 4xx 拒绝，平台返回 200，参数可能未校验"),
    "beyond": ("超出基线渠道能力", "info", "Bedrock 不提供该能力而平台支持，不算缺陷"),
    "strict": ("基线接受 · 平台拒绝", "warn", "错误值用例基线实际接受，平台拒绝"),
    "same": ("一致", "pass", "基线与平台的处理一致"),
    "na": ("无法对比", "skip", "缺少基线用例，或请求未完成"),
}

# Bedrock 不提供的能力。这些用例基线为 4xx 属于渠道限制，平台返回 200 不算缺陷。
# 只列正确取值的用例，错误取值返回 200 仍算未校验。更新基线后需同步核对。
BEDROCK_UNSUPPORTED = {
    "image_url": "URL 图片输入",
    "pdf_url": "URL 文档输入",
    "image_file_fake": "Files API",
    "pdf_file_fake": "Files API",
    "server_web_search": "联网搜索",
    "server_web_search_new": "联网搜索",
    "server_web_search_stream": "联网搜索",
    "server_web_search_0318": "联网搜索",
    "server_web_fetch": "网页抓取",
    "server_web_fetch_0318": "网页抓取",
    "server_code_execution": "代码执行",
    "server_advisor": "advisor 工具",
    "programmatic_tool_calling": "程序化工具调用",
    "container_skills": "Agent Skills",
    "container_fake": "代码执行容器",
    "mcp_servers": "MCP connector",
    "mcp_servers_no_toolset": "MCP connector",
    "fallbacks_default": "服务端 fallbacks",
    "fallbacks_invalid_model": "服务端 fallbacks",
    "models_list": "Models API",
    "service_tier_auto": "service_tier=auto（实测）",
    "speed_fast": "speed（实测）",
    "speed_standard": "speed（实测）",
    "inference_geo": "inference_geo（实测）",
    "diagnostics": "diagnostics（实测）",
    "tool_input_examples": "input_examples（实测）",
}


# ---------------------------------------------------------------- 基线


@lru_cache(maxsize=1)
def baselines() -> dict[tuple[str, str], dict]:
    """全部基线，键为（渠道, 型号）。文件随代码分发，只需读取一次。"""
    docs = {}
    for path in sorted((Path(__file__).parent / "baselines").glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["by_key"] = {c["key"]: c for c in doc.pop("cases")}
        docs[doc["provider"], doc["family"]] = doc
    return docs


def channels(models: list[str]) -> list[dict]:
    """供创建任务时选择的渠道，并列出其中有同型号基线的模型。"""
    docs = baselines()
    return [
        {"id": cid, "label": label, "models": [m for m in models if (cid, detect_family(m)) in docs]}
        for cid, label in CHANNELS.items()
    ]


def _describe(doc: dict) -> dict:
    source = doc["source"]
    return {
        "provider": doc["provider"],
        "label": CHANNELS[doc["provider"]],
        "model": source["model"],
        "version": source["anthropic_version"],
        "tested_at": source["tested_at"],
    }


# ---------------------------------------------------------------- 单条记录


def _alignable(row: dict, case) -> bool:
    if case is not None and case.custom:
        return False
    param = row["param"]
    return not param.startswith("(") or param in ("(request body)", "(unknown)")


def _attempt(detail: dict) -> dict:
    """得出结论的那次请求。旧记录没有保存位置，取最后一次。"""
    attempts = detail.get("attempts") or [{}]
    return next((a for a in attempts if [a.get("round"), a.get("retry")] == detail.get("attempt")), attempts[-1])


def _top(param: str) -> str:
    return re.split(r"[.\[]", param)[0] or param


def _clip(text: str) -> str:
    if len(text) <= RAW_LIMIT:
        return text
    head, tail = int(RAW_LIMIT * 0.6), int(RAW_LIMIT * 0.3)
    return f"{text[:head]}\n…（省略中间 {len(text) - head - tail} 字符，完整内容见用例详情）…\n{text[-tail:]}"


def _raw(attempt: dict) -> str:
    text = attempt.get("raw_text") or ""
    if not text:
        return attempt.get("error") or "（无响应内容）"
    if not attempt.get("stream"):
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        except (ValueError, RecursionError):
            pass  # 网关错误页等非 JSON 响应保留原样
    return _clip(text)


def _test_value(param: str, attempt: dict) -> str:
    """所测参数在请求中的取值。请求头参数取请求头，其余取请求体的顶层字段。"""
    request = attempt.get("request") or {}
    headers, body = request.get("headers") or {}, request.get("body")
    name = param.lower()
    if name.startswith("anthropic-") or name in ("x-api-key", "authorization"):
        return f"{param}: {headers[name]}" if name in headers else f"{param}（不发送）" if headers else ""
    if not isinstance(body, dict):
        return ""
    top = _top(param)
    if top not in body:
        extra = [k for k in body if k not in ("model", "max_tokens", "messages", "stream")]
        return ", ".join(f"{k}=…" for k in extra[:4])
    value = json.dumps(body[top], ensure_ascii=False)
    return f"{top}={value if len(value) <= 200 else value[:190] + '…'}"


def _kind_label(kind: str | None, rule: str | None) -> str:
    if rule:
        return {"negative": "正确值（该型号官方拒绝）", "probe": "正确值（探测）"}.get(kind, "正确值")
    return {"positive": "正确值", "negative": "错误值", "probe": "探测"}.get(kind, "—")


# ---------------------------------------------------------------- 对齐判定


def classify(base: dict | None, record: dict, provider: str | None) -> tuple[str, str]:
    """平台用例相对主基线的结论代码与说明。

    record 需包含 key、kind、rule、status、verdict、error（请求未完成的原因）和 reason（未通过的原因）。
    """
    if provider is None:
        return "na", "所选渠道没有该型号的基线"
    label = CHANNELS[provider]
    if not base:
        return "na", "主基线中没有该用例"
    code, outcome = base["http_status"], base["outcome"]
    if not base.get("model_rule") and not record["rule"] and base["kind"] != record["kind"]:
        return "na", "主基线测的是该用例的旧定义，预期相反，需更新基线"
    if outcome not in ("accepted", "rejected"):
        return "na", f"{label} 当次请求未正常完成（{f'HTTP {code}' if code else '无响应'}），不作为依据"
    status = record["status"]
    if status is None or status in (429, 529) or record["error"]:
        reason = f"被限流或过载（{status}）" if status in (429, 529) else record["error"] or "没有发出请求"
        return "na", f"平台请求未完成：{reason}"
    ok = 200 <= status < 300
    if outcome == "rejected":
        if ok:
            if base.get("accept_4xx"):
                return "same", f"边界用例：{label} 返回 {code} 明确拒绝，平台返回 {status} 正常处理，两者都合规"
            ability = BEDROCK_UNSUPPORTED.get(record["key"]) if provider == "aws-bedrock" else None
            if ability:
                return "beyond", f"Bedrock 不提供 {ability}（返回 {code}），平台返回 {status}"
            message = str((base.get("error") or {}).get("message") or "")
            if base["kind"] == "negative" and "not supported" in message.lower():
                return "na", (
                    f"{label} 因不支持该能力而拒绝（{code}：{message}），不是参数校验，"
                    f"无法据此判断平台返回 {status} 是否合理"
                )
            return "lax", f"{label} 返回 {code} 拒绝，平台返回 {status} 接受。参数可能被静默丢弃，或平台没有校验"
        if status >= 500:
            return "same", f"均未接受，但平台返回 {status}（{label} 为 {code}），应为 4xx"
        return "same", "均拒绝" if status == code else f"均拒绝，状态码不同：{label} {code}，平台 {status}"
    if base["kind"] == "negative":
        if ok:
            return "same", f"均返回 200，{label} 实际不校验"
        return "strict", f"{label} 实际接受该请求（{code}，不校验），平台返回 {status}"
    if not base.get("effective"):
        return "same", f"{label} 返回 {code} 但效果校验同样未通过，不能视为支持。平台返回 {status}，以判定说明为准"
    if not ok:
        return "error", f"{label} 返回 {code} 且生效，平台返回 {status}"
    if record["verdict"] == "FAIL":
        return "ignored", f"{label} 参数生效，平台返回 {status} 但校验未通过，可能受模型随机性影响，建议复测。{record['reason']}"
    return "same", "均返回 200 且参数生效"


def _base_state(case: dict) -> tuple[str, str]:
    """基线行自身的结果说明与颜色。"""
    outcome, negative = case["outcome"], case["kind"] == "negative"
    if outcome == "accepted":
        if negative:
            return "接受（不校验）", "warn"
        return ("支持且生效", "pass") if case.get("effective") else ("返回 200，效果校验未通过", "warn")
    if outcome == "rejected":
        if negative:
            return "正确拒绝（错误值）", "skip"
        if case.get("accept_4xx"):
            return "明确拒绝（边界用例合规）", "skip"
        return "不支持（模型或渠道限制）", "info"
    return "请求未完成", "skip"


# ---------------------------------------------------------------- 汇总


def _base_row(role: str, doc: dict, case: dict, main: dict | None = None) -> dict:
    text, tone = _base_state(case)
    return {
        "role": role,
        "provider": CHANNELS[doc["provider"]],
        "seq": case["seq"],
        "title": case["title"],
        "value": case.get("test_value") or "",
        "kind": case.get("kind_label") or _kind_label(case["kind"], case.get("model_rule")),
        "http": case["http_status"],
        "conclusion": ("基准：" if role == "base" else "参考：") + text,
        "note": "与主基线不同" if main and main["outcome"] != case["outcome"] else "",
        "tone": tone,
        "raw": case.get("raw") or "",
    }


def _platform_record(store: Store, tid: str, row: dict, case) -> tuple[dict, dict]:
    """返回用于判定的平台记录和对应的请求。详情损坏时只影响当前用例。"""
    try:
        detail = store.detail(tid, row["model"], row["seq"]) or {}
        broken = None if "issues" in detail or detail.get("attempts") else "用例详情不可用"
    except (OSError, ValueError, EOFError, zlib.error):
        detail, broken = {}, "用例详情无法读取"
    attempt = _attempt(detail)
    failures = [i["message"] for i in detail.get("issues") or [] if i["level"] == "fail"]
    skipped = row.get("note") if row.get("verdict") == "SKIP" else None
    record = {
        "key": row["key"],
        "kind": row.get("kind"),
        "rule": case.rule if case else None,
        "status": attempt.get("status"),
        "verdict": row.get("verdict"),
        "error": broken or attempt.get("error") or (None if attempt.get("status") else skipped),
        "reason": next(iter(failures), row.get("note") or ""),
    }
    return record, attempt


def _notices(task: dict, model: str, main: dict | None, versions: Counter) -> list[str]:
    config, notices = task["config"], []
    channel = config.get("channel")
    if main is None:
        where = f"「{CHANNELS[channel]}」" if channel else "现有渠道"
        notices.append(f"{where}没有与 {model} 同型号的基线，对齐结论均为「无法对比」。")
        return notices
    if not channel:
        notices.append(f"该任务创建时没有选择渠道，已自动使用「{CHANNELS[main['provider']]}」基线。")
    if main["provider"] == "claude-subscription":
        notices.append("Claude 订阅号基线经中转访问测得，不代表官方 API 的行为。")
    if config["protocol"] != "anthropic":
        notices.append("基线测的是 Messages 接口，本次上游为 OpenAI 格式，请求已转换，对比仅供参考。")
    version = next((v for v, _ in versions.most_common(1)), None)
    measured = main["source"]["anthropic_version"]
    if version and version != measured:
        notices.append(f"基线使用 anthropic-version {measured} 测得，本次为 {version}，部分差异可能来自版本不同。")
    return notices


def build(store: Store, task: dict, index: int) -> dict:
    """对齐一个模型的结果。task 为 Store.snapshot 返回的完整快照。"""
    model, chosen = task["models"][index], task["config"].get("channel")
    family, docs = detect_family(model), baselines()
    matched = {cid: docs[cid, family] for cid in CHANNELS if (cid, family) in docs}
    main = matched.get(chosen) if chosen else next(iter(matched.values()), None)
    refs = [doc for doc in matched.values() if doc is not main]
    provider = main["provider"] if main else None

    rows = [r for r in task["cases"] if r["model"] == index]
    cases = {c.key: c for c in engine.CASES}
    counts, versions, groups = Counter(), Counter(), []
    for row in rows if any(r["dimension"] == PARAM for r in rows) else []:
        case = cases.get(row["key"])
        if row.get("requests") is None or row["status"] == "na" or not _alignable(row, case):
            continue
        record, attempt = _platform_record(store, task["id"], row, case)
        version = ((attempt.get("request") or {}).get("headers") or {}).get("anthropic-version")
        if version and version != "***":
            versions[version] += 1
        base = main["by_key"].get(row["key"]) if main else None
        code, note = classify(base, record, provider)
        counts[code] += 1
        kind = _kind_label(record["kind"], record["rule"])
        lines = [_base_row("base", main, base)] if base else []
        lines += [_base_row("ref", d, d["by_key"][row["key"]], base) for d in refs if row["key"] in d["by_key"]]
        lines.append(
            {
                "role": "platform",
                "provider": task["config"]["provider"],
                "seq": row["seq"],
                "title": row["title"],
                "value": _test_value(row["param"], attempt),
                "kind": kind,
                "http": record["status"],
                "conclusion": CONCLUSIONS[code][0],
                "note": note,
                "tone": CONCLUSIONS[code][1],
                "raw": _raw(attempt),
            }
        )
        groups.append(
            {
                "seq": row["seq"],
                "id": row["id"],
                "param": row["param"],
                "top": _top(row["param"]),
                "kind": kind,
                "code": code,
                "status": row["status"],
                "judgement": row.get("note") or "",
                "rows": lines,
            }
        )
    return {
        "baseline": _describe(main) if main else None,
        "references": [_describe(d) for d in refs],
        "notices": _notices(task, model, main, versions),
        "counts": [
            {"code": code, "label": label, "tone": tone, "description": text, "count": counts[code]}
            for code, (label, tone, text) in CONCLUSIONS.items()
        ],
        "groups": groups,
    }
