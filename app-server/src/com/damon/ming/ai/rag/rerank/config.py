# app-server/src/com/damon/ming/ai/rag/rerank/config.py
"""Reranker configuration owned and validated by the rerank module."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, StrictStr, field_validator
from src.com.damon.ming.ai.rag.rerank.params import RerankerParams


class RerankConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model_dir: StrictStr
    roles: dict[str, RerankerParams]

    @field_validator("model_dir")
    @classmethod
    def _non_empty_dir(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("RAG rerank.model_dir 必须是非空字符串")
        return value

    @field_validator("roles")
    @classmethod
    def _has_roles(cls, value: dict[str, RerankerParams]) -> dict[str, RerankerParams]:
        if not value:
            raise ValueError("RAG rerank 配置必须包含至少一个 role")
        return value

    @classmethod
    def from_mapping(cls, raw: Any) -> RerankConfig:
        if not isinstance(raw, dict):
            raise TypeError("RAG rerank 配置必须是键值对象")
        common = raw.get("common", {})
        if not isinstance(common, dict):
            raise TypeError("RAG rerank.common 必须是键值对象")
        if "score_threshold" not in common:
            raise ValueError("RAG rerank.common 缺少必填字段: score_threshold")
        raw_roles = raw.get("roles")
        if not isinstance(raw_roles, dict) or not raw_roles:
            raise ValueError("RAG rerank 配置缺少 roles")

        known_fields = set(RerankerParams.model_fields)
        roles: dict[str, RerankerParams] = {}
        for name, values in raw_roles.items():
            if not isinstance(values, dict):
                raise TypeError(f"重排器配置 '{name}' 必须是键值对象")
            merged_values = {**common, **values}
            base_kwargs = {
                key: value
                for key, value in merged_values.items()
                if key in known_fields
            }
            extra_kwargs = {
                key: value
                for key, value in merged_values.items()
                if key not in known_fields
            }
            roles[name] = RerankerParams.model_validate(
                {**base_kwargs, "extra": extra_kwargs}
            )
        return cls(model_dir=raw.get("model_dir"), roles=roles)
