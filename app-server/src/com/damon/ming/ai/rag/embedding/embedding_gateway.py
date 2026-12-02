# app-server/src/com/damon/ming/ai/rag/embedding/embedding_gateway.py
"""按角色提供已配置的 embedding 服务。"""

from __future__ import annotations

from typing import Any

from src.com.damon.ming.ai.rag.embedding.BaseEmbeddingService import (
    BaseEmbeddingService,
)
from src.com.damon.ming.ai.rag.embedding.config import EmbeddingConfig
from src.com.damon.ming.ai.rag.embedding.params import EmbeddingRoleParams


class EmbeddingGateway:
    """统一 embedding 入口，按需实例化已配置的角色。"""

    def __init__(
        self,
        roles: dict[str, EmbeddingRoleParams],
    ) -> None:
        """保留已校验的角色参数，首次获取时再加载模型 tokenizer。"""
        self._roles = dict(roles)
        self._models: dict[str, BaseEmbeddingService] = {}

    @classmethod
    def from_mapping(
        cls,
        raw: Any,
        *,
        base_url: str,
    ) -> EmbeddingGateway:
        """解析 RAG embedding 配置并保存各角色的服务参数。"""
        config = EmbeddingConfig.from_mapping(
            raw,
            base_url=base_url,
        )
        return cls(config.roles)

    def get(self, role: str) -> BaseEmbeddingService:
        """首次访问时装配角色，后续调用复用同一实例。"""
        if role not in self._roles:
            raise ValueError(f"未配置 embedding role: {role}")
        if role not in self._models:
            from src.com.damon.ming.ai.rag.embedding.vllm_embedding import (
                VllmEmbedding,
            )

            params = self._roles[role]
            self._models[role] = VllmEmbedding(params.embedding, params.gateway)
        return self._models[role]

    def get_bge_m3(self) -> BaseEmbeddingService:
        return self.get("bge_m3")

    def get_qwen3_embedding_4b(self) -> BaseEmbeddingService:
        return self.get("qwen3_embedding_4b")
