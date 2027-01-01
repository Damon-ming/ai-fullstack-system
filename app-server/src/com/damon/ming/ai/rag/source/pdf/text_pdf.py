# app-server/src/com/damon/ming/ai/rag/source/pdf/text_pdf.py
"""
文本型 PDF 解析器 —— 基于 pymupdf4llm 的快速路径。

适用于：可复制文字的数字 PDF（有可选中文字层）。
策略：pymupdf4llm → markdown 文本（含图片位置引用）→ OCR 替换 → Document。

图片处理：
  write_images=True 时 pymupdf4llm 在版面分析中识别 picture/formula 块，
  按阅读顺序在 markdown 中插入 ![](path) 引用，并将图片区域渲染为 pixmap
  保存到 images/png/{source-dir}/。
  本类解析 ![](path) 引用 → OCR → 重命名为 page{N}_img{M}.png → 替换为
  [图片] + OCR 文本，保持图片与上下文的位置关系。
"""

import os
import re
import shutil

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
from src.com.damon.ming.ai.rag.source.common.markdown_style import (
    strip_inline_styles,
)
from src.com.damon.ming.ai.rag.source.office.common.element_anchor_type import (
    ElementAnchor,
    ElementAnchorType,
)
from src.com.damon.ming.corpus.file_naming import image_source_directory_name
from src.com.damon.ming.log import pin

from .base_pdf import BasePdfParser
from .pdf_comments import (
    collect_pdf_text_annots,
    format_pdf_comment_blocks,
    strip_text_annot_lines,
    text_annot_contents,
)

# 匹配 markdown 图片引用 ![](path)
_IMG_REF_PATTERN = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")


class TextPdfParser(BasePdfParser):
    """文本 PDF 解析器。"""

    def __init__(
        self,
        images_dir: str,
        opened_doc,
        dpi: int,
        image_prefix: str,
        include_comments: bool,
        comment_context_prefix: str,
        include_annots: bool,
        text_annot_prefix: str,
        include_images: bool = False,
        vision: VisionImageExtractor | None = None,
    ):
        super().__init__(opened_doc=opened_doc)
        self.images_dir = images_dir
        self.include_images = include_images
        self.dpi = dpi
        self.image_prefix = image_prefix
        self.include_comments = include_comments
        self.comment_context_prefix = comment_context_prefix
        self.include_annots = include_annots
        self.text_annot_prefix = text_annot_prefix
        self._vision = vision if vision is not None else VisionImageExtractor()
        self.logger = pin("TextPdfParser")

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

            # 图片保存目录：images/png/{source-dir}/（与其他格式规范一致）
            image_dir = ""
            if self.include_images:
                source_dir = image_source_directory_name(file_path, file_sha256)
                image_dir = os.path.join(self.images_dir, "png", source_dir)

            md_pages = pymupdf4llm.to_markdown(
                file_path,
                page_chunks=True,
                write_images=self.include_images,
                image_path=image_dir,
                image_format="png",
                dpi=self.dpi,
            )
            total_page_count = len(md_pages)
            docs: list[Document] = []

            prev_page_no = 0
            prev_fallback_idx = -1
            for fallback_idx, page_item in enumerate(md_pages):
                # pymupdf4llm 的 metadata.page_number 为 1-based 页号
                meta = page_item.get("metadata", {})
                page_no = meta.get("page_number")
                if not (isinstance(page_no, int) and page_no >= 1):
                    # 沿用上一次有效页号 + fallback_idx 间隔；首段缺失时退回循环序号
                    if prev_page_no > 0:
                        page_no = prev_page_no + (fallback_idx - prev_fallback_idx)
                    else:
                        page_no = fallback_idx + 1
                    self.logger.warning(
                        f"无法解析页码，按页序回退为 {page_no}: metadata={meta}"
                    )
                prev_page_no = page_no
                prev_fallback_idx = fallback_idx
                page_idx = page_no - 1

                page_text = page_item.get("text", "")
                # 清除 pymupdf4llm 输出的字符级样式标记（**bold** / *italic* /
                # ~~strike~~），与 DOCX 等纯文本路径对齐；标题 #、表格、列表等
                # 结构性语法保留。需在图片引用解析前执行，避免样式标记干扰
                # ![](path) 的识别。
                page_text = strip_inline_styles(page_text)
                image_paths: list[str] = []
                element_anchors: list[ElementAnchor] = []

                if self.include_images:
                    page_text, image_paths = self._process_page_images(
                        page_text, page_no, file_path, file_sha256
                    )

                # 批注提取（/Text 便签 + 文本标注），追加到页尾
                if self.include_comments or self.include_annots:
                    pdf_page = doc[page_idx]
                    # pymupdf4llm 的页面文本已包含文本标注（FreeText）内容
                    # （标注外观被合并进页面文本），批注提取前先剔除重复行；
                    # include_annots=False 时不去重，文本框内容保留在正文流
                    page_text = strip_text_annot_lines(
                        page_text,
                        text_annot_contents(pdf_page, doc, self.include_annots),
                    )
                    comments = collect_pdf_text_annots(
                        pdf_page,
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
                        f"[TextPdf] 跳过空页面 | file={file_name} | page={page_no}"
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

                doc_item = Document(text=full_text, metadata=metadata)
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

    def _process_page_images(
        self,
        page_text: str,
        page_no: int,
        file_path: str,
        file_sha256: str,
    ) -> tuple[str, list[str]]:
        """将 markdown 中的 ![](path) 图片引用替换为 OCR 文本，并重命名图片。

        Args:
            page_text: pymupdf4llm 生成的页面 markdown 文本（含 ![](path) 引用）
            page_no: 当前页号（1-based）
            file_path: 源 PDF 文件路径
            file_sha256: 源文件 SHA256

        Returns:
            (处理后的文本, 重命名后的图片文件路径列表)
        """
        img_refs = _IMG_REF_PATTERN.findall(page_text)
        if not img_refs:
            return page_text, []

        # 解析图片路径并收集
        resolved: list[tuple[str, str]] = []  # (md_ref, abs_path)
        for ref in img_refs:
            abs_path = self._resolve_layout_image(ref)
            if abs_path:
                resolved.append((ref, abs_path))

        if not resolved:
            # 图片文件都不存在，移除所有引用
            for ref in img_refs:
                page_text = page_text.replace(f"![]({ref})", "")
            return page_text, []

        # 批量 OCR
        ocr_texts = self._vision.extract_texts([p for _, p in resolved])

        # 逐个重命名 + 替换 ![](ref) → [图片] OCR文本
        image_paths: list[str] = []
        for idx, ((ref, old_path), ocr_text) in enumerate(
            zip(resolved, ocr_texts), start=1
        ):
            # 重命名为 page{N}_img{M}.png（与其他格式规范一致）
            new_path = get_embedded_image_path(
                source_path=file_path,
                output_dir=self.images_dir,
                source_sha256=file_sha256,
                position_name="page",
                position_number=page_no,
                image_number=idx,
                extension="png",
            )
            if old_path != new_path:
                try:
                    shutil.move(old_path, new_path)
                except OSError:
                    self.logger.debug(
                        f"[TextPdf] 图片重命名失败，保留原路径 | "
                        f"{old_path} → {new_path}"
                    )
                    new_path = old_path
            image_paths.append(new_path)

            if ocr_text:
                if self.image_prefix:
                    replacement = f"\n\n[{self.image_prefix}]\n{ocr_text}\n\n"
                else:
                    replacement = f"\n\n{ocr_text}\n\n"
            else:
                replacement = "\n\n"
            page_text = page_text.replace(f"![]({ref})", replacement)

        # 移除未解析的引用（文件不存在的）
        for ref in img_refs:
            if f"![]({ref})" in page_text:
                page_text = page_text.replace(f"![]({ref})", "")

        return page_text, image_paths

    @staticmethod
    def _resolve_layout_image(md_ref: str) -> str | None:
        """将 pymupdf4llm 的 markdown 图片引用解析为实际文件路径。

        pymupdf4llm 的 md_path() 返回相对于 cwd 的路径或绝对路径，
        文件实际保存在 image_path 目录下。
        """
        # 绝对路径
        if os.path.isabs(md_ref):
            return md_ref if os.path.exists(md_ref) else None
        # 相对于 cwd
        candidate = os.path.normpath(os.path.join(os.getcwd(), md_ref))
        if os.path.exists(candidate):
            return candidate
        return None
