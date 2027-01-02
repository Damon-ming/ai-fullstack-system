"""改写模块配置 schema 和 YAML 映射解析。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 支持的改写角色名。
_REWRITE_ROLES = ("query_rewrite", "query_expand", "hyde")


@dataclass(frozen=True, kw_only=True)
class _RoleConfig:
    """单个改写角色的配置。"""

    prompt: str
    max_output_tokens: int


@dataclass(frozen=True, kw_only=True)
class RewriteConfig:
    """改写模块配置，持有三个角色的 prompt 和输出 token 上限。

    角色：
      - query_rewrite: 将原始 query 改写为检索友好表述
      - query_expand:  生成多个同义 query，按行输出
      - hyde:          生成假设性答案文档用于 dense embedding 检索
    """

    query_rewrite: _RoleConfig
    query_expand: _RoleConfig
    hyde: _RoleConfig

    def __post_init__(self) -> None:
        for role_name in _REWRITE_ROLES:
            role: _RoleConfig = getattr(self, role_name)
            if not isinstance(role.prompt, str) or not role.prompt.strip():
                raise ValueError(f"rewrite.roles.{role_name}.prompt 必须是非空字符串")
            if "{query}" not in role.prompt:
                raise ValueError(
                    f"rewrite.roles.{role_name}.prompt 必须包含 {{query}} 占位符"
                )
            if type(role.max_output_tokens) is not int or role.max_output_tokens <= 0:
                raise ValueError(
                    f"rewrite.roles.{role_name}.max_output_tokens 必须是正整数"
                )

    @classmethod
    def from_mapping(cls, roles: Any) -> RewriteConfig:
        """从 YAML 的 roles 段构造配置。"""
        if not isinstance(roles, dict):
            raise TypeError("rewrite.roles 配置必须是键值对象")
        kwargs: dict[str, _RoleConfig] = {}
        for role_name in _REWRITE_ROLES:
            raw = roles.get(role_name)
            if not isinstance(raw, dict):
                raise TypeError(f"rewrite.roles.{role_name} 必须是映射")
            kwargs[role_name] = _RoleConfig(
                prompt=raw.get("prompt"),
                max_output_tokens=raw.get("max_output_tokens"),
            )
        return cls(**kwargs)

    def get_prompt(self, role: str, query: str, **kwargs: Any) -> str:
        """返回格式化后的 prompt，替换 {query} 及其他占位符。"""
        if role not in _REWRITE_ROLES:
            raise ValueError(f"未知的改写角色: {role}")
        prompt: str = getattr(self, role).prompt
        return prompt.replace("{query}", query, 1).format(
            **{
                "query": query,
                **kwargs,
            }
        )

    def get_max_output_tokens(self, role: str) -> int:
        """返回指定角色的输出 token 上限。"""
        if role not in _REWRITE_ROLES:
            raise ValueError(f"未知的改写角色: {role}")
        return getattr(self, role).max_output_tokens
