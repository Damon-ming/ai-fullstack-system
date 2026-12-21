# app-server/src/com/damon/ming/ai/rag/constructor/config.py
"""Configuration contract for RAG section reconstruction."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, StrictStr, field_validator


class ConstructorConfig(BaseModel):
    """Formatting rules used when reconstructed sections are sent to the model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_label_template: StrictStr
    heading_label_template: StrictStr
    heading_separator: StrictStr

    @field_validator("source_label_template", "heading_label_template")
    @classmethod
    def _contains_value(cls, value: str) -> str:
        if "{value}" not in value:
            raise ValueError("必须是包含 {value} 的字符串")
        return value

    @field_validator("heading_separator")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("必须是非空字符串")
        return value

    @classmethod
    def from_mapping(cls, raw: Any) -> ConstructorConfig:
        """Validate the constructor section from the runtime YAML mapping."""
        if not isinstance(raw, dict):
            raise TypeError("constructor 配置必须是键值对象")
        return cls.model_validate(raw)
