# model-gateway/src/com/damon/ming/model_gateway/gateway.py
"""
vLLM API Gateway —— 应用组装入口。

配置来源：/etc/gateway/gateway.yaml 和 /etc/gateway/models.yaml，运行时只读挂载。
"""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from src.com.damon.ming.model_gateway.config import load_gateway_config
from src.com.damon.ming.model_gateway.error_schema import (
    GatewayErrorDetail,
    GatewayErrorResponse,
)
from src.com.damon.ming.model_gateway.model_config import router as model_config_router
from src.com.damon.ming.model_gateway.proxy import DEFAULT_TIMEOUT_SECONDS, GatewayError
from src.com.damon.ming.model_gateway.proxy import router as proxy_router

_CONFIG_PATH = "/etc/gateway/gateway.yaml"
_MODEL_CONFIG_PATH = "/etc/gateway/models.yaml"

# 启动导入时读取并校验配置；配置错误时保持 fail-fast。
GATEWAY_CONFIG = load_gateway_config(_CONFIG_PATH, _MODEL_CONFIG_PATH)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时创建共享连接池，关闭时释放。"""
    client = httpx.AsyncClient(
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )
    app.state.gateway_http_client = client
    try:
        yield
    finally:
        app.state.gateway_http_client = None
        await client.aclose()


# SECURITY: P1-24 FastAPI 默认暴露 /docs (Swagger UI) + /redoc，泄露路由/schema/版本信息。
# 当前仅 ai-network 内网可达，风险可控。
# 上公网前：加 docs_url=None, redoc_url=None，并新增 /health 端点替换 healthcheck 探测。
app = FastAPI(title="vLLM Gateway", version="1.0", lifespan=lifespan)
app.state.gateway_config = GATEWAY_CONFIG


@app.exception_handler(GatewayError)
async def handle_gateway_error(_: Request, exc: GatewayError) -> JSONResponse:
    """返回简短稳定的错误 code，message 仅供日志和诊断使用。"""
    return JSONResponse(
        status_code=exc.status_code,
        content=GatewayErrorResponse(
            error=GatewayErrorDetail(code=exc.code, message=exc.message)
        ).model_dump(),
    )


# 先注册具体内部接口，再注册通配代理路由，避免代理路由截获内部路径。
app.include_router(model_config_router)
app.include_router(proxy_router)
