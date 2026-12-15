# app-server/src/com/damon/ming/ai/rag/source/markdown_data_source.py
"""
Markdown 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

与纯文本数据源的核心差异：
  - 使用 LlamaIndex MarkdownNodeParser 做 AST 解析，
    按标题层级（## / ### / ####）切分 pre-chunk，
    保留标题路径作为 metadata（header_path）。
  - 超过 chunk_chars 的叶子节点按自然边界二次切分。

可配置项由 DataSourceManager 注入：
  - markdown_source.pre_chunk: 二次切分配置（边界优先级 + 块大小）
"""

import os

from llama_index.core import Document
from llama_index.core.node_parser import MarkdownNodeParser
from llama_index.core.schema import TextNode
from src.com.damon.ming.ai.rag.corpus.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    PAGE_INDEX,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import LocalDirectoryDataSource
from src.com.damon.ming.ai.rag.source.pre_chunk import split_by_boundaries
from src.com.damon.ming.utils.text_decode import decode_text


@register_engine("md")
class LocalMarkdownDataSource(LocalDirectoryDataSource):
    """Markdown 数据源，基于 AST 按标题层级预分块。"""

    _log_tag = "MarkdownDataSource"
    _logger_name = "LocalMarkdownDataSource"
    _extensions = (".md",)
    _skip_warning = "跳过非MD/不存在文件"

    def __init__(
        self,
        folder_path: str,
        pre_chunk_config,
    ):
        super().__init__(folder_path)

        self._pre_chunk_config = pre_chunk_config

        # AST 解析器（线程安全，可复用）
        self._parser = MarkdownNodeParser()

    def _read_text(self, file_path: str) -> str:
        """按 UTF-8 → GB18030 解码 Markdown；解码失败由单文件处理逻辑记录为失败。"""
        with open(file_path, "rb") as f:
            return decode_text(f.read())

    def _pre_chunk_text(self, text: str) -> list[tuple[str, dict]]:
        """基于 AST 按标题层级预分块。

        Returns:
            [(chunk_text, header_metadata), ...]
            header_metadata 包含 header_path 等信息。
        """
        doc = Document(text=text)
        nodes: list[TextNode] = self._parser.get_nodes_from_documents([doc])

        chunks: list[tuple[str, dict]] = []
        cfg = self._pre_chunk_config

        for node in nodes:
            node_text = node.text.strip()
            if not node_text:
                continue

            header_meta = dict(node.metadata) if node.metadata else {}

            # 未启用二次切分或未超限，整体作为一个 chunk
            if not cfg.enabled or len(node_text) <= cfg.chunk_chars:
                chunks.append((node_text, header_meta))
                continue

            # 超限，按自然边界二次切分
            sub_chunks = split_by_boundaries(node_text, cfg.chunk_chars, cfg.boundaries)
            for sub, _ in sub_chunks:
                chunks.append((sub, header_meta))

        # 无子标题时整个文档作为一个 chunk
        if not chunks:
            chunks.append((text, {}))

        return chunks

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 Markdown 文件"""
        file_name = os.path.basename(file_path)

        try:
            file_sha256 = self._get_file_sha256(file_path)
            text = self._read_text(file_path)
            text_stripped = text.strip()

            if not text_stripped:
                self.logger.warning(f"[MarkdownDataSource] 空文件: {file_name}")
                return []

            # AST 解析 + 预分块
            chunks_with_meta = self._pre_chunk_text(text_stripped)

            docs = []
            for idx, (chunk_text, header_meta) in enumerate(chunks_with_meta):
                doc = Document(
                    text=chunk_text,
                    metadata={
                        FILE_NAME: file_name,
                        FILE_PATH: file_path,
                        FILE_SHA256: file_sha256,
                        SOURCE_REF_ID: file_sha256,
                        PAGE: 1,
                        PAGE_INDEX: 0,
                        TOTAL_PAGES: 1,
                        "pre_chunk_index": idx,
                        "pre_chunk_total": len(chunks_with_meta),
                        **header_meta,
                    },
                )
                docs.append(doc)

            self._stats["success_files"] += 1

            self.logger.info(
                f"[MarkdownDataSource] 读取成功 | file={file_name} | "
                f"sections={len(chunks_with_meta)} | sha256={file_sha256[:8]}..."
            )
            return docs

        except Exception as e:
            self._stats["failed_files"] += 1

            self.logger.exception(
                f"[MarkdownDataSource] 读取失败 | file={file_name} | error={e!s}",
            )
            return []
