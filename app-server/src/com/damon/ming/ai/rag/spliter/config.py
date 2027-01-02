"""Splitter configuration schema and YAML mapping parser."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SplitterConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_token_size: int = Field(gt=0, strict=True)
    chunk_overlap: int = Field(ge=0, strict=True)
    max_chunks_per_grouped_section: int = Field(gt=0, strict=True)
    max_chunks_per_heading_section: int = Field(gt=0, strict=True)
    # 语义分块：无表格的超长 section 先按句子 embedding 相似度断句，
    # 再合并到 chunk 预算内；false 时完全走原 TokenTextSplitter 路径。
    semantic_chunking: bool
    # 相邻句余弦相似度低于该阈值视为话题切换点。
    semantic_split_threshold: float = Field(gt=0.0, lt=1.0)
    # 单 section 句子数上限，超过则回退 token 硬切（控制索引耗时）。
    semantic_max_sentences: int = Field(gt=0, strict=True)

    @classmethod
    def from_mapping(cls, raw: Any) -> SplitterConfig:
        if not isinstance(raw, dict):
            raise TypeError("RAG splitter 配置必须是键值对象")
        data = dict(raw)
        if data.get("chunk_overlap") is None:
            data["chunk_overlap"] = 0
        return cls.model_validate(data)
