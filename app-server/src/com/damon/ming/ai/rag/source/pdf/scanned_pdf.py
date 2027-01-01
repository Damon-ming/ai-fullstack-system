# app-server/src/com/damon/ming/ai/rag/source/pdf/scanned_pdf.py
"""
扫描件 PDF 解析器 —— 基于 PaddleOCR 的图像路径。

适用于：纯图片扫描件（无可选中文字层）。
策略：整页渲染截图 → PaddleOCR 识别 → Document。
      整页渲染失败/无文字时，回退到逐张提取内嵌图片区域再 OCR。

图片处理：
  整页路径通过 page.get_pixmap(dpi=...) 渲染整页为截图（已应用页面
  变换：旋转/缩放/透明度），对 OCR 更友好，且不依赖页内图片对象。
  回退路径通过 page.get_image_bbox() 定位内嵌图片，
  用 page.get_pixmap(clip=bbox) 只渲染图片区域。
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
from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    VisionImageExtractor,
    get_embedded_image_path,
)
from src.com.damon.ming.ai.rag.source.office.common.element_anchor_type import (
    ElementAnchor,
    ElementAnchorType,
)
from src.com.damon.ming.log import pin

from .base_pdf import BasePdfParser
from .pdf_comments import (
    collect_pdf_text_annots,
    format_pdf_comment_blocks,
    strip_text_annot_lines,
    text_annot_contents,
)


class ScannedPdfParser(BasePdfParser):
    """扫描件 PDF 解析器。"""

    def __init__(
        self,
        images_dir: str,
        opened_doc,
        dpi: int,
        include_comments: bool,
        comment_context_prefix: str,
        include_annots: bool,
        text_annot_prefix: str,
        vision: VisionImageExtractor | None = None,
    ):
        super().__init__(opened_doc=opened_doc)
        self.images_dir = images_dir
        self.dpi = dpi
        self.include_comments = include_comments
        self.comment_context_prefix = comment_context_prefix
        self.include_annots = include_annots
        self.text_annot_prefix = text_annot_prefix
        self._vision = vision if vision is not None else VisionImageExtractor()
        self.logger = pin("ScannedPdfParser")

    def parse(self, file_path: str) -> list[Document]:
        file_name = os.path.basename(file_path)
        doc = self.opened_doc
        owned_doc = doc is None
        try:
            import pymupdf

            if owned_doc:
                doc = pymupdf.open(file_path)

            file_sha256 = self._get_file_sha256(file_path)
            docs: list[Document] = []

            total_page_count = doc.page_count

            for page_idx in range(total_page_count):
                page = doc[page_idx]
                page_no = page_idx + 1
                image_paths: list[str] = []
                page_text_parts: list[str] = []

                # 首选：整页渲染截图 → OCR，覆盖页面上所有内容
                try:
                    pix = page.get_pixmap(dpi=self.dpi)
                    if pix and pix.width > 0 and pix.height > 0:
                        image_path = self._save_page_image(
                            file_path, file_sha256, page_no, 1, pix.tobytes("png")
                        )
                        image_paths.append(image_path)
                        page_text_parts = [
                            text
                            for text in self._vision.extract_texts([image_path])
                            if text
                        ]
                except Exception:
                    self.logger.exception(
                        f"[ScannedPdf] 整页渲染失败，回退内嵌图片路径 | "
                        f"file={file_name} | page={page_no}"
                    )

                # 回退：页内无图片可提取或整页 OCR 无文字时，
                # 逐张提取内嵌图片区域再 OCR
                if not page_text_parts:
                    for img_idx, img_info in enumerate(page.get_images(full=True)):
                        # 获取图片在页面上的位置
                        bbox = page.get_image_bbox(img_info)
                        if not bbox:
                            self.logger.debug(
                                f"[ScannedPdf] 图片 bbox 为空，跳过 | "
                                f"page={page_no} | img_idx={img_idx}"
                            )
                            continue

                        # 渲染图片区域为截图（非原始内嵌图，对 OCR 更友好）
                        pix = page.get_pixmap(clip=bbox, dpi=self.dpi)
                        if not pix or pix.width <= 0 or pix.height <= 0:
                            self.logger.debug(
                                f"[ScannedPdf] 渲染图片区域为空，跳过 | "
                                f"page={page_no} | img_idx={img_idx}"
                            )
                            continue

                        image_path = self._save_page_image(
                            file_path,
                            file_sha256,
                            page_no,
                            img_idx + 1,
                            pix.tobytes("png"),
                        )
                        image_paths.append(image_path)

                    if image_paths:
                        page_text_parts = [
                            text
                            for text in self._vision.extract_texts(image_paths)
                            if text
                        ]

                page_text = "\n".join(page_text_parts).strip()
                element_anchors: list[ElementAnchor] = []

                # 批注提取（/Text 便签 + 文本标注），追加到页尾
                if self.include_comments or self.include_annots:
                    # 整页渲染截图会把文本标注（FreeText）一并 OCR 出来，
                    # 批注提取前先剔除 OCR 文本中的重复行；include_annots=False
                    # 时不去重，文本框内容保留在 OCR 正文流中
                    page_text = strip_text_annot_lines(
                        page_text,
                        text_annot_contents(page, doc, self.include_annots),
                    )
                    comments = collect_pdf_text_annots(
                        page,
                        page_no,
                        self.comment_context_prefix,
                        doc=doc,
                        text_annot_tag=self.text_annot_prefix,
                        include_comments=self.include_comments,
                        include_annots=self.include_annots,
                    )
                    if comments:
                        comment_lines = format_pdf_comment_blocks(comments)
                        page_text += "\n\n" + "\n\n".join(comment_lines)
                        element_anchors = [
                            ElementAnchor(
                                type=ElementAnchorType.COMMENT,
                                label=c.anchor.label,
                            )
                            for c in comments
                            if c.anchor is not None and c.anchor.label
                        ]

                full_text = page_text.strip()
                if not full_text:
                    self.logger.debug(
                        f"[ScannedPdf] 跳过无文字页面 | file={file_name} | page={page_no}"
                    )
                    continue

                metadata = {
                    FILE_NAME: file_name,
                    FILE_PATH: file_path,
                    FILE_SHA256: file_sha256,
                    SOURCE_REF_ID: file_sha256,
                    PAGE: page_no,
                    TOTAL_PAGES: total_page_count,
                    IMAGE_PATHS: image_paths,
                }
                if element_anchors:
                    metadata[ELEMENT_ANCHORS] = element_anchors

                page_doc = Document(text=full_text, metadata=metadata)
                docs.append(page_doc)

            self.logger.info(
                f"[ScannedPdf] 解析成功 | file={file_name} | "
                f"pages={total_page_count} | text_pages={len(docs)} | "
                f"sha256={file_sha256[:8]}..."
            )
            return docs

        except Exception as e:
            self.logger.exception(
                f"[ScannedPdf] 解析失败 | file={file_name} | error={e!s}"
            )
            raise
        finally:
            if owned_doc and doc is not None:
                doc.close()

    def _save_page_image(
        self,
        file_path: str,
        file_sha256: str,
        page_no: int,
        image_number: int,
        image_bytes: bytes,
    ) -> str:
        """渲染截图保存到磁盘，返回图片路径。"""
        image_path = get_embedded_image_path(
            source_path=file_path,
            output_dir=self.images_dir,
            source_sha256=file_sha256,
            position_name="page",
            position_number=page_no,
            image_number=image_number,
            extension="png",
        )
        with open(image_path, "wb") as f:
            f.write(image_bytes)
        return image_path
