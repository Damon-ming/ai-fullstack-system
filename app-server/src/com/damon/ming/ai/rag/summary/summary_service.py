# app-server/src/com/damon/ming/ai/rag/summary/summary_service.py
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
from math import floor

from src.com.damon.ming.ai.inference.base_inference import ContextWindowExceededError
from src.com.damon.ming.ai.inference.inference_gateway import RoleInference
from src.com.damon.ming.ai.rag.summary.config import SummaryConfig
from src.com.damon.ming.ai.rag.summary.summary_segmenter import (
    SummarySegment,
    SummarySegmenter,
)
from src.com.damon.ming.ai.rag.tokenizer.base_tokenizer import BaseTokenizer
from src.com.damon.ming.log import pin

logger = pin("SummaryService")


class SummaryService:
    """摘要压缩服务，纯技术模块，不含业务逻辑。"""

    def __init__(
        self,
        tokenizer: BaseTokenizer,
        summary_inference: RoleInference,
        config: SummaryConfig,
    ):
        self.tokenizer = tokenizer
        self.summary_inference = summary_inference
        self.config = config
        self.segmenter = SummarySegmenter(
            tokenizer=tokenizer,
            context_message_template=config.context_message_template,
            context_overlap_ratio=config.context_overlap_ratio,
        )

    # ── 公开接口 ──────────────────────────────────────────────────────

    async def run_summary(self, text: str, max_tokens: int) -> str:
        """单文本摘要压缩。超长自动分段，失败降级硬截断。"""
        if max_tokens <= 0:
            raise ValueError("摘要输出目标 max_tokens 必须大于 0")

        num_ctx = self.summary_inference.context_window()
        prompt_tokens = self.tokenizer.count_tokens(
            self._build_system_prompt(max_tokens)
        )
        margin_ratio = self.config.context_margin_ratio or 0.0
        input_limit = self._input_limit(max_tokens)
        text_tokens = self.tokenizer.count_tokens(text)

        if input_limit <= 0:
            logger.warning(
                "摘要模型窗口不足，降级到硬截断 | 窗口=%d | 提示词=%d | 输出目标=%d | 余量比例=%.2f%%",
                num_ctx,
                prompt_tokens,
                max_tokens,
                margin_ratio * 100,
            )
            return self.truncate_by_token(text, max_tokens)

        if text_tokens > input_limit:
            logger.info(
                "摘要选择分段流程 | 输入tokens=%d | 输入上限=%d | 摘要目标=%d",
                text_tokens,
                input_limit,
                max_tokens,
            )
            return await self._run_segmented_summary(text, max_tokens, input_limit)

        logger.info(
            "摘要选择单段流程 | 输入tokens=%d | 输入上限=%d | 摘要目标=%d",
            text_tokens,
            input_limit,
            max_tokens,
        )
        return await self._run_single_summary(text, max_tokens)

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

    def _build_system_prompt(self, max_tokens: int) -> str:
        return self.config.system_prompt_template.replace(
            "{max_tokens}", str(max_tokens), 1
        )

    def _input_limit(self, output_tokens: int) -> int:
        """扣除输出、系统提示词及安全余量后的 user 消息预算。"""
        window = self.summary_inference.context_window()
        margin = self.config.context_margin_ratio or 0.0
        return floor((window - output_tokens) / (1 + margin)) - (
            self.tokenizer.count_tokens(self._build_system_prompt(output_tokens))
        )

    def _build_messages(
        self, text: str, max_tokens: int, context: str = ""
    ) -> list[dict[str, str]]:
        user_content = self._build_user_content(text, context)
        return [
            {"role": "system", "content": self._build_system_prompt(max_tokens)},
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
        fallback_on_error: bool = True,
    ) -> str:
        """单段摘要，带容错降级。"""
        messages = self._build_messages(text, max_tokens, context)
        # max_tokens 为 vLLM OpenAI 兼容接口的输出上限参数。
        # 目标值覆盖角色默认值，保证摘要长度受调用方控制。
        try:
            summary = await self.summary_inference.generate(
                messages=messages,
                options={"max_tokens": max_tokens},
            )
            return self.truncate_by_token(summary, max_tokens)
        except asyncio.CancelledError:
            logger.warning("_run_single_summary | 摘要生成被取消")
            raise
        except Exception as e:
            error_details = f"exception_type={type(e).__name__} error={e!r}"
            if isinstance(e, ContextWindowExceededError):
                if fallback_on_error:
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
                if fallback_on_error:
                    logger.warning(
                        "摘要生成失败，降级到硬截断 | %s",
                        error_details,
                    )
                else:
                    logger.warning(
                        "摘要生成失败，交由分段结果收集器兜底 | %s",
                        error_details,
                    )
            if not fallback_on_error:
                raise
            return self.truncate_by_token(text, max_tokens)

    async def _run_segmented_summary(
        self, text: str, max_tokens: int, segment_size: int
    ) -> str:
        """平均分配最终输入窗口给中间摘要，再生成目标长度的总体摘要。"""
        final_input_limit = segment_size
        # 中间输出额度变化会影响分段调用可用的输入窗口，因此重新切分直到
        # 每段原文、衔接上下文、提示词和中间输出均可容纳。只缩小分段上限，
        # 避免段数改变后在两个切分方案之间来回振荡。
        while True:
            segments = self.segmenter.split(text, segment_size)
            separator_tokens = self.tokenizer.count_tokens("\n") * max(
                len(segments) - 1, 0
            )
            content_budget = max(final_input_limit - separator_tokens, 1)
            output_budgets = self._allocate_output_budgets(segments, content_budget)
            if all(
                self.tokenizer.count_tokens(
                    self._build_user_content(segment.content, segment.context)
                )
                <= self._input_limit(budget)
                for segment, budget in zip(segments, output_budgets)
            ):
                break
            next_size = min(self._input_limit(budget) for budget in output_budgets)
            if next_size <= 0 or next_size >= segment_size:
                logger.warning("分段摘要窗口不足，降级到原文截断")
                return self.truncate_by_token(text, max_tokens)
            segment_size = next_size

        logger.info(
            "分段摘要预算 | 输入tokens=%d | 段数=%d | 分段输入上限=%d | "
            "合并输入上限=%d | 各段输出上限=%s | 最终输出上限=%d",
            self.tokenizer.count_tokens(text),
            len(segments),
            segment_size,
            final_input_limit,
            output_budgets,
            max_tokens,
        )

        separator = "\n"
        summary_tasks = [
            asyncio.create_task(
                self._run_single_summary(
                    segment.content,
                    output_budget,
                    context=segment.context,
                    fallback_on_error=False,
                )
            )
            for segment, output_budget in zip(segments, output_budgets)
        ]
        try:
            results = await asyncio.gather(*summary_tasks, return_exceptions=True)
        except (asyncio.CancelledError, Exception) as e:
            for task in summary_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*summary_tasks, return_exceptions=True)
            if isinstance(e, asyncio.CancelledError):
                raise
            logger.warning("分段摘要任务异常，整批降级到硬截断 | error=%s", e)
            return self.truncate_by_token(text, max_tokens)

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
                continue
            summaries.append(self.truncate_by_token(result, output_budget))

        if not summaries:
            logger.warning("全部分段摘要失败，降级到整体硬截断")
            return self.truncate_by_token(text, max_tokens)

        combined_summary = separator.join(summaries)

        combined_tokens = self.tokenizer.count_tokens(combined_summary)
        if combined_tokens > final_input_limit:
            # 拼接后的 token 数不一定等于各段之和；极多段时每段至少一个
            # token 也可能超窗。继续分层收敛，但必须确保文本在缩短。
            logger.info(
                "中间摘要合并后超出输入窗口，继续分层收敛 | tokens=%d | 输入上限=%d",
                combined_tokens,
                final_input_limit,
            )
            if combined_tokens >= self.tokenizer.count_tokens(text):
                logger.warning("中间摘要未缩短，截取到最终调用的输入上限")
                combined_summary = self.truncate_by_token(
                    combined_summary, final_input_limit
                )
                return await self._run_single_summary(combined_summary, max_tokens)
            return await self.run_summary(combined_summary, max_tokens)

        logger.info(
            "执行最终汇总摘要 | 中间摘要tokens=%d | 输入上限=%d | 输出上限=%d",
            combined_tokens,
            final_input_limit,
            max_tokens,
        )
        return await self._run_single_summary(combined_summary, max_tokens)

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
