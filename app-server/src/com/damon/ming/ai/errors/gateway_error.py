# app-server/src/com/damon/ming/ai/errors/gateway_error.py
"""app-server 对 model-gateway 错误的内部表示。"""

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
    """gateway 返回的 error 对象。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: GatewayErrorCode
    message: str


class GatewayRequestError(RuntimeError):
    """app-server 调用 model-gateway 时得到的统一错误。"""

    def __init__(self, code: GatewayErrorCode):
        super().__init__(f"model-gateway error: code={code}")
        self.code = code
