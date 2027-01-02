# app-server/src/com/damon/ming/ai/rag/source/office/pptx/pptx_data_source.py
"""
PPTX 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

使用 python-pptx 提取 PPT 文件的文本、表格、备注内容。

工业级特性：
  - 按幻灯片分页，每页一个 Document（slide 文本 + speaker notes）
  - 表格提取：Word/PPT 内嵌表格格式化为 Markdown 表格
  - 图片提取：幻灯片内嵌图片 OCR 后追加到当页文本

可配置项由 DataSourceManager 注入：office 公共项（图片 / 批注 / 各类标记词
与 vision 服务）打包为 OfficeExtractOptions 经 ``office`` 参数传入，
对应 source.yaml 的 office 节点：
  - pptx.include_tables: 是否提取表格
  - pptx.include_notes: 是否提取演讲者备注
  - pptx.notes_prefix: 备注输出标记词（空串不加标记）
  - office.include_images: 是否提取图片并 OCR
  - office.include_comments: 是否提取幻灯片批注（comments）并锚定到形状
  - office.comment_context_prefix: 批注输出标记词
  - office.comment_reply_prefix: 线程评论回复标记词（slide rels 有 /threadedComment 时生效）
  - office.image_prefix: 图片 OCR/VLM 文本标记词（空串不加标记）
  - pptx.slide_source_prefix: SOURCE_CONTEXT 文案前缀

page 语义：每张幻灯片 = 一"页"，page_index 按幻灯片顺序递增。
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
    SECTION_GROUP,
    SLIDE_INDEX,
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
    append_comment_blocks,
)
from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    VisionImageExtractor,
)
from src.com.damon.ming.ai.rag.source.office.common.element_anchor_type import (
    ElementAnchor,
    ElementAnchorType,
)
from src.com.damon.ming.ai.rag.source.office.pptx.pptx_extract import (
    extract_images_from_slide,
    extract_tables_from_shapes,
    extract_text_from_shapes,
)
from src.com.damon.ming.ai.rag.source.params import PptxSourceParams


@register_engine("pptx")
class LocalPptxDataSource(LocalDirectoryDataSource):
    """PPTX 文件加载实现，同步处理。

    上层 RagChoreographer 使用 asyncio.to_thread 或 ThreadPoolExecutor
    将本类的调用提交到线程池，本类不感知线程环境。
    """

    _log_tag = "PptxDataSource"
    _logger_name = "LocalPptxDataSource"
    _extensions = (".pptx",)
    _skip_warning = "跳过不支持的格式/不存在文件"
    _extra_stats = (
        ("total_pages", 0),
        ("total_tables", 0),
        ("total_notes", 0),
        ("total_comments", 0),
    )
    _summary_fields = (
        ("total_pages", "总页数"),
        ("total_tables", "总表格"),
        ("total_notes", "总备注"),
        ("total_comments", "总批注"),
    )

    def __init__(
        self,
        folder_path: str,
        params: PptxSourceParams,
        vision: VisionImageExtractor | None = None,
    ):
        super().__init__(folder_path)
        self._images_dir = os.path.join(folder_path, IMAGES_DIR_NAME)
        self._office = params.to_options(vision)

        self._include_tables = params.include_tables
        self._include_notes = params.include_notes
        # 备注标记词：空串表示不加标记词（直接追加备注文本）
        self._notes_prefix = params.notes_prefix or ""
        # SOURCE_CONTEXT 文案前缀，拼接在幻灯片序号之前
        self._slide_source_prefix = params.slide_source_prefix

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 PPTX 文件"""
        file_name = os.path.basename(file_path)

        file_sha256 = self._get_file_sha256(file_path)

        # .ppt 不会到达这里：_extensions 只含 .pptx，旧版 .ppt 由
        # DataSourceManager 经 legacy_office_converter 转成 .pptx 后再解析
        from pptx import Presentation

        prs = Presentation(file_path)

        if not prs.slides:
            self.logger.warning(f"[PptxDataSource] 空演示文稿: {file_name}")
            return []

        docs: list[Document] = []
        global_page_index = 0
        total_notes_count = 0
        total_tables_count = 0
        total_comments_count = 0
        comment_authors: dict[str, str] | None = None
        comment_persons: dict[str, str] | None = None

        for slide_idx, slide in enumerate(prs.slides):
            # 提取幻灯片文本
            shape_texts = extract_text_from_shapes(slide.shapes)
            slide_text = "\n".join(shape_texts)

            # 提取备注
            notes_text = ""
            if self._include_notes and slide.has_notes_slide:
                notes_slide = slide.notes_slide
                notes_texts = extract_text_from_shapes(notes_slide.shapes)
                notes_text = "\n".join(notes_texts)
                if notes_text.strip():
                    total_notes_count += 1

            # 提取表格（返回 [(shape_name, markdown), ...]）
            table_texts: list[tuple[str, str]] = []
            if self._include_tables:
                table_texts = extract_tables_from_shapes(slide.shapes)
                total_tables_count += len(table_texts)

            # 提取图片 + OCR（返回 (texts, paths, 锚点label列表)）
            image_texts: list[str] = []
            all_image_paths: list[str] = []
            image_anchor_labels: list[str] = []
            if self._office.include_images:
                (
                    image_texts,
                    all_image_paths,
                    image_anchor_labels,
                ) = extract_images_from_slide(
                    slide,
                    self._images_dir,
                    slide_idx,
                    file_path,
                    file_sha256,
                    self._office.vision,
                )

            # 提取批注（作者表每文件只解析一次）；正文行进 text，锚点进 metadata
            slide_comments: list[OfficeComment] = []
            if self._office.include_comments:
                from src.com.damon.ming.ai.rag.source.office.pptx.pptx_comments import (
                    collect_slide_comments,
                    load_comment_authors,
                    load_persons,
                )

                if comment_authors is None:
                    comment_authors = load_comment_authors(prs)
                if comment_persons is None:
                    comment_persons = load_persons(prs)
                slide_comments = collect_slide_comments(
                    slide,
                    comment_authors,
                    self._office.comment_context_prefix,
                    reply_prefix=self._office.comment_reply_prefix,
                    persons=comment_persons,
                )
                total_comments_count += len(slide_comments)

            # 合并页面文本
            full_text = slide_text
            if notes_text:
                if self._notes_prefix:
                    full_text += f"\n\n[{self._notes_prefix}]\n{notes_text}"
                else:
                    full_text += f"\n\n{notes_text}"
            for _, tbl in table_texts:
                full_text += f"\n\n{tbl}"
            for img_txt in image_texts:
                full_text += f"\n\n{self._office.format_image_text(img_txt)}"
            full_text, _ = append_comment_blocks(full_text, slide_comments)

            full_text = full_text.strip()
            if not full_text:
                continue

            # 元素锚点：顺序与正文追加顺序一致（表格 → 图片 → 批注）；
            # label 为形状名（批注沿用其自身的形状锚点），取不到为空串
            slide_anchors: list[ElementAnchor] = (
                [
                    ElementAnchor(type=ElementAnchorType.TABLE, label=name)
                    for name, _ in table_texts
                ]
                + [
                    ElementAnchor(type=ElementAnchorType.IMAGE, label=name)
                    for name in image_anchor_labels
                ]
                + [
                    ElementAnchor(
                        type=ElementAnchorType.COMMENT,
                        label=(
                            c.anchor.label
                            if c.anchor is not None and c.anchor.label
                            else ""
                        ),
                    )
                    for c in slide_comments
                ]
            )

            metadata = {
                FILE_NAME: file_name,
                FILE_PATH: file_path,
                FILE_SHA256: file_sha256,
                SOURCE_REF_ID: file_sha256,
                PAGE: slide_idx + 1,
                SLIDE_INDEX: slide_idx,
                SOURCE_CONTEXT: f"{self._slide_source_prefix}{slide_idx + 1}",
                SECTION_GROUP: f"slide:{slide_idx}",
                IMAGE_PATHS: all_image_paths,
            }
            if slide_anchors:
                metadata[ELEMENT_ANCHORS] = slide_anchors
            docs.append(Document(text=full_text, metadata=metadata))
            global_page_index += 1

        total_pages = global_page_index
        # 回填 total_pages
        for doc in docs:
            doc.metadata[TOTAL_PAGES] = total_pages

        self._stats["total_pages"] += total_pages
        self._stats["total_tables"] += total_tables_count
        self._stats["total_notes"] += total_notes_count
        self._stats["total_comments"] += total_comments_count

        self.logger.info(
            f"[PptxDataSource] 读取成功 | file={file_name} | "
            f"slides={len(prs.slides)} | pages={total_pages} | "
            f"tables={total_tables_count} | notes={total_notes_count} | "
            f"comments={total_comments_count} | "
            f"sha256={file_sha256[:8]}..."
        )
        return docs
