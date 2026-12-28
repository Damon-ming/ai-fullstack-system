# app-server/src/com/damon/ming/ai/rag/embedding/params.py
"""Runtime parameters for embedding behavior and gateway access."""

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator


class EmbeddingParams(BaseModel):
    """Business and model parameters shared by embedding implementations."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model_name: StrictStr
    dimension: int = Field(gt=0, strict=True)
    max_model_len: int = Field(gt=0, strict=True)
    batch_size: int = Field(gt=0, strict=True)
    query_prefix: StrictStr
    passage_prefix: StrictStr
    cache_folder: str | None = None

    @field_validator("model_name")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("model_name 必须是非空字符串")
        return value


class EmbeddingGatewayParams(BaseModel):
    """Connection and authentication parameters for the embedding API."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: StrictStr
    api_key: StrictStr
    timeout_seconds: float = Field(gt=0, strict=True, allow_inf_nan=False)

    @field_validator("base_url", "api_key")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("必须是非空字符串")
        return value


class EmbeddingRoleParams(BaseModel):
    """同一角色的 embedding 业务参数和网关连接参数。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    embedding: EmbeddingParams
    gateway: EmbeddingGatewayParams


class HuggingFaceEmbeddingParams(EmbeddingParams):
    device: StrictStr
    concurrency: int = Field(gt=0, strict=True)
    normalize_embeddings: bool = Field(strict=True)

    @field_validator("device")
    @classmethod
    def _non_empty_device(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("device 必须是非空字符串")
        return value
