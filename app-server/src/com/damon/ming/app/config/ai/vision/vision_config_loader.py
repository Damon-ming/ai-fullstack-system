# app-server/src/com/damon/ming/app/config/ai/vision/vision_config_loader.py
"""读取并缓存应用侧 vision YAML 配置。"""

import math
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator
from src.com.damon.ming.utils.yaml_loader import load_yaml


class VisionRuntimeConfig(BaseModel):
    """视觉能力运行时配置：调用参数与图片描述提示词。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    request_timeout: float = Field(gt=0, strict=True)
    options: dict[str, Any]
    ocr_context_template: StrictStr
    prompt: StrictStr

    @field_validator("ocr_context_template")
    @classmethod
    def _has_ocr_placeholder(cls, value: str) -> str:
        if "{ocr_text}" not in value:
            raise ValueError("ocr_context_template 必须包含 {ocr_text}")
        return value

    @field_validator("options")
    @classmethod
    def _valid_options(cls, value: dict[str, Any]) -> dict[str, Any]:
        for field, lower, upper in (("temperature", 0, 2), ("top_p", 0, 1)):
            if field not in value:
                continue
            item = value[field]
            if (
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not math.isfinite(item)
                or not lower <= item <= upper
                or (field == "top_p" and item == 0)
            ):
                raise ValueError(f"options.{field} 超出有效数值范围")
        return value

    @field_validator("prompt")
    @classmethod
    def _non_empty_prompt(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt 必须是非空字符串")
        return value


class VisionConfigLoader:
    def __init__(self) -> None:
        self._config_dir = Path(__file__).resolve().parent
        self._config: dict[str, Any] | None = None

    def load(self) -> VisionRuntimeConfig:
        if self._config is None:
            self._config = load_yaml(self._config_dir / "vision-config.yaml")
        return VisionRuntimeConfig.model_validate(self._config)
