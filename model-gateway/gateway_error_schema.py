"""model-gateway 对外错误响应的数据结构。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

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
    """gateway 错误详情。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: GatewayErrorCode
    message: str


class GatewayErrorResponse(BaseModel):
    """gateway HTTP / SSE 共用的错误响应体。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    error: GatewayErrorDetail
