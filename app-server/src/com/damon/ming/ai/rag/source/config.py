# app-server/src/com/damon/ming/ai/rag/source/config.py
"""Validated configuration contract for RAG data sources."""

from pydantic import BaseModel, ConfigDict
from src.com.damon.ming.ai.rag.source.params import (
    CsvSourceParams,
    DocSourceParams,
    HtmlSourceParams,
    ImageSourceParams,
    LegacyOfficeSourceParams,
    OcrParams,
    PdfSourceParams,
    PptxSourceParams,
    TextSourceParams,
    XlsxSourceParams,
)


class SourceConfig(BaseModel):
    """数据源总配置。所有参数由应用配置显式提供，无内置默认值。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # CSV 数据源配置
    csv_source: CsvSourceParams

    # XLSX 数据源配置
    xlsx_source: XlsxSourceParams

    # 图片数据源配置
    image_source: ImageSourceParams

    # OCR 推理配置（PDF、Office 内嵌图片和独立图片共用）
    ocr: OcrParams

    # 旧版 Office 转换配置
    legacy_office_source: LegacyOfficeSourceParams

    # 文本数据源配置
    text_source: TextSourceParams

    # PDF 数据源配置
    pdf_source: PdfSourceParams

    # DOC/DOCX 数据源配置
    doc_source: DocSourceParams

    # PPTX 数据源配置
    pptx_source: PptxSourceParams

    # HTML 数据源配置
    html_source: HtmlSourceParams

    @classmethod
    def parse(cls, raw: dict) -> "SourceConfig":
        """从原始映射校验并构造配置。"""
        return cls.model_validate(raw)
