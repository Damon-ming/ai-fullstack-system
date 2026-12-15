# app-server/src/com/damon/ming/ai/rag/source/markdown_data_source.py
"""
Markdown 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

数据源层只读取原文并生成单个 Document；标题层级切章节、
header_path 生成和 token 切分统一由下游 splitter 负责。
"""

import os

from llama_index.core import Document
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
from src.com.damon.ming.utils.text_decode import decode_text


@register_engine("md")
class LocalMarkdownDataSource(LocalDirectoryDataSource):
    """Markdown 数据源，原样读取文本，切分交给下游 splitter。"""

    _log_tag = "MarkdownDataSource"
    _logger_name = "LocalMarkdownDataSource"
    _extensions = (".md",)
    _skip_warning = "跳过非MD/不存在文件"

    def _read_text(self, file_path: str) -> str:
        """按 UTF-8 → GB18030 解码 Markdown；解码失败由单文件处理逻辑记录为失败。"""
        with open(file_path, "rb") as f:
            return decode_text(f.read())

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 Markdown 文件。"""
        file_name = os.path.basename(file_path)

        try:
            file_sha256 = self._get_file_sha256(file_path)
            text = self._read_text(file_path)
            text_stripped = text.strip()

            if not text_stripped:
                self.logger.warning(f"[MarkdownDataSource] 空文件: {file_name}")
                return []

            docs = [
                Document(
                    text=text_stripped,
                    metadata={
                        FILE_NAME: file_name,
                        FILE_PATH: file_path,
                        FILE_SHA256: file_sha256,
                        SOURCE_REF_ID: file_sha256,
                        PAGE: 1,
                        PAGE_INDEX: 0,
                        TOTAL_PAGES: 1,
                    },
                )
            ]

            self._stats["success_files"] += 1

            self.logger.info(
                f"[MarkdownDataSource] 读取成功 | file={file_name} | "
                f"chars={len(text_stripped)} | sha256={file_sha256[:8]}..."
            )
            return docs

        except Exception as e:
            self._stats["failed_files"] += 1

            self.logger.exception(
                f"[MarkdownDataSource] 读取失败 | file={file_name} | error={e!s}",
            )
            return []
