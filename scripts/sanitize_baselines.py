"""清理渠道基线中可关联到账号或提供商的内容，可重复执行。

在仓库根目录运行：python -m scripts.sanitize_baselines
从技能复制新基线后必须先运行，再提交。tests/test_alignment.py 会检查仓库中的基线是否已清理。
"""

import json
import re
from pathlib import Path

BASELINES = Path(__file__).parent.parent / "backend/alignment/baselines"
MASK = "（已脱敏）"
MASK_URL = "https://redacted.invalid/"

# 用例自带的公开地址和官方文档。其余地址可能是中转平台或私有存储，一律替换。
PUBLIC_HOSTS = {
    "arxiv.org",
    "cdn.jsdelivr.net",
    "docs.claude.com",
    "example.com",
    "mcp.deepwiki.com",
    "platform.claude.com",
    "wiki.example.com",
}
_BEDROCK = re.compile(r"bedrock-runtime\.[a-z0-9-]+\.amazonaws\.com")

# 上游生成的 ID 至少 16 位。用例中的 toolu_nonexistent_compat_000 等假 ID 不会命中。
_ID = re.compile(r"\b((?:msg|req|toolu|srvtoolu|container|file|org|user)_(?:bdrk_)?)[A-Za-z0-9]{16,}\b")
_CIPHER = re.compile(r'("(?:signature|encrypted_content|encrypted_index|data)"\s*:\s*")[A-Za-z0-9+/=_-]{16,}')
# 响应原文过长时省略了中间部分，省略标记之后可能残留半段密文。
_CIPHER_TAIL = re.compile(r'(省略中间[^\n]*\n)[A-Za-z0-9+/=_-]{16,}(?=")')
_URL = re.compile(r"https?://([^\s\"'\\/<>)）]+)[^\s\"'\\<>)）…]*…?")


def _mask_url(match: re.Match) -> str:
    host = match[1].lower()
    return match[0] if host in PUBLIC_HOSTS or _BEDROCK.fullmatch(host) else MASK_URL


def _clean(value, ids: dict[str, str], raw: bool = False, urls: bool = True):
    if isinstance(value, dict):
        return {k: _clean(v, ids, raw, urls) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v, ids, raw, urls) for v in value]
    if not isinstance(value, str):
        return value
    if raw:  # 请求参数中的 data 是用例自带的测试图片和文档，不是密文
        value = _CIPHER.sub(rf"\g<1>{MASK}", value)
        value = _CIPHER_TAIL.sub(rf"\g<1>{MASK}", value)
    # 保留前缀并按出现顺序编号，仍能看出 ID 类型和前后引用关系。
    value = _ID.sub(lambda m: ids.setdefault(m[0], f"{m[1]}redacted{len(ids) + 1}"), value)
    return _URL.sub(_mask_url, value) if urls else value


def sanitize(doc: dict) -> dict:
    """返回清理后的基线。联网用例的响应原文含搜索结果，其中的网址予以保留。"""
    result = _clean({k: v for k, v in doc.items() if k != "cases"}, {})
    result["cases"] = []
    for case in doc["cases"]:
        ids: dict[str, str] = {}
        web = case["key"].startswith("server_web_")
        result["cases"].append(
            {k: _clean(v, ids, raw=k == "raw", urls=not (web and k == "raw")) for k, v in case.items()}
        )
    return result


def main() -> None:
    for path in sorted(BASELINES.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        clean = sanitize(doc)
        if clean != doc:
            path.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{path.name}：{'已清理' if clean != doc else '无需清理'}")


if __name__ == "__main__":
    main()
