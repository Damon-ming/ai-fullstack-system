# app-server/src/com/damon/ming/ai/rag/source/params.py
"""Validated runtime parameters for data sources."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator


def _normalize_extensions(section_name: str, value: frozenset[str]) -> frozenset[str]:
    """规范化并校验扩展名：去空白、转小写、要求带点号且非空。"""
    normalized: set[str] = set()
    for item in value:
        extension = item.strip().lower()
        if len(extension) < 2 or not extension.startswith("."):
            raise ValueError(
                f"{section_name}.extensions 必须是带点号的扩展名: {item!r}"
            )
        normalized.add(extension)
    if not normalized:
        raise ValueError(f"{section_name}.extensions 不能为空")
    return frozenset(normalized)


class _SourceParams(BaseModel):
    """数据源参数基类：不可变、拒绝未知字段。"""

    model_config = ConfigDict(frozen=True, extra="forbid")


class TextSourceParams(_SourceParams):
    """文本数据源配置。"""

    # 支持的文件扩展名（带点号，小写）
    extensions: frozenset[StrictStr]

    @field_validator("extensions")
    @classmethod
    def _normalize(cls, value: frozenset[str]) -> frozenset[str]:
        return _normalize_extensions("text_source", value)


class CsvSourceParams(_SourceParams):
    """CSV 数据源配置。"""

    # 每个 Document 包含的数据行数（不含表头）
    batch_rows: int = Field(gt=0, strict=True)


class XlsxSourceParams(_SourceParams):
    """XLSX 数据源配置。"""

    # 每个 Document 包含的数据行数（不含表头）
    batch_rows: int = Field(gt=0, strict=True)

    # SOURCE_CONTEXT 文案前缀，直接拼接在工作表名之前；
    # 随 embedding 模型语言能力调整（如英文模型可改为 "Sheet "）
    source_context_prefix: StrictStr


class ImageSourceParams(_SourceParams):
    """独立图片数据源配置。"""

    # 支持的图片文件扩展名（带点号，小写）
    extensions: frozenset[StrictStr]

    @field_validator("extensions")
    @classmethod
    def _normalize(cls, value: frozenset[str]) -> frozenset[str]:
        return _normalize_extensions("image_source", value)


class OcrParams(_SourceParams):
    """OCR 推理配置。"""

    # gpu 时同时启用 VLM 图片描述（OCR 文字作为上下文，输出 VLM 描述 + 未覆盖的 OCR 行）
    device: Literal["cpu", "gpu"]


class LegacyOfficeSourceParams(_SourceParams):
    """旧版 Office 转换配置。"""

    conversion_timeout: int = Field(gt=0, strict=True)


class PdfSourceParams(_SourceParams):
    """PDF 数据源配置。"""

    # 是否从文本型 PDF 的嵌入图片中提取文字
    include_images: bool = Field(strict=True)

    # 采样前 5 页的平均每页可提取字符数超过此阈值时，判定为文本型 PDF
    min_avg_chars_per_page: int = Field(gt=0, strict=True)


class DocSourceParams(_SourceParams):
    """DOCX 数据源配置。"""

    # 是否提取表格为 Markdown 表格
    include_tables: bool = Field(strict=True)

    # 是否提取 Word 内嵌图片并 OCR 提取文字
    include_images: bool = Field(strict=True)


class PptxSourceParams(_SourceParams):
    """PPTX 数据源配置。"""

    # 是否提取表格为 Markdown 表格
    include_tables: bool = Field(strict=True)

    # 是否提取演讲者备注
    include_notes: bool = Field(strict=True)

    # 是否提取图片并 OCR
    include_images: bool = Field(strict=True)


class HtmlSourceParams(_SourceParams):
    """HTML 数据源配置。"""

    # 是否保留超链接 URL
    include_links: bool = Field(strict=True)

    # 是否提取 HTML 表格
    include_tables: bool = Field(strict=True)
