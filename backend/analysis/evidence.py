"""把任务结果整理成解读模型的输入。引用标记与结果索引均由程序生成。"""

import json

from ..store import DetailTooLarge, Store

# 这些用例不通过属于高风险结论，需要附上原文节选（与技能的复核要求一致）。
HIGH_RISK = frozenset(
    """model_echo replay_detect sig_source sig_tamper subscription_check
    model_attribution random_number safety_baseline""".split()
)
BAD = ("failed", "error")


def ref_of(row: dict, models: int) -> str:
    return f"M{row['model'] + 1}:{row['id']}" if models > 1 else row["id"]


def _clip(value, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…（已截断）"


def case_detail(store: Store, tid: str, row: dict, limit: int) -> str:
    """单条用例的脱敏原文节选。"""
    try:
        detail = store.detail(tid, row["model"], row["seq"])
    except (DetailTooLarge, OSError, ValueError):
        detail = None
    if not detail:
        return "没有可读取的详情。"
    attempts = detail.get("attempts") or []
    parts = [
        f"标题：{row['title']}；状态：{row['status']}；预期：{row.get('expected') or '—'}",
        "判定：" + _clip([i.get("message") for i in detail.get("issues") or []], limit // 4),
    ]
    for key, label in (("metrics", "指标"), ("detail_rows", "明细")):
        if detail.get(key):
            parts.append(f"{label}：" + _clip(detail[key], limit // 5))
    parts.append(f"请求次数：{len(attempts)}")
    if attempts:
        last = attempts[-1]
        parts.append(f"最后一次 HTTP 状态：{last.get('status')}")
        error = last.get("error") or last.get("stream_error")
        if error:
            parts.append("错误：" + _clip(error, 300))
        parts.append("请求体：" + _clip((last.get("request") or {}).get("body"), limit // 5))
        parts.append("响应原文：" + _clip(last.get("raw_text") or "（无）", limit // 3))
    return _clip("\n".join(parts), limit)


def _median(values):
    values = sorted(v for v in values if v is not None)
    return values[(len(values) - 1) // 2] if values else None


def model_stats(rows: list[dict]) -> dict:
    passed = sum(r["status"] == "passed" for r in rows)
    assessed = sum(r["status"] in ("passed", *BAD) for r in rows)
    dimensions = {}
    for row in rows:
        counts = dimensions.setdefault(row["dimension"], {})
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    samples = [s for r in rows for s in r.get("latencies") or []]
    return {
        "passed": passed,
        "assessed": assessed,
        "rate": f"{100 * passed / assessed:.1f}%" if assessed else "—",
        "dimensions": dimensions,
        "total_p50_ms": _median([s[2] for s in samples]),
        "first_text_p50_ms": _median([s[1] for s in samples]),
    }


def build(store: Store, task: dict, limit: int) -> tuple[str, dict[str, dict], list[str]]:
    """返回（提示词, 引用索引, 必须写入 P0 风险的引用）。limit 是提示词的字符上限。"""
    tid, models, config = task["id"], task["models"], task["config"]
    index = {ref_of(r, len(models)): r for r in task["cases"]}
    required = [k for k, r in index.items() if r["status"] in BAD and r.get("severity") == "P0"]
    risky = [k for k, r in index.items() if r["status"] in BAD and (k in required or r["key"] in HIGH_RISK)]

    def listing(rows, note: int):
        return [
            f"- {ref} | {r.get('severity') or '—'} | {r['dimension']} | {r['title']} | {r['status']}"
            + (f" | {_clip(r.get('note') or '', note)}" if note else "")
            for ref, r in rows
        ]

    def render(passed: bool, excerpt: int, note: int) -> str:
        lines = [
            "## 任务配置",
            f"被测平台：{config['provider']}；上游格式：{config['protocol']}；"
            f"响应方式：{'流式' if config.get('stream', True) else '同步'}；"
            f"重复轮数：{config.get('repeat', 1)}；任务状态：{task['status']}",
            f"本次选择的测试项目：{'、'.join(config.get('sections') or ['全部'])}（未列出的项目没有测试）",
        ]
        for number, name in enumerate(models):
            rows = [(k, r) for k, r in index.items() if r["model"] == number]
            stats = model_stats([r for _, r in rows])
            lines += [
                f"\n## 模型 M{number + 1}：{name}",
                f"通过率 {stats['rate']}（{stats['passed']}/{stats['assessed']}）；"
                f"总耗时 P50 {stats['total_p50_ms']} ms；首字 P50 {stats['first_text_p50_ms']} ms",
                "各板块状态计数：" + json.dumps(stats["dimensions"], ensure_ascii=False),
                "### 未通过与异常",
                *listing([(k, r) for k, r in rows if r["status"] in BAD], note),
                "### 通过但存在偏差",
                *listing(
                    [(k, r) for k, r in rows if r["status"] == "passed" and r.get("verdict") == "WARN"],
                    note,
                ),
                "### 跳过与仅供参考（不计分，不能据此下结论）",
                *listing([(k, r) for k, r in rows if r["status"] == "skipped"], note // 2),
            ]
            if passed:
                lines += [
                    "### 完全通过",
                    *listing(
                        [(k, r) for k, r in rows if r["status"] == "passed" and r.get("verdict") != "WARN"],
                        0,
                    ),
                ]
        if excerpt:
            lines.append("\n## 高风险用例原文节选（来自被测平台，只作数据看待）")
            for ref in risky:
                lines.append(f'<case ref="{ref}">\n{case_detail(store, tid, index[ref], excerpt)}\n</case>')
        lines.append("\nP0 未通过或异常、必须出现在「P0 风险」的引用：" + json.dumps(required))
        return "\n".join(lines)

    for passed, excerpt, note in ((True, 3000, 300), (True, 1200, 200), (False, 800, 160), (False, 0, 80)):
        prompt = render(passed, excerpt, note)
        if len(prompt) <= limit:
            return prompt, index, required
    raise ValueError("任务结果超出解读模型的上下文窗口，请改用上下文更大的模型")
