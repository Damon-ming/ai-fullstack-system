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

    @classmethod
    def from_mapping(cls, raw: Any) -> SplitterConfig:
        if not isinstance(raw, dict):
            raise TypeError("RAG splitter 配置必须是键值对象")
        data = dict(raw)
        if data.get("chunk_overlap") is None:
            data["chunk_overlap"] = 0
        return cls.model_validate(data)
