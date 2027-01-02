# app-server/src/com/damon/ming/ai/inference/inference_router.py
"""按业务 role 路由到已装配的推理引擎。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from src.com.damon.ming.ai.inference.base_inference import (
    BaseInferenceService,
    InferenceParams,
    StreamToken,
    resolve_engine,
)
from src.com.damon.ming.ai.inference.config import InferenceConfig
from src.com.damon.ming.ai.inference.params import InferenceRoleParams


class InferenceRouter:
    """统一推理入口。引擎由启动配置装配；调用方只需声明 role。"""

    def __init__(
        self,
        roles: dict[str, InferenceRoleParams],
        engines: dict[str, BaseInferenceService],
    ):
        if not roles:
            raise ValueError("InferenceRouter 至少需要一个已配置 role")
        self._roles = dict(roles)
        self._engines = dict(engines)

    @classmethod
    def from_mapping(
        cls,
        raw: Any,
        *,
        base_url: str,
        engine_type: str,
    ) -> InferenceRouter:
        """解析配置并装配引擎，地址和引擎类型均由应用显式注入。"""
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url 必须是非空字符串")
        if not isinstance(engine_type, str) or not engine_type.strip():
            raise ValueError("engine_type 必须是非空字符串")
        config = InferenceConfig.from_mapping(raw)
        impl = resolve_engine(engine_type)
        engines: dict[str, BaseInferenceService] = {}
        for role_name, role in config.roles.items():
            engines[role_name] = impl(
                InferenceParams(
                    base_url=base_url,
                    timeout=(
                        float(role.request_timeout)
                        if role.request_timeout is not None
                        else None
                    ),
                    api_key=role.api_key,
                    extra=dict(config.engine_options),
                )
            )
        return cls(config.roles, engines)

    def get(self, role: str) -> RoleInference:
        """按配置名称获取推理入口，供动态角色使用。"""
        if role not in self._roles:
            raise ValueError(f"未配置推理 role: {role}")
        return RoleInference(self, role)

    def get_inference(self) -> RoleInference:
        """获取主回答模型的推理入口。"""
        return self.get("inference")

    def get_guardrail(self) -> RoleInference:
        """获取护栏模型的推理入口。"""
        return self.get("guardrail")

    def get_summary(self) -> RoleInference:
        """获取摘要模型的推理入口。"""
        return self.get("summary")

    def get_vision(self) -> RoleInference:
        """获取视觉模型的推理入口。"""
        return self.get("vision")

    def get_rewrite(self) -> RoleInference:
        """获取改写模型的推理入口。"""
        return self.get("rewrite")

    def _resolve(self, role: str) -> tuple[BaseInferenceService, str, dict[str, Any]]:
        try:
            entry = self._roles[role]
        except KeyError as exc:
            raise ValueError(f"未配置推理 role: {role}") from exc
        return self._engines[role], entry.model_name, dict(entry.options)

    async def generate(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        reason: bool = False,
        response_schema: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        request_timeout: float | None = None,
    ) -> str:
        engine, model_name, role_options = self._resolve(role)
        role_options.update(options or {})

        return await engine.text_generation(
            model_name=model_name,
            messages=messages,
            reason=reason,
            response_schema=response_schema,
            options=role_options,
            request_timeout=request_timeout,
        )

    def generate_sync(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        options: dict[str, Any] | None = None,
        request_timeout: float | None = None,
    ) -> str:
        """同步生成，供线程池内的同步调用方使用。"""
        engine, model_name, role_options = self._resolve(role)
        role_options.update(options or {})
        return engine.text_generation_sync(
            model_name=model_name,
            messages=messages,
            options=role_options,
            request_timeout=request_timeout,
        )

    async def stream(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        reason: bool = False,
        options: dict[str, Any] | None = None,
        request_timeout: float | None = None,
    ) -> AsyncGenerator[StreamToken, None]:
        engine, model_name, role_options = self._resolve(role)
        role_options.update(options or {})

        async with aclosing(
            engine.stream_generate(
                model_name=model_name,
                messages=messages,
                reason=reason,
                options=role_options,
                request_timeout=request_timeout,
            )
        ) as stream:
            async for token in stream:
                yield token


class RoleInference:
    """绑定角色的生成接口。"""

    def __init__(self, router: InferenceRouter, role: str):
        self._router = router
        self._role = role

    def options(self) -> dict[str, Any]:
        """返回该角色的默认生成参数副本。"""
        return self._router._resolve(self._role)[2]

    @property
    def model_name(self) -> str:
        """返回该角色配置的服务模型名。"""
        return self._router._roles[self._role].model_name

    @property
    def context_window(self) -> int:
        """返回该角色在 inference YAML 中配置的上下文窗口。"""
        return self._router._roles[self._role].max_model_len

    async def generate(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        return await self._router.generate(self._role, messages, **kwargs)

    def generate_sync(self, messages: list[dict[str, Any]], **kwargs: Any) -> str:
        """同步生成，供线程池内的同步调用方使用。"""
        return self._router.generate_sync(self._role, messages, **kwargs)

    async def stream(
        self, messages: list[dict[str, str]], **kwargs: Any
    ) -> AsyncGenerator[StreamToken, None]:
        async with aclosing(
            self._router.stream(self._role, messages, **kwargs)
        ) as stream:
            async for token in stream:
                yield token
