# app-server/src/com/damon/ming/ai/gateway_error.py
"""app-server 对 model-gateway 错误的内部表示。"""

from typing import Literal

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError
from pydantic import BaseModel, ConfigDict, ValidationError

GatewayErrorCode = Literal[
    "Gateway.BODY_TOO_LARGE",
    "Gateway.CONTEXT_LIMIT",
    "Gateway.INTERNAL_ERROR",
    "Gateway.INVALID_API_KEY",
    "Gateway.INVALID_REQUEST",
    "Gateway.MODEL_ERROR",
    "Gateway.NOT_READY",
    "Gateway.RATE_LIMITED",
    "Gateway.TIMEOUT",
    "Gateway.UNAVAILABLE",
    "Gateway.UPSTREAM_ERROR",
]


class GatewayErrorDetail(BaseModel):
    """gateway 返回的 error 对象。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: GatewayErrorCode
    message: str


class GatewayRequestError(RuntimeError):
    """app-server 调用 model-gateway 时得到的统一错误。"""

    def __init__(self, code: GatewayErrorCode):
        super().__init__(f"model-gateway error: code={code}")
        self.code = code


def from_openai_error(exc: APIError) -> GatewayRequestError:
    """把 HTTP、SSE 与本地连接故障统一成内部 gateway code。"""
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
