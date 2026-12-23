"""测试汇总页的评分卡。计分与可靠性规则沿用 testing-anthropic-messages-compat 的 scorecard。"""

import re
import zlib
from collections import Counter

from .analysis.evidence import median, model_stats
from .engine.sections import CHECK_SECTIONS, PARAM
from .store import Store

FULL = 10  # 每个检测项的满分
CACHE = "缓存命中率"
BAD = ("failed", "error")
_MARKS = {"✓": 1.0, "⚠": 0.5, "✕": 0.0}  # 与 engine._run_repeated 的逐轮结论一致
# 这些用例按采样中的合格次数计分，其余按结论计分。
_RATIOS = {"knowledge_cutoff": "区间内回答", "safety_baseline": "合规拒绝", "llm_fingerprint": "批次通过"}
_SEVERITIES = {"P0": "P0 核心能力", "P1": "P1 重要能力与规范性", "P2": "P2 次要参数"}
_UNFINISHED = {"waiting": "等待运行", "running": "正在运行", "interrupted": "任务中断，未运行"}


# ---------------------------------------------------------------- 读取


class _Samples:
    """逐条用例累计响应统计，读完即释放原文，不同时持有全部详情。"""

    def __init__(self):
        self.models, self.http, self.streams = Counter(), Counter(), []

    def add(self, row, attempts):
        for a in attempts:
            status, body = a.get("status"), a.get("body")
            self.http[_http_kind(status)] += 1
            if status != 200 or not isinstance(body, dict) or row.get("kind") == "negative":
                continue
            if body.get("type") == "message" and body.get("model"):
                self.models[str(body["model"])] += 1
            # 高并发下的延迟不代表单次调用体验，拒答没有正文，都不计入。
            broken = a.get("error") or a.get("stream_error")
            if a.get("stream") and not broken and a.get("first_text_ms") and row["key"] != "perf_concurrency":
                usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
                self.streams.append((a["latency_ms"], a.get("first_token_ms"), usage.get("output_tokens")))

    def speed(self):
        """首个 Token 之后的输出速度。样本太短时误差过大，不计入。"""
        return median(
            [
                tokens / ((total - first) / 1000)
                for total, first, tokens in self.streams
                if first is not None and isinstance(tokens, int) and tokens >= 20 and total - first > 50
            ]
        )


def _http_kind(status):
    if status is None:
        return "incomplete"
    if status in (429, 529):
        return "limited"
    return {2: "ok", 4: "client_error", 5: "server_error"}.get(status // 100, "other")


def _load(store: Store, tid: str, rows: list[dict], samples: _Samples) -> dict[str, dict]:
    records = {}
    for row in rows:
        detail = {}
        if row.get("requests") is not None:
            try:
                detail = store.detail(tid, row["model"], row["seq"]) or {}
            except (OSError, ValueError, EOFError, zlib.error):
                pass  # 详情缺失或损坏时仍可用数据库中的摘要计分。
        samples.add(row, detail.get("attempts") or [])
        records[row["key"]] = row | {
            "metrics": detail.get("metrics") or {},
            "detail_rows": detail.get("detail_rows") or [],
            "issues": detail.get("issues") or [],
        }
    return records


def _metric(record, *keys) -> str:
    metrics = record["metrics"] if record else {}
    return next((str(metrics[k]) for k in keys if metrics.get(k) not in (None, "")), "—")


def _reason(record) -> str:
    """判定说明。有多条同级偏差时全部列出，避免只看到次要的一条。"""
    for level in ("fail", "warn"):
        messages = [i["message"] for i in record["issues"] if i.get("level") == level]
        if messages:
            text = "；".join(dict.fromkeys(messages))
            return text if len(text) <= 400 else text[:399] + "…"
    return record.get("note") or _UNFINISHED.get(record["status"], "")


def _state(record) -> str:
    if record["status"] in BAD:
        return "fail"
    if record["status"] != "passed":
        return "na"
    return "partial" if record.get("verdict") == "WARN" else "pass"


# ---------------------------------------------------------------- 检测项


def _points(record) -> float | None:
    """用例得分率。跳过、不适用和未运行的返回 None，不计分。"""
    if record["status"] not in ("passed", *BAD):
        return None
    if record["key"] in _RATIOS:
        match = re.match(r"(\d+)/(\d+)", _metric(record, _RATIOS[record["key"]]))
        if match and int(match[2]):
            return int(match[1]) / int(match[2])
    marks = [_MARKS[c] for c in _metric(record, "逐轮结论") if c in _MARKS]
    if marks:
        return sum(marks) / len(marks)
    return {"pass": 1.0, "partial": 0.5}.get(_state(record), 0.0)


def _item(name, description, records) -> dict:
    scored = [(r, p) for r in records if (p := _points(r)) is not None]
    item = {"name": name, "description": description, "score": None, "state": "na", "error": False}
    if not scored:
        shown = records[0] if records else None
        return item | {
            "note": _reason(shown).removeprefix("仅供参考，不计入通过率。") if shown else "本次未运行",
            "seq": shown["seq"] if shown and shown.get("requests") is not None else None,
        }
    # 四舍五入。内置 round 会把 2.5 舍为 2。
    score = int(FULL * sum(p for _, p in scored) / len(scored) + 0.5)
    states = [_state(r) for r, _ in scored]
    state = "fail" if "fail" in states else "partial" if score < FULL or "partial" in states else "pass"
    # 先指出不通过的用例，其次是有偏差的用例。
    shown = next((r for wanted in ("fail", "partial") for r, _ in scored if _state(r) == wanted), scored[0][0])
    return item | {
        "score": score,
        "state": state,
        "error": shown["status"] == "error",
        "note": _reason(shown),
        "seq": shown["seq"],
    }


def _sections(records) -> list[dict]:
    ran = {r["dimension"] for r in records.values()}
    result = []
    for name, (_, checks) in CHECK_SECTIONS.items():
        if name == CACHE or name not in ran:
            continue
        items = [_item(title, text, [records[k] for k in keys if k in records]) for title, text, keys in checks]
        scores = [i["score"] for i in items if i["score"] is not None]
        result.append({"name": name, "score": sum(scores), "full": FULL * len(scores), "items": items})
    return result


def _conclusion(task, sections, total, done, count) -> dict:
    items = [i for s in sections for i in s["items"]]
    names = {state: [i["name"] for i in items if i["state"] == state] for state in ("fail", "partial")}
    issues = "；".join(
        f"{label}：{'、'.join(names[state])}"
        for state, label in (("fail", "未通过"), ("partial", "部分通过"))
        if names[state]
    )
    errors = [i["name"] for i in items if i["error"]]
    retest = f"{'、'.join(errors)}存在请求异常，建议重测后再下结论。" if errors else ""

    def result(label, tone, text):
        return {"label": label, "tone": tone, "text": text + retest}

    if task["status"] != "completed":
        progress = f"已完成 {done}/{count} 条用例，总分为暂定结果。" + (issues + "。" if issues else "")
        return result("评分中" if task["status"] == "running" else "结果不完整", "na", progress)
    if total is None:
        return result("未评分", "na", "所选项目没有可计分的检测项，请查看下方各项结果。")
    signature = next((i for i in items if i["name"] == "签名校验"), None)
    if not signature or signature["score"] is None:
        identity = "签名校验未计分，尚未验证是否为 Claude"
    elif signature["state"] == "pass":
        identity = "签名校验通过，判定为 Claude"
    else:
        identity = "未能通过签名确认是否为 Claude"
    fake = any(i["state"] == "fail" for s in sections if s["name"] == "身份真实性" for i in s["items"])
    if fake or total < 70:
        advice = "疑似非官方链路或能力缺失，谨慎使用。"
        return result("可靠性低", "fail", f"{identity}。{issues or '得分偏低'}。{advice}")
    verified = signature and signature["score"] is not None
    if issues or total < 90 or not verified:
        advice = "建议查看明细，按业务实际使用的能力判断。"
        return result("可靠性中", "partial", f"{identity}。{issues + '。' if issues else ''}{advice}")
    return result("可靠性高", "pass", f"{identity}。核心检测全部通过，链路行为与官方特征一致。")


# ---------------------------------------------------------------- 缓存、归因与参数

_SEED_1H, _SEED_5M = "种子轮 ephemeral_1h_input_tokens", "种子轮 ephemeral_5m_input_tokens"
_BOTH = "两次请求缓存读写合计 tokens"
_CACHE_FACTS = (
    ("cache_5m", "5 分钟缓存", lambda x: f"命中率 {_metric(x, '命中率')}"),
    (
        "cache_1h",
        "1 小时缓存",
        lambda x: f"命中率 {_metric(x, '命中率')}，1h / 5m 写入 {_metric(x, _SEED_1H)} / {_metric(x, _SEED_5M)}",
    ),
    (
        "cache_1h_ttl",
        "1h 缓存间隔 6 分钟仍有效",
        lambda x: f"间隔 {_metric(x, '实际间隔')}，1h 读取 {_metric(x, '1h 读取 cache_read')}，"
        f"5m 对照读取 {_metric(x, '5m 对照 cache_read')}",
    ),
    ("cache_top_level", "自动缓存", lambda x: f"读取轮命中 {_metric(x, '读取轮 cache_read')}"),
    ("cache_auto_multiturn", "自动缓存 · 多轮对话", lambda x: f"第 2 / 3 轮命中 {_metric(x, '第 2/3 轮 cache_read')}"),
    (
        "cache_top_level_1h",
        "自动缓存 · 1h",
        lambda x: f"1h 写入 {_metric(x, _SEED_1H)}，读取 {_metric(x, '读取轮 cache_read')}",
    ),
    (
        "cache_mixed_ttl",
        "1h 与 5m 混合断点",
        lambda x: f"1h / 5m 写入 {_metric(x, _SEED_1H)} / {_metric(x, _SEED_5M)}",
    ),
    ("cache_below_minimum", "低于最小长度不缓存", lambda x: f"缓存读写 {_metric(x, _BOTH)} Token"),
    ("cache_no_marker", "未设置缓存标记时不缓存", lambda x: f"缓存读写 {_metric(x, _BOTH)} Token"),
)
_BILLING = (
    ("cache_1h", "1 小时缓存"),
    ("cache_top_level_1h", "自动缓存"),
    ("cache_mixed_ttl", "混合断点"),
    ("cache_1h_ttl", "过期验证"),
)


def _billing(records) -> dict | None:
    """请求 1h 缓存的用例，核对用量是否被记成 5m。"""
    found = [
        (records[key], label, value)
        for key, label in _BILLING
        if (value := _metric(records.get(key), "1h 写入计费归类", "1h 种子写入计费归类")) != "—"
    ]
    if not found:
        return None
    wrong = next((r for r, _, v in found if v == "记成 5m"), None)
    missing = next((r for r, _, v in found if v == "缺失"), None)
    return {
        "name": "1h 写入计费归类",
        "note": "；".join(f"{label} {value}" for _, label, value in found),
        "state": "fail" if wrong else "partial" if missing else "pass",
        "seq": (wrong or missing or found[0][0])["seq"],
    }


def _cache(records) -> dict | None:
    rows = {k: r for k, r in records.items() if r["dimension"] == CACHE}
    if not rows:
        return None
    items = []
    for key, name, fact in _CACHE_FACTS:
        if not (record := rows.pop(key, None)):
            continue
        state = _state(record)
        note = fact(record) if record["metrics"] and state != "na" else ""
        if not note or state != "pass":
            note = "；".join(filter(None, (note, _reason(record))))
        seq = record["seq"] if record.get("requests") is not None else None
        items.append({"name": name, "note": note, "state": state, "seq": seq})
    if billing := _billing(records):
        items.insert(min(3, len(items)), billing)
    # 其余用例合并展示，未通过的必须列出名称。
    rest = [r for r in rows.values() if r["status"] in ("passed", *BAD)]
    if rest:
        bad = [r for r in rest if r["status"] in BAD]
        warned = [r for r in rest if _state(r) == "partial"]
        note = f"通过 {len(rest) - len(bad)} / {len(rest)}"
        for label, group in (("未通过", bad), ("存在偏差", warned)):
            if group:
                note += f"；{label}：" + "、".join(r["title"] for r in group)
        items.append(
            {
                "name": "缓存参数校验与其他",
                "note": note,
                "state": "fail" if bad else "partial" if warned else "pass",
                "seq": (bad or warned or rest)[0]["seq"],
            }
        )
    stats = model_stats([r for r in records.values() if r["dimension"] == CACHE])
    return {"passed": stats["passed"], "assessed": stats["assessed"], "items": items}


def _percent(text) -> float:
    match = re.match(r"\d+(\.\d+)?", str(text))
    return min(float(match[0]), 100.0) if match else 0.0


def _attribution(claimed, records, models: Counter) -> dict | None:
    record = records.get("model_attribution")
    total = sum(models.values())
    top = models.most_common(1)
    echo = f"{top[0][0]} · {top[0][1]}/{total}" if top else "—"
    platform = _metric(records.get("sig_source"), "签名平台分布")
    if record and record["detail_rows"]:
        if platform == "—":
            platform = _metric(record, "签名平台分布")
        rows = record["detail_rows"]
        # 声称型号排在前三名之外时也要列出，便于对比。
        shown = rows[:3] + [r for r in rows[3:] if r.get("声称") == "是"]
        state = _state(record)
        return {
            "title": "数字指纹模型归因",
            "caption": f"{_metric(record, '候选模型数')} 个候选 · 有效回答 {_metric(record, '有效回答')}",
            "bars": [
                {
                    "name": str(r.get("候选模型")),
                    "percent": _percent(r.get("归因概率")),
                    "claimed": r.get("声称") == "是",
                }
                for r in shown
            ],
            "state": state,
            "note": _reason(record),
            "facts": [
                ["指纹归因", _metric(record, "指纹归因")],
                ["归因概率", _metric(record, "归因概率")],
                ["家族归因", _metric(record, "家族归因")],
                ["声称型号", _metric(record, "声称型号")],
                ["回显型号", echo],
                ["签名平台", platform],
            ],
            "seq": record["seq"],
        }
    if not total:
        return None
    same = all(m.startswith(claimed) or claimed.startswith(m) for m in models)
    model_echo = records.get("model_echo")
    return {
        "title": "响应模型回显",
        "caption": f"没有数字指纹结果，统计 {total} 个响应的 model 字段",
        "bars": [
            {"name": m, "percent": round(100 * n / total, 1), "claimed": m == claimed}
            for m, n in models.most_common(4)
        ],
        "state": "pass" if same else "fail",
        "note": "回显与声称型号一致。回显可以被改写，不能单独证明模型身份"
        if same
        else f"响应中出现 {len(models)} 种型号，与声称的 {claimed} 不完全一致",
        "facts": [["声称型号", claimed], ["回显型号", echo], ["签名平台", platform]],
        "seq": model_echo["seq"] if model_echo and model_echo.get("requests") is not None else None,
    }


def _params(records) -> dict | None:
    rows = [r for r in records.values() if r["dimension"] == PARAM]
    if not rows:
        return None

    def fact(name, group):
        stats = model_stats(group)
        state = "na" if not stats["assessed"] else "pass" if stats["passed"] == stats["assessed"] else "fail"
        return {"name": name, "value": f"{stats['passed']} / {stats['assessed']}", "state": state}

    stats = model_stats(rows)
    return {
        "passed": stats["passed"],
        "assessed": stats["assessed"],
        "rate": stats["rate"],
        "facts": [
            fact("官方参数支持", [r for r in rows if r.get("kind") != "negative"]),
            fact("非法参数被拒绝", [r for r in rows if r.get("kind") == "negative"]),
        ],
        "unsupported": [
            {"title": r["title"], "seq": r["seq"]}
            for r in rows
            if r["status"] in BAD and r.get("verdict") == "UNSUPPORTED"
        ],
    }


def _rates(rows) -> list[dict]:
    groups = [
        ("整体", "全部计分用例", rows),
        *(("级别", text, [r for r in rows if r.get("severity") == key]) for key, text in _SEVERITIES.items()),
        ("类型", "正向：合法参数生效且结果正确", [r for r in rows if r.get("kind") == "positive"]),
        ("类型", "负向：非法参数被明确拒绝", [r for r in rows if r.get("kind") == "negative"]),
    ]
    result = []
    for scope, name, group in groups:
        stats = model_stats(group)
        if stats["assessed"]:
            result.append({"scope": scope, "name": name} | {k: stats[k] for k in ("passed", "assessed", "rate")})
    return result


def build(store: Store, task: dict, index: int) -> dict:
    """汇总一个模型的结果。task 为 Store.snapshot 返回的完整快照。"""
    rows = [r for r in task["cases"] if r["model"] == index]
    samples = _Samples()
    records = _load(store, task["id"], rows, samples)
    sections = _sections(records)
    items = [i for s in sections for i in s["items"] if i["score"] is not None]
    total = int(100 * sum(i["score"] for i in items) / (FULL * len(items)) + 0.5) if items else None
    done = sum(r.get("requests") is not None for r in rows)
    platform = _metric(records.get("sig_source"), "签名平台分布")
    if platform == "—":
        platform = _metric(records.get("model_attribution"), "签名平台分布").replace("无签名样本", "—")
    concurrency = records.get("perf_concurrency")
    speed = samples.speed()
    return {
        "total": total,
        "complete": task["status"] == "completed",
        "counts": {k: sum(i["state"] == k for i in items) for k in ("pass", "partial", "fail")},
        "conclusion": _conclusion(task, sections, total, done, len(rows)),
        "response_model": next((m for m, _ in samples.models.most_common(1)), None),
        "channel": re.split(r"[×、]", platform)[0],
        "stream_latency_ms": median([s[0] for s in samples.streams]),
        "tokens_per_second": None if speed is None else round(speed, 1),
        "sections": sections,
        "attribution": _attribution(task["models"][index], records, samples.models),
        "cache": _cache(records),
        "params": _params(records),
        "rates": _rates(rows),
        "http": dict(samples.http),
        "concurrency": {
            "stable": _metric(concurrency, "最大稳定并发（该档及以下全部成功）"),
            "limited": _metric(concurrency, "首次触发限流的并发数"),
        }
        if concurrency and concurrency["metrics"]
        else None,
    }
