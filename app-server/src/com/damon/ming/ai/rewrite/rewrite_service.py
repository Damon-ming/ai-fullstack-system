# app-server/src/com/damon/ming/ai/rewrite/rewrite_service.py
"""
改写服务 —— 检索前置 LLM 预处理能力。

职责：
  - query 改写：将口语化/模糊 query 改写为检索友好表述
  - query 扩展：生成多个同义 query，按行输出
  - HyDE：生成假设性答案文档用于 dense embedding 检索

不持有线程池，纯 asyncio。

失败策略：
  - 改写/扩展失败或超时时降级返回原始 query，不阻塞检索链路
  - HyDE 失败或超时时返回空字符串，调用方判断为空则跳过 HyDE
  - CancelledError 始终向上传播
"""

import asyncio
import time
from typing import Any

from src.com.damon.ming.ai.inference.inference_router import RoleInference
from src.com.damon.ming.ai.rewrite.config import RewriteConfig
from src.com.damon.ming.log import pin

logger = pin("RewriteService")


class RewriteService:
    """检索前置 LLM 预处理服务，纯技术模块，不含业务逻辑。"""

    def __init__(
        self,
        rewrite_inference: RoleInference,
        config: RewriteConfig,
        options: dict[str, Any],
        request_timeout: float,
    ) -> None:
        self._inference = rewrite_inference
        self._config = config
        self._options = dict(options)
        self._request_timeout = request_timeout

    # ── 公开接口 ──────────────────────────────────────────────────────

    async def rewrite_query(self, query: str) -> str:
        """将原始 query 改写为检索友好表述；失败降级返回原始 query。"""
        result = await self._invoke(
            role="query_rewrite",
            query=query,
        )
        if result is None:
            logger.warning("query 改写降级，使用原始 query | query=%s", query[:80])
            return query
        return result.strip()

    async def expand_query(self, query: str, expand_count: int = 3) -> list[str]:
        """生成多个同义 query；失败降级返回 [原始 query]。"""
        result = await self._invoke(
            role="query_expand",
            query=query,
            expand_count=expand_count,
        )
        if result is None:
            logger.warning("query 扩展降级，使用原始 query | query=%s", query[:80])
            return [query]
        lines = [line.strip() for line in result.strip().splitlines() if line.strip()]
        if not lines:
            return [query]
        return lines

    async def generate_hyde(self, query: str) -> str:
        """生成假设性答案文档；失败降级返回空字符串。"""
        result = await self._invoke(
            role="hyde",
            query=query,
        )
        if result is None:
            logger.warning("HyDE 降级，跳过假设文档 | query=%s", query[:80])
            return ""
        return result.strip()

    # ── 私有：LLM 调用 ───────────────────────────────────────────────

    async def _invoke(
        self,
        *,
        role: str,
        query: str,
        **format_kwargs: Any,
    ) -> str | None:
        """调用 LLM 生成改写结果，返回 None 表示降级。"""
        prompt = self._config.get_prompt(role, query, **format_kwargs)
        max_output_tokens = self._config.get_max_output_tokens(role)
        messages = [{"role": "user", "content": prompt}]
        started_at = time.monotonic()
        try:
            content = await self._inference.generate(
                messages=messages,
                options={**self._options, "max_tokens": max_output_tokens},
                request_timeout=self._request_timeout,
            )
            elapsed = time.monotonic() - started_at
            logger.info(
                "改写请求完成 | role=%s | elapsed_seconds=%.1f | output_chars=%d",
                role,
                elapsed,
                len(content) if content else 0,
            )
            return content
        except asyncio.CancelledError:
            logger.warning("改写请求被取消 | role=%s", role)
            raise
        except Exception as e:
            logger.warning(
                "改写请求失败，降级 | role=%s | error_type=%s | error=%r | elapsed_seconds=%.1f",
                role,
                type(e).__name__,
                e,
                time.monotonic() - started_at,
            )
            return None
