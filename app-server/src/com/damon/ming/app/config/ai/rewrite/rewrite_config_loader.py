# app-server/src/com/damon/ming/app/config/ai/rewrite/rewrite_config_loader.py
"""读取并缓存应用侧改写 YAML 配置。"""

import math
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from src.com.damon.ming.utils.yaml_loader import load_yaml

# 支持的改写角色名。
_REWRITE_ROLES = ("query_rewrite", "query_expand", "hyde")


class RewriteRuntimeConfig(BaseModel):
    """改写运行时配置。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    request_timeout: float = Field(gt=0, strict=True)
    max_concurrency: int = Field(gt=0, strict=True)
    options: dict[str, Any]
    roles: dict[str, Any]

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

    @field_validator("roles")
    @classmethod
    def _valid_roles(cls, value: dict[str, Any]) -> dict[str, Any]:
        for role_name in _REWRITE_ROLES:
            if role_name not in value:
                raise ValueError(f"roles.{role_name} 缺失")
            role = value[role_name]
            if not isinstance(role, dict):
                raise TypeError(f"roles.{role_name} 必须是映射")
            prompt = role.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError(f"roles.{role_name}.prompt 必须是非空字符串")
            if "{query}" not in prompt:
                raise ValueError(f"roles.{role_name}.prompt 必须包含 {{query}} 占位符")
            max_output_tokens = role.get("max_output_tokens")
            if type(max_output_tokens) is not int or max_output_tokens <= 0:
                raise ValueError(
                    f"roles.{role_name}.max_output_tokens 必须是正整数"
                )
        return value


class RewriteConfigLoader:
    def __init__(self) -> None:
        self._config_dir = Path(__file__).resolve().parent
        self._config: dict[str, Any] | None = None

    def load(self) -> RewriteRuntimeConfig:
        if self._config is None:
            self._config = load_yaml(self._config_dir)
        return RewriteRuntimeConfig.model_validate(self._config)
