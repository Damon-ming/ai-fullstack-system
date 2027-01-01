# app-server/src/com/damon/ming/ai/rag/source/office/docx/doc_data_source.py
"""
DOCX 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

使用 python-docx 提取 .docx 文件的文本和表格内容。
旧版 .doc（BIFF 格式）无法直接读取，需先转换为 .docx。

工业级特性：
  - 标题感知：识别 Heading 1~9 样式，保留层级信息
  - 表格提取：将 Word 表格格式化为 Markdown 表格
  - 文本框提取：w:txbxContent 浮动文本框按宿主段落归集（doc.paragraphs 不含）
  - 可配置：是否包含表格、是否提取内嵌图片

可配置项由 DataSourceManager 注入：office 公共项（图片 / 批注 / 各类标记词
与 vision 服务）打包为 OfficeExtractOptions 经 ``office`` 参数传入，
对应 source.yaml 的 office 节点：
  - doc.include_tables: 是否提取表格为 Markdown 表格
  - doc.nested_table_owner_label: 嵌套表格"归属"列的列头文案
    （缺省 "归属"，随模型语言调整）
  - office.include_images: 是否提取内嵌图片并 OCR
  - office.include_comments: 是否提取批注（comments）并锚定到文字区间
  - office.comment_context_prefix: 批注输出标记词
  - office.comment_reply_prefix: 线程评论回复标记词（commentsExtended*.xml 存在时生效）
  - office.image_prefix: 图片 OCR/VLM 文本标记词（空串不加标记）

page 语义：按 page break 分页，每个正文页对应一个 Document。
"""

import os

from llama_index.core import Document
from src.com.damon.ming.ai.metadata_keys import (
    ELEMENT_ANCHORS,
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    IMAGE_PATHS,
    PAGE,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import (
    IMAGES_DIR_NAME,
    LocalDirectoryDataSource,
)
from src.com.damon.ming.ai.rag.source.office.common.anchor_label import (
    anchor_snippet,
)
from src.com.damon.ming.ai.rag.source.office.common.element_anchor_type import (
    ElementAnchor,
    ElementAnchorType,
)
from src.com.damon.ming.ai.rag.source.office.common.office_comment import (
    OfficeComment,
    format_comment_lines,
)
from src.com.damon.ming.ai.rag.source.office.common.options import (
    OfficeExtractOptions,
)
from src.com.damon.ming.ai.rag.source.office.docx.doc_extract import (
    TextboxBlockKind,
    extract_paragraphs,
    extract_tables,
    extract_textboxes,
)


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
    _extra_stats = (
        ("total_pages", 0),
        ("total_tables", 0),
        ("total_comments", 0),
        ("total_textboxes", 0),
    )
    _summary_fields = (
        ("total_pages", "总页数"),
        ("total_tables", "总表格"),
        ("total_comments", "总批注"),
        ("total_textboxes", "总文本框"),
    )

    def __init__(
        self,
        folder_path: str,
        include_tables: bool,
        nested_table_owner_label: str,
        office: OfficeExtractOptions,
    ):
        super().__init__(folder_path)
        self._images_dir = os.path.join(folder_path, IMAGES_DIR_NAME)
        self._office = office

        self._include_tables = include_tables
        # 嵌套表格"归属"列的列头文案（source.yaml doc.nested_table_owner_label，必填）
        self._nested_owner_label = nested_table_owner_label

    def _render_textbox_block(
        self,
        txbx_blocks: list[tuple[TextboxBlockKind, str | int]],
        r_id_to_text: dict[str, str],
        r_id_to_path: dict[str, str],
        comment_by_cid: dict[int, OfficeComment],
        page_image_list: list[str],
        page_comment_list: list[OfficeComment],
    ) -> str:
        """将一个文本框的有序内容块渲染为单个文本段。

        连续 text 块用 \\n 连接（保持段落内文本流），
        不同类型块之间用 \\n\\n 分隔（与段落级尾随块一致）；
        图片加 image_prefix（复用 format_image_text），批注加 comment_context_prefix
        （复用 format_comment_line）。图片/批注的路径与锚点
        同步写入 page_image_list / page_comment_list。
        """
        from src.com.damon.ming.ai.rag.source.office.common.office_comment import (
            format_comment_line,
        )

        # 先把所有块解析为 (kind, text) 列表，保留类型信息
        resolved: list[tuple[str, str]] = []
        for kind, data in txbx_blocks:
            if kind == "text":
                resolved.append(("text", data))  # type: ignore[arg-type]
            elif kind == "table":
                resolved.append(("table", data))  # type: ignore[arg-type]
            elif kind == "image":
                r_id = data  # type: ignore[assignment]
                ocr_text = r_id_to_text.get(r_id, "")
                if ocr_text:
                    resolved.append(("image", self._office.format_image_text(ocr_text)))
                img_path = r_id_to_path.get(r_id, "")
                if img_path:
                    page_image_list.append(img_path)
            elif kind == "comment":
                cid = data  # type: ignore[assignment]
                comment = comment_by_cid.get(cid)
                if comment:
                    resolved.append(("comment", format_comment_line(comment)))
                    page_comment_list.append(comment)

        # 合并连续 text 块（用 \n），不同类型块之间用 \n\n
        # 追踪上一个块的类型，只在连续 text 时用 \n 合并
        parts: list[str] = []
        prev_kind = ""
        for kind, text in resolved:
            if kind == "text" and prev_kind == "text":
                # 连续 text 块：用 \n 追加到上一个 text 块
                parts[-1] += "\n" + text
            else:
                parts.append(text)
            prev_kind = kind
        return "\n\n".join(parts) if parts else ""

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 DOCX 文件"""
        file_name = os.path.basename(file_path)

        file_sha256 = self._get_file_sha256(file_path)

        # .doc 不会到达这里：_extensions 只含 .docx，旧版 .doc 由
        # DataSourceManager 经 legacy_office_converter 转成 .docx 后再解析
        from docx import Document as DocxDocument

        doc = DocxDocument(file_path)

        # ── 统一遍历 body 段落，同时处理分页、文本和图片 ──────────────
        from docx.oxml.ns import qn

        body_element = doc.element.body
        if not list(body_element.iter(qn("w:p"))):
            self.logger.warning(f"[DocDataSource] 空文档: {file_name}")
            return []

        # 提取所有段落文本和标题层级
        paragraphs: list[tuple[str, int | None]] = extract_paragraphs(doc)

        # 段落索引 → 锚点标签（前 20 字符摘要），供 ELEMENT_ANCHORS 使用；
        # 键与 doc.paragraphs / page_paras 的 pidx 同口径
        para_snippet: dict[int, str] = {
            i: anchor_snippet(text) for i, (text, _) in enumerate(paragraphs)
        }

        # ── 浮动文本框提取：w:txbxContent 不在 doc.paragraphs 内，单独收集 ──
        # 锚点口径与表格/图片/批注一致：宿主顶层段落索引，表格内文本框
        # 归入表格前最近段落，文档以表格开头时为 -1（回退第 1 页末尾）。
        textbox_map, textbox_image_r_ids, textbox_comment_cids = extract_textboxes(
            body_element, owner_label=self._nested_owner_label
        )

        # 检查文档是否有内容
        if (
            not any(text for text, _ in paragraphs)
            and not any(textbox_map.values())
            and not self._office.include_images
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
        # 元素锚点（宿主段落摘要）进 metadata[ELEMENT_ANCHORS]。
        para_comments: dict[int, list[OfficeComment]] = {}
        total_comments_count = 0
        if self._office.include_comments:
            from src.com.damon.ming.ai.rag.source.office.common.office_comment.docx_comments import (
                build_page_comments,
            )

            para_comments, total_comments_count = build_page_comments(
                doc,
                body_element,
                self._office.comment_context_prefix,
                reply_prefix=self._office.comment_reply_prefix,
            )

        # 构建 cid → OfficeComment 完整映射（含文本框内批注），
        # 用于文本框块渲染；随后从段落级批注中移除文本框内批注避免重复
        comment_by_cid: dict[int, OfficeComment] = {}
        for comments in para_comments.values():
            for c in comments:
                comment_by_cid[c.sort_key] = c

        # 文本框内批注由文本框块渲染，从段落级批注中移除以避免重复
        if textbox_comment_cids and para_comments:
            for cid in textbox_comment_cids:
                for para_idx in list(para_comments.keys()):
                    para_comments[para_idx] = [
                        c for c in para_comments[para_idx] if c.sort_key != cid
                    ]
                    if not para_comments[para_idx]:
                        del para_comments[para_idx]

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
            tables_with_position = extract_tables(
                doc, owner_label=self._nested_owner_label
            )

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
        # 文本框内图片由文本框块渲染，从段落级图片中移除以避免重复。
        image_texts: list[str] = []
        para_images: dict[int, list[tuple[str, str]]] = {}
        r_id_to_text: dict[str, str] = {}
        r_id_to_path: dict[str, str] = {}
        if self._office.include_images:
            from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
                extract_images_from_docx,
            )

            docx_images = extract_images_from_docx(
                doc, self._images_dir, file_path, file_sha256
            )
            image_text_results = self._office.vision.extract_texts(
                [img_path for img_path, _, _ in docx_images]
            )

            for (img_path, paragraph_index, r_id), img_text in zip(
                docx_images, image_text_results
            ):
                # 构建 r_id → OCR文本 / 路径映射，供文本框内图片渲染
                r_id_to_text[r_id] = img_text
                r_id_to_path[r_id] = img_path

                if not img_text:
                    continue
                image_texts.append(img_text)
                # 文本框内图片由文本框块渲染，不在段落级重复
                if r_id in textbox_image_r_ids:
                    continue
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
            page_textbox_count = 0
            # 本页元素锚点：[{"type","label"}]，顺序与 segments 中文本块一致；
            # label 为宿主段落前 20 字符摘要，锚点 -1（文档开头）给空串
            page_anchors: list[ElementAnchor] = []

            def anchor_label(pidx: int) -> str:
                return para_snippet.get(pidx, "")

            def flush_paragraphs() -> None:
                if para_lines:
                    segments.append("\n".join(para_lines))
                    para_lines.clear()

            # 文档以表格开头（锚点 -1）：插到第 1 页段落之前
            if page_no == 1:
                if pre_tables:
                    self.logger.debug(
                        f"[DocDataSource] 表格锚点在文档开头，"
                        f"插入第 1 页开头 | file={file_name} | "
                        f"count={len(pre_tables)}"
                    )
                for tbl_text in pre_tables:
                    segments.append(tbl_text)
                    page_table_count += 1
                    page_anchors.append(
                        ElementAnchor(type=ElementAnchorType.TABLE, label="")
                    )

            for pidx, text, level in page_paras:
                para_lines.append(f"{'#' * min(level, 6)} {text}" if level else text)
                # 浮动文本框内容块插到宿主段落正后方（先于图片/表格/批注）
                for txbx_blocks in textbox_map.get(pidx, []):
                    flush_paragraphs()
                    txbx_text = self._render_textbox_block(
                        txbx_blocks,
                        r_id_to_text,
                        r_id_to_path,
                        comment_by_cid,
                        page_image_list,
                        page_comment_list,
                    )
                    if txbx_text:
                        segments.append(txbx_text)
                        page_textbox_count += 1
                        page_anchors.append(
                            ElementAnchor(
                                type=ElementAnchorType.TEXTBOX,
                                label=anchor_label(pidx),
                            )
                        )
                # 图片 OCR 文本插到锚点段落正后方（与批注同规则，\n\n 分段）
                for img_text, img_path in para_images.get(pidx, []):
                    flush_paragraphs()
                    segments.append(self._office.format_image_text(img_text))
                    page_image_list.append(img_path)
                    page_anchors.append(
                        ElementAnchor(
                            type=ElementAnchorType.IMAGE, label=anchor_label(pidx)
                        )
                    )
                # 表格按文档顺序插到锚点段落之后（批注之前，批注永远最后）
                for tbl_text in para_tables.get(pidx, []):
                    flush_paragraphs()
                    segments.append(tbl_text)
                    page_table_count += 1
                    page_anchors.append(
                        ElementAnchor(
                            type=ElementAnchorType.TABLE, label=anchor_label(pidx)
                        )
                    )
                # 批注块插到锚点段落正后方（每条批注一个 \n\n 分段）；
                # 锚点标签进 metadata[ELEMENT_ANCHORS]（type=comment）
                pidx_comments = para_comments.get(pidx, [])
                if pidx_comments:
                    flush_paragraphs()
                    segments.extend(format_comment_lines(pidx_comments))
                    page_comment_list.extend(pidx_comments)
                    for _ in pidx_comments:
                        page_anchors.append(
                            ElementAnchor(
                                type=ElementAnchorType.COMMENT,
                                label=anchor_label(pidx),
                            )
                        )

            flush_paragraphs()

            # 锚点段落未知（-1）的文本框/批注/图片回退到第 1 页末尾
            if page_no == 1:
                fb_textboxes = textbox_map.get(-1, [])
                fb_comments = para_comments.get(-1, [])
                fb_images = para_images.get(-1, [])
                if fb_textboxes or fb_comments or fb_images:
                    self.logger.debug(
                        f"[DocDataSource] 锚点未知内容回退第 1 页末尾 | "
                        f"file={file_name} | 文本框={len(fb_textboxes)} "
                        f"批注={len(fb_comments)} 图片={len(fb_images)}"
                    )
                for txbx_blocks in fb_textboxes:
                    txbx_text = self._render_textbox_block(
                        txbx_blocks,
                        r_id_to_text,
                        r_id_to_path,
                        comment_by_cid,
                        page_image_list,
                        page_comment_list,
                    )
                    if txbx_text:
                        segments.append(txbx_text)
                        page_textbox_count += 1
                        page_anchors.append(
                            ElementAnchor(type=ElementAnchorType.TEXTBOX, label="")
                        )
                if fb_comments:
                    segments.extend(format_comment_lines(fb_comments))
                    page_comment_list.extend(fb_comments)
                    for _ in fb_comments:
                        page_anchors.append(
                            ElementAnchor(type=ElementAnchorType.COMMENT, label="")
                        )
                for img_text, img_path in fb_images:
                    segments.append(self._office.format_image_text(img_text))
                    page_image_list.append(img_path)
                    page_anchors.append(
                        ElementAnchor(type=ElementAnchorType.IMAGE, label="")
                    )

            page_text = "\n\n".join(seg for seg in segments if seg.strip())

            # 空白页也生成文档，标记为空白。
            # 判断基于段落原始文本：仅含空标题（如 "# "）的页面同样视为空白，
            # 避免拼接出 "#" 这类无意义文本流入 splitter。
            # 例外：仅含批注/图片/表格/文本框的页面不算空白（这些本身是内容）。
            has_content = any(text.strip() for _, text, _ in page_paras)
            is_empty_page = (
                not has_content
                and not page_comment_list
                and not page_image_list
                and page_table_count == 0
                and page_textbox_count == 0
            )

            metadata = {
                FILE_NAME: file_name,
                FILE_PATH: file_path,
                FILE_SHA256: file_sha256,
                SOURCE_REF_ID: file_sha256,
                PAGE: page_no,
                TOTAL_PAGES: total_physical_pages,
            }
            if page_image_list:
                metadata[IMAGE_PATHS] = page_image_list
            if page_anchors:
                metadata[ELEMENT_ANCHORS] = page_anchors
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
        self._stats["total_textboxes"] += sum(len(v) for v in textbox_map.values())

        self.logger.info(
            f"[DocDataSource] 读取成功 | file={file_name} | "
            f"物理页={total_physical_pages} | 内容页={content_pages} | "
            f"表格={len(tables_with_position)} | 图片={len(image_texts)} | "
            f"批注={total_comments_count} | "
            f"文本框={sum(len(v) for v in textbox_map.values())} | "
            f"sha256={file_sha256[:8]}..."
        )
        return docs
