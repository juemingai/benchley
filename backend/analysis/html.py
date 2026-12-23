"""自包含的 HTML 解读报告。全部动态文本转义，页面不执行脚本。"""

import time
from html import escape

from ..stats import BAD, model_stats
from .evidence import ref_of

VERDICTS = {
    "replace": "可替代官方端点",
    "conditional": "有条件替代",
    "reject": "不建议替代",
    "insufficient": "证据不足",
}
SECTIONS = (
    ("replacement", "能否替代官方端点"),
    ("risks", "P0 风险"),
    ("usable", "可放心使用的能力"),
    ("advice", "接入建议"),
)
LABELS = {
    "passed": "通过",
    "failed": "未通过",
    "error": "异常",
    "skipped": "已跳过",
    "na": "不适用",
    "interrupted": "已中断",
    "waiting": "未运行",
    "running": "未完成",
}
_STYLE = """
:root{color-scheme:light dark;--bg:#f6f7fa;--panel:#fff;--ink:#201e3f;--muted:#64697c;--line:#e2e5ec;--bad:#b42b42}
@media(prefers-color-scheme:dark){:root{--bg:#13141e;--panel:#1c1d2b;--ink:#f1efff;--muted:#abb0c6;--line:#333549;--bad:#ff97a6}}
body{margin:0;padding:24px 16px;background:var(--bg);color:var(--ink);font:14px/1.7 -apple-system,'PingFang SC','Microsoft YaHei',sans-serif}
main{max-width:920px;margin:auto}section,article{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px 20px;margin:16px 0;overflow-wrap:anywhere}
h1{font-size:24px}h2{font-size:18px;margin:0 0 8px}h3{font-size:15px;margin:0}a{color:inherit}.muted{color:var(--muted)}.bad{color:var(--bad)}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}
.scroll table{min-width:520px}li{margin-bottom:8px}p{margin:6px 0;white-space:pre-wrap}
"""


def _anchor(ref: str) -> str:
    return "case-" + escape(ref.replace(":", "-"))


def _table(head, rows) -> str:
    cells = lambda tag, row: "".join(f"<{tag}>{escape(str(c))}</{tag}>" for c in row)  # noqa: E731
    body = "".join(f"<tr>{cells('td', row)}</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{cells("th", head)}</tr></thead><tbody>{body}</tbody></table></div>'


def _review(review: dict) -> str:
    out = [f"<section><h2>复核记录</h2><p>AI 打开原始记录核对了 {len(review['read'])} 条用例。</p>"]
    if review["read"]:
        out.append(f'<p class="muted">{escape("、".join(review["read"]))}</p>')
    if review["unread"]:
        out.append(f'<p class="bad">以下高风险用例未核对原文，请人工复核：{escape("、".join(review["unread"]))}</p>')
    if review["retests"]:
        rows = [
            [r["ref"], LABELS.get(r["before"], r["before"]), LABELS.get(r["status"], r["status"]), r["note"] or ""]
            for r in review["retests"]
        ]
        out.append(_table(["复测用例", "原结果", "复测结果", "复测说明"], rows))
    return "".join(out) + "</section>"


def render(task: dict, analysis: dict) -> str:
    result, models, config = analysis["result"], task["models"], task["config"]
    stamp = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t))  # noqa: E731
    out = [
        f"<h1>{escape(config['provider'])} 报告解读</h1>",
        f'<p class="muted">测试时间 {stamp(task["created"])} · 模型 {escape("、".join(models))} · '
        f"解读模型 {escape(analysis['model'] or '—')} · 内容由 AI 生成，请结合原始记录复核</p>",
    ]
    if result.get("partial"):
        out.append('<p class="bad">测试任务未正常完成，以下解读基于不完整的结果。</p>')
    out.append(
        f"<section><h2>结论：{VERDICTS[result['verdict']]}</h2><p>{escape(result['summary'])}</p></section>"
    )
    for key, title in SECTIONS:
        items = []
        for point in result[key]:
            refs = "、".join(f'<a href="#{_anchor(r)}">{escape(r)}</a>' for r in point["refs"])
            items.append(
                f"<li><strong>{escape(point['lead'])}</strong><p>{escape(point['detail'])}</p>"
                + (f'<span class="muted">引用用例：{refs}</span>' if refs else "")
                + "</li>"
            )
        out.append(f"<section><h2>{title}</h2><ul>{''.join(items) or '<li>无</li>'}</ul></section>")
    if review := result.get("review"):
        out.append(_review(review))
    summary, problems = [], []
    for number, name in enumerate(models):
        rows = [r for r in task["cases"] if r["model"] == number]
        stats = model_stats(rows)
        summary.append(
            f"<h3>{escape(name)}：通过率 {stats['rate']}（{stats['passed']}/{stats['assessed']}）</h3>"
        )
        states = ("passed", "failed", "error", "skipped", "na")
        summary.append(
            _table(
                ["测试项目", *(LABELS[s] for s in states)],
                [[d, *(c.get(s, 0) for s in states)] for d, c in stats["dimensions"].items()],
            )
        )
        problems += [
            [
                ref_of(r, len(models)),
                r.get("severity") or "—",
                r["title"],
                LABELS[r["status"]],
                r.get("note") or "",
            ]
            for r in rows
            if r["status"] in BAD
        ]
    out.append(f"<section><h2>测试汇总</h2>{''.join(summary)}</section>")
    out.append(
        "<section><h2>未通过与异常清单</h2>"
        + (_table(["引用", "级别", "测试项", "状态", "判定说明"], problems) if problems else "<p>无</p>")
        + "</section>"
    )
    if result["cases"]:
        out.append("<h2>引用用例</h2>")
    for ref, case in result["cases"].items():
        out.append(
            f'<article id="{_anchor(ref)}"><h3>{escape(ref)} · {escape(case["title"])}</h3>'
            f'<p class="muted">{escape(models[case["model"]])} · {escape(case["dimension"])} · '
            f"{escape(case.get('severity') or '—')} · {LABELS.get(case['status'], case['status'])}</p>"
            f"<p>预期：{escape(case.get('expected') or '—')}</p><p>判定：{escape(case.get('note') or '—')}</p></article>"
        )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        f"<title>{escape(config['provider'])} 报告解读</title><style>{_STYLE}</style></head>"
        f"<body><main>{''.join(out)}</main></body></html>"
    )
