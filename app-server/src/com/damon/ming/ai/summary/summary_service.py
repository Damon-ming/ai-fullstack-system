# app-server/src/com/damon/ming/ai/summary/summary_service.py
"""
摘要服务 —— 封装所有 LLM 摘要压缩能力，与 reconstruction 解耦。

职责：
  - 单文本摘要（含分段和容错）
  - 不持有线程池，纯 asyncio 并发

取消策略：
  - 不感知取消——由上层 RagChoreographer 通过 asyncio.CancelledError 统一处理
  - run_summary 中的 await 点被 CancelledError 自然中断
  - 中断时直接抛弃所有中间结果（副本、压缩文本等），不做任何保存/恢复
"""

import asyncio
import time
from math import floor
from typing import Any

from src.com.damon.ming.ai.errors.gateway_error import GatewayRequestError
from src.com.damon.ming.ai.inference.inference_gateway import RoleInference
from src.com.damon.ming.ai.summary.config import SummaryConfig
from src.com.damon.ming.ai.summary.summary_segmenter import (
    SummarySegment,
    SummarySegmenter,
)
from src.com.damon.ming.ai.summary.tokenizer import SummaryTokenizer
from src.com.damon.ming.log import pin

logger = pin("SummaryService")


class SummaryService:
    """摘要压缩服务，纯技术模块，不含业务逻辑。"""

    def __init__(
        self,
        tokenizer: SummaryTokenizer,
        summary_inference: RoleInference,
        config: SummaryConfig,
        options: dict[str, Any],
        request_timeout: float,
    ):
        self.tokenizer = tokenizer
        self.summary_inference = summary_inference
        self.config = config
        self._options = dict(options)
        self._request_timeout = request_timeout
        self.segmenter = SummarySegmenter(
            tokenizer=tokenizer,
            context_message_template=config.context_message_template,
            context_overlap_ratio=config.context_overlap_ratio,
        )

    # ── 公开接口 ──────────────────────────────────────────────────────

    async def run_summary(
        self,
        text: str,
        max_tokens: int,
        *,
        final_prompt_template: str,
    ) -> str:
        """单文本摘要压缩。超长自动分段，失败降级硬截断。"""
        if max_tokens <= 0:
            raise ValueError("摘要输出目标 max_tokens 必须大于 0")
        if (
            not isinstance(final_prompt_template, str)
            or not final_prompt_template.strip()
        ):
            raise ValueError("最终摘要提示词必须是非空字符串")
        if "{max_tokens}" not in final_prompt_template:
            raise ValueError("最终摘要提示词必须包含 {max_tokens}")

        requested_max_tokens = max_tokens
        max_tokens = self._fit_output_budget(
            max_tokens, final_prompt_template=final_prompt_template
        )
        if max_tokens < requested_max_tokens:
            logger.warning(
                "摘要输出目标超过模型上下文可用上限，已自动调整 | requested=%d | effective=%d | model_context_tokens=%d",
                requested_max_tokens,
                max_tokens,
                self.summary_inference.context_window,
            )

        num_ctx = self.summary_inference.context_window
        prompt_tokens = self.tokenizer.count_tokens(
            self._build_system_prompt(
                max_tokens,
                final_summary=True,
                final_prompt_template=final_prompt_template,
            )
        )
        margin_ratio = self.config.context_margin_ratio or 0.0
        input_limit = self._input_limit(
            max_tokens,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )
        text_tokens = self.tokenizer.count_tokens(text)
        pipeline = "segmented" if text_tokens > input_limit else "single"
        logger.info(
            "摘要任务开始 | pipeline=%s | input_chars=%d | input_tokens=%d | "
            "model_context_tokens=%d | final_input_limit=%d | final_output_budget=%d",
            pipeline,
            len(text),
            text_tokens,
            num_ctx,
            input_limit,
            max_tokens,
        )

        if input_limit < self.config.min_input_tokens:
            logger.warning(
                "摘要模型窗口不足，降级到硬截断 | 窗口=%d | 提示词=%d | 输出目标=%d | "
                "输入上限=%d | 最低输入=%d | 余量比例=%.2f%%",
                num_ctx,
                prompt_tokens,
                max_tokens,
                input_limit,
                self.config.min_input_tokens,
                margin_ratio * 100,
            )
            return self.truncate_by_token(text, max_tokens)

        if text_tokens > input_limit:
            return await self._run_segmented_summary(
                text,
                max_tokens,
                final_prompt_template=final_prompt_template,
            )

        return await self._run_single_summary(
            text,
            max_tokens,
            fallback_to_truncated_input=self.config.fallback_to_truncated_input,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )

    def _fit_output_budget(
        self, requested_tokens: int, *, final_prompt_template: str
    ) -> int:
        """将输出目标限制在模型窗口内，并为提示词和最低输入预算留空间。"""
        upper = min(requested_tokens, self.summary_inference.context_window)
        lower = 1
        best = 0

        while lower <= upper:
            candidate = (lower + upper) // 2
            if (
                self._input_limit(
                    candidate,
                    final_summary=True,
                    final_prompt_template=final_prompt_template,
                )
                >= self.config.min_input_tokens
            ):
                best = candidate
                lower = candidate + 1
            else:
                upper = candidate - 1

        # 即使提示词本身已占满模型窗口，也保持正数输出预算，让既有的窗口不足
        # 降级路径处理该请求，而不是把无效的 0 传给推理接口。
        return max(best, 1)

    def truncate_by_token(self, text: str, max_tokens: int) -> str:
        """二分法按 token 截断文本: 按 token 上限截取原文前缀，避免 token decode 切断 UTF-8 字符。"""
        if self.tokenizer.count_tokens(text) <= max_tokens:
            return text

        start, end = 0, len(text)
        best_end = 0
        while start <= end:
            middle = (start + end) // 2
            if self.tokenizer.count_tokens(text[:middle]) <= max_tokens:
                best_end = middle
                start = middle + 1
            else:
                end = middle - 1

        # 极小 token 上限可能连一个完整 Unicode 字符都容不下，优先保留字符完整性。
        if best_end == 0 and text:
            return text[0]
        return text[:best_end]

    # ── 私有：摘要实现 ────────────────────────────────────────────────

    def _build_system_prompt(
        self,
        max_tokens: int,
        *,
        final_summary: bool = False,
        final_prompt_template: str | None = None,
    ) -> str:
        if not final_summary:
            template = self.config.segment_summary_prompt
        else:
            template = final_prompt_template
            if not isinstance(template, str) or not template.strip():
                raise ValueError("最终摘要提示词必须是非空字符串")
        return template.replace("{max_tokens}", str(max_tokens), 1)

    def _input_limit(
        self,
        output_tokens: int,
        *,
        final_summary: bool = False,
        final_prompt_template: str | None = None,
    ) -> int:
        """扣除输出、系统提示词及安全余量后的 user 消息预算。"""
        window = self.summary_inference.context_window
        margin = self.config.context_margin_ratio or 0.0
        return floor((window - output_tokens) / (1 + margin)) - (
            self.tokenizer.count_tokens(
                self._build_system_prompt(
                    output_tokens,
                    final_summary=final_summary,
                    final_prompt_template=final_prompt_template,
                )
            )
        )

    def _build_messages(
        self,
        text: str,
        max_tokens: int,
        context: str = "",
        *,
        final_summary: bool = False,
        final_prompt_template: str | None = None,
    ) -> list[dict[str, str]]:
        user_content = self._build_user_content(text, context)
        return [
            {
                "role": "system",
                "content": self._build_system_prompt(
                    max_tokens,
                    final_summary=final_summary,
                    final_prompt_template=final_prompt_template,
                ),
            },
            {"role": "user", "content": user_content},
        ]

    def _build_user_content(self, text: str, context: str = "") -> str:
        if not context:
            return text
        return self.segmenter.build_context_message(text, context)

    async def _run_single_summary(
        self,
        text: str,
        max_tokens: int,
        *,
        context: str = "",
        fallback_to_truncated_input: bool,
        final_summary: bool = False,
        final_prompt_template: str | None = None,
    ) -> str:
        """单段摘要，带容错降级。"""
        messages = self._build_messages(
            text,
            max_tokens,
            context,
            final_summary=final_summary,
            final_prompt_template=final_prompt_template,
        )
        started_at = time.monotonic()
        input_tokens = self.tokenizer.count_tokens(
            self._build_user_content(text, context)
        )
        logger.info(
            "单段摘要请求开始 | input_tokens=%d | output_budget=%d",
            input_tokens,
            max_tokens,
        )
        # max_tokens 为 vLLM OpenAI 兼容接口的输出上限参数。
        # 目标值覆盖角色默认值，保证摘要长度受调用方控制。
        try:
            summary = await self.summary_inference.generate(
                messages=messages,
                options={**self._options, "max_tokens": max_tokens},
                request_timeout=self._request_timeout,
            )
            logger.info(
                "单段摘要请求完成 | input_tokens=%d | output_budget=%d | "
                "elapsed_seconds=%.1f | output_tokens=%d",
                input_tokens,
                max_tokens,
                time.monotonic() - started_at,
                self.tokenizer.count_tokens(summary),
            )
            return self.truncate_by_token(summary, max_tokens)
        except asyncio.CancelledError:
            logger.warning("_run_single_summary | 摘要生成被取消")
            raise
        except Exception as e:
            error_details = (
                f"exception_type={type(e).__name__} error={e!r} "
                f"elapsed_seconds={time.monotonic() - started_at:.1f} "
                f"input_tokens={input_tokens} output_budget={max_tokens}"
            )
            if isinstance(e, GatewayRequestError) and e.code == "Gateway.CONTEXT_LIMIT":
                if fallback_to_truncated_input:
                    logger.warning(
                        "摘要后端返回上下文超限，直接硬截断 | %s",
                        error_details,
                    )
                else:
                    logger.warning(
                        "摘要后端返回上下文超限，交由分段结果收集器兜底 | %s",
                        error_details,
                    )
            else:
                if fallback_to_truncated_input:
                    logger.warning(
                        "摘要生成失败，降级到硬截断 | %s",
                        error_details,
                    )
                else:
                    logger.warning(
                        "摘要生成失败，交由分段结果收集器兜底 | %s",
                        error_details,
                    )
            if not fallback_to_truncated_input:
                raise
            return self.truncate_by_token(text, max_tokens)

    async def _run_segmented_summary(
        self,
        text: str,
        max_tokens: int,
        *,
        final_prompt_template: str,
    ) -> str:
        """分层摘要：中间层先保留更多内容，再逐层压到最终输入窗口。"""
        final_input_limit = self._input_limit(
            max_tokens,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )
        current_text = text
        level = 0

        while self.tokenizer.count_tokens(current_text) > final_input_limit:
            level += 1
            input_tokens = self.tokenizer.count_tokens(current_text)
            # 每层至少压缩一半；中间结果最多达到最终输入窗口的两倍，
            # 避免大上下文模型一次生成数万 token，导致 72B 摘要请求长时间不结束。
            aggregate_output_budget = min(
                (input_tokens + 1) // 2,
                final_input_limit * 2,
            )
            if aggregate_output_budget <= 0 or aggregate_output_budget >= input_tokens:
                logger.warning("分层摘要预算无法继续收敛，降级到原文截断")
                return self.truncate_by_token(current_text, max_tokens)

            logger.info(
                "执行分层摘要 | level=%d | 输入tokens=%d | 中间结果预算=%d | "
                "最终输入上限=%d | 最终输出目标=%d",
                level,
                input_tokens,
                aggregate_output_budget,
                final_input_limit,
                max_tokens,
            )
            next_text = await self._summarize_level(
                current_text,
                aggregate_output_budget,
                self._input_limit(1),
            )
            next_tokens = self.tokenizer.count_tokens(next_text)
            if next_tokens >= input_tokens:
                logger.warning("分层摘要未缩短，截断到本层预算以继续收敛")
                next_text = self.truncate_by_token(next_text, aggregate_output_budget)
            current_text = next_text

        logger.info(
            "执行最终汇总摘要 | 中间摘要tokens=%d | 输入上限=%d | 输出上限=%d",
            self.tokenizer.count_tokens(current_text),
            final_input_limit,
            max_tokens,
        )
        return await self._run_single_summary(
            current_text,
            max_tokens,
            fallback_to_truncated_input=self.config.fallback_to_truncated_input,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )

    async def _summarize_level(
        self,
        text: str,
        aggregate_output_budget: int,
        initial_segment_size: int,
    ) -> str:
        """将一层原文分段摘要，并把合并结果限制在本层预算内。"""
        segment_size = max(initial_segment_size, 1)
        while True:
            segments = self.segmenter.split(text, segment_size)
            separator_tokens = self.tokenizer.count_tokens("\n") * max(
                len(segments) - 1, 0
            )
            content_budget = max(aggregate_output_budget - separator_tokens, 1)
            output_budgets = self._allocate_output_budgets(segments, content_budget)
            fits = all(
                self.tokenizer.count_tokens(
                    self._build_user_content(segment.content, segment.context)
                )
                <= self._input_limit(budget)
                for segment, budget in zip(segments, output_budgets)
            )
            if fits:
                break

            next_size = min(self._input_limit(budget) for budget in output_budgets)
            if segment_size <= 1 or next_size <= 0:
                logger.warning("分层摘要窗口不足，使用原文截断兜底")
                return self.truncate_by_token(text, aggregate_output_budget)
            segment_size = min(segment_size - 1, next_size)

        logger.info(
            "分层摘要分段预算 | 输入chars=%d | 输入tokens=%d | 段数=%d | "
            "分段输入上限=%d | 分段chars范围=%d-%d | 分段tokens范围=%d-%d | "
            "本层输出预算=%d | 各段输出上限=%s",
            len(text),
            self.tokenizer.count_tokens(text),
            len(segments),
            segment_size,
            min(len(segment.content) for segment in segments),
            max(len(segment.content) for segment in segments),
            min(self.tokenizer.count_tokens(segment.content) for segment in segments),
            max(self.tokenizer.count_tokens(segment.content) for segment in segments),
            aggregate_output_budget,
            output_budgets,
        )

        tasks = [
            asyncio.create_task(
                self._run_single_summary(
                    segment.content,
                    output_budget,
                    context=segment.context,
                    fallback_to_truncated_input=False,
                )
            )
            for segment, output_budget in zip(segments, output_budgets)
        ]
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        except (asyncio.CancelledError, Exception) as exc:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if isinstance(exc, asyncio.CancelledError):
                raise
            logger.warning("分层摘要任务异常，整层降级到硬截断 | error=%s", exc)
            return self.truncate_by_token(text, aggregate_output_budget)

        summaries: list[str] = []
        for index, (result, segment, output_budget) in enumerate(
            zip(results, segments, output_budgets), start=1
        ):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                logger.warning(
                    "第%d/%d段摘要失败，使用该段原文截断兜底 | error=%s",
                    index,
                    len(segments),
                    result,
                )
                summaries.append(self.truncate_by_token(segment.content, output_budget))
            else:
                summary = self.truncate_by_token(result, output_budget)
                logger.info(
                    "第%d/%d段摘要成功 | output_tokens=%d",
                    index,
                    len(segments),
                    self.tokenizer.count_tokens(summary),
                )
                summaries.append(summary)

        combined = "\n".join(summaries)
        return self.truncate_by_token(combined, aggregate_output_budget)

    def _allocate_output_budgets(
        self, segments: list[SummarySegment], max_tokens: int
    ) -> list[int]:
        """将合并输入预算平均分给各段，余数按原文顺序分配。"""
        segment_count = len(segments)
        if segment_count == 0:
            return []
        if segment_count > max_tokens:
            # 每段至少一个 token；合并超窗时继续分层收敛。
            return [1] * segment_count

        budget, remainder = divmod(max_tokens, segment_count)
        return [budget + (index < remainder) for index in range(segment_count)]
