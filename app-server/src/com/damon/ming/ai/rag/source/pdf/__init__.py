# app-server/src/com/damon/ming/ai/rag/source/pdf/__init__.py
"""
PDF 解析策略层 —— 多策略解析 + 路由。

路由规则：
    1. PDF 有可选中文字 → TextPdfParser（pymupdf4llm 快速路径）
    2. PDF 无可选中文字（纯图片） → ScannedPdfParser（PaddleOCR 路径）

新增策略：
    1. 继承 BasePdfParser，实现 parse()
    2. 在 route_pdf_parser() 中加一条规则
"""

from src.com.damon.ming.ai.rag.source.pdf.base_pdf import BasePdfParser
from src.com.damon.ming.ai.rag.source.pdf.scanned_pdf import ScannedPdfParser
from src.com.damon.ming.ai.rag.source.pdf.text_pdf import TextPdfParser
from src.com.damon.ming.log import pin

logger = pin("PdfRouter")

# PDF 可选文字检测时采样的最大页数
_MAX_SAMPLE_PAGES = 5


def route_pdf_parser(
    file_path: str,
    images_dir: str,
    *,
    min_avg_chars_per_page: int,
    dpi: int,
    image_prefix: str,
    include_comments: bool,
    comment_context_prefix: str,
    include_annots: bool,
    text_annot_prefix: str,
    include_images: bool = False,
    vision=None,
):
    """根据 PDF 特征路由到对应的解析器。

    检测逻辑：
      - 采样前 5 页，统计每页可提取文字的字符数
      - 平均每字符数超过阈值 → 文本 PDF
      - 否则 → 扫描件 PDF

    为避免同一文件被反复打开，本函数打开的 doc 句柄会作为 opened_doc
    交给解析器复用（pymupdf.Document 非线程安全，仅在当前线程内使用）。

    新增解析策略只需在此函数中追加 elif 分支。
    """
    if min_avg_chars_per_page <= 0:
        raise ValueError("min_avg_chars_per_page 必须是正整数")
    import pymupdf

    with pymupdf.open(file_path) as probe_doc:
        has_text = _has_selectable_text(probe_doc, min_avg_chars_per_page)
        opened_doc = pymupdf.open(file_path)

    if has_text:
        return TextPdfParser(
            images_dir=images_dir,
            opened_doc=opened_doc,
            dpi=dpi,
            image_prefix=image_prefix,
            include_comments=include_comments,
            comment_context_prefix=comment_context_prefix,
            include_annots=include_annots,
            text_annot_prefix=text_annot_prefix,
            include_images=include_images,
            vision=vision,
        )
    return ScannedPdfParser(
        images_dir=images_dir,
        opened_doc=opened_doc,
        dpi=dpi,
        include_comments=include_comments,
        comment_context_prefix=comment_context_prefix,
        include_annots=include_annots,
        text_annot_prefix=text_annot_prefix,
        vision=vision,
    )


def _has_selectable_text(doc, min_avg_chars_per_page: int) -> bool:
    """检测已打开的 PDF 是否有可选中文字层。

    采样前 5 页，统计平均每页可提取字符数是否超过阈值。
    """
    try:
        sample_pages = min(_MAX_SAMPLE_PAGES, doc.page_count)
        if sample_pages == 0:
            return False

        text_chars = 0
        for i in range(sample_pages):
            page = doc[i]
            text = page.get_text()
            text_chars += len(text.strip())

        avg_chars_per_page = text_chars / sample_pages
        return avg_chars_per_page > min_avg_chars_per_page

    except Exception:
        logger.debug("PDF 可选文字检测失败，按扫描件处理")
        return False


__all__ = [
    "BasePdfParser",
    "ScannedPdfParser",
    "TextPdfParser",
    "route_pdf_parser",
]
