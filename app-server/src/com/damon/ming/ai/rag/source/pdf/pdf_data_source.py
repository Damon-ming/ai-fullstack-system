# app-server/src/com/damon/ming/ai/rag/source/pdf/pdf_data_source.py
"""
PDF 数据源 —— 路由层，线程编排由上层 RagChoreographer 负责。

本模块只负责"给定 PDF 文件路径，返回 Document 列表"，
具体解析策略由 pdf/ 子包内的多策略解析器承担。
"""

import os

from llama_index.core import Document
from src.com.damon.ming.ai.metadata_keys import TOTAL_PAGES
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import (
    IMAGES_DIR_NAME,
    LocalDirectoryDataSource,
)
from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    VisionImageExtractor,
)
from src.com.damon.ming.ai.rag.source.pdf import route_pdf_parser


@register_engine("pdf")
class LocalPDFDataSource(LocalDirectoryDataSource):
    """PDF 文件加载实现 —— 多策略路由。

    根据 PDF 特征自动选择解析策略：
      - 文本 PDF → pymupdf4llm 快速路径
      - 扫描件 PDF → PaddleOCR 路径

    新增解析策略只需在 pdf/__init__.py 的路由函数中追加规则，
    本类无需改动。
    """

    _log_tag = "PDFDataSource"
    _logger_name = "LocalPDFDataSource"
    _extensions = (".pdf",)
    _skip_warning = "跳过非PDF/不存在文件"
    _extra_stats = (("total_pages", 0),)
    _summary_fields = (("total_pages", "总页数"),)

    def __init__(
        self,
        folder_path: str,
        min_avg_chars_per_page: int,
        dpi: int,
        image_prefix: str,
        include_comments: bool,
        comment_context_prefix: str,
        include_annots: bool,
        text_annot_prefix: str,
        include_images: bool = False,
        vision: VisionImageExtractor | None = None,
    ):
        super().__init__(folder_path)
        self.min_avg_chars_per_page = min_avg_chars_per_page
        self.dpi = dpi
        self.image_prefix = image_prefix
        self.include_comments = include_comments
        self.comment_context_prefix = comment_context_prefix
        self.include_annots = include_annots
        self.text_annot_prefix = text_annot_prefix
        self.include_images = include_images
        self._vision = vision if vision is not None else VisionImageExtractor()
        self._images_dir = os.path.join(folder_path, IMAGES_DIR_NAME)

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 PDF —— 自动路由到对应解析器"""
        file_name = os.path.basename(file_path)

        parser = route_pdf_parser(
            file_path=file_path,
            images_dir=self._images_dir,
            include_images=self.include_images,
            vision=self._vision,
            min_avg_chars_per_page=self.min_avg_chars_per_page,
            dpi=self.dpi,
            image_prefix=self.image_prefix,
            include_comments=self.include_comments,
            comment_context_prefix=self.comment_context_prefix,
            include_annots=self.include_annots,
            text_annot_prefix=self.text_annot_prefix,
        )

        self.logger.debug(
            f"[PDFDataSource] 路由选择 | file={file_name} | "
            f"parser={type(parser).__name__}"
        )

        try:
            docs = parser.parse(file_path)
        finally:
            # 路由阶段打开的 doc 句柄由本层统一关闭，避免泄漏
            parser.close()

        page_count = max(
            (d.metadata.get(TOTAL_PAGES, 1) for d in docs),
            default=0,
        )
        self._stats["total_pages"] += page_count

        return docs
