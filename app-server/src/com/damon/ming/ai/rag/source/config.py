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
    OfficeSourceParams,
    PdfSourceParams,
    PptxSourceParams,
    TextSourceParams,
    XlsxSourceParams,
)


class SourceConfig(BaseModel):
    """数据源总配置。所有参数由应用配置显式提供，无内置默认值。

    节点名与 source.yaml 一致（不带 _source 后缀）；office 节点是
    doc / pptx / xlsx 三者公共项的锚点来源，YAML 侧经 <<: *office 展开到
    各格式节点，因此 pydantic 侧各格式模型已含公共字段，无需再合并。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Office 公共配置（表格 / 图片 / 批注开关与批注标记词）
    office: OfficeSourceParams

    # CSV 数据源配置
    csv: CsvSourceParams

    # XLSX 数据源配置
    xlsx: XlsxSourceParams

    # 图片数据源配置
    image: ImageSourceParams

    # OCR 推理配置（PDF、Office 内嵌图片和独立图片共用）
    ocr: OcrParams

    # 旧版 Office 转换配置
    legacy_office: LegacyOfficeSourceParams

    # 文本数据源配置
    text: TextSourceParams

    # PDF 数据源配置
    pdf: PdfSourceParams

    # DOC/DOCX 数据源配置
    doc: DocSourceParams

    # PPTX 数据源配置
    pptx: PptxSourceParams

    # HTML 数据源配置
    html: HtmlSourceParams

    @classmethod
    def parse(cls, raw: dict) -> "SourceConfig":
        """从原始映射校验并构造配置。"""
        return cls.model_validate(raw)
