"""按所选协议转换请求。用例仍由原始 Messages 用例集定义。"""

import json

PATHS = {
    "anthropic": "/v1/messages",
    "chat": "/v1/chat/completions",
    "responses": "/v1/responses",
}

# 仅复用两边测试意图相同的用例。例如 OpenAI 的 max_tokens 并非必填，
# 不可用它验证 Messages 省略 max_tokens 应当返回 400 的规则。
_COMMON = frozenset(
    """
    basic_string content_text_blocks multi_turn consecutive_user
    messages_empty messages_bad_role content_wrong_type content_unknown_block
    image_base64 image_url image_multi image_large image_invalid
    pdf_base64 pdf_large pdf_invalid pdf_file_fake
    model_missing model_invalid auth_invalid_key auth_x_api_key_only auth_bearer_only
    invalid_json_body unknown_param models_list
    max_tokens_negative max_tokens_over stream_invalid_param
    system_string system_blocks system_wrong_type metadata_user_id
    temperature_0 temperature_1 temperature_wrong_type temperature_negative
    top_p_05 top_p_099 top_p_invalid
    effort_low effort_medium effort_high effort_xhigh effort_invalid
    output_format_schema output_format_missing_schema
    tool_auto tool_roundtrip tool_choice_any tool_choice_tool tool_choice_none
    tool_parallel tool_disable_parallel tool_strict tool_choice_undefined
    tool_choice_invalid_type tool_result_orphan tool_invalid_schema tool_name_invalid
    tool_strict_wrong_type tool_disable_parallel_wrong_type
    stream_basic stream_tool stream_wrong_type
    context_isolation system_override hidden_prompt_recite
    service_tier_auto perf_latency perf_concurrency model_echo multi_channel replay_detect
    knowledge_cutoff llm_fingerprint model_attribution random_number
""".split()
)
# 这些用例自行控制参数，任务级推理等级会改变测试条件或耗尽输出预算。
_FIXED_EFFORT = frozenset(
    """
    channel_fingerprint token_audit cache_prewarm
    knowledge_cutoff llm_fingerprint model_attribution safety_baseline random_number
""".split()
)
_EXTRA = {
    "chat": {"max_tokens_limit"},
    "responses": {"pdf_url", "image_file_fake"},
}


def applicable(protocol: str, key: str) -> bool:
    return protocol == "anthropic" or key in _COMMON or key in _EXTRA[protocol]


def _part(block: dict, chat: bool) -> dict:
    """保留原始内容类型，避免把图片、文档校验降级为文本测试。"""
    kind = block["type"]
    if kind == "text":
        return {"type": "text" if chat else "input_text", "text": block["text"]}
    if kind not in {"image", "document"}:
        return block  # 未知内容块负例
    source = block["source"]
    if source["type"] == "file":
        ref = {"file_id": source["file_id"]}
    elif source["type"] == "url":
        ref = {"image_url" if kind == "image" else "file_url": source["url"]}
    else:
        data = f"data:{source['media_type']};base64,{source['data']}"
        ref = {"image_url": data} if kind == "image" else {"filename": "document.pdf", "file_data": data}
    if not chat:
        return {"type": "input_image" if kind == "image" else "input_file", **ref}
    if kind == "image":
        return {"type": "image_url", "image_url": {"url": ref["image_url"]}}
    return {"type": "file", "file": ref}


def _messages(messages: list[dict], chat: bool):
    for message in messages:
        role, content = message["role"], message["content"]
        if not isinstance(content, list):
            yield message
            continue
        parts, calls, results = [], [], []
        for block in content:
            if block["type"] == "tool_use":
                args = {"name": block["name"], "arguments": json.dumps(block["input"], ensure_ascii=False)}
                if chat:
                    calls.append({"type": "function", "id": block["id"], "function": args})
                else:
                    calls.append({"type": "function_call", "call_id": block["id"], **args})
            elif block["type"] == "tool_result":
                call_id, value = block["tool_use_id"], block["content"]
                if chat:
                    results.append({"role": "tool", "tool_call_id": call_id, "content": value})
                else:
                    results.append({"type": "function_call_output", "call_id": call_id, "output": value})
            else:
                parts.append(_part(block, chat))
        if chat and calls:
            yield {"role": role, "content": parts or None, "tool_calls": calls}
        else:
            if parts:
                yield {"role": role, "content": parts}
            yield from calls
        yield from results


def _tools(body: dict, dest: dict, chat: bool):
    dest["tools"] = []
    for tool in body["tools"]:
        function = {k: v for k, v in tool.items() if k != "input_schema"}
        function["parameters"] = tool["input_schema"]
        dest["tools"].append({"type": "function", **({"function": function} if chat else function)})
    choice = body.get("tool_choice")
    if not choice:
        return
    kind = choice["type"]
    if kind == "tool":
        name = {"name": choice["name"]}
        dest["tool_choice"] = {"type": "function", **({"function": name} if chat else name)}
    else:
        dest["tool_choice"] = "required" if kind == "any" else kind
    if "disable_parallel_tool_use" in choice:
        flag = choice["disable_parallel_tool_use"]
        # 非布尔值是预期被拒绝的用例，不能强制转换。
        dest["parallel_tool_calls"] = not flag if isinstance(flag, bool) else flag


def generation_body(protocol: str, body: dict, key: str, effort: str) -> dict:
    """构造单次生成请求，不修改复用的用例参数或上一次结果。"""
    params = dict(body)
    params.setdefault("stream", True)
    use_default = key not in _FIXED_EFFORT
    if use_default and effort != "auto" and "output_config" not in params and "thinking" not in params:
        params["output_config"] = {"effort": effort}
    if protocol == "anthropic":
        return params

    chat = protocol == "chat"
    target = {
        k: params[k]
        for k in ("model", "stream", "temperature", "top_p", "service_tier", "metadata", "foo_unknown_param")
        if k in params
    }
    if "max_tokens" in params:
        target["max_completion_tokens" if chat else "max_output_tokens"] = params["max_tokens"]
    messages = params.get("messages", [])
    if "system" in params:
        messages = [{"role": "system", "content": params["system"]}, *messages]
    target["messages" if chat else "input"] = list(_messages(messages, chat))
    if chat and target["stream"] is True:
        target["stream_options"] = {"include_usage": True}
    if "tools" in params:
        _tools(params, target, chat)
    output = params.get("output_config", {})
    if "effort" in output:
        if chat:
            target["reasoning_effort"] = output["effort"]
        else:
            target["reasoning"] = {"effort": output["effort"]}
    if "format" in output:
        schema = {"name": "order", "strict": True}
        if "schema" in output["format"]:
            schema["schema"] = output["format"]["schema"]
        if chat:
            target["response_format"] = {"type": "json_schema", "json_schema": schema}
        else:
            target["text"] = {"format": {"type": "json_schema", **schema}}
    return target
