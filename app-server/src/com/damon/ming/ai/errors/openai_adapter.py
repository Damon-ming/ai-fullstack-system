# app-server/src/com/damon/ming/ai/errors/openai_adapter.py
"""将 OpenAI SDK 异常转换为共享的 model-gateway 错误。"""

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError
from pydantic import ValidationError
from src.com.damon.ming.ai.errors.gateway_error import (
    GatewayErrorDetail,
    GatewayRequestError,
)


def from_openai_error(exc: APIError) -> GatewayRequestError:
    """统一 HTTP、SSE 与本地连接故障的错误码。"""
    if isinstance(exc, APITimeoutError):
        return GatewayRequestError("Gateway.TIMEOUT")
    if isinstance(exc, APIConnectionError):
        return GatewayRequestError("Gateway.UNAVAILABLE")
    if isinstance(exc, APIStatusError):
        try:
            response_body = exc.response.json()
        except ValueError:
            response_body = None
        error_body = (
            response_body.get("error") if isinstance(response_body, dict) else None
        )
    else:
        # OpenAI SDK 对 SSE error 事件抛异常时，body 已是内部 error 对象。
        error_body = getattr(exc, "body", None)
    try:
        detail = GatewayErrorDetail.model_validate(error_body)
    except ValidationError:
        return GatewayRequestError("Gateway.INTERNAL_ERROR")
    return GatewayRequestError(detail.code)
