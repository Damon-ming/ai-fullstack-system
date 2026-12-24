"""Summary configuration schema and YAML mapping parser."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, kw_only=True)
class SummaryConfig:
    segment_summary_prompt: str
    context_message_template: str
    context_margin_ratio: float | None
    context_overlap_ratio: float | None
    min_input_tokens: int
    min_output_tokens: int
    fallback_to_truncated_input: bool

    def __post_init__(self) -> None:
        if type(self.fallback_to_truncated_input) is not bool:
            raise TypeError("summary.fallback_to_truncated_input 必须是布尔值")
        if type(self.min_input_tokens) is not int or self.min_input_tokens <= 0:
            raise ValueError("summary.min_input_tokens 必须是正整数")
        if type(self.min_output_tokens) is not int or self.min_output_tokens <= 0:
            raise ValueError("summary.min_output_tokens 必须是正整数")
        if self.context_margin_ratio is not None:
            value = self.context_margin_ratio
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise TypeError("summary.context_margin_ratio 必须是有限数值或 null")
            if not 0 <= value < 1:
                raise ValueError("summary.context_margin_ratio 必须大于等于 0 且小于 1")
        if self.context_overlap_ratio is not None:
            value = self.context_overlap_ratio
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise TypeError("summary.context_overlap_ratio 必须是有限数值或 null")
            if not 0 <= value < 0.5:
                raise ValueError(
                    "summary.context_overlap_ratio 必须大于等于 0 且小于 0.5"
                )
        if (
            not isinstance(self.context_message_template, str)
            or not self.context_message_template.strip()
        ):
            raise ValueError("summary.context_message_template 必须是非空字符串")
        if any(
            token not in self.context_message_template
            for token in ("{context}", "{content}")
        ):
            raise ValueError(
                "summary.context_message_template 必须包含 {context} 和 {content}"
            )
        template = self.segment_summary_prompt
        if not isinstance(template, str) or not template.strip():
            raise ValueError("summary.segment_summary_prompt 必须是非空字符串")
        if "{max_tokens}" not in template:
            raise ValueError("summary.segment_summary_prompt 必须包含 {max_tokens}")

    @classmethod
    def from_mapping(cls, pipeline: Any, prompt: Any) -> SummaryConfig:
        if not isinstance(pipeline, dict):
            raise TypeError("summary.pipeline 配置必须是键值对象")
        if not isinstance(prompt, dict):
            raise TypeError("summary.prompt 配置必须是键值对象")
        return cls(
            segment_summary_prompt=prompt.get("segment_summary_prompt"),
            context_message_template=prompt.get("context_message_template"),
            context_margin_ratio=pipeline.get("context_margin_ratio"),
            context_overlap_ratio=pipeline.get("context_overlap_ratio"),
            min_input_tokens=pipeline.get("min_input_tokens"),
            min_output_tokens=pipeline.get("min_output_tokens"),
            fallback_to_truncated_input=pipeline.get("fallback_to_truncated_input"),
        )
