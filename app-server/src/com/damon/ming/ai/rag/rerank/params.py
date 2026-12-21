# app-server/src/com/damon/ming/ai/rag/rerank/params.py
"""Runtime parameters consumed by reranker implementations."""

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator


class RerankerParams(BaseModel):
    """Validated initialization parameters consumed by a reranker engine."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model_name: StrictStr
    top_k: int = Field(gt=0, strict=True)
    max_seq_len: int = Field(gt=0, strict=True)
    batch_size: int = Field(gt=0, strict=True)
    window_overlap: int = Field(ge=0, strict=True)
    max_windows_per_node: int = Field(gt=0, strict=True)
    include_heading: bool = Field(strict=True)
    heading_prefix_template: StrictStr
    engine: StrictStr
    score_threshold: float | None = None
    device: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("engine", "model_name")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("必须是非空字符串")
        return value

    @field_validator("heading_prefix_template")
    @classmethod
    def _has_heading_path(cls, value: str) -> str:
        if "{heading_path}" not in value:
            raise ValueError("必须是包含 {heading_path} 的字符串")
        return value

    @field_validator("score_threshold")
    @classmethod
    def _valid_threshold(cls, value: float | None) -> float | None:
        if value is None:
            return value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise ValueError("必须是有限数值或 None")
        if not 0 <= value <= 1:
            raise ValueError("必须在 [0, 1] 范围内")
        return float(value)
