# app-server/src/com/damon/ming/ai/rag/source/pdf/scanned_pdf.py
"""
扫描件 PDF 解析器 —— 基于 PaddleOCR 的图像路径。

适用于：纯图片扫描件（无可选中字层）。
策略：pymupdf 逐页提取图片 → PaddleOCR 识别文字 → Document。
"""

import os

from llama_index.core import Document
from src.com.damon.ming.ai.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    extract_image_texts,
    get_embedded_image_path,
)
from src.com.damon.ming.log import pin

from .base_pdf import BasePdfParser


class ScannedPdfParser(BasePdfParser):
    """扫描件 PDF 解析器。"""

    def __init__(
        self,
        images_dir: str,
        vision_service=None,
        vision_pool=None,
        opened_doc=None,
    ):
        super().__init__(opened_doc=opened_doc)
        self.images_dir = images_dir
        self.vision_service = vision_service
        self.vision_pool = vision_pool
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
                    xref = img_info[0]
                    base_image = doc.extract_image(xref)
                    if not base_image:
                        continue

                    image_bytes = base_image["image"]
                    ext = base_image.get("ext", "png")
                    image_path = get_embedded_image_path(
                        source_path=file_path,
                        output_dir=self.images_dir,
                        source_sha256=file_sha256,
                        position_name="page",
                        position_number=page_no,
                        image_number=img_idx + 1,
                        extension=ext,
                    )

                    with open(image_path, "wb") as f:
                        f.write(image_bytes)

                    image_paths.append(image_path)

                page_text_parts = [
                    text
                    for text in extract_image_texts(
                        image_paths,
                        self.vision_service,
                        self.vision_pool,
                    )
                    if text
                ]

                full_text = "\n".join(page_text_parts).strip()
                if not full_text:
                    self.logger.debug(
                        f"[ScannedPdf] 跳过无文字页面 | file={file_name} | page={page_no}"
                    )
                    continue

                page_doc = Document(
                    text=full_text,
                    metadata={
                        FILE_NAME: file_name,
                        FILE_PATH: file_path,
                        FILE_SHA256: file_sha256,
                        SOURCE_REF_ID: file_sha256,
                        PAGE: page_no,
                        TOTAL_PAGES: total_page_count,
                        "images": image_paths,
                        "parse_method": "ocr",
                    },
                )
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
