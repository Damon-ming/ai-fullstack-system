# app-server/src/com/damon/ming/ai/inference/inference_gateway.py
"""按业务 role 路由到已装配的推理引擎。"""

from __future__ import annotations

import asyncio
import time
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
from src.com.damon.ming.log import pin

logger = pin("InferenceGateway")


class InferenceGateway:
    """统一推理入口。引擎由启动配置装配；调用方只需声明 role。"""

    def __init__(
        self,
        roles: dict[str, InferenceRoleParams],
        engines: dict[str, BaseInferenceService],
        inference_semaphore: asyncio.Semaphore,
    ):
        if not roles:
            raise ValueError("InferenceGateway 至少需要一个已配置 role")
        self._roles = dict(roles)
        self._engines = dict(engines)
        self._inference_semaphore = inference_semaphore

    @classmethod
    def from_mapping(
        cls,
        raw: Any,
        *,
        base_url: str,
        engine_type: str,
    ) -> InferenceGateway:
        """解析配置并装配引擎，地址和引擎类型均由应用显式注入。"""
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url 必须是非空字符串")
        if not isinstance(engine_type, str) or not engine_type.strip():
            raise ValueError("engine_type 必须是非空字符串")
        config = InferenceConfig.from_mapping(raw)
        impl = resolve_engine(engine_type)
        engines: dict[str, BaseInferenceService] = {}
        for role in config.roles.values():
            if role.api_key not in engines:
                engines[role.api_key] = impl(
                    InferenceParams(
                        base_url=base_url,
                        timeout=float(config.timeout_seconds),
                        api_key=role.api_key,
                        extra=dict(config.engine_options),
                    )
                )
        return cls(config.roles, engines, asyncio.Semaphore(config.max_concurrency))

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

    def _resolve(self, role: str) -> tuple[BaseInferenceService, str, dict[str, Any]]:
        try:
            entry = self._roles[role]
        except KeyError as exc:
            raise ValueError(f"未配置推理 role: {role}") from exc
        return self._engines[entry.api_key], entry.model_name, dict(entry.options)

    async def generate(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        reason: bool = False,
        response_schema: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> str:
        engine, model_name, role_options = self._resolve(role)
        role_options.update(options or {})

        async def call() -> str:
            return await engine.text_generation(
                model_name=model_name,
                messages=messages,
                reason=reason,
                response_schema=response_schema,
                options=role_options,
            )

        timeout_seconds = self._roles[role].timeout_seconds
        started_at = time.monotonic()
        semaphore_acquired = False
        try:
            async with asyncio.timeout(timeout_seconds), self._inference_semaphore:
                semaphore_acquired = True
                return await call()
        except TimeoutError:
            logger.warning(
                "推理请求超时 | role=%s | timeout_seconds=%.1f | elapsed_seconds=%.1f | phase=%s",
                role,
                timeout_seconds,
                time.monotonic() - started_at,
                "upstream_request" if semaphore_acquired else "semaphore_wait",
            )
            raise

    async def stream(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        reason: bool = False,
        options: dict[str, Any] | None = None,
    ) -> AsyncGenerator[StreamToken, None]:
        engine, model_name, role_options = self._resolve(role)
        role_options.update(options or {})

        async with (
            asyncio.timeout(self._roles[role].timeout_seconds),
            self._inference_semaphore,
            aclosing(
                engine.stream_generate(
                    model_name=model_name,
                    messages=messages,
                    reason=reason,
                    options=role_options,
                )
            ) as stream,
        ):
            async for token in stream:
                yield token


class RoleInference:
    """绑定角色的生成接口。"""

    def __init__(self, gateway: InferenceGateway, role: str):
        self._gateway = gateway
        self._role = role

    def options(self) -> dict[str, Any]:
        """返回该角色的默认生成参数副本。"""
        return self._gateway._resolve(self._role)[2]

    def model_name(self) -> str:
        """返回该角色配置的服务模型名。"""
        return self._gateway._roles[self._role].model_name

    def context_window(self) -> int:
        """返回该角色在 inference YAML 中配置的上下文窗口。"""
        return self._gateway._roles[self._role].max_model_len

    async def generate(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        return await self._gateway.generate(self._role, messages, **kwargs)

    async def stream(
        self, messages: list[dict[str, str]], **kwargs: Any
    ) -> AsyncGenerator[StreamToken, None]:
        async with aclosing(
            self._gateway.stream(self._role, messages, **kwargs)
        ) as stream:
            async for token in stream:
                yield token
