# app-server/src/com/damon/ming/ai/rag/spliter/manager.py
"""分割器的初始化和访问入口。"""

from src.com.damon.ming.ai.rag.embedding.BaseEmbeddingService import (
    BaseEmbeddingService,
)
from src.com.damon.ming.ai.rag.spliter.config import SplitterConfig
from src.com.damon.ming.ai.rag.spliter.semantic_splitter import SemanticSplitter
from src.com.damon.ming.ai.rag.spliter.spliter import StructuredDocumentSplitter
from src.com.damon.ming.ai.rag.tokenizer.base_tokenizer import BaseTokenizer
from src.com.damon.ming.log import pin

_logger = pin("SplitterManager")


def _make_count_tokens(tokenizer: BaseTokenizer):
    """与 StructuredDocumentSplitter._count_tokens 相同的回退策略。"""

    def _count(text: str) -> int:
        try:
            return tokenizer.count_tokens(text)
        except Exception as e:
            _logger.warning(
                f"[Splitter] tokenizer 计数失败，回退字符估算 | "
                f"error={e} | text_length={len(text)}"
            )
            return max(len(text) // 2, 1)

    return _count


class SplitterManager:
    """使用注入的切分策略和 embedding 单块正文上限创建分割器。"""

    def __init__(self) -> None:
        self._structured: StructuredDocumentSplitter | None = None

    def initialize(
        self,
        tokenizer: BaseTokenizer,
        max_document_tokens: int,
        config: dict[str, object],
        embedder: BaseEmbeddingService | None = None,
    ) -> None:
        if self._structured is not None:
            raise RuntimeError("RAG 分割器已经初始化")
        config = SplitterConfig.from_mapping(config)
        chunk_size = min(config.chunk_token_size, max_document_tokens)
        overlap = min(config.chunk_overlap, chunk_size - 1)

        semantic_splitter = None
        if config.semantic_chunking:
            if embedder is None:
                raise ValueError("splitter.semantic_chunking 已启用，但未注入 embedder")
            semantic_splitter = SemanticSplitter(
                embed_documents=embedder.embed_documents,
                count_tokens=_make_count_tokens(tokenizer),
                similarity_threshold=config.semantic_split_threshold,
                max_sentences=config.semantic_max_sentences,
            )

        self._structured = StructuredDocumentSplitter(
            tokenizer=tokenizer,
            chunk_token_size=chunk_size,
            chunk_overlap=overlap,
            max_chunks_per_grouped_section=config.max_chunks_per_grouped_section,
            max_chunks_per_heading_section=config.max_chunks_per_heading_section,
            semantic_splitter=semantic_splitter,
        )

    def get_structured(self) -> StructuredDocumentSplitter:
        if self._structured is None:
            raise RuntimeError("RAG 分割器尚未初始化")
        return self._structured
