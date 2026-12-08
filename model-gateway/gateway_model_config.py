"""model-gateway 的内部模型配置接口。"""

from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/v1/internal/model-config")
async def get_model_config(request: Request) -> dict:
    """返回 app-server 启动时使用的模型上下文窗口配置。"""
    return {"models": request.app.state.gateway_config.models}
