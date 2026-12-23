"""视觉模型能力装配。"""

from typing import Any, Protocol

from src.com.damon.ming.ai.inference.inference_gateway import RoleInference
from src.com.damon.ming.ai.vision.vision_service import VisionService


class _VisionConfig(Protocol):
    request_timeout: float
    options: dict[str, Any]
    prompt: str
    ocr_context_template: str


def create_vision_service(
    vision_inference: RoleInference,
    config: _VisionConfig,
) -> VisionService:
    """根据 vision 配置和推理入口装配视觉能力。"""
    return VisionService(
        inference=vision_inference,
        request_timeout=config.request_timeout,
        options=dict(config.options),
        prompt=config.prompt,
        ocr_context_template=config.ocr_context_template,
    )


__all__ = ["VisionService", "create_vision_service"]
