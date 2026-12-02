"""使用本地模型的 tokenizer 计算生成模型 token 数量。"""

from pathlib import Path

from src.com.damon.ming.ai.rag.tokenizer import register_engine
from src.com.damon.ming.ai.rag.tokenizer.base_tokenizer import BaseTokenizer
from src.com.damon.ming.ai.rag.tokenizer.params import HuggingFaceTokenizerParams
from transformers import AutoTokenizer


@register_engine("huggingface")
class HuggingFaceTokenizer(BaseTokenizer):
    def __init__(self, params: HuggingFaceTokenizerParams):
        super().__init__(params)
        model_dir = Path(params.model_dir)
        if not model_dir.is_dir():
            raise FileNotFoundError(f"生成模型 tokenizer 目录不存在: {model_dir}")
        self._tokenizer = AutoTokenizer.from_pretrained(
            str(model_dir), local_files_only=True
        )

    def encode(self, text: str) -> list[int]:
        return self._tokenizer.encode(text, add_special_tokens=False)

    def decode(self, tokens: list[int]) -> str:
        return self._tokenizer.decode(tokens, skip_special_tokens=True)

    def count_tokens(self, text: str) -> int:
        return len(self.encode(text))

    def get_encoding_name(self) -> str:
        return self.params.model_dir
