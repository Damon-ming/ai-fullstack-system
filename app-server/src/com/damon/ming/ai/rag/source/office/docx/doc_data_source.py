# app-server/src/com/damon/ming/ai/rag/source/office/docx/doc_data_source.py
"""
DOCX 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

使用 python-docx 提取 .docx 文件的文本和表格内容。
旧版 .doc（BIFF 格式）无法直接读取，需先转换为 .docx。

工业级特性：
  - 标题感知：识别 Heading 1~9 样式，保留层级信息
  - 表格提取：将 Word 表格格式化为 Markdown 表格
  - 可配置：是否包含表格、是否提取内嵌图片

可配置项由 DataSourceManager 注入（图片 / 批注公共项来自 source.yaml 的 office 节点）：
  - doc.include_tables: 是否提取表格为 Markdown 表格
  - office.include_images: 是否提取内嵌图片并 OCR
  - office.include_comments: 是否提取批注（comments）并锚定到文字区间
  - office.comment_context_prefix: 批注输出标记词
  - office.comment_reply_prefix: 线程评论回复标记词（commentsExtended*.xml 存在时生效）
  - office.image_prefix: 图片 OCR/VLM 文本标记词（空串不加标记）

page 语义：按 page break 分页，每个正文页对应一个 Document。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from llama_index.core import Document

if TYPE_CHECKING:
    from docx.document import Document as DocxDocumentType

from src.com.damon.ming.ai.metadata_keys import (
    COMMENT_ANCHORS,
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import (
    IMAGES_DIR_NAME,
    LocalDirectoryDataSource,
)
from src.com.damon.ming.ai.rag.source.common.markdown_table import format_markdown_table
from src.com.damon.ming.ai.rag.source.office.common.office_comment import (
    OfficeComment,
    format_comment_line,
)

# 匹配 Word 内置标题样式的正则：Heading 1 ~ Heading 9
_HEADING_PATTERN = re.compile(r"^Heading\s+(\d+)$", re.IGNORECASE)


@register_engine("doc")
class LocalDocDataSource(LocalDirectoryDataSource):
    """DOCX 文件加载实现，同步处理。

    上层 RagChoreographer 使用 asyncio.to_thread 或 ThreadPoolExecutor
    将本类的调用提交到线程池，本类不感知线程环境。
    """

    _log_tag = "DocDataSource"
    _logger_name = "LocalDocDataSource"
    _extensions = (".docx",)
    _skip_warning = "跳过不支持的格式/不存在文件"
    _extra_stats = (("total_pages", 0), ("total_tables", 0), ("total_comments", 0))
    _summary_fields = (
        ("total_pages", "总页数"),
        ("total_tables", "总表格"),
        ("total_comments", "总批注"),
    )

    def __init__(
        self,
        folder_path: str,
        include_tables: bool,
        comment_reply_prefix: str,
        include_images: bool = False,
        include_comments: bool = False,
        comment_context_prefix: str = "",
        image_prefix: str = "",
        vision_service=None,
        vision_pool=None,
    ):
        super().__init__(folder_path)
        self._images_dir = os.path.join(folder_path, IMAGES_DIR_NAME)
        self.include_images = include_images
        self.vision_service = vision_service
        self.vision_pool = vision_pool

        self._include_tables = include_tables
        self._include_comments = include_comments
        # 标记词支持空/None，统一归一为 ""
        self._comment_context_prefix = comment_context_prefix or ""
        # 回复标记词：空串表示不加标记词（"作者（被回复者）"）
        self._comment_reply_prefix = comment_reply_prefix or ""
        # 图片标记词：空串表示不加标记词（直接追加图片文本）
        self._image_prefix = image_prefix or ""

    def _format_image_text(self, text: str) -> str:
        """图片 OCR/VLM 文本块：有标记词时输出 "[{prefix}]\n{text}"。"""
        if self._image_prefix:
            return f"[{self._image_prefix}]\n{text}"
        return text

    def _extract_paragraphs(
        self, doc: DocxDocumentType
    ) -> list[tuple[str, int | None]]:
        """提取段落文本和标题层级。

        Returns:
            list of (text, heading_level)
            heading_level 为 None 表示普通段落，1-9 表示标题层级。
        """
        results: list[tuple[str, int | None]] = []
        for para in doc.paragraphs:
            text = para.text.strip()

            # 检测标题样式
            heading_level = None
            style_name = para.style.name if para.style else ""
            match = _HEADING_PATTERN.match(style_name)
            if match:
                heading_level = int(match.group(1))

            results.append((text, heading_level))

        return results

    @staticmethod
    def _extract_tables(doc: DocxDocumentType) -> list[tuple[str, int]]:
        """提取 Word 表格并返回（表格文本, 锚点段落索引）。

        返回列表中的每个元素是 (markdown_table_text, paragraph_index)，
        paragraph_index 是表格前最后一个顶层段落的索引（0-based），
        作为锚点：表格文本插到该段落之后、下一个块级元素之前，
        保持与原文档的顺序一致。文档以表格开头时锚点为 -1。
        """

        tables: list[tuple[str, int]] = []

        # 遍历 body 直接子元素，记录表格前最近的顶层段落
        body_elements = list(doc.element.body)

        current_para_idx = -1  # 当前段落索引（body 直接子 w:p，即顶层段落）
        table_count = 0  # 已遍历到的表格数，即当前表格在 doc.tables 中的索引

        for element in body_elements:
            if element.tag.endswith("}p"):  # w:p 元素
                # 更新当前段落索引
                current_para_idx += 1
            elif element.tag.endswith("}tbl"):  # w:tbl 元素
                table_count_before = table_count
                table_count += 1

                if table_count_before < len(doc.tables):
                    table = doc.tables[table_count_before]
                    if table and table.rows:
                        rows: list[list[str]] = [
                            [cell.text for cell in row.cells] for row in table.rows
                        ]
                        if rows:
                            table_text = format_markdown_table(rows[0], rows[1:])
                            tables.append((table_text, current_para_idx))

        return tables

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 DOCX 文件"""
        file_name = os.path.basename(file_path)
        suffix = Path(file_path).suffix.lower()

        file_sha256 = self._get_file_sha256(file_path)

        if suffix == ".doc":
            self.logger.warning(
                f"[DocDataSource] 跳过旧版 .doc 文件（请先转为 .docx）: {file_name}"
            )
            return []

        from docx import Document as DocxDocument

        doc = DocxDocument(file_path)

        # ── 统一遍历 body 段落，同时处理分页、文本和图片 ──────────────
        from docx.oxml.ns import qn

        body_element = doc.element.body
        if not list(body_element.iter(qn("w:p"))):
            self.logger.warning(f"[DocDataSource] 空文档: {file_name}")
            return []

        # 提取所有段落文本和标题层级
        paragraphs: list[tuple[str, int | None]] = self._extract_paragraphs(doc)

        # 检查文档是否有内容
        if (
            not any(text for text, _ in paragraphs)
            and not self.include_images
            and not self._include_tables
        ):
            self.logger.warning(f"[DocDataSource] 空文档: {file_name}")
            return []

        # 构建"段落索引 -> 页号"映射，并收集分页符位置。
        # 索引口径统一为 body 顶层段落（即 doc.paragraphs），与 _extract_paragraphs
        # 返回的 paragraphs 等长同序；表格内段落归入其前最近的顶层段落，避免递归
        # iter(w:p) 造成索引错位导致丢页/页码偏移。
        page_by_paragraph: dict[int, int] = {}
        body_index_to_top: dict[int, int] = {}
        page_break_indices: set[int] = set()
        current_page = 1
        top_level_index = -1  # 当前最近的顶层段落索引（body 直接子 w:p）
        body_para_index = -1  # body 递归顺序索引（含表格内段落）

        for element in body_element.iter():
            tag = element.tag
            if not isinstance(tag, str) or tag != qn("w:p"):
                continue
            body_para_index += 1
            if element.getparent() is body_element:
                top_level_index += 1
                page_by_paragraph[top_level_index] = current_page
            body_index_to_top[body_para_index] = top_level_index
            if 'w:type="page"' in element.xml:
                page_break_indices.add(top_level_index)
                current_page += 1

        # ── 批注提取：comments.xml 内容 + 正文 commentRange 锚点 ──
        # 锚点是被批注的文字区间（比 pptx 坐标锚定更精确）；
        # 批注块插到锚点所在段落正后方（保持与锚点的邻近性），
        # 锚点描述进 metadata[COMMENT_ANCHORS]。
        para_comments: dict[int, list[OfficeComment]] = {}
        total_comments_count = 0
        if self._include_comments:
            from src.com.damon.ming.ai.rag.source.office.common.office_comment.docx_comments import (
                build_page_comments,
            )

            para_comments, total_comments_count = build_page_comments(
                doc,
                body_element,
                self._comment_context_prefix,
                reply_prefix=self._comment_reply_prefix,
            )

        # 按 page break 分组段落（保留全局段落索引，供批注定位）
        pages: list[list[tuple[int, str, int | None]]] = []
        current_page_paras: list[tuple[int, str, int | None]] = []

        for idx, (text, level) in enumerate(paragraphs):
            current_page_paras.append((idx, text, level))
            if idx in page_break_indices:
                pages.append(current_page_paras)
                current_page_paras = []

        if current_page_paras:
            pages.append(current_page_paras)

        # 无 page break 时整文档为一页
        if not pages:
            pages = [[(i, t, l) for i, (t, l) in enumerate(paragraphs)]]

        total_physical_pages = len(pages)

        # ── 提取表格 ────────────────────────────────────────────
        # 表格不再生成独立 Document，而是按锚点段落插入正文页
        # （与图片/批注同规则），保持原文档"正文/表格/正文"的顺序。
        tables_with_position: list[tuple[str, int]] = []
        if self._include_tables:
            tables_with_position = self._extract_tables(doc)

        # 锚点段落索引 → 表格文本列表（保持文档顺序）；
        # 锚点 -1 表示表格位于文档首段之前
        para_tables: dict[int, list[str]] = {}
        for table_text, anchor_idx in tables_with_position:
            para_tables.setdefault(anchor_idx, []).append(table_text)
        pre_tables: list[str] = para_tables.pop(-1, [])

        # ── 图片提取 + OCR ─────────────────────────────────────
        # 图片 OCR 文本不再生成独立 Document，而是按锚点段落插入正文页
        # （与批注同规则：锚点段落正后方，\n\n 分段），保持图文上下文；
        # 锚点段落未知（-1）的回退第 1 页末尾。
        image_texts: list[str] = []
        para_images: dict[int, list[tuple[str, str]]] = {}
        if self.include_images:
            from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
                extract_image_texts,
                extract_images_from_docx,
            )

            docx_images = extract_images_from_docx(
                doc, self._images_dir, file_path, file_sha256
            )
            image_text_results = extract_image_texts(
                [img_path for img_path, _ in docx_images],
                self.vision_service,
                self.vision_pool,
            )

            for (img_path, paragraph_index), img_text in zip(
                docx_images, image_text_results
            ):
                if not img_text:
                    continue
                image_texts.append(img_text)
                # extract_images_from_docx 返回的是 body 递归顺序索引
                # （含表格内段落），先映射到顶层段落索引；
                # 映射失败的归 -1，回退第 1 页末尾（与批注同规则）。
                top_index = body_index_to_top.get(paragraph_index, -1)
                if top_index not in page_by_paragraph:
                    self.logger.warning(
                        f"[DocDataSource] 图片页码映射失败 | "
                        f"file={file_name} | img={img_path} | "
                        f"paragraph_index={paragraph_index} | top_index={top_index}"
                    )
                    top_index = -1
                para_images.setdefault(top_index, []).append((img_text, img_path))

        # ── 构建 Document 列表 ──────────────────────────────────
        docs: list[Document] = []

        # 先处理所有物理页（包括空白页）
        for page_no, page_paras in enumerate(pages, start=1):
            # 段落间 \n 分隔；挂有批注的段落后插入批注块（\n\n 分隔的独立块），
            # 保持批注与锚点原文的邻近性；锚点只进 metadata
            segments: list[str] = []
            para_lines: list[str] = []
            page_comment_list: list[OfficeComment] = []
            page_image_list: list[str] = []
            page_table_count = 0

            def flush_paragraphs() -> None:
                if para_lines:
                    segments.append("\n".join(para_lines))
                    para_lines.clear()

            # 文档以表格开头（锚点 -1）：插到第 1 页段落之前
            if page_no == 1:
                for tbl_text in pre_tables:
                    segments.append(tbl_text)
                    page_table_count += 1

            for pidx, text, level in page_paras:
                para_lines.append(f"{'#' * min(level, 6)} {text}" if level else text)
                # 图片 OCR 文本插到锚点段落正后方（与批注同规则，\n\n 分段）
                for img_text, img_path in para_images.get(pidx, []):
                    flush_paragraphs()
                    segments.append(self._format_image_text(img_text))
                    page_image_list.append(img_path)
                # 表格按文档顺序插到锚点段落之后（批注之前，批注永远最后）
                for tbl_text in para_tables.get(pidx, []):
                    flush_paragraphs()
                    segments.append(tbl_text)
                    page_table_count += 1
                for comment in para_comments.get(pidx, []):
                    flush_paragraphs()
                    segments.append(format_comment_line(comment))
                    page_comment_list.append(comment)

            flush_paragraphs()

            # 锚点段落未知（-1）的批注/图片回退到第 1 页末尾
            if page_no == 1:
                for comment in para_comments.get(-1, []):
                    segments.append(format_comment_line(comment))
                    page_comment_list.append(comment)
                for img_text, img_path in para_images.get(-1, []):
                    segments.append(self._format_image_text(img_text))
                    page_image_list.append(img_path)

            page_text = "\n\n".join(seg for seg in segments if seg.strip())
            comment_anchors = [
                c.anchor.label for c in page_comment_list if c.anchor and c.anchor.label
            ]

            # 空白页也生成文档，标记为空白。
            # 判断基于段落原始文本：仅含空标题（如 "# "）的页面同样视为空白，
            # 避免拼接出 "#" 这类无意义文本流入 splitter。
            # 例外：仅含批注/图片/表格的页面不算空白（这些本身是内容）。
            has_content = any(text.strip() for _, text, _ in page_paras)
            is_empty_page = (
                not has_content
                and not page_comment_list
                and not page_image_list
                and page_table_count == 0
            )

            metadata = {
                FILE_NAME: file_name,
                FILE_PATH: file_path,
                FILE_SHA256: file_sha256,
                SOURCE_REF_ID: file_sha256,
                PAGE: page_no,
                TOTAL_PAGES: total_physical_pages,
            }
            if comment_anchors:
                metadata[COMMENT_ANCHORS] = comment_anchors
            if page_image_list:
                metadata["images"] = page_image_list
            docs.append(
                Document(
                    text="" if is_empty_page else page_text.strip(),
                    metadata=metadata,
                )
            )

        # 统计实际有内容的页数（排除空白页）
        content_pages = sum(1 for doc in docs if doc.text.strip())

        self._stats["total_pages"] += content_pages
        self._stats["total_tables"] += len(tables_with_position)
        self._stats["total_comments"] += total_comments_count

        self.logger.info(
            f"[DocDataSource] 读取成功 | file={file_name} | "
            f"物理页={total_physical_pages} | 内容页={content_pages} | "
            f"表格={len(tables_with_position)} | 图片={len(image_texts)} | "
            f"批注={total_comments_count} | "
            f"sha256={file_sha256[:8]}..."
        )
        return docs
