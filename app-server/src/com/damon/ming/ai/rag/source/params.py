"""Validated runtime parameters for data sources."""

from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class TextSourceParams:
    """文本数据源配置（纯数据类）。"""

    # 支持的文件扩展名（带点号，小写）
    extensions: frozenset[str]


@dataclass(frozen=True, kw_only=True)
class CsvSourceParams:
    """CSV 数据源配置（纯数据类）。"""

    # 每个 Document 包含的数据行数（不含表头）
    batch_rows: int


@dataclass(frozen=True, kw_only=True)
class XlsxSourceParams:
    """XLSX 数据源配置（纯数据类）。"""

    # 每个 Document 包含的数据行数（不含表头）
    batch_rows: int


@dataclass(frozen=True, kw_only=True)
class ImageSourceParams:
    """独立图片数据源配置。"""

    # 支持的图片文件扩展名（带点号，小写）
    extensions: frozenset[str]


@dataclass(frozen=True, kw_only=True)
class OcrParams:
    """OCR 推理配置。"""

    device: str

    # OCR 提取字符少于此值时触发 VLM 描述
    vlm_fallback_threshold: int


@dataclass(frozen=True, kw_only=True)
class LegacyOfficeSourceParams:
    """旧版 Office 转换配置。"""

    conversion_timeout_seconds: int


@dataclass(frozen=True, kw_only=True)
class PdfSourceParams:
    """PDF 数据源配置（纯数据类）。"""

    # 是否从文本型 PDF 的嵌入图片中提取文字
    enable_image_extract: bool

    # 采样前 5 页的平均每页可提取字符数超过此阈值时，判定为文本型 PDF
    min_avg_chars_per_page: int


@dataclass(frozen=True, kw_only=True)
class DocSourceParams:
    """DOCX 数据源配置（纯数据类）。"""

    # 是否提取表格为 Markdown 表格
    include_tables: bool

    # 是否提取 Word 内嵌图片并 OCR 提取文字
    enable_image_extract: bool


@dataclass(frozen=True, kw_only=True)
class PptxSourceParams:
    """PPTX 数据源配置（纯数据类）。"""

    # 是否提取表格为 Markdown 表格
    include_tables: bool

    # 是否提取演讲者备注
    include_notes: bool

    # 是否提取图片并 OCR
    extract_images: bool


@dataclass(frozen=True, kw_only=True)
class HtmlSourceParams:
    """HTML 数据源配置（纯数据类）。"""

    # 是否保留超链接 URL
    include_links: bool

    # 是否提取 HTML 表格
    include_tables: bool
