# app-server/src/com/damon/ming/ai/rag/tokenizer/manager.py
"""RAG 分词器的初始化和访问入口。"""

from typing import cast

from src.com.damon.ming.ai.rag.tokenizer.base_tokenizer import (
    BaseTokenizer,
    BaseWordTokenizer,
)
from src.com.damon.ming.ai.rag.tokenizer.config import TokenizerConfig
from src.com.damon.ming.ai.rag.tokenizer.embedding_tokenizer import EmbeddingTokenizer
from src.com.damon.ming.ai.rag.tokenizer.params import TokenizerRoleParams


class RagTokenizers:
    def __init__(self) -> None:
        self._items: dict[str, object] | None = None
        self._roles: dict[str, TokenizerRoleParams] | None = None
        self._embedding_tokenizer: BaseTokenizer | None = None

    def initialize(self, config: dict[str, object], embedding_tokenizer=None) -> None:
        if self._items is not None:
            raise RuntimeError("RAG 分词器已经初始化")
        parsed_config = TokenizerConfig.from_mapping(config)
        from src.com.damon.ming.ai.rag.tokenizer import list_engines
        from src.com.damon.ming.log import pin

        engines = list_engines()
        if engines:
            pin("RagTokenizers").info("[Registry] 可用分词器引擎: %s", engines)
        else:
            pin("RagTokenizers").warning("[Registry] 未注册任何分词器引擎")
        self._roles = parsed_config.roles
        self._items = {}
        if embedding_tokenizer is not None:
            self._embedding_tokenizer = EmbeddingTokenizer(embedding_tokenizer)

    def _get(self, name: str) -> object:
        if self._items is None or self._roles is None:
            raise RuntimeError("RAG 分词器尚未初始化")
        try:
            spec = self._roles[name]
        except KeyError as exc:
            raise ValueError(f"缺少 RAG 分词器配置: {name}") from exc
        if name not in self._items:
            from src.com.damon.ming.ai.rag.tokenizer import resolve_tokenizer

            self._items[name] = resolve_tokenizer(spec.tokenizer_engine)(spec.params)
        return self._items[name]

    def get_llm_tokenizer(self) -> BaseTokenizer:
        return cast(BaseTokenizer, self._get("llm_counter"))

    def get_bm25_tokenizer(self) -> BaseWordTokenizer:
        return cast(BaseWordTokenizer, self._get("bm25_searcher"))

    def get_embedding_tokenizer(self) -> BaseTokenizer | None:
        if self._items is None:
            raise RuntimeError("RAG 分词器尚未初始化")
        return self._embedding_tokenizer
