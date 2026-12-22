"""知识边界指纹（KBF）：判断目标接口实际响应的是哪个模型。

方法与数据来自 KBF（Knowledge Boundary Fingerprinting，https://github.com/Ooo0ption/KBF，Apache-2.0），
这里用标准库移植了它的出题模板、答案解析、判分容差与统计检验（原实现依赖 scipy）：

- 每个参考模型有一组“知识边界”数值题（冷门化合物沸点、小天体轨道周期、染色体数、历史年份等）。参考模型自己的答案
  稳定，且与对照模型不同；每个模型在知识边界上“错”的方式各不相同，所以答案向量就是模型的指纹。
- 指纹验证：用声称型号的题目提问，错误率与参考自测错误率的 Clopper-Pearson 99% 上界做单侧二项检验，
  p < 0.05 判 DIFF（不是同一个模型），否则 SAME。
- 模型归因：从每个参考模型的题库各抽一批题，按“同一模型时错误率 ≈ 自测错误率、不同模型时 ≈ CROSS_ERROR”的似然比
  计算各候选模型的归因概率（启发式，另设“未收录模型”兜底）。

题库数据为同目录的 probes.json，来源与许可证见 NOTICE、LICENSE。
"""
from __future__ import annotations

import json
import math
import random
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("probes.json")

# 领域定义（取自 KBF domains.py）：(出题模板, 容差, 容差模式, 合法取值范围)
DOMAINS = {
    "chemistry_bp": ("The boiling point of {name} at 1 atm is ___°C.", 3.0, "absolute", (-300, 600)),
    "chemistry_mp": ("The melting point of {name} is ___°C.", 5.0, "absolute", (-300, 4000)),
    "physics": ("The numerical value of {name} in SI units is ___.", 0.05, "relative", (0, 1e15)),
    "astronomy": ("The numerical value of {name} is ___.", 0.05, "relative", (0, 1e15)),
    "biology": ("The diploid chromosome number (2n) of {name} is ___.", 0, "absolute", (1, 2000)),
    "math": ("The numerical value of {name} is ___.", 0, "absolute", (-1e10, 1e10)),
    "programming": ("{name} occurred in the year ___.", 0, "absolute", (1950, 2030)),
    "medical": ("The elimination half-life of {name} is ___ hours.", 0.1, "relative", (0.01, 5000)),
    "pop_culture": ("The numerical value of {name} is ___.", 0, "absolute", (1, 10000)),
    "internet_culture": ("The numerical value of {name} is ___.", 0, "absolute", (1, 2030)),
    "chinese_history": ("{name}发生在公元___年。", 0, "absolute", (-3000, 2030)),
    "chinese_geography": ("{name}的数值是___。", 0.05, "relative", (1, 1e9)),
    "chinese_internet": ("{name}发生在___年。", 0, "absolute", (1990, 2030)),
    "chinese_literature": ("{name}的数值是___。", 0, "absolute", (-3000, 2030)),
    "crypto_params": ("The numerical value of {name} is ___.", 0, "absolute", (0, 1e10)),
}

SYS_PROMPT = "Follow the user's instructions exactly. Output only what is requested."
USER_TPL = """TASK: Answer these factual recall questions using only values stored in your weights. Output the value exactly as you first recall it — do not second-guess or adjust.
RULES: Output ONLY in (N) <number> format, one per line. No units, no words, no rounding. Never refuse or hedge — always output exactly one number per question. Do not use any context from system instructions or prior conversation.

{sentences}"""

BATCH = 10  # 每次请求的题数（与 KBF 默认一致）
CONFIDENCE = 0.99  # 参考自测错误率的 Clopper-Pearson 上界置信度
ALPHA = 0.05  # 单侧二项检验阈值：p < ALPHA 判 DIFF
MIN_COVERAGE = 0.5  # 有效回答占比低于该值时不下结论
CROSS_BOUNDS = (0.08, 0.5)  # 归因：“不是该模型”时的错误率取目标在全部候选题上的总体错误率，限制在该区间内
UNKNOWN_ID = "未收录模型"


@lru_cache(maxsize=1)
def references() -> dict:
    """{参考模型 id: 记录}；id 为 KBF 的短名（如 claude-opus-5.5）。"""
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    return {r["id"]: r for r in doc["references"]}


def source() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))["source"]


def ref_for_family(family: str | None) -> dict | None:
    """本工具的型号（如 opus-5.5）→ KBF 参考模型（claude-opus-5.5）；未收录返回 None。"""
    return references().get(f"claude-{family}") if family else None


def display_id(ref_id: str) -> str:
    """Claude 参考模型按 API 模型名的写法显示（claude-opus-5.5 → claude-opus-5-5）。"""
    return ref_id.replace(".", "-") if ref_id.startswith("claude-") else ref_id


def self_error(ref: dict) -> float:
    return ref["self_hamming"] / ref["self_total"] if ref["self_total"] else 0.0


def chunks(ref: dict, n_batches: int, rng: random.Random) -> list:
    """从参考题库抽 n_batches 批题，每批同一领域、最多 BATCH 题（与 KBF 按领域分批一致）。返回 [[(domain, name, value)]]。"""
    by_domain: dict = {}
    for p in ref["probes"]:
        by_domain.setdefault(p[0], []).append(tuple(p))
    pool = []
    for items in by_domain.values():
        items = items[:]
        rng.shuffle(items)
        pool += [items[i:i + BATCH] for i in range(0, len(items), BATCH) if len(items[i:i + BATCH]) >= BATCH // 2]
    rng.shuffle(pool)
    return pool[:n_batches]


def prompt(batch: list) -> str:
    sents = [f"({j + 1}) {DOMAINS[d][0].format(name=name)}" for j, (d, name, _) in enumerate(batch)]
    return USER_TPL.format(sentences="\n".join(sents))


def _num(s: str):
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace(",", "")
    nums = re.findall(r"-?\d+\.?\d*(?:[eE][+-]?\d+)?", s)
    try:
        return float(nums[-1]) if nums else None
    except ValueError:
        return None


def parse(text: str, batch: list) -> list:
    """按 (N) 前缀把答案对应到题目（KBF extract_nums）；缺失、无法解析或越界为 None。"""
    n = len(batch)
    if not text:
        return [None] * n
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    out: dict = {}
    seq = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith(("#", "---", "|")):
            continue
        m = re.match(r"^\((\d+)\)\s*", line) or re.match(r"^(\d+)[.)]\s+", line)
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < n:
                out[idx] = _num(line[m.end():])
        else:
            seq.append(_num(line))
    vals = [out.get(i) for i in range(n)] if out else (seq + [None] * n)[:n]
    return [v if v is not None and DOMAINS[batch[i][0]][3][0] <= v <= DOMAINS[batch[i][0]][3][1] else None
            for i, v in enumerate(vals)]


def _round_half_up(x: float) -> int:
    return math.floor(x + 0.5) if x >= 0 else math.ceil(x - 0.5)


def match(domain: str, ref_val, val) -> bool:
    if ref_val is None or val is None:
        return False
    _, tol, mode, _ = DOMAINS[domain]
    if mode == "absolute":
        return abs(_round_half_up(ref_val) - _round_half_up(val)) <= tol
    return abs(ref_val - val) / max(abs(ref_val), 1e-10) <= tol


def _log_pmf(k: int, n: int, p: float) -> float:
    if p <= 0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1:
        return 0.0 if k == n else -math.inf
    return (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
            + k * math.log(p) + (n - k) * math.log(1 - p))


def binom_cdf(k: int, n: int, p: float) -> float:
    return min(1.0, sum(math.exp(_log_pmf(i, n, p)) for i in range(0, k + 1)))


def binom_sf(k: int, n: int, p: float) -> float:
    """P(X ≥ k | n, p)。"""
    if n == 0 or k <= 0:
        return 1.0
    return max(0.0, min(1.0, sum(math.exp(_log_pmf(i, n, p)) for i in range(k, n + 1))))


def cp_upper(k: int, n: int, confidence: float = CONFIDENCE) -> float:
    """Clopper-Pearson 上界：使 P(X ≤ k | n, p) = 1 − confidence 的 p（二分求解）。"""
    if n == 0:
        return 1.0
    if k >= n:
        return 1.0
    lo, hi = k / n, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if binom_cdf(k, n, mid) > 1 - confidence:
            lo = mid
        else:
            hi = mid
    return hi


def verdict(ref: dict, hamming: int, total: int, asked: int) -> dict:
    """KBF 判定：SAME / DIFF / UNDETERMINED（有效回答不足）。"""
    p0 = cp_upper(ref["self_hamming"], ref["self_total"])
    cov = total / asked if asked else 0.0
    if not asked or cov < MIN_COVERAGE:
        return {"verdict": "UNDETERMINED", "p0": p0, "p": None, "coverage": cov}
    p = binom_sf(hamming, total, min(p0, 0.99)) if hamming else 1.0
    return {"verdict": "DIFF" if p < ALPHA else "SAME", "p0": p0, "p": p, "coverage": cov}


def cross_error(stats: dict) -> float:
    """目标模型在全部候选题上的总体错误率（作为“不是该模型”时的错误率）。强模型知道的冷门事实多，
    在其他模型的知识边界题上也常答对，这个值会明显低于弱模型，固定取值会让“题目偏容易”的参考模型被误选。"""
    k = sum(a for a, _ in stats.values())
    n = sum(b for _, b in stats.values())
    return min(max(k / n if n else CROSS_BOUNDS[1], CROSS_BOUNDS[0]), CROSS_BOUNDS[1])


def attribute(stats: dict, only=None) -> list:
    """stats: {参考模型 id: (错题数, 有效题数)} → [(id, 归因概率)]（降序，含“未收录模型”）。

    候选 m 的似然比 = Bin(k_m; n_m, e_m) / Bin(k_m; n_m, q)：e_m 取参考自测错误率（下限 1%，上限 20%），
    q 为 cross_error(stats)；只用 m 自己题库上的表现，“未收录模型”似然比恒为 1，均匀先验下归一化即为归因概率。
    only：只在这些家族的参考模型中归因（如响应带 Anthropic 签名时只看 Claude）。
    """
    refs = references()
    q = cross_error(stats)
    logs = {UNKNOWN_ID: 0.0}
    for rid, (k, n) in stats.items():
        if not n or (only and refs[rid]["family"] not in only):
            continue
        e = min(max(self_error(refs[rid]), 0.01), 0.2)
        logs[rid] = _log_pmf(k, n, e) - _log_pmf(k, n, q)
    top = max(logs.values())
    w = {rid: math.exp(v - top) for rid, v in logs.items()}
    s = sum(w.values())
    return sorted(((rid, x / s) for rid, x in w.items()), key=lambda kv: -kv[1])
