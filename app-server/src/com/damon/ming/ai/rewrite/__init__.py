# app-server/src/com/damon/ming/ai/rewrite/__init__.py
"""检索前置 LLM 预处理能力 —— query 改写 / 扩展 / HyDE。"""

from typing import Any, Protocol

from src.com.damon.ming.ai.inference.inference_router import RoleInference
from src.com.damon.ming.ai.rewrite.config import RewriteConfig
from src.com.damon.ming.ai.rewrite.rewrite_service import RewriteService


class _RewriteAssemblyConfig(Protocol):
    request_timeout: float
    options: dict[str, Any]
    roles: dict[str, Any]


def create_rewrite_service(
    rewrite_inference: RoleInference,
    config: _RewriteAssemblyConfig,
) -> RewriteService:
    """根据改写配置装配服务。"""
    return RewriteService(
        rewrite_inference=rewrite_inference,
        config=RewriteConfig.from_mapping(config.roles),
        options=config.options,
        request_timeout=config.request_timeout,
    )


__all__ = ["RewriteConfig", "RewriteService", "create_rewrite_service"]
