"""Validated configuration contract for RAG data sources."""

from dataclasses import dataclass

from src.com.damon.ming.ai.rag.source.params import (
    CsvSourceParams,
    DocSourceParams,
    HtmlSourceParams,
    ImageSourceParams,
    LegacyOfficeSourceParams,
    MarkdownSourceParams,
    OcrParams,
    PdfSourceParams,
    PptxSourceParams,
    PreChunkParams,
    TextSourceParams,
    XlsxSourceParams,
)


@dataclass(frozen=True, kw_only=True)
class SourceConfig:
    """数据源总配置（纯数据类）。所有参数由应用配置显式提供，无内置默认值。"""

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

    # Markdown 数据源配置
    markdown_source: MarkdownSourceParams

    # PDF 数据源配置
    pdf_source: PdfSourceParams

    # DOC/DOCX 数据源配置
    doc_source: DocSourceParams

    # PPTX 数据源配置
    pptx_source: PptxSourceParams

    # HTML 数据源配置
    html_source: HtmlSourceParams


class SourceConfigParser:
    """校验并构造数据源配置。"""

    @classmethod
    def parse(cls, raw: dict) -> SourceConfig:
        if not isinstance(raw, dict):
            raise TypeError("数据源配置必须是键值对象")
        csv_section = cls._required_section(raw, "csv_source")
        xlsx_section = cls._required_section(raw, "xlsx_source")
        image_section = cls._required_section(raw, "image_source")
        ocr_section = cls._required_section(raw, "ocr")
        legacy_office_section = cls._required_section(raw, "legacy_office_source")
        text_section = cls._required_section(raw, "text_source")
        markdown_section = cls._required_section(raw, "markdown_source")
        pdf_section = cls._required_section(raw, "pdf_source")
        doc_section = cls._required_section(raw, "doc_source")
        pptx_section = cls._required_section(raw, "pptx_source")
        html_section = cls._required_section(raw, "html_source")

        text_extensions = cls._parse_extensions(text_section, "text_source")
        image_extensions = cls._parse_extensions(image_section, "image_source")

        ocr_device = cls._required_value(ocr_section, "device", "ocr")
        if not isinstance(ocr_device, str) or ocr_device not in {"cpu", "gpu"}:
            raise ValueError("ocr.device 只支持 'cpu' 或 'gpu'")

        config = SourceConfig(
            csv_source=CsvSourceParams(
                batch_rows=cls._required_positive_int(
                    csv_section, "batch_rows", "csv_source"
                ),
            ),
            xlsx_source=XlsxSourceParams(
                batch_rows=cls._required_positive_int(
                    xlsx_section, "batch_rows", "xlsx_source"
                ),
            ),
            image_source=ImageSourceParams(extensions=image_extensions),
            ocr=OcrParams(device=ocr_device),
            legacy_office_source=LegacyOfficeSourceParams(
                conversion_timeout_seconds=cls._required_positive_int(
                    legacy_office_section,
                    "conversion_timeout_seconds",
                    "legacy_office_source",
                ),
            ),
            text_source=TextSourceParams(
                extensions=text_extensions,
                pre_chunk=cls._parse_pre_chunk(text_section, "text_source"),
            ),
            markdown_source=MarkdownSourceParams(
                pre_chunk=cls._parse_pre_chunk(markdown_section, "markdown_source"),
            ),
            pdf_source=PdfSourceParams(
                enable_image_extract=cls._required_bool(
                    pdf_section, "enable_image_extract", "pdf_source"
                ),
            ),
            doc_source=DocSourceParams(
                pre_chunk=cls._parse_pre_chunk(doc_section, "doc_source"),
                include_tables=cls._required_bool(
                    doc_section, "include_tables", "doc_source"
                ),
                enable_image_extract=cls._required_bool(
                    doc_section, "enable_image_extract", "doc_source"
                ),
            ),
            pptx_source=PptxSourceParams(
                pre_chunk=cls._parse_pre_chunk(pptx_section, "pptx_source"),
                include_tables=cls._required_bool(
                    pptx_section, "include_tables", "pptx_source"
                ),
                include_notes=cls._required_bool(
                    pptx_section, "include_notes", "pptx_source"
                ),
                extract_images=cls._required_bool(
                    pptx_section, "extract_images", "pptx_source"
                ),
            ),
            html_source=HtmlSourceParams(
                pre_chunk=cls._parse_pre_chunk(html_section, "html_source"),
                include_links=cls._required_bool(
                    html_section, "include_links", "html_source"
                ),
                include_tables=cls._required_bool(
                    html_section, "include_tables", "html_source"
                ),
            ),
        )
        return config

    @classmethod
    def _parse_extensions(
        cls, section: dict, section_name: str, *, allow_empty: bool = False
    ) -> set[str]:
        raw = cls._required_value(section, "extensions", section_name)
        if not isinstance(raw, list) or not all(
            isinstance(extension, str) for extension in raw
        ):
            raise TypeError(f"{section_name}.extensions 必须是字符串列表")
        extensions: set[str] = set()
        for item in raw:
            extension = item.strip().lower()
            if len(extension) < 2 or not extension.startswith("."):
                raise ValueError(
                    f"{section_name}.extensions 必须是带点号的扩展名: {item!r}"
                )
            extensions.add(extension)
        if not extensions and not allow_empty:
            raise ValueError(f"{section_name}.extensions 不能为空")
        return extensions

    @staticmethod
    def _required_section(parent: dict, key: str) -> dict:
        section = parent.get(key)
        if not isinstance(section, dict):
            raise TypeError(f"缺少有效的 {key} 配置项")
        return section

    @staticmethod
    def _required_value(section: dict, key: str, section_name: str):
        if key not in section or section[key] is None:
            raise ValueError(f"缺少 {section_name}.{key} 配置项")
        return section[key]

    @classmethod
    def _parse_pre_chunk(cls, source_section: dict, source_name: str) -> PreChunkParams:
        section = cls._required_section(source_section, "pre_chunk")
        enabled = cls._required_bool(section, "enabled", f"{source_name}.pre_chunk")
        chunk_chars = cls._required_positive_int(
            section, "chunk_chars", f"{source_name}.pre_chunk"
        )
        boundaries_raw = cls._required_value(
            section, "boundaries", f"{source_name}.pre_chunk"
        )
        if not isinstance(boundaries_raw, list) or not all(
            isinstance(boundary, str) for boundary in boundaries_raw
        ):
            raise TypeError(f"{source_name}.pre_chunk.boundaries 必须是字符串列表")
        if not boundaries_raw:
            raise ValueError(f"{source_name}.pre_chunk.boundaries 不能为空")

        return PreChunkParams(
            enabled=enabled,
            chunk_chars=chunk_chars,
            boundaries=tuple(boundaries_raw),
        )

    @classmethod
    def _required_positive_int(cls, section: dict, key: str, section_name: str) -> int:
        value = cls._required_value(section, key, section_name)
        if type(value) is not int or value <= 0:
            raise ValueError(f"{section_name}.{key} 必须是正整数")
        return value

    @classmethod
    def _required_bool(cls, section: dict, key: str, section_name: str) -> bool:
        value = cls._required_value(section, key, section_name)
        if not isinstance(value, bool):
            raise TypeError(f"{section_name}.{key} 必须是布尔值")
        return value
