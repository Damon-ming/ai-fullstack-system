# app-server/src/com/damon/ming/ai/rag/source/pdf/text_pdf.py
"""
文本型 PDF 解析器 —— 基于 pymupdf4llm 的快速路径。

适用于：可复制文字的数字 PDF（有可选中文字层）。
策略：pymupdf4llm → markdown 文本 + 图片提取 OCR → Document。
"""

import os

from llama_index.core import Document
from src.com.damon.ming.ai.rag.corpus.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source.image_text_extractor import (
    extract_image_text,
    extract_images_from_pdf_page,
)
from src.com.damon.ming.log import pin
from src.com.damon.ming.security.digest import sha256_file

from .base_pdf import BasePdfParser


class TextPdfParser(BasePdfParser):
    """文本 PDF 解析器。"""

    def __init__(
        self,
        images_dir: str,
        enable_image_extract: bool = False,
        vlm_model: str | None = None,
        opened_doc=None,
    ):
        super().__init__(opened_doc=opened_doc)
        self.images_dir = images_dir
        self.enable_image_extract = enable_image_extract
        self.vlm_model = vlm_model
        self.logger = pin("TextPdfParser")

    @staticmethod
    def _get_file_sha256(file_path: str) -> str:
        return sha256_file(file_path)

    def parse(self, file_path: str) -> list[Document]:
        file_name = os.path.basename(file_path)
        doc = self.opened_doc
        owned_doc = doc is None
        try:
            import pymupdf
            import pymupdf4llm

            if owned_doc:
                doc = pymupdf.open(file_path)

            file_sha256 = self._get_file_sha256(file_path)
            md_pages = pymupdf4llm.to_markdown(
                file_path,
                page_chunks=True,
                write_images=False,
                dpi=150,
            )
            total_page_count = len(md_pages)
            docs: list[Document] = []

            for fallback_idx, page_item in enumerate(md_pages):
                page_idx = page_item.get("page")
                if page_idx is not None:
                    page_no = page_idx + 1
                else:
                    # pymupdf4llm 的 metadata.page_number 为 1-based 页号
                    meta = page_item.get("metadata", {})
                    page_no = meta.get("page_number")
                    if isinstance(page_no, int) and page_no >= 1:
                        page_idx = page_no - 1
                    else:
                        page_idx = fallback_idx
                        page_no = page_idx + 1
                        self.logger.warning(
                            f"无法解析页码，按页序回退为 {page_no}: {page_item}"
                        )

                page_text = page_item.get("text", "")

                # 图片提取 + OCR（复用已打开的 doc，避免重复打开文件）
                image_text = ""
                image_paths: list[str] = []
                if self.enable_image_extract:
                    page_images = extract_images_from_pdf_page(
                        file_path,
                        page_idx,
                        self.images_dir,
                        file_sha256,
                        doc=doc,
                    )
                    for img_path in page_images:
                        img_text = extract_image_text(img_path, self.vlm_model)
                        if img_text:
                            image_text += f"\n{img_text}"
                        image_paths.append(img_path)

                full_text = (page_text + image_text).strip()
                if not full_text:
                    self.logger.debug(
                        f"[TextPdf] 跳过空页面 | file={file_name} | page={page_no}"
                    )
                    continue

                doc_item = Document(
                    text=full_text,
                    metadata={
                        FILE_NAME: file_name,
                        FILE_PATH: file_path,
                        FILE_SHA256: file_sha256,
                        SOURCE_REF_ID: file_sha256,
                        PAGE: page_no,
                        TOTAL_PAGES: total_page_count,
                        "images": image_paths,
                        "parse_method": "text",
                    },
                )
                docs.append(doc_item)

            self.logger.info(
                f"[TextPdf] 解析成功 | file={file_name} | "
                f"pages={total_page_count} | sha256={file_sha256[:8]}..."
            )
            return docs

        except Exception as e:
            self.logger.exception(
                f"[TextPdf] 解析失败 | file={file_name} | error={e!s}"
            )
            raise
        finally:
            if owned_doc and doc is not None:
                doc.close()
