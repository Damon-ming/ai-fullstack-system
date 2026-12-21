"""Runtime parameters for tokenizer implementations."""

from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    StrictStr,
    field_validator,
    model_validator,
)


class TokenizerParams(BaseModel):
    """Tokenizer 实例的参数基类。"""

    model_config = ConfigDict(frozen=True, extra="forbid")


class TiktokenTokenizerParams(TokenizerParams):
    """tiktoken 编码规则参数。"""

    encoding_name: StrictStr

    @field_validator("encoding_name")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("encoding_name 必须是非空字符串")
        return value


class HuggingFaceTokenizerParams(TokenizerParams):
    """本地 Hugging Face 模型 tokenizer 的目录。"""

    model_dir: StrictStr

    @field_validator("model_dir")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("model_dir 必须是非空字符串")
        return value


class JiebaTokenizerParams(TokenizerParams):
    """jieba 已解析的用户词典路径。"""

    user_dict_paths: tuple[StrictStr, ...] = ()

    @field_validator("user_dict_paths")
    @classmethod
    def _non_empty_paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for path in value:
            if not path.strip():
                raise ValueError("user_dict_paths 必须是非空路径字符串组成的元组")
        return value


class EmbeddingTokenizerParams(TokenizerParams):
    """包装 embedding 模型 tokenizer 时使用的名称。"""

    encoding_name: StrictStr

    @field_validator("encoding_name")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("encoding_name 必须是非空字符串")
        return value


class TokenizerRoleParams(BaseModel):
    """供装配器使用的引擎标识与已解析参数。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tokenizer_engine: Literal["tiktoken", "huggingface", "jieba"]
    params: Any

    @model_validator(mode="after")
    def _check_params_type(self) -> "TokenizerRoleParams":
        expected_type = {
            "tiktoken": TiktokenTokenizerParams,
            "huggingface": HuggingFaceTokenizerParams,
            "jieba": JiebaTokenizerParams,
        }[self.tokenizer_engine]
        if not isinstance(self.params, expected_type):
            raise TypeError(
                f"{self.tokenizer_engine} 必须使用 {expected_type.__name__}"
            )
        return self
