# app-server/src/com/damon/ming/ai/summary/__init__.py
"""供 RAG 与文件摘要复用的文本摘要能力。"""

from typing import Any, Protocol

from src.com.damon.ming.ai.inference.inference_gateway import RoleInference
from src.com.damon.ming.ai.summary.config import SummaryConfig
from src.com.damon.ming.ai.summary.summary_service import SummaryService
from src.com.damon.ming.ai.summary.tokenizer import create_summary_tokenizer


class _SummaryAssemblyConfig(Protocol):
    tokenizer: dict[str, Any]
    pipeline: dict[str, Any]
    prompt: dict[str, Any]
    options: dict[str, Any]
    request_timeout: float


def create_summary_service(
    summary_inference: RoleInference,
    config: _SummaryAssemblyConfig,
) -> SummaryService:
    """根据摘要配置装配 tokenizer 和摘要服务。"""
    return SummaryService(
        tokenizer=create_summary_tokenizer(
            config.tokenizer, model_name=summary_inference.model_name
        ),
        summary_inference=summary_inference,
        config=SummaryConfig.from_mapping(config.pipeline, config.prompt),
        options=config.options,
        request_timeout=config.request_timeout,
    )


__all__ = ["SummaryConfig", "SummaryService", "create_summary_service"]
