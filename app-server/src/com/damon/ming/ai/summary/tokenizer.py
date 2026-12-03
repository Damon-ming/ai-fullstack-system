"""摘要使用自身模型的本地 tokenizer 计算 token 预算。"""

from pathlib import Path
from typing import Any, Protocol


class SummaryTokenizer(Protocol):
    def count_tokens(self, text: str) -> int: ...


class HuggingFaceSummaryTokenizer:
    """只实现摘要所需的 token 计数，不加载 RAG tokenizer 角色。"""

    def __init__(self, model_dir: str) -> None:
        from transformers import AutoTokenizer

        path = Path(model_dir)
        if not path.is_dir():
            raise FileNotFoundError(f"摘要 tokenizer 模型目录不存在: {path}")
        self._tokenizer = AutoTokenizer.from_pretrained(
            str(path), local_files_only=True
        )

    def count_tokens(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False))


def create_summary_tokenizer(config: Any, *, model_name: str) -> SummaryTokenizer:
    """按摘要推理角色的模型名加载同名目录中的本地分词器。"""
    if not isinstance(config, dict):
        raise TypeError("summary.tokenizer 必须是配置映射")
    models_dir = config.get("models_dir")
    if not isinstance(models_dir, str) or not models_dir.strip():
        raise ValueError("summary.tokenizer.models_dir 必须是非空路径")
    if (
        not isinstance(model_name, str)
        or not model_name.strip()
        or model_name in {".", ".."}
        or "/" in model_name
        or "\\" in model_name
    ):
        raise ValueError("摘要推理模型名必须是单个目录名")
    return HuggingFaceSummaryTokenizer(str(Path(models_dir) / model_name))
