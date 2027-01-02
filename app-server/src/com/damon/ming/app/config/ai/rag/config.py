# app-server/src/com/damon/ming/app/config/ai/rag/config.py
"""加载 RAG YAML，并解析应用侧请求预算与提示词配置。"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator
from src.com.damon.ming.utils.yaml_loader import load_yaml


class RagPromptConfig(BaseModel):
    """rag.prompt 段：标签、系统提示词和参考上下文摘要提示词。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ref_label: StrictStr
    query_label: StrictStr
    context_summary_prompt: StrictStr
    system_prompt: StrictStr

    @field_validator(
        "ref_label",
        "query_label",
        "context_summary_prompt",
        "system_prompt",
    )
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("必须是非空字符串")
        return value

    @field_validator("context_summary_prompt")
    @classmethod
    def _has_max_tokens_placeholder(cls, value: str) -> str:
        if "{max_tokens}" not in value:
            raise ValueError("必须包含 {max_tokens}")
        return value


class RagRoleParams(BaseModel):
    """RAG 流程中某个推理角色的调用参数。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_timeout: float = Field(gt=0, strict=True)
    options: dict[str, Any]

    @field_validator("options")
    @classmethod
    def _valid_options(cls, value: dict[str, Any]) -> dict[str, Any]:
        for field, lower, upper in (("temperature", 0, 2), ("top_p", 0, 1)):
            if field not in value:
                continue
            item = value[field]
            if (
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not math.isfinite(item)
                or not lower <= item <= upper
                or (field == "top_p" and item == 0)
            ):
                raise ValueError(f"options.{field} 超出有效数值范围")
        return value


class RagRewriteConfig(BaseModel):
    """rag.rewrite 段：query 改写开关。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool


class RagConfig(BaseModel):
    """rag 段。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    execution_timeout: float = Field(gt=0, strict=True)
    context_max_tokens: int = Field(gt=0, strict=True)
    max_concurrency: int = Field(gt=0, strict=True)
    retry_ms: int = Field(ge=0, strict=True)
    query_max_chars: int = Field(gt=0, strict=True)
    inference: RagRoleParams
    guardrail: RagRoleParams
    rewrite: RagRewriteConfig
    prompt: RagPromptConfig

    @classmethod
    def from_mapping(cls, rag: Any) -> RagConfig:
        if not isinstance(rag, dict):
            raise TypeError("运行时配置缺少 rag 段")
        return cls.model_validate(rag)


class RagConfigLoader:
    """加载一层模块引用，展开显式提供的变量，缓存配置字典。"""

    def __init__(
        self,
        *,
        variables: dict[str, str] | None = None,
        deferred_variables: set[str] | None = None,
    ) -> None:
        self._config_dir = Path(__file__).resolve().parent
        self._variables = dict(variables or {})
        self._deferred_variables = frozenset(deferred_variables or ())
        self._config: dict[str, Any] | None = None

    def load(self) -> dict[str, Any]:
        """展开入口和 include 的变量，解析资源路径；字段语义由各使用方校验。"""
        if self._config is None:
            raw = load_yaml(self._config_dir)
            raw = self._expand_variables(raw, "root")
            raw["modules"] = self._load_modules(raw.get("modules"))
            self._config = raw
        return self._config

    def _expand_variables(self, value: Any, location: str) -> Any:
        if isinstance(value, dict):
            return {
                key: self._expand_variables(item, f"{location}.{key}")
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [
                self._expand_variables(item, f"{location}[{index}]")
                for index, item in enumerate(value)
            ]
        if not isinstance(value, str):
            return value

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name in self._deferred_variables:
                return match.group(0)
            if name not in self._variables:
                raise ValueError(f"RAG 配置变量 '{name}' 未提供 | path={location}")
            replacement = self._variables[name]
            if not isinstance(replacement, str) or not replacement.strip():
                raise ValueError(
                    f"RAG 配置变量 '{name}' 必须是非空字符串 | path={location}"
                )
            return replacement

        return re.sub(r"\$\{([^{}]+)\}", replace, value)

    def _load_modules(self, raw: Any) -> dict[str, dict[str, Any]]:
        if not isinstance(raw, dict) or not raw:
            raise TypeError("RAG 配置缺少有效的 modules 段")
        modules: dict[str, dict[str, Any]] = {}
        for name, reference in raw.items():
            if not isinstance(reference, dict) or set(reference) != {"include"}:
                raise ValueError(f"modules.{name} 必须只声明 include 文件路径")
            location = reference["include"]
            if not isinstance(location, str) or not location.strip():
                raise ValueError(f"modules.{name}.include 必须是非空字符串")
            path = Path(location)
            if path.is_absolute() or path.suffix.lower() not in {".yaml", ".yml"}:
                raise ValueError(f"modules.{name}.include 必须是相对 YAML 文件路径")
            module_path = self._config_dir / path
            module = load_yaml(module_path)
            if "include" in module:
                raise ValueError(f"modules.{name} 不支持嵌套 include")
            module = self._expand_variables(module, f"root.modules.{name}")
            if name == "tokenizer":
                self._resolve_tokenizer_dict_paths(module, module_path.parent)
            modules[name] = module
        return modules

    @staticmethod
    def _resolve_tokenizer_dict_paths(module: dict[str, Any], config_dir: Path) -> None:
        """业务词典的相对路径以 tokenizer YAML 所在目录为基准。"""
        roles = module.get("roles")
        if not isinstance(roles, dict):
            return
        for role in roles.values():
            if not isinstance(role, dict) or role.get("tokenizer_engine") != "jieba":
                continue
            params = role.get("params")
            if not isinstance(params, dict):
                continue
            location = params.get("dicts_dir")
            if not isinstance(location, str) or not location.strip():
                continue
            path = Path(location.strip())
            if not path.is_absolute():
                path = config_dir / path
            params["dicts_dir"] = str(path.resolve())

    def get_rag_config(self) -> dict[str, Any]:
        return self._get_section("rag")

    def get_modules_config(self) -> dict[str, Any]:
        return self._get_section("modules")

    def get_embedding_config(self) -> dict[str, Any]:
        return self._get_section("modules", "embedding")

    def _get_section(self, *path: str) -> dict[str, Any]:
        section = self.load()
        for index, name in enumerate(path):
            value = section.get(name)
            if not isinstance(value, dict):
                location = ".".join(path[: index + 1])
                raise TypeError(f"RAG 配置缺少有效的 {location} 段")
            section = value
        return section
