"""Validated runtime parameters for RAG retrievers."""

from __future__ import annotations

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictStr,
    field_validator,
    model_validator,
)


class RetrieverRoleParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: StrictStr
    retrieve_top_k: int = Field(gt=0, strict=True)
    dense_top_k: int = Field(gt=0, strict=True)
    sparse_top_k: int = Field(gt=0, strict=True)
    dedup_by_section: bool = Field(strict=True)
    dense_weight: float = Field(ge=0, strict=True, allow_inf_nan=False)
    sparse_weight: float = Field(ge=0, strict=True, allow_inf_nan=False)
    fuse_k: int = Field(gt=0, strict=True)
    max_section_oversample_multiplier: int = Field(gt=0, strict=True)
    rrf_oversample_multiplier: int = Field(gt=0, strict=True)

    @field_validator("name")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("retriever role 名称不能为空")
        return value

    @model_validator(mode="after")
    def _weights_not_both_zero(self) -> RetrieverRoleParams:
        if self.dense_weight == 0 and self.sparse_weight == 0:
            raise ValueError("dense_weight 和 sparse_weight 不能同时为 0")
        return self
