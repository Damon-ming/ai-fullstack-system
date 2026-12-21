"""映射 tokenizer YAML，并转换为内部使用的参数对象。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator
from src.com.damon.ming.ai.rag.tokenizer.params import (
    HuggingFaceTokenizerParams,
    JiebaTokenizerParams,
    TiktokenTokenizerParams,
    TokenizerRoleParams,
)


class TokenizerConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    roles: dict[str, TokenizerRoleParams]

    @field_validator("roles")
    @classmethod
    def _has_roles(
        cls, value: dict[str, TokenizerRoleParams]
    ) -> dict[str, TokenizerRoleParams]:
        if not value:
            raise ValueError("RAG tokenizer 配置缺少 roles")
        return value

    @classmethod
    def from_mapping(cls, raw: Any) -> TokenizerConfig:
        if not isinstance(raw, dict):
            raise TypeError("RAG tokenizer 配置必须是键值对象")
        raw_roles = raw.get("roles")
        if not isinstance(raw_roles, dict) or not raw_roles:
            raise ValueError("RAG tokenizer 配置缺少 roles")
        roles: dict[str, TokenizerRoleParams] = {}
        for name, entry in raw_roles.items():
            if not isinstance(entry, dict):
                raise TypeError(f"分词器配置 '{name}' 必须是键值对象")
            engine = entry.get("tokenizer_engine")
            params = cls._parse_params(engine, entry.get("params", {}))
            roles[name] = TokenizerRoleParams(
                tokenizer_engine=engine,
                params=params,
            )
        return cls(roles=roles)

    @staticmethod
    def _parse_params(engine: Any, raw: Any) -> Any:
        if not isinstance(engine, str) or not engine.strip():
            raise ValueError("配置缺少有效的 tokenizer_engine 字段")
        if not isinstance(raw, dict):
            raise TypeError("分词器 params 必须是键值对象")
        if engine == "tiktoken":
            return TiktokenTokenizerParams.model_validate(
                {"encoding_name": raw.get("encoding_name")}
            )
        if engine == "huggingface":
            return HuggingFaceTokenizerParams.model_validate(
                {"model_dir": raw.get("model_dir")}
            )
        if engine == "jieba":
            return JiebaTokenizerParams.model_validate(
                {
                    "user_dict_paths": TokenizerConfig._discover_jieba_dict_paths(
                        raw.get("dicts_dir")
                    )
                }
            )
        raise ValueError(f"分词器引擎 '{engine}' 尚未配置对应的参数解析器")

    @staticmethod
    def _discover_jieba_dict_paths(location: Any) -> tuple[str, ...]:
        if location is None:
            return ()
        if not isinstance(location, str):
            raise TypeError("params.dicts_dir 必须是字符串")
        location = location.strip()
        if not location:
            return ()
        dicts_dir = Path(location)
        if not dicts_dir.is_absolute():
            raise ValueError("params.dicts_dir 必须由应用配置加载器解析为绝对路径")
        dicts_dir = dicts_dir.resolve()
        if not dicts_dir.is_dir():
            raise FileNotFoundError(f"词典目录不存在: {dicts_dir}")
        return tuple(
            str(path.resolve())
            for path in sorted(dicts_dir.glob("*.txt"))
            if path.is_file()
        )
