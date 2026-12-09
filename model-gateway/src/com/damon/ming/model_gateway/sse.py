"""网关 SSE 事件分帧、错误事件构造和上游错误转换。"""

import json

from src.com.damon.ming.model_gateway.error_schema import (
    GatewayErrorCode,
    GatewayErrorDetail,
    GatewayErrorResponse,
)
from src.com.damon.ming.model_gateway.upstream_error import map_upstream_error


def build_sse_error(code: GatewayErrorCode, message: str) -> bytes:
    payload = json.dumps(
        GatewayErrorResponse(
            error=GatewayErrorDetail(code=code, message=message)
        ).model_dump(),
        ensure_ascii=False,
    )
    return f"event: error\ndata: {payload}\n\n".encode()


def take_sse_frame(buffer: bytearray) -> bytes | None:
    """从任意分块的字节流中取出一个完整 SSE 事件。"""
    boundaries = [(buffer.find(b"\n\n"), 2), (buffer.find(b"\r\n\r\n"), 4)]
    positions = [(index, length) for index, length in boundaries if index >= 0]
    if not positions:
        return None
    index, length = min(positions)
    frame = bytes(buffer[: index + length])
    del buffer[: index + length]
    return frame


def normalize_sse_frame(frame: bytes) -> tuple[bytes, bool]:
    """只替换 vLLM 错误事件，普通 token 保持原样。"""
    lines = frame.decode("utf-8", errors="replace").splitlines()
    event_type = next(
        (line[6:].strip() for line in lines if line.startswith("event:")), ""
    )
    data = "\n".join(line[5:].lstrip() for line in lines if line.startswith("data:"))
    try:
        payload = json.loads(data)
    except ValueError:
        payload = None
    if event_type != "error" and not (isinstance(payload, dict) and "error" in payload):
        return frame, False
    code, message = map_upstream_error(200, data)
    return build_sse_error(code, message), True
