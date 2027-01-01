# app-server/src/com/damon/ming/ai/rag/source/pdf/scanned_pdf.py
"""
扫描件 PDF 解析器 —— 基于 PaddleOCR 的图像路径。

适用于：纯图片扫描件（无可选中字层）。
策略：pymupdf 逐页渲染图片区域 → PaddleOCR 识别文字 → Document。

图片处理：
  通过 page.get_image_bbox() 获取图片在页面上的位置，
  用 page.get_pixmap(clip=bbox) 渲染图片区域为截图（非原始内嵌图）。
  渲染截图已应用页面变换（旋转/缩放/透明度），对 OCR 更友好。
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
from src.com.damon.ming.ai.rag.source.common.comment.anchor import (
    format_comment_lines,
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
from .pdf_comments import collect_pdf_text_annots


class ScannedPdfParser(BasePdfParser):
    """扫描件 PDF 解析器。"""

    def __init__(
        self,
        images_dir: str,
        opened_doc,
        dpi: int,
        include_comments: bool,
        comment_context_prefix: str,
        vision: VisionImageExtractor | None = None,
    ):
        super().__init__(opened_doc=opened_doc)
        self.images_dir = images_dir
        self.dpi = dpi
        self.include_comments = include_comments
        self.comment_context_prefix = comment_context_prefix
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

                images = page.get_images(full=True)
                for img_idx, img_info in enumerate(images):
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

                    image_bytes = pix.tobytes("png")
                    image_path = get_embedded_image_path(
                        source_path=file_path,
                        output_dir=self.images_dir,
                        source_sha256=file_sha256,
                        position_name="page",
                        position_number=page_no,
                        image_number=img_idx + 1,
                        extension="png",
                    )

                    with open(image_path, "wb") as f:
                        f.write(image_bytes)

                    image_paths.append(image_path)

                page_text_parts = [
                    text for text in self._vision.extract_texts(image_paths) if text
                ]

                page_text = "\n".join(page_text_parts).strip()
                element_anchors: list[ElementAnchor] = []

                # 批注提取（/Text 便签），追加到页尾
                if self.include_comments:
                    comments = collect_pdf_text_annots(
                        page, page_no, self.comment_context_prefix
                    )
                    if comments:
                        comment_lines = format_comment_lines(comments)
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
