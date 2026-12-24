# app-server/src/com/damon/ming/ai/summary/summary_service.py
"""
摘要服务 —— 封装所有 LLM 摘要压缩能力，与 reconstruction 解耦。

职责：
  - 单文本摘要（含分段）
  - 不持有线程池，纯 asyncio 并发

失败策略：
  - LLM 调用失败直接抛异常，不做截断兜底
  - 截断只发生在 LLM 返回结果超过 request_output_tokens 时
  - 窗口不足以容纳 min_input_tokens + min_output_tokens 时抛 ValueError

取消策略：
  - 不感知取消——由上层 RagChoreographer 通过 asyncio.CancelledError 统一处理
  - run_summary / compress_context 中的 await 点被 CancelledError 自然中断
  - 中断时直接抛弃所有中间结果（副本、压缩文本等），不做任何保存/恢复
"""

import asyncio
import time
from math import floor
from typing import Any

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
        request_output_tokens: int,
        *,
        final_prompt_template: str,
    ) -> str:
        """生成一段摘要文本；分段摘要合并后必定经过最终 LLM 汇总。"""
        return await self._run(
            text,
            request_output_tokens,
            final_prompt_template=final_prompt_template,
            raw_merge=False,
        )

    async def compress_context(
        self,
        text: str,
        request_output_tokens: int,
        *,
        final_prompt_template: str,
    ) -> str:
        """把文本压进 request_output_tokens 预算；分段摘要合并结果已足够短时直接返回拼接文本。"""
        return await self._run(
            text,
            request_output_tokens,
            final_prompt_template=final_prompt_template,
            raw_merge=True,
        )

    async def _run(
        self,
        text: str,
        request_output_tokens: int,
        *,
        final_prompt_template: str,
        raw_merge: bool,
    ) -> str:
        """单文本摘要压缩。超长自动分段，LLM 失败抛异常。"""
        if request_output_tokens <= 0:
            raise ValueError("摘要输出目标 request_output_tokens 必须大于 0")
        if (
            not isinstance(final_prompt_template, str)
            or not final_prompt_template.strip()
        ):
            raise ValueError("最终摘要提示词必须是非空字符串")
        if "{max_tokens}" not in final_prompt_template:
            raise ValueError("最终摘要提示词必须包含 {max_tokens}")

        max_output_tokens = self._fit_output_budget(
            request_output_tokens, final_prompt_template=final_prompt_template
        )
        if max_output_tokens is None:
            raise ValueError(
                f"摘要模型窗口不足，无法同时容纳 min_input_tokens={self.config.min_input_tokens} "
                f"和 min_output_tokens={self.config.min_output_tokens} | "
                f"model_context_tokens={self.summary_inference.context_window} "
                f"| request_output_tokens={request_output_tokens}"
            )
        if max_output_tokens < request_output_tokens:
            logger.warning(
                "摘要输出目标超过模型上下文可用上限，已自动调整 | request=%d | max_output=%d | model_context_tokens=%d",
                request_output_tokens,
                max_output_tokens,
                self.summary_inference.context_window,
            )

        num_ctx = self.summary_inference.context_window
        max_input_tokens = self._input_limit(
            max_output_tokens,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )
        text_tokens = self.tokenizer.count_tokens(text)
        pipeline = "segmented" if text_tokens > max_input_tokens else "single"
        logger.info(
            "摘要任务开始 | pipeline=%s | input_chars=%d | input_tokens=%d | "
            "model_context_tokens=%d | max_input_tokens=%d | max_output_tokens=%d",
            pipeline,
            len(text),
            text_tokens,
            num_ctx,
            max_input_tokens,
            max_output_tokens,
        )

        if text_tokens > max_input_tokens:
            return await self._run_segmented_summary(
                text,
                max_output_tokens,
                final_prompt_template=final_prompt_template,
                raw_merge=raw_merge,
            )

        return await self._run_single_summary(
            text,
            max_output_tokens,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )

    def _fit_output_budget(
        self, request_output_tokens: int, *, final_prompt_template: str
    ) -> int | None:
        """二分查找满足窗口约束的最大输出预算。

        在 [min_output_tokens, min(request_output_tokens, context_window)] 区间内，
        找最大的 max_output_tokens 使得 _input_limit(max_output_tokens) >= min_input_tokens。
        窗口不足时返回 None。
        """
        upper = min(request_output_tokens, self.summary_inference.context_window)
        lower = self.config.min_output_tokens
        best: int | None = None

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

        return best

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
        max_output_tokens: int,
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
        return template.replace("{max_tokens}", str(max_output_tokens), 1)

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
        max_output_tokens: int,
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
                    max_output_tokens,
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
        max_output_tokens: int,
        *,
        context: str = "",
        final_summary: bool = False,
        final_prompt_template: str | None = None,
    ) -> str:
        """单段摘要，LLM 失败抛异常，成功后截断到 max_output_tokens。"""
        messages = self._build_messages(
            text,
            max_output_tokens,
            context,
            final_summary=final_summary,
            final_prompt_template=final_prompt_template,
        )
        started_at = time.monotonic()
        input_tokens = self.tokenizer.count_tokens(
            self._build_user_content(text, context)
        )
        logger.info(
            "单段摘要请求开始 | input_tokens=%d | max_output_tokens=%d",
            input_tokens,
            max_output_tokens,
        )
        try:
            summary = await self.summary_inference.generate(
                messages=messages,
                options={**self._options, "max_tokens": max_output_tokens},
                request_timeout=self._request_timeout,
            )
            summary_tokens = self.tokenizer.count_tokens(summary)
            logger.info(
                "单段摘要请求完成 | input_tokens=%d | max_output_tokens=%d | "
                "elapsed_seconds=%.1f | output_tokens=%d",
                input_tokens,
                max_output_tokens,
                time.monotonic() - started_at,
                summary_tokens,
            )
            if summary_tokens > max_output_tokens:
                logger.warning(
                    "摘要结果超过输出预算，已截断 | output_tokens=%d | max_output_tokens=%d",
                    summary_tokens,
                    max_output_tokens,
                )
            return self.truncate_by_token(summary, max_output_tokens)
        except asyncio.CancelledError:
            logger.warning("_run_single_summary | 摘要生成被取消")
            raise
        except Exception as e:
            error_details = (
                f"exception_type={type(e).__name__} error={e!r} "
                f"elapsed_seconds={time.monotonic() - started_at:.1f} "
                f"input_tokens={input_tokens} max_output_tokens={max_output_tokens}"
            )
            logger.warning("摘要生成失败 | %s", error_details)
            raise

    async def _run_segmented_summary(
        self,
        text: str,
        max_output_tokens: int,
        *,
        final_prompt_template: str,
        raw_merge: bool,
    ) -> str:
        """单层分段摘要：切段、并发摘要、合并，合并结果直接进最终汇总。"""
        max_input_tokens = self._input_limit(
            max_output_tokens,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )
        merged_text = await self._summarize_level(
            text,
            max_input_tokens,
            self._input_limit(self.config.min_output_tokens),
        )

        if raw_merge and self.tokenizer.count_tokens(merged_text) <= max_output_tokens:
            logger.info(
                "分段摘要合并结果已满足输出预算，跳过最终汇总 | merged_tokens=%d | max_output_tokens=%d",
                self.tokenizer.count_tokens(merged_text),
                max_output_tokens,
            )
            return merged_text

        logger.info(
            "执行最终汇总摘要 | 中间摘要tokens=%d | max_input_tokens=%d | max_output_tokens=%d",
            self.tokenizer.count_tokens(merged_text),
            max_input_tokens,
            max_output_tokens,
        )
        return await self._run_single_summary(
            merged_text,
            max_output_tokens,
            final_summary=True,
            final_prompt_template=final_prompt_template,
        )

    async def _summarize_level(
        self,
        text: str,
        merged_budget: int,
        initial_segment_size: int,
    ) -> str:
        """单层分段摘要，并发生成各段摘要后合并，合并结果不超过 merged_budget。"""
        segment_size = max(initial_segment_size, 1)
        while True:
            segments = self.segmenter.split(text, segment_size)
            separator_tokens = self.tokenizer.count_tokens("\n") * max(
                len(segments) - 1, 0
            )
            content_budget = max(merged_budget - separator_tokens, 1)
            max_output_tokens_list = self._allocate_output_budgets(
                segments, content_budget
            )
            fits = all(
                self.tokenizer.count_tokens(
                    self._build_user_content(segment.content, segment.context)
                )
                <= self._input_limit(budget)
                for segment, budget in zip(segments, max_output_tokens_list)
            )
            if fits:
                break

            next_size = min(
                self._input_limit(budget) for budget in max_output_tokens_list
            )
            if segment_size <= 1 or next_size <= 0:
                raise ValueError(
                    f"分段摘要窗口不足，无法容纳任何分段 | segment_size={segment_size} "
                    f"| merged_budget={merged_budget} | segment_count={len(segments)}"
                )
            segment_size = min(segment_size - 1, next_size)

        logger.info(
            "分段摘要分段预算 | 输入chars=%d | 输入tokens=%d | 段数=%d | "
            "分段输入上限=%d | 分段chars范围=%d-%d | 分段tokens范围=%d-%d | "
            "合并预算=%d | 各段输出上限=%s",
            len(text),
            self.tokenizer.count_tokens(text),
            len(segments),
            segment_size,
            min(len(segment.content) for segment in segments),
            max(len(segment.content) for segment in segments),
            min(self.tokenizer.count_tokens(segment.content) for segment in segments),
            max(self.tokenizer.count_tokens(segment.content) for segment in segments),
            merged_budget,
            max_output_tokens_list,
        )

        tasks = [
            asyncio.create_task(
                self._run_single_summary(
                    segment.content,
                    max_output_tokens,
                    context=segment.context,
                )
            )
            for segment, max_output_tokens in zip(segments, max_output_tokens_list)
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
            raise

        summaries: list[str] = []
        for index, (result, segment, max_output_tokens) in enumerate(
            zip(results, segments, max_output_tokens_list), start=1
        ):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                logger.warning(
                    "第%d/%d段摘要失败 | error=%s",
                    index,
                    len(segments),
                    result,
                )
                raise result
            summary = self.truncate_by_token(result, max_output_tokens)
            logger.info(
                "第%d/%d段摘要成功 | output_tokens=%d",
                index,
                len(segments),
                self.tokenizer.count_tokens(summary),
            )
            summaries.append(summary)

        combined = "\n".join(summaries)
        combined_tokens = self.tokenizer.count_tokens(combined)
        if combined_tokens > merged_budget:
            logger.warning(
                "分段摘要合并结果超过预算，已截断 | combined_tokens=%d | merged_budget=%d | 超出=%d",
                combined_tokens,
                merged_budget,
                combined_tokens - merged_budget,
            )
        return self.truncate_by_token(combined, merged_budget)

    def _allocate_output_budgets(
        self, segments: list[SummarySegment], merged_budget: int
    ) -> list[int]:
        """将合并预算平均分给各段，余数按原文顺序分配。"""
        segment_count = len(segments)
        if segment_count == 0:
            return []
        if segment_count > merged_budget:
            # 每段至少一个 token；合并超窗时由 fits 循环收紧段大小。
            return [1] * segment_count

        budget, remainder = divmod(merged_budget, segment_count)
        return [budget + (index < remainder) for index in range(segment_count)]
