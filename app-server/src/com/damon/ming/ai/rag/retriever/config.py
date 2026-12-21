"""Retriever configuration schema and YAML mapping parser."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator
from src.com.damon.ming.ai.rag.retriever.params import RetrieverRoleParams


class RetrieverConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    roles: dict[str, RetrieverRoleParams]

    @field_validator("roles")
    @classmethod
    def _has_hybrid(
        cls, value: dict[str, RetrieverRoleParams]
    ) -> dict[str, RetrieverRoleParams]:
        if not value:
            raise ValueError("RAG retriever 配置缺少 roles")
        if "hybrid" not in value:
            raise ValueError("RAG retriever 配置缺少 hybrid role")
        return value

    @classmethod
    def from_mapping(cls, raw: Any) -> RetrieverConfig:
        if not isinstance(raw, dict):
            raise TypeError("RAG retriever 配置必须是键值对象")
        raw_roles = raw.get("roles")
        if not isinstance(raw_roles, dict) or not raw_roles:
            raise ValueError("RAG retriever 配置缺少 roles")

        roles: dict[str, RetrieverRoleParams] = {}
        for name, section in raw_roles.items():
            if not isinstance(section, dict):
                raise TypeError(f"检索器配置 '{name}' 必须是键值对象")
            params = section.get("params", {})
            if not isinstance(params, dict):
                raise TypeError(f"检索器配置 '{name}' 的 params 必须是键值对象")
            roles[name] = RetrieverRoleParams.model_validate(
                {
                    "name": name,
                    "retrieve_top_k": section.get("retrieve_top_k"),
                    "dense_top_k": section.get("dense_top_k"),
                    "sparse_top_k": section.get("sparse_top_k"),
                    "dedup_by_section": section.get("dedup_by_section"),
                    "dense_weight": section.get("dense_weight"),
                    "sparse_weight": section.get("sparse_weight"),
                    "fuse_k": section.get("fuse_k"),
                    "max_section_oversample_multiplier": params.get(
                        "max_section_oversample_multiplier"
                    ),
                    "rrf_oversample_multiplier": params.get(
                        "rrf_oversample_multiplier"
                    ),
                }
            )
        return cls(roles=roles)
