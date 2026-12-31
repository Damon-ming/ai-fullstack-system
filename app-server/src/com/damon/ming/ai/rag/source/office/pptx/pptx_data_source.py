# app-server/src/com/damon/ming/ai/rag/source/office/pptx/pptx_data_source.py
"""
PPTX 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

使用 python-pptx 提取 PPT 文件的文本、表格、备注内容。

工业级特性：
  - 按幻灯片分页，每页一个 Document（slide 文本 + speaker notes）
  - 表格提取：Word/PPT 内嵌表格格式化为 Markdown 表格
  - 图片提取：幻灯片内嵌图片 OCR 后追加到当页文本

可配置项由 DataSourceManager 注入（图片 / 批注公共项来自 source.yaml 的 office 节点）：
  - pptx.include_tables: 是否提取表格
  - pptx.include_notes: 是否提取演讲者备注
  - pptx.notes_prefix: 备注输出标记词（空串不加标记）
  - office.include_images: 是否提取图片并 OCR
  - office.include_comments: 是否提取幻灯片批注（comments）并锚定到形状
  - office.comment_context_prefix: 批注输出标记词
  - office.comment_reply_prefix: 线程评论回复标记词（slide rels 有 /threadedComment 时生效）
  - office.image_prefix: 图片 OCR/VLM 文本标记词（空串不加标记）

page 语义：每张幻灯片 = 一"页"，page_index 按幻灯片顺序递增。
"""

import os
from pathlib import Path

from llama_index.core import Document
from src.com.damon.ming.ai.metadata_keys import (
    COMMENT_ANCHORS,
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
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
from src.com.damon.ming.ai.rag.source.common.markdown_table import format_markdown_table

# 可 OCR 的图片 content_type 到扩展名映射；其他嵌入对象（音视频、矢量图等）跳过
_IMAGE_CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/pjpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/bmp": "bmp",
    "image/x-ms-bmp": "bmp",
    "image/tiff": "tiff",
    "image/webp": "webp",
}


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
        ("total_notes", "总备注"),
        ("total_comments", "总批注"),
    )

    def __init__(
        self,
        folder_path: str,
        include_tables: bool,
        include_notes: bool,
        include_comments: bool,
        include_images: bool,
        comment_reply_prefix: str,
        comment_context_prefix: str = "",
        notes_prefix: str = "",
        image_prefix: str = "",
        # todo 看下要不要包一起
        vision_service=None,
        vision_pool=None,
    ):
        super().__init__(folder_path)
        self._images_dir = os.path.join(folder_path, IMAGES_DIR_NAME)
        self.vision_service = vision_service
        self.vision_pool = vision_pool

        self._include_tables = include_tables
        self._include_notes = include_notes
        self._include_comments = include_comments
        # 标记词支持空/None，统一归一为 ""
        self._comment_context_prefix = comment_context_prefix or ""
        # 回复标记词：空串表示不加标记词（"作者（被回复者）"）
        self._comment_reply_prefix = comment_reply_prefix or ""
        # 备注标记词：空串表示不加标记词（直接追加备注文本）
        self._notes_prefix = notes_prefix or ""
        # 图片标记词：空串表示不加标记词（直接追加图片文本）
        self._image_prefix = image_prefix or ""
        self.include_images = include_images

    @staticmethod
    def _extract_text_from_shapes(shapes) -> list[str]:
        """从幻灯片形状中提取文本（文本框、占位符等）。"""
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        texts: list[str] = []
        for shape in shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = para.text.strip()
                    if text:
                        texts.append(text)
            # 递归处理组合形状（group shapes）
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                sub_texts = LocalPptxDataSource._extract_text_from_shapes(shape.shapes)
                texts.extend(sub_texts)
        return texts

    @staticmethod
    def _extract_tables_from_shapes(shapes) -> list[str]:
        """从幻灯片形状中提取表格，格式化为 Markdown 表格。"""
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        tables: list[str] = []
        for shape in shapes:
            if shape.has_table:
                table = shape.table
                rows: list[list[str]] = [
                    [cell.text for cell in row.cells] for row in table.rows
                ]
                if not rows:
                    continue

                tables.append(format_markdown_table(rows[0], rows[1:]))

            # 递归处理组合形状（group shapes）
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                sub_tables = LocalPptxDataSource._extract_tables_from_shapes(
                    shape.shapes
                )
                tables.extend(sub_tables)

        return tables

    def _extract_images_from_slide(
        self,
        slide,
        output_dir: str,
        slide_idx: int,
        source_path: str,
        source_sha256: str,
    ) -> tuple[list[str], list[str]]:
        """从幻灯片中提取图片，OCR 返回文本列表和路径列表。

        python-pptx 不直接提供图片提取接口，
        通过遍历 slide 的 XML 找 <a:blip> 元素获取图片 rId，
        再从 package 中提取原始字节。
        """
        image_paths: list[str] = []
        image_texts: list[str] = []

        try:
            from pptx.oxml.ns import qn
            from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
                extract_image_texts,
                get_embedded_image_path,
            )

            # 只匹配 <a:blip r:embed="..."> 并去重，避免重复图片/非图片嵌入对象
            embed_attr = qn("r:embed")
            seen_r_ids: set[str] = set()
            blip_embeds: list[str] = []
            for elem in slide._element.iter(qn("a:blip")):
                r_id = elem.get(embed_attr)
                if r_id and r_id not in seen_r_ids:
                    seen_r_ids.add(r_id)
                    blip_embeds.append(r_id)

            if not blip_embeds:
                return image_texts, image_paths

            for r_id in blip_embeds:
                image_number = len(image_paths) + 1
                try:
                    try:
                        image_part = slide.part.related_part(r_id)
                    except KeyError:
                        continue

                    content_type = (
                        image_part.content_type
                        if hasattr(image_part, "content_type")
                        else ""
                    )
                    normalized_type = content_type.lower().split(";")[0].strip()
                    ext = _IMAGE_CONTENT_TYPE_EXTENSIONS.get(normalized_type)
                    if ext is None:
                        self.logger.debug(
                            f"[PptxDataSource] 跳过非图片/不支持 OCR 的嵌入对象 | "
                            f"slide={slide_idx + 1} | rId={r_id} | "
                            f"content_type={content_type}"
                        )
                        continue

                    image_bytes = image_part.blob
                    image_path = get_embedded_image_path(
                        source_path=source_path,
                        output_dir=output_dir,
                        source_sha256=source_sha256,
                        position_name="slide",
                        position_number=slide_idx + 1,
                        image_number=image_number,
                        extension=ext,
                    )

                    with open(image_path, "wb") as f:
                        f.write(image_bytes)

                    image_paths.append(image_path)

                except Exception as e:
                    self.logger.debug(
                        f"[PptxDataSource] 图片提取失败 slide{slide_idx + 1} "
                        f"img{image_number}: {e!s}"
                    )
                    continue

            # OCR + VLM：OCR 串行，VLM 使用 vision 池并发
            image_texts = [
                text
                for text in extract_image_texts(
                    image_paths,
                    self.vision_service,
                    self.vision_pool,
                )
                if text
            ]

        except Exception as e:
            self.logger.exception(
                f"[PptxDataSource] 图片提取失败 slide{slide_idx + 1}: {e!s}"
            )

        return image_texts, image_paths

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 PPTX 文件"""
        file_name = os.path.basename(file_path)
        suffix = Path(file_path).suffix.lower()

        file_sha256 = self._get_file_sha256(file_path)

        if suffix in (".ppt",):
            self.logger.warning(
                f"[PptxDataSource] 跳过旧版 .ppt 文件（请先转为 .pptx）: {file_name}"
            )
            return []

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
            shape_texts = self._extract_text_from_shapes(slide.shapes)
            slide_text = "\n".join(shape_texts)

            # 提取备注
            notes_text = ""
            if self._include_notes and slide.has_notes_slide:
                notes_slide = slide.notes_slide
                notes_texts = self._extract_text_from_shapes(notes_slide.shapes)
                notes_text = "\n".join(notes_texts)
                if notes_text.strip():
                    total_notes_count += 1

            # 提取表格
            table_texts: list[str] = []
            if self._include_tables:
                table_texts = self._extract_tables_from_shapes(slide.shapes)
                total_tables_count += len(table_texts)

            # 提取图片 + OCR
            image_texts: list[str] = []
            all_image_paths: list[str] = []
            if self.include_images:
                image_texts, all_image_paths = self._extract_images_from_slide(
                    slide,
                    self._images_dir,
                    slide_idx,
                    file_path,
                    file_sha256,
                )

            # 提取批注（作者表每文件只解析一次）；正文行进 text，锚点进 metadata
            comment_lines: list[str] = []
            comment_anchors: list[str] = []
            if self._include_comments:
                from src.com.damon.ming.ai.rag.source.office.common.office_comment import (
                    format_comment_line,
                )
                from src.com.damon.ming.ai.rag.source.office.common.office_comment.pptx_comments import (
                    collect_slide_comments,
                    load_comment_authors,
                    load_persons,
                )

                if comment_authors is None:
                    comment_authors = load_comment_authors(prs, self.logger)
                if comment_persons is None:
                    comment_persons = load_persons(prs, self.logger)
                slide_comments = collect_slide_comments(
                    slide,
                    comment_authors,
                    self.logger,
                    self._comment_context_prefix,
                    reply_prefix=self._comment_reply_prefix,
                    persons=comment_persons,
                )
                comment_lines = [format_comment_line(c) for c in slide_comments]
                comment_anchors = [
                    c.anchor.label
                    for c in slide_comments
                    if c.anchor and c.anchor.label
                ]
                total_comments_count += len(comment_lines)

            # 合并页面文本
            full_text = slide_text
            if notes_text:
                if self._notes_prefix:
                    full_text += f"\n\n[{self._notes_prefix}]\n{notes_text}"
                else:
                    full_text += f"\n\n{notes_text}"
            for tbl in table_texts:
                full_text += f"\n\n{tbl}"
            for img_txt in image_texts:
                if self._image_prefix:
                    img_txt = f"[{self._image_prefix}]\n{img_txt}"
                full_text += f"\n\n{img_txt}"
            for line in comment_lines:
                full_text += f"\n\n{line}"

            full_text = full_text.strip()
            if not full_text:
                continue

            metadata = {
                FILE_NAME: file_name,
                FILE_PATH: file_path,
                FILE_SHA256: file_sha256,
                SOURCE_REF_ID: file_sha256,
                PAGE: slide_idx + 1,
                SLIDE_INDEX: slide_idx,
                SOURCE_CONTEXT: f"幻灯片 {slide_idx + 1}",
                SECTION_GROUP: f"slide:{slide_idx}",
                "images": all_image_paths,
            }
            if comment_anchors:
                metadata[COMMENT_ANCHORS] = comment_anchors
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
