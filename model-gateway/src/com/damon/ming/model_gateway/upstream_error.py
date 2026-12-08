"""把上游模型错误转换为 gateway 的稳定错误码。"""

import json
from typing import Any

from src.com.damon.ming.model_gateway.error_schema import GatewayErrorCode


def _upstream_details(body: bytes | str) -> tuple[str, str]:
    try:
        payload: Any = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return "", ""
    if not isinstance(payload, dict):
        return "", ""
    error = payload.get("error", payload)
    if not isinstance(error, dict):
        return "", ""
    code = error.get("code")
    message = error.get("message")
    return (
        code.casefold() if isinstance(code, str) else "",
        message.casefold() if isinstance(message, str) else "",
    )


def map_upstream_error(
    status_code: int, body: bytes | str
) -> tuple[GatewayErrorCode, str]:
    """只识别有业务价值的错误；未知上游细节归为 MODEL_ERROR。"""
    code, message = _upstream_details(body)
    if (
        code == "context_length_exceeded"
        or "maximum context length" in message
        or "max_model_len" in message
        or ("prompt" in message and "too long" in message)
    ):
        return "Gateway.CONTEXT_LIMIT", "模型上下文长度超限"
    if status_code in {408, 504}:
        return "Gateway.TIMEOUT", "模型服务超时"
    if status_code == 429:
        return "Gateway.RATE_LIMITED", "模型服务请求过于频繁"
    if status_code in {400, 422}:
        return "Gateway.INVALID_REQUEST", "模型请求参数无效"
    if status_code == 503:
        return "Gateway.UNAVAILABLE", "模型服务不可用"
    return "Gateway.MODEL_ERROR", "模型服务异常"
