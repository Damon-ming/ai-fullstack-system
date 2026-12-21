"""解析 embedding YAML，组合各角色的业务参数与网关参数。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator
from src.com.damon.ming.ai.rag.embedding.params import (
    EmbeddingGatewayParams,
    EmbeddingParams,
    EmbeddingRoleParams,
)


class EmbeddingConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    roles: dict[str, EmbeddingRoleParams]

    @field_validator("roles")
    @classmethod
    def _has_roles(
        cls, value: dict[str, EmbeddingRoleParams]
    ) -> dict[str, EmbeddingRoleParams]:
        if not value:
            raise ValueError("RAG embedding 配置缺少 roles")
        return value

    @classmethod
    def from_mapping(
        cls,
        raw: Any,
        *,
        base_url: str,
    ) -> EmbeddingConfig:
        """解析 YAML 的缓存目录和角色配置，注入应用提供的网关地址。"""
        if not isinstance(raw, dict):
            raise TypeError("RAG embedding 配置必须是 YAML 对象")
        cache_folder = raw.get("cache_folder")
        if not isinstance(cache_folder, str) or not cache_folder.strip():
            raise ValueError("RAG embedding.cache_folder 必须是非空字符串")
        transport = raw.get("transport")
        if not isinstance(transport, dict):
            raise TypeError("Embedding 配置缺少 transport")
        roles_raw = raw.get("roles")
        if not isinstance(roles_raw, dict) or not roles_raw:
            raise ValueError("RAG embedding 配置缺少 roles")

        roles: dict[str, EmbeddingRoleParams] = {}
        for role, entry in roles_raw.items():
            if not isinstance(entry, dict):
                raise TypeError(f"Embedding role '{role}' 配置必须是 YAML 对象")
            roles[role] = EmbeddingRoleParams(
                embedding=EmbeddingParams.model_validate(
                    {
                        "model_name": entry.get("model_name"),
                        "dimension": entry.get("dimension"),
                        "max_model_len": entry.get("max_model_len"),
                        "batch_size": entry.get("batch_size"),
                        "query_prefix": entry.get("query_prefix", ""),
                        "passage_prefix": entry.get("passage_prefix", ""),
                        "cache_folder": cache_folder,
                    }
                ),
                gateway=EmbeddingGatewayParams.model_validate(
                    {
                        "base_url": base_url,
                        "api_key": entry.get("api_key"),
                        "timeout_seconds": transport.get("timeout_seconds"),
                    }
                ),
            )
        return cls(roles=roles)
