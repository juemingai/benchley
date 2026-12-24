"""任务结果的基础统计，供评分卡、解读和下载报告共用。"""

BAD = ("failed", "error")


def median(values):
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
        "total_p50_ms": median([s[2] for s in samples]),
        "first_text_p50_ms": median([s[1] for s in samples]),
    }
