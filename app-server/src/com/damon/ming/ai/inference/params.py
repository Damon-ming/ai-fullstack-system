# app-server/src/com/damon/ming/ai/inference/params.py
"""Internal role parameters used by inference routing and request budgets."""

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator


class InferenceRoleParams(BaseModel):
    """单个推理角色的连接身份与默认生成参数。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model_name: StrictStr
    api_key: StrictStr
    options: dict[str, Any] = Field(default_factory=dict)
    request_timeout: float | None = None
    max_model_len: int = Field(ge=2, strict=True)

    @field_validator("model_name", "api_key")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("必须是非空字符串")
        return value

    @field_validator("request_timeout")
    @classmethod
    def _positive_timeout(cls, value: float | None) -> float | None:
        if value is None:
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("必须是有限正数")
        if not math.isfinite(value) or value <= 0:
            raise ValueError("必须是有限正数")
        return float(value)

    @field_validator("options")
    @classmethod
    def _valid_options(cls, value: dict[str, Any]) -> dict[str, Any]:
        if "max_tokens" in value:
            max_tokens = value["max_tokens"]
            if type(max_tokens) is not int or max_tokens < 1:
                raise ValueError("options.max_tokens 必须是正整数")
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
