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


def create_summary_tokenizer(config: Any) -> SummaryTokenizer:
    """解析摘要 tokenizer 配置，并加载对应模型的本地分词器。"""
    if not isinstance(config, dict):
        raise TypeError("summary.tokenizer 必须是配置映射")
    model_dir = config.get("model_dir")
    if not isinstance(model_dir, str) or not model_dir.strip():
        raise ValueError("summary.tokenizer.model_dir 必须是非空路径")
    return HuggingFaceSummaryTokenizer(model_dir)
