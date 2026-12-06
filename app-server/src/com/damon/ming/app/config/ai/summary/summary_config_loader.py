# app-server/src/com/damon/ming/app/config/ai/summary/summary_config_loader.py
"""读取并缓存应用侧摘要 YAML 配置。"""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.com.damon.ming.utils.yaml_loader import load_yaml


@dataclass(frozen=True, kw_only=True)
class SummaryRuntimeConfig:
    max_summary_token: int
    execution_timeout_seconds: float
    max_concurrency: int
    tokenizer: dict[str, Any]
    pipeline: dict[str, Any]
    prompt: dict[str, Any]


class SummaryConfigLoader:
    def __init__(self, *, model_root_dir: str) -> None:
        self._config_dir = Path(__file__).resolve().parent
        self._config: dict[str, Any] | None = None
        if not isinstance(model_root_dir, str) or not model_root_dir.strip():
            raise ValueError("summary MODEL_DIR 必须是非空路径")
        self._model_root_dir = model_root_dir

    def load(self) -> SummaryRuntimeConfig:
        if self._config is None:
            self._config = load_yaml(self._config_dir)
        max_summary_token = self._config.get("max_summary_token")
        if type(max_summary_token) is not int or not 0 < max_summary_token <= 4096:
            raise ValueError("summary.max_summary_token 必须是 1 到 4096 之间的整数")
        timeout = self._config.get("execution_timeout_seconds")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("summary.execution_timeout_seconds 必须是有限正数")
        concurrency = self._config.get("max_concurrency")
        if type(concurrency) is not int or concurrency <= 0:
            raise ValueError("summary.max_concurrency 必须是正整数")
        prompt = self._config.get("prompt")
        if not isinstance(prompt, dict):
            raise TypeError("summary.prompt 必须是配置映射")
        file_summary_prompt = prompt.get("file_summary_prompt")
        if not isinstance(file_summary_prompt, str) or not file_summary_prompt.strip():
            raise ValueError("summary.prompt.file_summary_prompt 必须是非空字符串")
        if "{max_tokens}" not in file_summary_prompt:
            raise ValueError("summary.prompt.file_summary_prompt 必须包含 {max_tokens}")
        tokenizer = self._config.get("tokenizer")
        if not isinstance(tokenizer, dict):
            raise TypeError("summary.tokenizer 必须是配置映射")
        models_dir = tokenizer.get("models_dir")
        prefix = "${MODEL_DIR}/"
        if not isinstance(models_dir, str) or not models_dir.startswith(prefix):
            raise ValueError("summary.tokenizer.models_dir 必须以 ${MODEL_DIR}/ 开头")
        resolved_tokenizer = {
            "models_dir": str(Path(self._model_root_dir) / models_dir[len(prefix) :])
        }
        pipeline = self._config.get("pipeline")
        if not isinstance(pipeline, dict):
            raise TypeError("summary.pipeline 必须是配置映射")
        return SummaryRuntimeConfig(
            max_summary_token=max_summary_token,
            execution_timeout_seconds=float(timeout),
            max_concurrency=concurrency,
            tokenizer=resolved_tokenizer,
            pipeline=pipeline,
            prompt=prompt,
        )
