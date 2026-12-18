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


def route_pdf_parser(
    file_path: str,
    images_dir: str,
    *,
    min_avg_chars_per_page: int,
    enable_image_extract: bool = False,
    vlm_model: str | None = None,
    vlm_fallback_threshold: int | None = None,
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
            enable_image_extract=enable_image_extract,
            vlm_model=vlm_model,
            vlm_fallback_threshold=vlm_fallback_threshold,
            opened_doc=opened_doc,
        )
    return ScannedPdfParser(
        images_dir=images_dir,
        vlm_model=vlm_model,
        vlm_fallback_threshold=vlm_fallback_threshold,
        opened_doc=opened_doc,
    )


def _has_selectable_text(doc, min_avg_chars_per_page: int) -> bool:
    """检测已打开的 PDF 是否有可选中文字层。

    采样前 5 页，统计平均每页可提取字符数是否超过阈值。
    """
    try:
        sample_pages = min(5, doc.page_count)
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
        return False


__all__ = [
    "BasePdfParser",
    "ScannedPdfParser",
    "TextPdfParser",
    "route_pdf_parser",
]
