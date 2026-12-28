# app-server/src/com/damon/ming/ai/rag/thread_pools/config.py
"""Configuration contract for RAG-owned thread pools."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, field_validator


class RagThreadPoolConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    workers: dict[StrictStr, StrictInt]

    @field_validator("workers")
    @classmethod
    def _validate_workers(cls, value: dict[str, int]) -> dict[str, int]:
        if not value:
            raise ValueError("RAG thread_pools 配置必须是非空键值对象")
        for name, count in value.items():
            if not name.strip():
                raise ValueError("RAG 线程池名称必须是非空字符串")
            if count <= 0:
                raise ValueError(f"RAG 线程池 {name} 的 worker 数必须是正整数")
        missing = {"retrieval", "document", "rerank", "bm25", "vision"} - value.keys()
        if missing:
            raise ValueError(
                f"RAG thread_pools 缺少线程池: {', '.join(sorted(missing))}"
            )
        return value

    @classmethod
    def from_mapping(cls, raw: Any) -> RagThreadPoolConfig:
        if not isinstance(raw, dict):
            raise TypeError("RAG thread_pools 配置必须是非空键值对象")
        return cls.model_validate({"workers": raw})
