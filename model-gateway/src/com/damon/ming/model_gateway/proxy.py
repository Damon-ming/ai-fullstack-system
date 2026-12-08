# model-gateway/src/com/damon/ming/model_gateway/proxy.py
"""model-gateway 的 OpenAI 兼容代理路由及转发实现。"""

import json
import logging
import time

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from src.com.damon.ming.model_gateway.error_schema import (
    GatewayErrorCode,
    GatewayErrorDetail,
    GatewayErrorResponse,
)
from src.com.damon.ming.model_gateway.upstream_error import map_upstream_error
from starlette.background import BackgroundTask

logger = logging.getLogger("gateway")

_MAX_BODY_SIZE = 10 * 1024 * 1024  # 10 MiB
DEFAULT_TIMEOUT_SECONDS = 12000  # 等待 vLLM 上游响应的超时
router = APIRouter()


class GatewayError(Exception):
    """可供 app-server 识别的网关错误。"""

    def __init__(self, status_code: int, code: GatewayErrorCode, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


# SECURITY: P1-25 网关无速率限制，单 key 可无限请求耗尽 GPU。
# 当前可接受：
#   - 仅 ai-network 内网可达，唯一调用方为 app-server（已有 slowapi 12 端点限速）
#   - vLLM 有 max_num_seqs 队列兜底，Ollama 单模型串行，不雪崩
#   - 拿到 upstream_key = 已突破容器/宿主机，此时限速亦无效
# 上公网 / 多租户前加 per-key 限速（slowapi 或 token bucket）。
def _extract_api_key(request: Request) -> str | None:
    """从 Authorization header 提取 Bearer token。"""
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


async def _read_request_body(request: Request) -> bytes:
    """在读取时限制请求体大小，避免超限请求先被完整缓冲到内存。"""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > _MAX_BODY_SIZE:
                raise GatewayError(413, "Gateway.BODY_TOO_LARGE", "请求体过大")
        except ValueError:
            raise GatewayError(
                400, "Gateway.INVALID_REQUEST", "无效的 Content-Length"
            ) from None

    chunks: list[bytes] = []
    total_size = 0
    async for chunk in request.stream():
        total_size += len(chunk)
        if total_size > _MAX_BODY_SIZE:
            raise GatewayError(413, "Gateway.BODY_TOO_LARGE", "请求体过大")
        chunks.append(chunk)
    return b"".join(chunks)


def _build_target_url(upstream_base: str, request: Request) -> str:
    target_url = f"{upstream_base}{request.url.path}"
    if request.url.query:
        target_url = f"{target_url}?{request.url.query}"
    return target_url


def _build_upstream_headers(request: Request, upstream_key: str) -> dict[str, str]:
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("content-length", None)
    headers.pop("authorization", None)
    headers["Authorization"] = f"Bearer {upstream_key}"
    return headers


def _is_stream_request(method: str, body: bytes) -> bool:
    if method != "POST" or not body:
        return False
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return False
    return isinstance(payload, dict) and payload.get("stream") is True


def _sse_error(code: GatewayErrorCode, message: str) -> bytes:
    payload = json.dumps(
        GatewayErrorResponse(
            error=GatewayErrorDetail(code=code, message=message)
        ).model_dump(),
        ensure_ascii=False,
    )
    return f"event: error\ndata: {payload}\n\n".encode()


def _take_sse_frame(buffer: bytearray) -> bytes | None:
    """从任意分块的字节流中取出一个完整 SSE 事件。"""
    boundaries = [(buffer.find(b"\n\n"), 2), (buffer.find(b"\r\n\r\n"), 4)]
    positions = [(index, length) for index, length in boundaries if index >= 0]
    if not positions:
        return None
    index, length = min(positions)
    frame = bytes(buffer[: index + length])
    del buffer[: index + length]
    return frame


def _normalize_sse_frame(frame: bytes) -> tuple[bytes, bool]:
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
    return _sse_error(code, message), True


def _filter_response_headers(headers: httpx.Headers) -> dict[str, str]:
    connection_tokens = {
        value.strip().lower()
        for value in headers.get("connection", "").split(",")
        if value.strip()
    }
    excluded_headers = {
        "connection",
        "content-encoding",
        "content-length",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    } | connection_tokens
    return {
        name: value
        for name, value in headers.items()
        if name.lower() not in excluded_headers
    }


async def _forward_stream(
    client: httpx.AsyncClient,
    request: Request,
    target_url: str,
    body: bytes,
    upstream_headers: dict[str, str],
    upstream_base: str,
) -> StreamingResponse:
    """建立上游流式响应，并透传状态、响应头和响应体。"""
    try:
        upstream_request = client.build_request(
            method=request.method,
            url=target_url,
            content=body,
            headers=upstream_headers,
            timeout=DEFAULT_TIMEOUT_SECONDS,
        )
        upstream_response = await client.send(upstream_request, stream=True)
    except httpx.TimeoutException as exc:
        logger.warning(
            "流式上游请求超时 | upstream=%s | path=%s | timeout_seconds=%s | error_type=%s",
            upstream_base,
            request.url.path,
            DEFAULT_TIMEOUT_SECONDS,
            type(exc).__name__,
        )
        raise GatewayError(504, "Gateway.TIMEOUT", "上游服务超时") from None
    except httpx.HTTPError as exc:
        logger.warning(
            "流式上游请求失败 | upstream=%s | error_type=%s",
            upstream_base,
            type(exc).__name__,
        )
        raise GatewayError(502, "Gateway.UPSTREAM_ERROR", "上游服务异常") from None

    if upstream_response.status_code >= 400:
        try:
            error_body = await upstream_response.aread()
            code, message = map_upstream_error(
                upstream_response.status_code, error_body
            )
        except httpx.HTTPError:
            raise GatewayError(
                502, "Gateway.UPSTREAM_ERROR", "上游错误读取失败"
            ) from None
        finally:
            await upstream_response.aclose()
        raise GatewayError(upstream_response.status_code, code, message)

    response_headers = _filter_response_headers(upstream_response.headers)
    is_sse_response = (
        "text/event-stream" in upstream_response.headers.get("content-type", "").lower()
    )

    async def stream_generator():
        pending = bytearray()
        try:
            try:
                async for chunk in upstream_response.aiter_bytes():
                    if not is_sse_response:
                        yield chunk
                        continue
                    pending.extend(chunk)
                    while (frame := _take_sse_frame(pending)) is not None:
                        normalized, is_error = _normalize_sse_frame(frame)
                        yield normalized
                        if is_error:
                            return
                if pending:
                    normalized, _ = _normalize_sse_frame(bytes(pending))
                    yield normalized
            except httpx.TimeoutException:
                logger.warning(
                    "流式上游读取超时 | upstream=%s | path=%s",
                    upstream_base,
                    request.url.path,
                )
                if is_sse_response:
                    yield _sse_error("Gateway.TIMEOUT", "上游服务响应超时，请重试")
            except httpx.HTTPError as exc:
                logger.warning(
                    "流式上游读取失败 | upstream=%s | error_type=%s",
                    upstream_base,
                    type(exc).__name__,
                )
                if is_sse_response:
                    yield _sse_error("Gateway.UPSTREAM_ERROR", "上游服务异常")
            except Exception:
                logger.exception(
                    "流式转发未知异常 | upstream=%s | path=%s",
                    upstream_base,
                    request.url.path,
                )
                if is_sse_response:
                    yield _sse_error("Gateway.INTERNAL_ERROR", "网关内部错误")
        finally:
            await upstream_response.aclose()

    return StreamingResponse(
        stream_generator(),
        status_code=upstream_response.status_code,
        headers=response_headers,
        background=BackgroundTask(upstream_response.aclose),
    )


async def _forward_buffered(
    client: httpx.AsyncClient,
    request: Request,
    target_url: str,
    body: bytes,
    upstream_headers: dict[str, str],
    upstream_base: str,
) -> Response:
    """转发普通请求，失败时返回合适的网关错误状态码。"""
    upstream_response: httpx.Response | None = None
    for attempt in range(2):
        started_at = time.monotonic()
        try:
            upstream_response = await client.request(
                method=request.method,
                url=target_url,
                content=body,
                headers=upstream_headers,
                timeout=DEFAULT_TIMEOUT_SECONDS,
            )
            break
        except httpx.ConnectError as exc:
            logger.warning(
                "上游连接失败 | upstream=%s | attempt=%s | error_type=%s",
                upstream_base,
                attempt + 1,
                type(exc).__name__,
            )
            if attempt == 0:
                continue
            raise GatewayError(502, "Gateway.UNAVAILABLE", "上游服务不可达") from None
        except httpx.TimeoutException as exc:
            logger.warning(
                "上游请求超时 | upstream=%s | path=%s | elapsed_seconds=%.1f | timeout_seconds=%s | error_type=%s",
                upstream_base,
                request.url.path,
                time.monotonic() - started_at,
                DEFAULT_TIMEOUT_SECONDS,
                type(exc).__name__,
            )
            raise GatewayError(504, "Gateway.TIMEOUT", "上游服务超时") from None
        except httpx.HTTPError as exc:
            logger.warning(
                "上游请求失败 | upstream=%s | error_type=%s",
                upstream_base,
                type(exc).__name__,
            )
            raise GatewayError(502, "Gateway.UPSTREAM_ERROR", "上游服务异常") from None

    if upstream_response is None:
        raise GatewayError(502, "Gateway.UPSTREAM_ERROR", "上游服务异常")

    if upstream_response.status_code >= 400:
        code, message = map_upstream_error(
            upstream_response.status_code, upstream_response.content
        )
        raise GatewayError(upstream_response.status_code, code, message)

    return Response(
        content=upstream_response.content,
        status_code=upstream_response.status_code,
        headers=_filter_response_headers(upstream_response.headers),
    )


@router.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
)
async def proxy(request: Request):
    """全路径透传代理。"""

    client = getattr(request.app.state, "gateway_http_client", None)
    if client is None:
        raise GatewayError(503, "Gateway.NOT_READY", "网关未就绪")

    api_key = _extract_api_key(request)
    gateway_config = request.app.state.gateway_config
    if not api_key or api_key not in gateway_config.routes:
        raise GatewayError(401, "Gateway.INVALID_API_KEY", "无效的 API key")

    route = gateway_config.routes[api_key]
    upstream_base = route["upstream"]
    target_url = _build_target_url(upstream_base, request)
    body = await _read_request_body(request)
    upstream_headers = _build_upstream_headers(request, route["upstream_key"])

    if _is_stream_request(request.method, body):
        return await _forward_stream(
            client,
            request,
            target_url,
            body,
            upstream_headers,
            upstream_base,
        )

    return await _forward_buffered(
        client,
        request,
        target_url,
        body,
        upstream_headers,
        upstream_base,
    )
