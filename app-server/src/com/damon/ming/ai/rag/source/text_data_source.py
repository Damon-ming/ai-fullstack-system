# app-server/src/com/damon/ming/ai/rag/source/text_data_source.py
"""
纯文本数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

本模块只负责"给定文本文件路径，返回 Document 列表"，
不感知线程池、取消令牌等基础设施。

大文件预分块：入库前按自然边界（段落→换行→字符级兜底）切成多个 Document，
使每个 Document 粒度合理，匹配 PDF 按标题切章节的效果，
避免检索时章节重建拉回全文。

可配置项由 DataSourceManager 注入：
  - text_source.extensions: 文本数据源支持的文件扩展名
  - text_source.pre_chunk: 预分块配置（边界优先级 + 块大小 + 重叠）

Markdown 文件由独立的 markdown_data_source.py 处理。
"""

import os

from llama_index.core import Document
from src.com.damon.ming.ai.rag.corpus.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    LINE_START,
    PAGE,
    PAGE_INDEX,
    SECTION_GROUP,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import LocalDirectoryDataSource
from src.com.damon.ming.ai.rag.source.pre_chunk import split_by_boundaries
from src.com.damon.ming.utils.text_decode import decode_text


@register_engine("text")
class LocalTextDataSource(LocalDirectoryDataSource):
    """纯文本数据源，同步处理。

    上层 RagChoreographer 使用 asyncio.to_thread 或 ThreadPoolExecutor
    将本类的调用提交到线程池，本类不感知线程环境。
    """

    _log_tag = "TextDataSource"
    _logger_name = "LocalTextDataSource"
    _skip_warning = "跳过非文本/不存在文件"

    def __init__(
        self,
        folder_path: str,
        supported_extensions: set[str],
        pre_chunk_config,
    ):
        super().__init__(folder_path)
        self._supported_extensions = supported_extensions
        self._pre_chunk_config = pre_chunk_config

    def _is_supported_suffix(self, suffix: str) -> bool:
        return suffix in self._supported_extensions

    def _read_text(self, file_path: str) -> str:
        """按 UTF-8 → GB18030 解码文本；解码失败由单文件处理逻辑记录为失败。"""
        with open(file_path, "rb") as f:
            return decode_text(f.read())

    def _pre_chunk_text(self, text: str) -> list[tuple[str, int]]:
        """按配置的自然边界优先级预分块。

        每个 pre-chunk 作为独立 Document 进入后续 splitter 流程，
        各自获得独立的 section_id，因此块间不需要 overlap。

        Returns:
            预分块后的 (文本片段, 原文字符起始偏移) 列表。
        """
        cfg = self._pre_chunk_config
        if not cfg.enabled or len(text) <= cfg.chunk_chars:
            return [(text, 0)]
        return split_by_boundaries(text, cfg.chunk_chars, cfg.boundaries)

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个文本文件（含预分块）"""
        file_name = os.path.basename(file_path)

        try:
            file_sha256 = self._get_file_sha256(file_path)
            text = self._read_text(file_path)
            text_stripped = text.strip()

            if not text_stripped:
                self.logger.warning(f"[TextDataSource] 空文件: {file_name}")
                return []

            # 预分块，并保存每段在去除文件首尾空白后的字符起点。
            sub_texts = self._pre_chunk_text(text_stripped)
            leading_line_count = text[: len(text) - len(text.lstrip())].count("\n")

            docs = []
            for idx, (chunk_text, start_char) in enumerate(sub_texts):
                line_start = (
                    1 + leading_line_count + text_stripped[:start_char].count("\n")
                )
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
                        SECTION_GROUP: f"text_pre_chunk:{idx}",
                        LINE_START: line_start,
                        "pre_chunk_index": idx,
                        "pre_chunk_total": len(sub_texts),
                    },
                )
                docs.append(doc)

            self._stats["success_files"] += 1

            self.logger.info(
                f"[TextDataSource] 读取成功 | file={file_name} | "
                f"chars={len(text_stripped)} | chunks={len(sub_texts)} | "
                f"sha256={file_sha256[:8]}..."
            )
            return docs

        except Exception as e:
            self._stats["failed_files"] += 1

            self.logger.exception(
                f"[TextDataSource] 读取失败 | file={file_name} | error={e!s}",
            )
            return []
