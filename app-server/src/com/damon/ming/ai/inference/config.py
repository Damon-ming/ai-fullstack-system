# app-server/src/com/damon/ming/ai/inference/config.py

"""映射 inference YAML 并构造内部角色参数。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from src.com.damon.ming.ai.inference.params import InferenceRoleParams


class InferenceConfig(BaseModel):
    """推理配置：引擎选项、模型配置读取超时与各 role 身份。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    read_model_config_timeout: float = Field(gt=0, strict=True)
    engine_options: dict[str, Any] = Field(default_factory=dict)
    roles: dict[str, InferenceRoleParams]

    @classmethod
    def from_mapping(cls, raw: Any) -> InferenceConfig:
        if not isinstance(raw, dict):
            raise TypeError("推理配置必须是 YAML 对象")
        return cls.model_validate(raw)
