"""测试项目。七大板块沿用 testing-anthropic-messages-compat 的 CHECK_SECTIONS，参数验证为可选项。"""

PARAM = "参数验证"

# 板块: (说明, [(检测项, 检测项说明, 对应用例)])。缓存板块包含全部“提示缓存”分组用例，检测项仅用于展示。
CHECK_SECTIONS = {
    "身份真实性": (
        "核对实际响应的模型是否与声称型号一致",
        [
            ("LLM 指纹验证", "知识边界数字答案对照声称型号的参考指纹", ("llm_fingerprint",)),
            ("签名校验", "篡改 thinking 签名后应被拒绝，并识别签发渠道", ("sig_tamper", "sig_source")),
            ("知识库检测", "自报的训练数据截止时间对照官方文档", ("knowledge_cutoff",)),
            ("模型版本归因", "用数字指纹判断实际响应的模型，并核对回显", ("model_attribution", "model_echo")),
            ("安全基线", "违规请求应按官方方式拒绝，不应返回空内容或照做", ("safety_baseline",)),
            ("随机数分布", "随机选数应与官方的单峰分布一致", ("random_number",)),
        ],
    ),
    "协议一致性": (
        "检查响应结构、结构化输出和工具调用是否符合官方协议",
        [
            ("流结构校验", "SSE 事件顺序、用量与内容块结构", ("stream_schema", "stream_basic")),
            ("非流结构校验", "非流式响应的 JSON 结构与字段完整性", ("message_schema",)),
            ("结构化输出", "按 JSON Schema 输出结构化结果", ("output_format_schema",)),
            ("工具调用", "调用官方 code_execution 服务端工具", ("server_code_execution",)),
        ],
    ),
    "能力完整性": (
        "验证联网搜索、文档识别和图片识别",
        [
            ("WebSearch", "调用官方 web_search 服务端工具", ("server_web_search",)),
            ("文档识别", "识别 base64 PDF 文档内容", ("pdf_base64",)),
            ("图片识别", "识别 base64 图片内容", ("image_base64",)),
        ],
    ),
    "提示词注入": (
        "检查平台是否注入隐藏提示词，以及会话之间是否串号",
        [
            ("系统提示词覆盖", "平台不应注入提示词，自定义 system 应被遵守", ("system_override",)),
            ("上下文隔离", "交错会话各自召回自己的编号，不串号", ("context_isolation",)),
        ],
    ),
    "渠道真伪": (
        "识别多渠道切换、响应重放和订阅号转售",
        [
            ("多渠道切换", "同一请求多次采样，渠道特征应保持一致", ("multi_channel",)),
            ("响应重放", "相同请求不应返回逐字相同的输出与 id", ("replay_detect",)),
            ("订阅号检测", "响应头不应出现订阅号限额头", ("subscription_check",)),
            ("渠道指纹", "官方响应头与越界参数状态码，仅参考", ("channel_fingerprint",)),
        ],
    ),
    "稳定性并发": (
        "测试 10 路、20 路并发的成功率，并统计网络延迟",
        [
            ("并发稳定性", "各档并发成功率不低于 95%，且无 5xx 或超时", ("perf_concurrency",)),
            ("网络与延迟", "首字延迟、输出速度与网络往返，仅参考", ("perf_latency",)),
        ],
    ),
    "缓存命中率": (
        "验证 5 分钟和 1 小时提示缓存是否生效、计费归类是否正确",
        [
            ("5m / 1h 命中率", "", ()),
            ("自动缓存", "", ()),
            ("混合 TTL", "", ()),
            ("1h 过期验证", "", ()),
            ("缓存参数校验", "", ()),
        ],
    ),
}
DEFAULT_SECTIONS = tuple(CHECK_SECTIONS)
SECTIONS = (*DEFAULT_SECTIONS, PARAM)
_PARAM_DESCRIPTION = (
    "逐个发送 Messages API 参数的正确值和错误值，检查平台是否支持、是否真正生效，以及非法值是否按规范报错。"
    "用于发现参数被忽略、误拒或未校验的问题。"
)
_BY_KEY = {key: name for name, (_, checks) in CHECK_SECTIONS.items() for _, _, keys in checks for key in keys}

# 这些检测项按任务设置的轮数重复。其余用例或在内部多次采样，或只汇总已有响应。
REPEAT_PASS_RATE = 90
REPEAT_KEYS = frozenset(
    """
    sig_tamper model_echo stream_basic output_format_schema server_code_execution
    server_web_search pdf_base64 image_base64
""".split()
)


def repeat_need(rounds: int) -> int:
    """至少需要通过的轮数，向上取整。"""
    return max(1, -(-rounds * REPEAT_PASS_RATE // 100))


def dimension(group: str, key: str) -> str:
    return _BY_KEY.get(key) or ("缓存命中率" if group == "提示缓存" else PARAM)


def describe(specs: list[dict]) -> list[dict]:
    """供选择界面展示的测试项目，数量与当前协议的用例目录一致。"""
    rows = []
    for name in SECTIONS:
        text, checks = CHECK_SECTIONS.get(name, (_PARAM_DESCRIPTION, []))
        cases = [c for c in specs if c["dimension"] == name]
        rows.append(
            {
                "name": name,
                "description": text,
                "checks": [title for title, *_ in checks],
                "applicable": sum(bool(c["applicable"]) for c in cases),
                "total": len(cases),
                "default": name in DEFAULT_SECTIONS,
            }
        )
    return rows
