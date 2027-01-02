# app-server/src/com/damon/ming/ai/rag/spliter/spliter.py
"""
文档分块器 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

本模块只负责"给定 Document 列表，返回切分后的 TextNode 列表"，
不感知线程池、取消令牌等基础设施。
"""

import re
from abc import ABC, abstractmethod
from collections import defaultdict

from llama_index.core import Document
from llama_index.core.node_parser import MarkdownNodeParser, TokenTextSplitter
from llama_index.core.schema import TextNode
from src.com.damon.ming.ai.metadata_keys import (
    CHAR_END,
    CHAR_START,
    CHUNK_ID,
    CHUNK_LENGTH,
    CONTENT_TYPE,
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    HEADER_PATH,
    HEADING_PATH,
    LINE_START,
    PAGE,
    PAGE_END,
    PAGE_START,
    RECONSTRUCTION_SKIP_CHARS,
    SECTION_GROUP,
    SECTION_ID,
    SECTION_SEQ,
    SOURCE_METADATA_KEYS,
    TOKEN_COUNT,
    TOTAL_CHUNKS_IN_SECTION,
    TOTAL_PAGES,
    ContentType,
)
from src.com.damon.ming.log import pin
from src.com.damon.ming.security.digest import sha256_hex

from ..tokenizer.base_tokenizer import BaseTokenizer
from .semantic_splitter import SemanticSplitter
from .table_splitter import TableAwareSplitter

_MARKDOWN_HEADING_RE = re.compile(r"(?m)^ {0,3}#{1,6}[ \t]+\S")
_UNKNOWN_VALUE = "unknown"


class BaseDocumentSplitter(ABC):
    """文档分割器抽象接口"""

    @abstractmethod
    def split(self, docs: list[Document]) -> list[TextNode]:
        pass


class StructuredDocumentSplitter(BaseDocumentSplitter):
    """统一文档分块器，按 Markdown 标题及表格边界处理解析后的文本。

    上层 RagChoreographer 使用 asyncio.to_thread 将本类的调用提交到线程池。
    """

    def __init__(
        self,
        tokenizer: BaseTokenizer,
        chunk_token_size: int,
        max_chunks_per_grouped_section: int,
        max_chunks_per_heading_section: int,
        chunk_overlap: int | None = None,
        semantic_splitter: SemanticSplitter | None = None,
    ):
        if type(chunk_token_size) is not int or chunk_token_size <= 0:
            raise ValueError("chunk_token_size 必须是正整数")
        if chunk_overlap is None:
            chunk_overlap = 0
        if type(chunk_overlap) is not int or not 0 <= chunk_overlap < chunk_token_size:
            raise ValueError("chunk_overlap 必须是小于 chunk_token_size 的非负整数")
        if (
            type(max_chunks_per_grouped_section) is not int
            or max_chunks_per_grouped_section <= 0
        ):
            raise ValueError("max_chunks_per_grouped_section 必须是正整数")
        if (
            type(max_chunks_per_heading_section) is not int
            or max_chunks_per_heading_section <= 0
        ):
            raise ValueError("max_chunks_per_heading_section 必须是正整数")
        self.chunk_token_size = chunk_token_size
        self.chunk_overlap = chunk_overlap
        self.max_chunks_per_grouped_section = max_chunks_per_grouped_section
        self.max_chunks_per_heading_section = max_chunks_per_heading_section
        self.tokenizer = tokenizer
        self.logger = pin("StructuredDocumentSplitter")
        self.md_parser = MarkdownNodeParser()
        self._table_splitter = TableAwareSplitter(self._count_tokens)
        self._semantic_splitter = semantic_splitter

    def _gen_section_id(
        self, file_sha256: str, node_text: str, section_group: str | None = None
    ):
        identity = (
            f"{section_group}:{node_text}" if section_group is not None else node_text
        )
        seg_hash = sha256_hex(identity)[:32]
        return f"section_{file_sha256}_{seg_hash}"

    def _count_tokens(self, text: str) -> int:
        try:
            return self.tokenizer.count_tokens(text)
        except Exception as e:
            # tokenizer 异常时保守估算：中文场景 1 字符 ≈ 1-3 token，
            # 取 len//2 确保不会因为低估而漏掉需要分割的超大章节
            self.logger.warning(
                f"[Splitter] tokenizer 计数失败，回退字符估算 | "
                f"error={e} | text_length={len(text)}"
            )
            return max(len(text) // 2, 1)

    def _merge_documents_by_file(
        self, docs: list[Document]
    ) -> tuple[list[Document], dict[tuple[str, str | None], list]]:
        """按文件及显式分组合并页面；无标题文本按页形成独立章节。"""
        file_groups = defaultdict(list)
        for d in docs:
            file_sha256 = d.metadata.get(FILE_SHA256)
            if file_sha256:
                file_groups[file_sha256].append(d)

        merged_docs = []
        file_page_mapping = {}
        sep = "\n\n"
        sep_len = len(sep)

        for file_sha256, page_doc_list in file_groups.items():
            page_doc_list.sort(key=lambda x: x.metadata[PAGE])
            has_headings = any(
                _MARKDOWN_HEADING_RE.search(page_doc.text) for page_doc in page_doc_list
            )
            logical_groups = defaultdict(list)
            for page_doc in page_doc_list:
                group = page_doc.metadata.get(SECTION_GROUP)
                if group is None and not has_headings:
                    group = f"page:{page_doc.metadata[PAGE] - 1}"
                logical_groups[group].append(page_doc)

            for group, group_docs in logical_groups.items():
                sample_meta = group_docs[0].metadata
                text_parts = []
                offset_records = []
                current_global_pos = 0

                for page_doc in group_docs:
                    page_text = page_doc.text
                    page_no = page_doc.metadata[PAGE]
                    text_len = len(page_text)
                    offset_records.append(
                        (current_global_pos, current_global_pos + text_len, page_no)
                    )
                    text_parts.append(page_text)
                    current_global_pos += text_len
                    text_parts.append(sep)
                    current_global_pos += sep_len

                metadata = {
                    FILE_NAME: sample_meta[FILE_NAME],
                    FILE_SHA256: file_sha256,
                    FILE_PATH: sample_meta[FILE_PATH],
                    TOTAL_PAGES: sample_meta[TOTAL_PAGES],
                }
                if group is not None:
                    metadata[SECTION_GROUP] = group
                metadata.update(
                    {
                        key: sample_meta[key]
                        for key in SOURCE_METADATA_KEYS
                        if key in sample_meta
                    }
                )
                source_line_start = metadata.get(LINE_START)
                if type(source_line_start) is int and group_docs:
                    first_text = group_docs[0].text
                    leading_text = first_text[
                        : len(first_text) - len(first_text.lstrip())
                    ]
                    metadata[LINE_START] = source_line_start + leading_text.count("\n")
                merged_docs.append(
                    Document(text="".join(text_parts).strip(), metadata=metadata)
                )
                file_page_mapping[(file_sha256, group)] = offset_records

        return merged_docs, file_page_mapping

    def _lookup_page(self, global_offset: int, offset_list):
        """根据全局偏移查找页码"""
        for g_start, g_end, p_no in offset_list:
            if g_start <= global_offset < g_end:
                return p_no
        return None

    def _process_single_document(
        self,
        doc: Document,
        page_offset_list: list,
        chunk_token_size: int,
        token_splitter: TokenTextSplitter,
        stats: dict[str, int],
    ) -> list[TextNode]:
        """处理单个文档（同步）"""
        limit = chunk_token_size
        doc_nodes = []
        doc_text = doc.text.strip()

        if not doc_text:
            return doc_nodes

        file_sha256 = doc.metadata.get(FILE_SHA256, _UNKNOWN_VALUE)
        file_name = doc.metadata.get(FILE_NAME, _UNKNOWN_VALUE)
        section_group = doc.metadata.get(SECTION_GROUP)
        doc_total_len = len(doc_text)

        # Markdown按标题切章节
        md_section_nodes = self.md_parser.get_nodes_from_documents([doc])
        if not md_section_nodes:
            self.logger.warning(
                f"[Splitter] MarkdownNodeParser 未切出章节，整篇作为单个 section | "
                f"file={file_name} | text_length={doc_total_len}"
            )
            md_section_nodes = [TextNode(text=doc_text)]

        self.logger.debug(
            f"[Splitter] 处理文档: {file_name} | "
            f"章节数: {len(md_section_nodes)} | "
            f"文档长度: {doc_total_len} 字符"
        )

        # 处理每个章节
        for section_node in md_section_nodes:
            section_raw_text = section_node.text.strip()
            if not section_raw_text:
                continue

            stats["total_sections"] += 1

            section_id = self._gen_section_id(
                file_sha256, section_raw_text, section_group
            )
            section_start = section_node.start_char_idx or 0
            section_end = section_node.end_char_idx or len(section_raw_text)
            section_tokens = self._count_tokens(section_raw_text)

            if section_tokens > limit:
                # 触发分割
                stats["split_sections"] += 1

                self.logger.debug(
                    f"[Splitter] 超大章节触发分割 | file={file_name} | "
                    f"tokens={section_tokens} | limit={limit}"
                )

                # 表格感知分割：检测表格边界，确保表格不被切碎
                table_blocks = self._table_splitter.find_table_blocks(section_raw_text)
                if table_blocks:
                    sub_nodes = self._table_splitter.split(
                        section_raw_text, table_blocks, limit, token_splitter
                    )
                elif self._semantic_splitter is not None:
                    # 语义分块：按句子 embedding 相似度断句，替代 token 硬切；
                    # 返回 None（句子过少/超上限/embedding 失败）时回退硬切。
                    semantic_nodes = self._semantic_splitter.split(
                        section_raw_text, limit, token_splitter
                    )
                    if semantic_nodes:
                        sub_nodes = semantic_nodes
                    else:
                        sub_nodes = token_splitter.get_nodes_from_documents(
                            [Document(text=section_raw_text)]
                        )
                else:
                    sub_nodes = token_splitter.get_nodes_from_documents(
                        [Document(text=section_raw_text)]
                    )

                section_chunk_limit = (
                    self.max_chunks_per_grouped_section
                    if section_group is not None
                    else self.max_chunks_per_heading_section
                )
                bounded = len(sub_nodes) > section_chunk_limit
                if bounded:
                    stats["total_sections"] += (
                        len(sub_nodes) - 1
                    ) // section_chunk_limit

                previous_node: TextNode | None = None
                for seq, sub_node in enumerate(sub_nodes):
                    if not sub_node.text.strip():
                        continue

                    if HEADER_PATH in section_node.metadata:
                        sub_node.metadata.setdefault(
                            HEADER_PATH, section_node.metadata[HEADER_PATH]
                        )

                    group_index = seq // section_chunk_limit if bounded else 0
                    chunk_section_id = (
                        f"{section_id}_{group_index}" if bounded else section_id
                    )
                    chunk_section_seq = seq % section_chunk_limit if bounded else seq
                    chunks_in_group = (
                        min(
                            section_chunk_limit,
                            len(sub_nodes) - group_index * section_chunk_limit,
                        )
                        if bounded
                        else len(sub_nodes)
                    )

                    if (
                        previous_node is not None
                        and chunk_section_seq > 0
                        and RECONSTRUCTION_SKIP_CHARS not in sub_node.metadata
                        and previous_node.metadata.get(CONTENT_TYPE)
                        != ContentType.TABLE
                        and sub_node.metadata.get(CONTENT_TYPE) != ContentType.TABLE
                    ):
                        sub_node.metadata[RECONSTRUCTION_SKIP_CHARS] = (
                            self._overlap_prefix_chars(
                                previous_node.text,
                                previous_node.end_char_idx,
                                sub_node.text,
                                sub_node.start_char_idx,
                            )
                        )
                    if bounded and chunk_section_seq == 0:
                        sub_node.metadata[RECONSTRUCTION_SKIP_CHARS] = 0

                    real_start = section_start + (sub_node.start_char_idx or 0)
                    real_end = section_start + (
                        sub_node.end_char_idx or len(sub_node.text)
                    )
                    real_start = max(0, min(real_start, doc_total_len - 1))
                    real_end = max(0, min(real_end, doc_total_len))

                    if real_start > real_end:
                        real_start, real_end = real_end, real_start

                    self._attach_metadata(
                        node=sub_node,
                        file_sha256=file_sha256,
                        file_name=file_name,
                        section_id=chunk_section_id,
                        section_seq=chunk_section_seq,
                        char_start=real_start,
                        char_end=real_end,
                        total_chunks_in_section=chunks_in_group,
                    )

                    # 回填页码
                    p_start = self._lookup_page(real_start, page_offset_list)
                    p_end = self._lookup_page(
                        max(real_end - 1, real_start), page_offset_list
                    )
                    if p_start is not None:
                        sub_node.metadata[PAGE_START] = p_start
                    if p_end is not None:
                        sub_node.metadata[PAGE_END] = p_end

                    doc_nodes.append(sub_node)
                    previous_node = sub_node
            else:
                # 不分割
                self._attach_metadata(
                    node=section_node,
                    file_sha256=file_sha256,
                    file_name=file_name,
                    section_id=section_id,
                    section_seq=0,
                    char_start=section_start,
                    char_end=section_end,
                    total_chunks_in_section=1,
                )

                p_start = self._lookup_page(section_start, page_offset_list)
                p_end = self._lookup_page(
                    max(section_end - 1, section_start), page_offset_list
                )
                if p_start is not None:
                    section_node.metadata[PAGE_START] = p_start
                if p_end is not None:
                    section_node.metadata[PAGE_END] = p_end

                doc_nodes.append(section_node)

        source_details = {
            key: doc.metadata[key]
            for key in SOURCE_METADATA_KEYS
            if key in doc.metadata
        }
        for node in doc_nodes:
            node.metadata.update(source_details)
            source_line_start = doc.metadata.get(LINE_START)
            char_start = node.metadata.get(CHAR_START)
            if (
                type(source_line_start) is int
                and source_line_start > 0
                and type(char_start) is int
                and char_start >= 0
            ):
                node.metadata[LINE_START] = source_line_start + doc_text[
                    : min(char_start, len(doc_text))
                ].count("\n")
        return doc_nodes

    def split(
        self,
        docs: list[Document],
    ) -> list[TextNode]:
        """分割文档列表（同步）。

        注意：本方法本身是同步的。当需要并行处理多个文档时，
        上层 RagChoreographer 应将每个文档的分割作为独立任务提交到线程池，
        而非在本方法内部做并行。这样可以保证：
        - RagChoreographer 控制线程生命周期
        - 取消时 RagChoreographer 只需取消未开始的 future

        Args:
            docs: 待分割的 Document 列表。
        """
        if not docs:
            return []

        effective_size = self.chunk_token_size
        effective_overlap = self.chunk_overlap
        if type(effective_size) is not int or effective_size <= 0:
            raise ValueError("chunk_token_size 必须是正整数")
        if (
            type(effective_overlap) is not int
            or not 0 <= effective_overlap < effective_size
        ):
            raise ValueError("chunk_overlap 必须是小于 chunk_token_size 的非负整数")
        token_splitter = TokenTextSplitter(
            chunk_size=effective_size,
            chunk_overlap=effective_overlap,
            tokenizer=self.tokenizer.encode,
        )

        self.logger.info(f"[Splitter] 开始分割 {len(docs)} 个Document")

        # 每次调用独立统计，避免并发索引时互相覆盖。
        stats = {
            "total_sections": 0,
            "split_sections": 0,
        }

        # 1. 按文件合并页面
        merged_docs, file_page_mapping = self._merge_documents_by_file(docs)
        self.logger.info(f"[Splitter] 合并为 {len(merged_docs)} 个文档")

        # 2. 逐个同步处理每个文档（无内部并行）
        #    并行由 RagChoreographer 在更高层编排（按文件粒度提交到线程池）
        all_nodes = []

        for doc in merged_docs:
            try:
                nodes = self._process_single_document(
                    doc,
                    file_page_mapping[
                        (doc.metadata[FILE_SHA256], doc.metadata.get(SECTION_GROUP))
                    ],
                    effective_size,
                    token_splitter,
                    stats,
                )
                all_nodes.extend(nodes)
            except Exception:
                self.logger.exception(
                    f"[Splitter] 处理文档失败 | "
                    f"file={doc.metadata.get(FILE_NAME, _UNKNOWN_VALUE)}",
                )
                raise

        self.logger.info(
            f"[Splitter] 分割完成 | "
            f"总chunk={len(all_nodes)} | "
            f"章节数={stats['total_sections']} | "
            f"触发分割={stats['split_sections']}"
        )

        return all_nodes

    def _overlap_prefix_chars(
        self,
        previous_text: str,
        previous_end_char_idx: int | None,
        current_text: str,
        current_start_char_idx: int | None,
    ) -> int:
        """根据 splitter 的字符偏移计算相邻 chunk 的实际重叠长度。"""
        if not previous_text or not current_text:
            self.logger.warning(
                "[Overlap] 无法计算字符重叠：文本为空 | "
                "previous_len=%d | current_len=%d",
                len(previous_text),
                len(current_text),
            )
            return 0

        if (
            type(previous_end_char_idx) is not int
            or type(current_start_char_idx) is not int
        ):
            self.logger.warning(
                "[Overlap] 无法计算字符重叠：字符偏移无效 | "
                "previous_end=%r | current_start=%r",
                previous_end_char_idx,
                current_start_char_idx,
            )
            return 0

        overlap = previous_end_char_idx - current_start_char_idx
        if overlap <= 0:
            return 0
        if overlap > min(len(previous_text), len(current_text)):
            self.logger.warning(
                "[Overlap] 字符偏移超出 chunk 长度 | overlap=%d | "
                "previous_len=%d | current_len=%d",
                overlap,
                len(previous_text),
                len(current_text),
            )
            return 0

        # 校验偏移计算出的区间确实对应文本重叠，防止错误地跳过正文。
        if previous_text[-overlap:] != current_text[:overlap]:
            self.logger.warning(
                "[Overlap] 字符偏移与 chunk 文本不匹配 | overlap=%d | "
                "previous_end=%d | current_start=%d",
                overlap,
                previous_end_char_idx,
                current_start_char_idx,
            )
            return 0
        return overlap

    def _attach_metadata(
        self,
        node: TextNode,
        file_sha256: str,
        file_name: str,
        section_id: str,
        section_seq: int,
        char_start: int,
        char_end: int,
        total_chunks_in_section: int,
    ):
        """附加元数据到节点"""
        chunk_hash = sha256_hex(f"{section_id}:{section_seq}:{node.text}")[:32]
        chunk_id = f"chunk_{file_sha256}_{chunk_hash}"

        node.node_id = chunk_id
        node.metadata[CHUNK_ID] = chunk_id
        node.metadata[FILE_NAME] = file_name
        node.metadata[FILE_SHA256] = file_sha256
        node.metadata[SECTION_ID] = section_id
        node.metadata[SECTION_SEQ] = section_seq
        node.metadata.setdefault(RECONSTRUCTION_SKIP_CHARS, 0)
        node.metadata[TOTAL_CHUNKS_IN_SECTION] = total_chunks_in_section
        node.metadata[CHAR_START] = char_start
        node.metadata[CHAR_END] = char_end
        node.metadata[CHUNK_LENGTH] = len(node.text)
        node.metadata[TOKEN_COUNT] = self._count_tokens(node.text)
        # 保留 MarkdownNodeParser 自动生成的章节标题链，供 LLM 理解上下文层级
        if HEADER_PATH in node.metadata:
            node.metadata[HEADING_PATH] = node.metadata[HEADER_PATH]
