# app-server/src/com/damon/ming/app/config/ai/summary/summary_config_loader.py
"""读取并缓存应用侧摘要 YAML 配置。"""

import math
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from src.com.damon.ming.utils.yaml_loader import load_yaml


class SummaryRuntimeConfig(BaseModel):
    """摘要运行时配置。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    max_summary_token: int = Field(gt=0, strict=True)
    execution_timeout: float = Field(gt=0, strict=True)
    request_timeout: float = Field(gt=0, strict=True)
    max_concurrency: int = Field(gt=0, strict=True)
    options: dict[str, Any]
    tokenizer: dict[str, Any]
    pipeline: dict[str, Any]
    prompt: dict[str, Any]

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

    @field_validator("prompt")
    @classmethod
    def _valid_prompt(cls, value: dict[str, Any]) -> dict[str, Any]:
        file_summary_prompt = value.get("file_summary_prompt")
        if not isinstance(file_summary_prompt, str) or not file_summary_prompt.strip():
            raise ValueError("prompt.file_summary_prompt 必须是非空字符串")
        if "{max_tokens}" not in file_summary_prompt:
            raise ValueError("prompt.file_summary_prompt 必须包含 {max_tokens}")
        return value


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
        return SummaryRuntimeConfig.model_validate(
            {
                "max_summary_token": self._config.get("max_summary_token"),
                "execution_timeout": self._config.get("execution_timeout"),
                "request_timeout": self._config.get("request_timeout"),
                "max_concurrency": self._config.get("max_concurrency"),
                "options": self._config.get("options"),
                "tokenizer": resolved_tokenizer,
                "pipeline": pipeline,
                "prompt": self._config.get("prompt"),
            }
        )
