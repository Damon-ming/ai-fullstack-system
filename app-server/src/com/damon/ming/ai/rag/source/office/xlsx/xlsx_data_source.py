# app-server/src/com/damon/ming/ai/rag/source/office/xlsx/xlsx_data_source.py
"""
Excel (XLSX) 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

与 CSV 数据源的核心差异：
  - 多 sheet 支持：每个 sheet 独立生成一组 Document（page_index 跨 sheet 递增）
  - 使用 openpyxl read_only 模式流式逐行读取，避免整本工作簿常驻内存
  - 空单元格自动填充为空字符串
  - 公式结果读取缓存值（openpyxl 的 data_only=True）

可配置项由 DataSourceManager 注入：office 公共项（图片 / 批注 / 各类标记词
与 vision 服务）打包为 OfficeExtractOptions 经 ``office`` 参数传入，
对应 source.yaml 的 office 节点：
  - office.include_images / include_comments / comment_context_prefix
    （xlsx 无 include_tables：逐行流式读取后直接渲染为 Markdown 表格，无可开关的表格提取步骤；
      include_comments 一个开关同时覆盖传统 Note 与 Excel 365 线程评论，
      标记词统一用 comment_context_prefix）
  - office.comment_reply_prefix: 线程评论回复标记词，仅 threaded comment 使用
  - office.image_prefix: 图片 OCR/VLM 文本标记词（空串不加标记）
  - xlsx.batch_rows: 每个 Document 的数据行数
  - xlsx.sheet_source_prefix: SOURCE_CONTEXT 文案前缀

图片锚定：drawing part 的 <xdr:from><xdr:row> 给出 0 基行号，+1 后与
physical_row_num 对齐；OCR 文本追加到锚定行所在的行分批 Document，
锚点落在表头/数据区间外的图片归入行号最近的批次；sheet 无任何数据
批次时，表头 + 批注 + 图片 OCR 合并为一条聚合 Document（占一个 PAGE）。

page 语义：每个 sheet 的每个 batch = 一"页"，sheet_name 写入 metadata。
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
    ROW_END,
    ROW_START,
    SECTION_GROUP,
    SHEET_NAME,
    SOURCE_CONTEXT,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import (
    IMAGES_DIR_NAME,
    LocalDirectoryDataSource,
)
from src.com.damon.ming.ai.rag.source.common.comment import (
    OfficeComment,
    format_comment_lines,
)
from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    VisionImageExtractor,
)
from src.com.damon.ming.ai.rag.source.common.markdown_table import format_markdown_table
from src.com.damon.ming.ai.rag.source.csv.csv_data_source import section_group_batch
from src.com.damon.ming.ai.rag.source.office.common.anchor_label import (
    anchor_snippet,
)
from src.com.damon.ming.ai.rag.source.office.common.element_anchor_type import (
    ElementAnchor,
    ElementAnchorType,
)
from src.com.damon.ming.ai.rag.source.office.xlsx.xlsx_comments import (
    load_sheet_comments,
)
from src.com.damon.ming.ai.rag.source.office.xlsx.xlsx_extract import (
    cell_to_text,
    row_distance,
    trim_trailing_empty,
)
from src.com.damon.ming.ai.rag.source.office.xlsx.xlsx_images import (
    extract_sheet_images,
)
from src.com.damon.ming.ai.rag.source.params import XlsxSourceParams


def _image_anchor_label(
    sheet_name: str,
    anchor_row: int | None,
    anchor_col: int | None,
    fallback: str,
) -> str:
    """图片锚点 label：行列齐全时拼 "Sheet!B2" 式单元格引用（与批注锚点同格式），
    absoluteAnchor 等缺定位信息时回退 fallback（表头摘要/工作表名）。"""
    if anchor_row is not None and anchor_col is not None:
        from openpyxl.utils import get_column_letter

        return f"{sheet_name}!{get_column_letter(anchor_col + 1)}{anchor_row}"
    return fallback


def _comment_anchor_label(comment: OfficeComment, fallback: str) -> str:
    """批注锚点 label：沿用批注自身的单元格引用（"Sheet!B2"），无锚点回退 fallback。"""
    if comment.anchor is not None and comment.anchor.label:
        return comment.anchor.label
    return fallback


@register_engine("xlsx")
class LocalXlsxDataSource(LocalDirectoryDataSource):
    """Excel (XLSX) 数据源，按 sheet × 行分批打包为 Document。"""

    _log_tag = "XlsxDataSource"
    _logger_name = "LocalXlsxDataSource"
    _extensions = (".xlsx",)
    _skip_warning = "跳过非Excel/不存在文件"
    _extra_stats = (
        ("total_rows", 0),
        ("total_sheets", 0),
        ("total_comments", 0),
        ("total_images", 0),
    )
    _summary_fields = (
        ("total_sheets", "sheets"),
        ("total_rows", "总行数"),
        ("total_comments", "总批注"),
        ("total_images", "总图片"),
    )

    def __init__(
        self,
        folder_path: str,
        params: XlsxSourceParams,
        vision: VisionImageExtractor | None = None,
    ):
        super().__init__(folder_path)
        self._images_dir = os.path.join(folder_path, IMAGES_DIR_NAME)
        self._office = params.to_options(vision)
        self._batch_rows = params.batch_rows
        self._sheet_source_prefix = params.sheet_source_prefix

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 XLSX 文件（流式逐 sheet、逐行读取）"""
        file_name = os.path.basename(file_path)

        from openpyxl import load_workbook

        file_sha256 = self._get_file_sha256(file_path)
        docs: list[Document] = []
        global_page_index = 0
        total_rows_all = 0
        total_sheets = 0
        total_comments_count = 0

        # 批注按 sheet 预解析：{sheet_name: {row_num: [OfficeComment, ...]}}
        # include_comments=False 时 load_sheet_comments 直接返回 {}，无需外层再判
        sheet_comments = load_sheet_comments(
            file_path,
            self._office.comment_context_prefix,
            include_comments=self._office.include_comments,
            reply_prefix=self._office.comment_reply_prefix,
        )

        # 图片按 sheet 预提取 + OCR：{sheet_name: [(anchor_row, anchor_col, path, text)]}
        sheet_images = self._extract_sheet_images(file_path, file_sha256)
        total_images_count = sum(len(entries) for entries in sheet_images.values())

        workbook = load_workbook(file_path, read_only=True, data_only=True)
        try:
            for sheet_name in workbook.sheetnames:
                worksheet = workbook[sheet_name]
                rows_iter = worksheet.iter_rows(values_only=True)
                header_row = next(rows_iter, None)

                # 本 sheet 待归属的图片：(anchor_row, anchor_col, path, text)；
                # flush_batch 消费锚定行落在批次区间内的项
                pending_images = list(sheet_images.get(sheet_name, []))
                comments_by_row = sheet_comments.get(sheet_name, {})

                if header_row is None:
                    # 无任何行的 sheet 不会有批次，但图片/批注已在上面预提取；
                    # 交给"表头外内容"分支生成聚合 Document
                    global_page_index, orphan_comments = (
                        self._emit_orphan_content_document(
                            pending_images,
                            docs,
                            file_name,
                            file_path,
                            file_sha256,
                            global_page_index,
                            sheet_name,
                            comments_by_row=comments_by_row,
                        )
                    )
                    total_comments_count += orphan_comments
                    continue

                headers = trim_trailing_empty(
                    [cell_to_text(cell) for cell in header_row]
                )
                if not headers:
                    # 表头全空：没有表格数据可读，但图片/批注仍可能有价值
                    global_page_index, orphan_comments = (
                        self._emit_orphan_content_document(
                            pending_images,
                            docs,
                            file_name,
                            file_path,
                            file_sha256,
                            global_page_index,
                            sheet_name,
                            comments_by_row=comments_by_row,
                        )
                    )
                    total_comments_count += orphan_comments
                    continue
                # 元素锚点兜底 label：表头首列摘要
                # （批注无锚点、图片 absoluteAnchor 等拿不到单元格引用时用）
                header_label = anchor_snippet(headers[0] if headers else sheet_name)

                consumed_comment_rows: set[int] = set()  # 已被某批次认领的批注行号
                sheet_batches: list[tuple[Document, int, int]] = []
                batch_rows: list[list[str]] = []
                last_valid_row = 1  # 表头是第1行
                data_row_count = 0  # 实际有数据的行数
                has_data = False

                def flush_batch(
                    row_start: int,
                    row_end: int,
                    sheet_name: str = sheet_name,
                    headers: list = headers,
                    comments_by_row: dict = comments_by_row,
                    header_label: str = header_label,
                    consumed_comment_rows: set[int] = consumed_comment_rows,
                    pending_images: list = pending_images,
                    sheet_batches: list = sheet_batches,
                ) -> None:
                    nonlocal global_page_index, batch_rows, total_comments_count
                    if not batch_rows:
                        return
                    table_text = format_markdown_table(headers, batch_rows)
                    # 批注按物理行号归入本批次（含被跳过的空行上的批注）；
                    # 保留行号关联不需要——label 直接用批注自身的单元格引用
                    batch_comments = [
                        comment
                        for row_num in range(row_start, row_end + 1)
                        for comment in comments_by_row.get(row_num, [])
                    ]
                    # 记录已被批次认领的批注行号，供末尾兜底挑出剩余项
                    consumed_comment_rows.update(
                        row_num
                        for row_num in comments_by_row
                        if row_start <= row_num <= row_end
                    )
                    comment_lines = format_comment_lines(batch_comments)
                    # 锚定行落在本批行区间内的图片归入本批
                    # pending_images 元素：(anchor_row, anchor_col, path, text)
                    matched_images: list[tuple[int | None, int | None, str, str]] = []
                    remaining_images: list[tuple[int | None, int | None, str, str]] = []
                    for entry in pending_images:
                        anchor_row = entry[0]
                        if (
                            anchor_row is not None
                            and row_start <= anchor_row <= row_end
                        ):
                            matched_images.append(entry)
                        else:
                            remaining_images.append(entry)
                    pending_images[:] = remaining_images
                    image_lines = [e[3] for e in matched_images if e[3]]
                    image_paths = [e[2] for e in matched_images]
                    # 元素锚点：顺序与正文追加顺序一致（先图片后批注）；
                    # 图片 label = 锚点单元格引用（Sheet!B2），批注 label 沿用
                    # 批注自身的单元格引用；absoluteAnchor/无锚点批注回退表头摘要
                    batch_anchors: list[ElementAnchor] = [
                        ElementAnchor(
                            type=ElementAnchorType.IMAGE,
                            label=_image_anchor_label(
                                sheet_name, e[0], e[1], header_label
                            ),
                        )
                        for e in matched_images
                    ] + [
                        ElementAnchor(
                            type=ElementAnchorType.COMMENT,
                            label=_comment_anchor_label(c, header_label),
                        )
                        for c in batch_comments
                    ]
                    text = table_text
                    for line in image_lines:
                        text += f"\n\n{self._office.format_image_text(line)}"
                    for line in comment_lines:
                        text += f"\n\n{line}"
                    total_comments_count += len(comment_lines)
                    doc = Document(
                        text=text,
                        metadata={
                            FILE_NAME: file_name,
                            FILE_PATH: file_path,
                            FILE_SHA256: file_sha256,
                            SOURCE_REF_ID: file_sha256,
                            PAGE: global_page_index + 1,
                            ROW_START: row_start,
                            ROW_END: row_end,
                            SHEET_NAME: sheet_name,
                            SOURCE_CONTEXT: self._sheet_source_prefix + sheet_name,
                            SECTION_GROUP: section_group_batch(global_page_index),
                            IMAGE_PATHS: image_paths,
                        },
                    )
                    if batch_anchors:
                        doc.metadata[ELEMENT_ANCHORS] = batch_anchors
                    docs.append(doc)
                    sheet_batches.append((doc, row_start, row_end))
                    global_page_index += 1
                    batch_rows = []

                for physical_row_num, row_values in enumerate(
                    rows_iter, start=2
                ):  # start=2 因为表头是第1行
                    row_cells = trim_trailing_empty(
                        [cell_to_text(cell) for cell in row_values]
                    )
                    if not row_cells:
                        # 空行跳过，保持物理行号连续
                        continue

                    batch_rows.append(row_cells)
                    last_valid_row = physical_row_num
                    data_row_count += 1
                    has_data = True

                    if len(batch_rows) >= self._batch_rows:
                        flush_batch(
                            last_valid_row - len(batch_rows) + 1, last_valid_row
                        )

                # 处理最后一批
                if batch_rows:
                    flush_batch(last_valid_row - len(batch_rows) + 1, last_valid_row)

                # 未被任何批次认领的批注兜底（表头行 / 末尾数据行之后）：
                # 批注内容本身有价值，不因位置错而丢弃——
                #   行号 < 首批起始行（含表头）→ 归首批（它说的往往是整列/整表）
                #   行号 > 末批末行            → 归末批
                # 无数据批次时批注随"表头外内容"聚合 Document 输出（见下）
                if sheet_batches:
                    attached_comments = self._attach_unclaimed_comments(
                        comments_by_row,
                        consumed_comment_rows,
                        sheet_batches,
                        header_label,
                    )
                    if attached_comments:
                        self.logger.debug(
                            f"[XlsxDataSource] 批注锚点在批次区间外，"
                            f"兜底归首/末批 | file={file_name} | "
                            f"sheet={sheet_name} | count={attached_comments}"
                        )
                    total_comments_count += attached_comments

                # 锚点落在表头/数据区间外的图片（含 absoluteAnchor）：
                # 归入行号最近的批次；无锚点时归入首个批次。
                # sheet 没有任何数据批次时（表头有内容但无数据行），
                # 图片/批注/表头合并为一条聚合 Document，不随空表丢弃
                if not sheet_batches:
                    global_page_index, orphan_comments = (
                        self._emit_orphan_content_document(
                            pending_images,
                            docs,
                            file_name,
                            file_path,
                            file_sha256,
                            global_page_index,
                            sheet_name,
                            headers=headers,
                            comments_by_row=comments_by_row,
                        )
                    )
                    total_comments_count += orphan_comments
                else:
                    if pending_images:
                        self.logger.debug(
                            f"[XlsxDataSource] 图片锚点在数据区间外，"
                            f"兜底归最近批次 | file={file_name} | "
                            f"sheet={sheet_name} | count={len(pending_images)}"
                        )
                    for (
                        anchor_row,
                        anchor_col,
                        image_path,
                        image_text,
                    ) in pending_images:
                        if anchor_row is None:
                            target_doc = sheet_batches[0][0]
                        else:
                            target_doc = min(
                                sheet_batches,
                                key=lambda b, ar=anchor_row: row_distance(
                                    ar, b[1], b[2]
                                ),
                            )[0]
                        if image_text:
                            image_text = self._office.format_image_text(image_text)
                            current_text = target_doc.text_resource.text or ""
                            target_doc.text_resource.text = (
                                f"{current_text}\n\n{image_text}"
                                if current_text
                                else image_text
                            )
                        image_paths = target_doc.metadata.get(IMAGE_PATHS)
                        if isinstance(image_paths, list):
                            image_paths.append(image_path)
                        # 元素锚点：单元格引用优先，absoluteAnchor 回退表头摘要
                        elem_anchors = target_doc.metadata.get(ELEMENT_ANCHORS)
                        merged = (
                            list(elem_anchors) if isinstance(elem_anchors, list) else []
                        )
                        merged.append(
                            ElementAnchor(
                                type=ElementAnchorType.IMAGE,
                                label=_image_anchor_label(
                                    sheet_name,
                                    anchor_row,
                                    anchor_col,
                                    header_label,
                                ),
                            )
                        )
                        target_doc.metadata[ELEMENT_ANCHORS] = merged

                if has_data:
                    total_sheets += 1
                total_rows_all += data_row_count
        finally:
            workbook.close()

        if not docs:
            self.logger.warning(f"[XlsxDataSource] 空文件/无有效 sheet: {file_name}")
            return []

        total_pages = global_page_index
        # 回填 total_pages
        for doc in docs:
            doc.metadata[TOTAL_PAGES] = total_pages

        self._stats["total_rows"] += total_rows_all
        self._stats["total_sheets"] += total_sheets
        self._stats["total_comments"] += total_comments_count
        self._stats["total_images"] += total_images_count

        self.logger.info(
            f"[XlsxDataSource] 读取成功 | file={file_name} | "
            f"sheets={total_sheets} | rows={total_rows_all} | "
            f"batches={total_pages} | comments={total_comments_count} | "
            f"images={total_images_count} | "
            f"sha256={file_sha256[:8]}..."
        )
        return docs

    def _attach_unclaimed_comments(
        self,
        comments_by_row: dict[int, list[OfficeComment]],
        consumed_rows: set[int],
        sheet_batches: list[tuple[Document, int, int]],
        fallback_label: str = "",
    ) -> int:
        """把未被任何批次认领的批注挂到首批或末批，返回挂上的条数。

        表头行（第 1 行）的批注往往针对整列/整表（如"此列口径为含税"），
        末尾数据行之后的批注也常有实质内容；只因位置不在数据区间就丢弃
        会损失信息。兜底规则：
          - 行号 < 首批起始行 → 首批
          - 行号 > 末批末行   → 末批
        锚点 label（单元格引用）写入 metadata[ELEMENT_ANCHORS]，
        检索侧可据此看出它原本指向表头。
        """
        if not sheet_batches:
            return 0
        first_doc, first_start, _ = sheet_batches[0]
        last_doc, _, _ = sheet_batches[-1]

        first_comments: list[OfficeComment] = []
        last_comments: list[OfficeComment] = []

        for row_num in sorted(comments_by_row):
            if row_num in consumed_rows:
                continue
            target = first_comments if row_num < first_start else last_comments
            target.extend(comments_by_row[row_num])

        attached = len(first_comments) + len(last_comments)
        for doc, comments in (
            (first_doc, first_comments),
            (last_doc, last_comments),
        ):
            if not comments:
                continue
            lines = format_comment_lines(comments)
            current = doc.text_resource.text or ""
            doc.text_resource.text = (
                f"{current}\n\n" + "\n\n".join(lines) if current else "\n\n".join(lines)
            )
            elem_anchors = [
                ElementAnchor(
                    type=ElementAnchorType.COMMENT,
                    label=_comment_anchor_label(c, fallback_label),
                )
                for c in comments
            ]
            existing = doc.metadata.get(ELEMENT_ANCHORS)
            merged = list(existing) if isinstance(existing, list) else []
            merged.extend(elem_anchors)
            doc.metadata[ELEMENT_ANCHORS] = merged
        return attached

    def _emit_orphan_content_document(
        self,
        pending_images: list[tuple[int | None, int | None, str, str]],
        docs: list[Document],
        file_name: str,
        file_path: str,
        file_sha256: str,
        global_page_index: int,
        sheet_name: str = "",
        headers: list[str] | None = None,
        comments_by_row: dict[int, list[OfficeComment]] | None = None,
    ) -> tuple[int, int]:
        """为没有数据批次可挂靠的 sheet 生成一条聚合 Document。

        适用场景：sheet 只有表头/批注/图片但无数据行（纯图表页、扫描件
        贴图、只有说明性批注的表），或表头为空导致整个 sheet 无批次。
        以前每张有 OCR 文本的图片各自生成独立 Document 占一个 PAGE；
        现在合并为一条：表头（若有）→ 批注 → 图片 OCR 文本，整条只占
        一个 PAGE——图片 OCR 碎片需要表头/表名提供上下文，拆成独立
        doc 反而语义残缺；同时让无处可去的批注也有了宿主（此前无数据
        批次时批注是直接丢弃的）。

        无任何可输出内容（无表头、无批注、无图片文本）时不产出 Document。
        返回 (新 global_page_index, 挂上的批注数)。
        """
        sections: list[str] = []
        if headers:
            header_table = format_markdown_table(headers, [])
            if header_table:
                sections.append(header_table)

        orphan_comments = [
            comment
            for row_num in sorted(comments_by_row or {})
            for comment in (comments_by_row or {}).get(row_num, [])
        ]
        comment_lines = format_comment_lines(orphan_comments)
        comments_count = len(orphan_comments)

        # 元素锚点兜底 label：表头首列摘要，表头也没有时用工作表名
        fallback_label = anchor_snippet(headers[0] if headers else "") or sheet_name
        # 顺序：表头 → 图片 → 批注（与正文 sections 顺序一致）
        orphan_anchors: list[ElementAnchor] = [
            ElementAnchor(
                type=ElementAnchorType.IMAGE,
                label=_image_anchor_label(sheet_name, e[0], e[1], fallback_label),
            )
            for e in pending_images
        ] + [
            ElementAnchor(
                type=ElementAnchorType.COMMENT,
                label=_comment_anchor_label(c, fallback_label),
            )
            for c in orphan_comments
        ]

        image_paths = [e[2] for e in pending_images]
        image_sections = [
            self._office.format_image_text(e[3]) for e in pending_images if e[3]
        ]

        # 顺序：表头 → 图片 → 批注（与 flush_batch 及 DOCX/PPTX 一致，批注永远最后）
        sections.extend(image_sections)
        sections.extend(comment_lines)

        if not sections:
            return global_page_index, 0

        self.logger.debug(
            f"[XlsxDataSource] sheet 无数据批次，聚合为单条 Document | "
            f"file={file_name} | sheet={sheet_name} | "
            f"images={len(image_paths)} comments={comments_count}"
        )
        global_page_index += 1
        orphan_doc = Document(
            text="\n\n".join(sections),
            metadata={
                FILE_NAME: file_name,
                FILE_PATH: file_path,
                FILE_SHA256: file_sha256,
                SOURCE_REF_ID: file_sha256,
                PAGE: global_page_index,
                ROW_START: 1,
                ROW_END: 1,
                SHEET_NAME: sheet_name,
                SOURCE_CONTEXT: self._sheet_source_prefix + sheet_name,
                SECTION_GROUP: section_group_batch(global_page_index),
                IMAGE_PATHS: image_paths,
            },
        )
        if orphan_anchors:
            orphan_doc.metadata[ELEMENT_ANCHORS] = orphan_anchors
        docs.append(orphan_doc)
        return global_page_index, comments_count

    def _extract_sheet_images(
        self, file_path: str, file_sha256: str
    ) -> dict[str, list[tuple[int | None, int | None, str, str]]]:
        """提取工作表内嵌图片并 OCR，
        返回 {sheet_name: [(anchor_row, anchor_col, path, text)]}。"""
        if not self._office.include_images:
            return {}

        extracted = extract_sheet_images(file_path, self._images_dir, file_sha256)
        all_paths = [path for entries in extracted.values() for _, _, path in entries]
        if not all_paths:
            return {}
        try:
            texts = self._office.vision.extract_texts(all_paths)
        except Exception as e:
            self.logger.exception(
                f"[XlsxDataSource] 图片 OCR 失败 | file={file_path} | {e!s}"
            )
            texts = [""] * len(all_paths)
        text_by_path = dict(zip(all_paths, texts))
        return {
            sheet_name: [
                (anchor_row, anchor_col, path, text_by_path.get(path, ""))
                for anchor_row, anchor_col, path in entries
            ]
            for sheet_name, entries in extracted.items()
        }
