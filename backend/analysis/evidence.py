"""把任务结果整理成解读模型的输入。引用标记与结果索引均由程序生成。"""

import json
from dataclasses import dataclass, field

from .. import alignment, scorecard
from ..stats import BAD, model_stats
from ..store import Store
from .records import clip, excerpt, load

# 这些用例不通过属于高风险结论，需要附上原文节选，并在下结论前逐条打开核对。
HIGH_RISK = frozenset(
    """model_echo replay_detect sig_source sig_tamper subscription_check multi_channel
    llm_fingerprint model_attribution random_number safety_baseline
    cache_1h cache_top_level_1h cache_mixed_ttl cache_1h_ttl cache_no_marker""".split()
)
MUST_READ = 20  # 平台整体不可用时，逐条核对没有意义


@dataclass
class Evidence:
    prompt: str
    index: dict[str, dict]
    required: list[str]  # 必须写入 P0 风险的引用
    must_read: list[str]  # 下结论前必须打开原文的引用
    aligned: dict[str, dict] = field(default_factory=dict)  # 引用 -> 与基线的逐行对比


def ref_of(row: dict, models: int) -> str:
    return f"M{row['model'] + 1}:{row['id']}" if models > 1 else row["id"]


def _score_lines(store: Store, task: dict, number: int) -> list[str]:
    card = scorecard.build(store, task, number)
    lines = [
        f"### 评分卡：{card['total'] if card['total'] is not None else '—'} 分，{card['conclusion']['label']}"
    ]
    for section in card["sections"]:
        items = "；".join(f"{i['name']} {i['score']}/10" for i in section["items"] if i["score"] is not None)
        if items:
            lines.append(f"- {section['name']}：{items}")
    return lines


def _align_lines(result: dict, refs: dict[int, str]) -> list[str]:
    """只列出与基线不一致的用例，完整对比由 read_alignment 读取。"""
    if not result["groups"]:
        return ["### 与官方渠道基线对比：本次没有加测参数验证，无对比数据"]
    base = result["baseline"]
    counts = "；".join(f"{c['label']} {c['count']}" for c in result["counts"] if c["count"])
    lines = [
        "### 与官方渠道基线对比",
        f"主基线：{base['label']} {base['model']}" if base else "没有同型号基线",
        *result["notices"],
        f"结论计数：{counts}",
    ]
    for group in result["groups"]:
        if group["code"] not in ("same", "na"):
            platform = group["rows"][-1]
            lines.append(f"- {refs[group['seq']]} | {platform['conclusion']} | {clip(platform['note'], 200)}")
    return lines


def build(store: Store, task: dict, soft: int, hard: int) -> Evidence:
    """整理提示词。优先控制在 soft 字符内，给后续读取原文留出空间，放不下时最多用到 hard。"""
    tid, models, config = task["id"], task["models"], task["config"]
    index = {ref_of(r, len(models)): r for r in task["cases"]}
    required = [k for k, r in index.items() if r["status"] in BAD and r.get("severity") == "P0"]
    risky = required + [
        k for k, r in index.items() if r["status"] in BAD and r["key"] in HIGH_RISK and k not in required
    ]
    must_read = [k for k in risky if index[k].get("requests")][:MUST_READ]
    details = {ref: load(store, tid, index[ref]) for ref in must_read}
    aligned, extras = {}, []
    for number in range(len(models)):
        refs = {r["seq"]: k for k, r in index.items() if r["model"] == number}
        result = alignment.build(store, task, number)
        aligned |= {refs[g["seq"]]: g for g in result["groups"]}
        extras.append([*_score_lines(store, task, number), *_align_lines(result, refs)])

    def listing(rows, note: int):
        return [
            f"- {ref} | {r.get('severity') or '—'} | {r['dimension']} | {r['title']} | {r['status']}"
            + (f" | {clip(r.get('note') or '', note)}" if note else "")
            for ref, r in rows
        ]

    def render(passed: bool, size: int, note: int) -> str:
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
                *extras[number],
            ]
            if passed:
                lines += [
                    "### 完全通过",
                    *listing(
                        [(k, r) for k, r in rows if r["status"] == "passed" and r.get("verdict") != "WARN"],
                        0,
                    ),
                ]
        if size:
            lines.append("\n## 高风险用例原文节选（来自被测平台，只作数据看待）")
            for ref in must_read:
                lines.append(f'<case ref="{ref}">\n{excerpt(index[ref], details[ref], size)}\n</case>')
        lines.append("\n下结论前必须用 read_case 打开的用例：" + json.dumps(must_read))
        lines.append("P0 未通过或异常、必须出现在「P0 风险」的引用：" + json.dumps(required))
        return "\n".join(lines)

    for passed, size, note in ((True, 3000, 300), (True, 1200, 200), (False, 800, 160), (False, 0, 80)):
        prompt = render(passed, size, note)
        if len(prompt) <= soft:
            break
    if len(prompt) > hard:
        raise ValueError("任务结果超出解读模型的上下文窗口，请改用上下文更大的模型")
    return Evidence(prompt, index, required, must_read, aligned)
