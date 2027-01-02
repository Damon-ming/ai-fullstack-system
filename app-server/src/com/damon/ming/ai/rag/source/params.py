# app-server/src/com/damon/ming/ai/rag/source/params.py
"""Validated runtime parameters for data sources."""

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

if TYPE_CHECKING:
    from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
        VisionImageExtractor,
    )
    from src.com.damon.ming.ai.rag.source.office.common.options import (
        OfficeExtractOptions,
    )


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


def _normalize_prefix(_: str, value: str | None) -> str:
    """标记词前缀归一：None / 空串 → ""，表示输出时不加标记词。"""
    if value is None:
        return ""
    return value.strip()


class OfficeSourceParams(_SourceParams):
    """Office（doc / pptx / xlsx）公共配置。

    三种格式真正共享的只有图片与批注两项；对应 source.yaml 的 office 节点，
    各格式节点通过 YAML 锚点（<<: *office）复用，pydantic 侧经继承复用。
    """

    # 是否提取内嵌图片并 OCR 提取文字
    include_images: bool = Field(strict=True)

    # 是否提取批注（comments）
    include_comments: bool = Field(strict=True)

    # 批注输出标记词，产出 "[{comment_context_prefix}@锚点] 作者: 内容"；
    # None / 空串 → ""（不加标记词）
    comment_context_prefix: StrictStr | None

    @field_validator("comment_context_prefix")
    @classmethod
    def _normalize_comment_prefix(cls, value: str | None) -> str:
        return _normalize_prefix("office", value)

    # 线程评论回复标记词，产出 "作者（{prefix}{被回复者}）: 内容" 的缩进块；
    # docx / pptx / xlsx 的现代线程批注都可能有回复（旧版文件只有扁平 Note）。
    # 必填（yaml office 节点统一配置）：None / 空串 → 不加标记词（"作者（被回复者）"）。
    # 不 strip：英文词条如 "reply to " 依赖尾随空格分隔被回复者名
    comment_reply_prefix: StrictStr | None

    @field_validator("comment_reply_prefix")
    @classmethod
    def _normalize_reply_prefix(cls, value: str | None) -> str:
        return value or ""

    # 图片 OCR/VLM 文本输出标记词，产出 "[{image_prefix}]\n{text}" 独立块；
    # None / 空串 → ""（不加标记词，直接追加图片文本）
    image_prefix: StrictStr | None

    @field_validator("image_prefix")
    @classmethod
    def _normalize_image_prefix(cls, value: str | None) -> str:
        return _normalize_prefix("office", value)

    def to_options(
        self,
        vision: "VisionImageExtractor | None" = None,
    ) -> "OfficeExtractOptions":
        """把 office 公共配置 + 视觉提取门面打包为 OfficeExtractOptions。"""
        from src.com.damon.ming.ai.rag.source.office.common.options import (
            OfficeExtractOptions,
        )

        return OfficeExtractOptions(
            include_images=self.include_images,
            include_comments=self.include_comments,
            comment_context_prefix=self.comment_context_prefix,
            comment_reply_prefix=self.comment_reply_prefix,
            image_prefix=self.image_prefix,
            vision=vision,
        )


class _TabularOfficeSourceParams(OfficeSourceParams):
    """doc / pptx 共有、xlsx 没有的配置。

    xlsx 不解析"表格对象"——它逐行流式读取后把每个批次直接渲染为
    Markdown 表格，没有可开关的表格提取步骤，因此不含 include_tables。
    """

    # 是否提取表格为 Markdown 表格
    include_tables: bool = Field(strict=True)


class TextSourceParams(_SourceParams):
    """文本数据源配置。"""

    # 支持的文件扩展名（带点号，小写）
    extensions: frozenset[StrictStr]

    @field_validator("extensions")
    @classmethod
    def _normalize(cls, value: frozenset[str]) -> frozenset[str]:
        return _normalize_extensions("text", value)


class CsvSourceParams(_SourceParams):
    """CSV 数据源配置。"""

    # 每个 Document 包含的数据行数（不含表头）
    batch_rows: int = Field(gt=0, strict=True)


class XlsxSourceParams(OfficeSourceParams):
    """XLSX 数据源配置。

    include_comments / comment_context_prefix 继承自 office 节点，一个开关
    同时覆盖传统 Note 与 Excel 365 线程评论（二者在 Excel UI 层互斥）。
    """

    # 每个 Document 包含的数据行数（不含表头）
    batch_rows: int = Field(gt=0, strict=True)

    # sheet_source_prefix：SOURCE_CONTEXT 文案前缀，直接拼接在工作表名之前；
    # 随 embedding 模型语言能力调整（如英文模型可改为 "Sheet "）
    sheet_source_prefix: StrictStr


class ImageSourceParams(_SourceParams):
    """独立图片数据源配置。"""

    # 支持的图片文件扩展名（带点号，小写）
    extensions: frozenset[StrictStr]

    @field_validator("extensions")
    @classmethod
    def _normalize(cls, value: frozenset[str]) -> frozenset[str]:
        return _normalize_extensions("image", value)


class OcrParams(_SourceParams):
    """OCR 推理配置。"""

    # gpu 时同时启用 VLM 图片描述（OCR 文字作为上下文，输出 VLM 描述 + 未覆盖的 OCR 行）
    device: Literal["cpu", "gpu"]

    # VLM/OCR 去重覆盖率阈值：OCR 行的 2-gram 命中率 ≥ 该值即视为已被
    # VLM 描述覆盖（丢弃）。越大越保守（保留更多 OCR 行，防丢失）。
    merge_min_ratio: float = Field(gt=0, le=1, strict=True)


class LegacyOfficeSourceParams(_SourceParams):
    """旧版 Office 转换配置。"""

    conversion_timeout: int = Field(gt=0, strict=True)


class PdfSourceParams(_SourceParams):
    """PDF 数据源配置。"""

    # 是否从文本型 PDF 的嵌入图片中提取文字
    include_images: bool = Field(strict=True)

    # 采样前 5 页的平均每页可提取字符数超过此阈值时，判定为文本型 PDF
    min_avg_chars_per_page: int = Field(gt=0, strict=True)

    # pymupdf4llm 渲染 PDF 页面为图像的分辨率（dpi），仅文本型 PDF 路径使用；
    # 越高版面识别越精确但越慢，150 是速度与精度的平衡值
    dpi: int = Field(gt=0, strict=True)

    # 图片 OCR/VLM 文本输出标记词，产出 "\n\n[{image_prefix}]\n{text}" 独立块；
    # None / 空串 → ""（不加标记词，直接追加图片文本）
    image_prefix: StrictStr | None

    @field_validator("image_prefix")
    @classmethod
    def _normalize_image_prefix(cls, value: str | None) -> str:
        return _normalize_prefix("pdf", value)

    # 是否提取 PDF /Text 便签批注
    include_comments: bool = Field(strict=True)

    # 便签批注输出标记词，产出 "[{comment_context_prefix}] 作者: 内容"；
    # None / 空串 → ""（不加标记词）
    comment_context_prefix: StrictStr | None

    @field_validator("comment_context_prefix")
    @classmethod
    def _normalize_comment_prefix(cls, value: str | None) -> str:
        return _normalize_prefix("pdf", value)

    # 是否提取 PDF /FreeText 文本标注（可拖拽文本框）——与便签独立开关
    include_annots: bool = Field(strict=True)

    # 文本标注输出标记词，产出 "[{text_annot_prefix}] 作者: 内容"；
    # None / 空串 → ""（不加标记词）
    text_annot_prefix: StrictStr | None

    @field_validator("text_annot_prefix")
    @classmethod
    def _normalize_text_annot_prefix(cls, value: str | None) -> str:
        return _normalize_prefix("pdf", value)


class DocSourceParams(_TabularOfficeSourceParams):
    """DOCX 数据源配置；公共项见 OfficeSourceParams。"""

    # 嵌套表格"归属"列的列头文案，随模型语言调整（英文可改 "Owner"）；
    # 必填；空串合法——归属列列头渲染为空单元格
    nested_table_owner_label: StrictStr

    @field_validator("nested_table_owner_label")
    @classmethod
    def _normalize_owner_label(cls, value: str) -> str:
        return value.strip()


class PptxSourceParams(_TabularOfficeSourceParams):
    """PPTX 数据源配置；公共项见 OfficeSourceParams。"""

    # 是否提取演讲者备注
    include_notes: bool = Field(strict=True)

    # 备注输出标记词，产出 "\n\n[{notes_prefix}]\n{text}" 独立块；
    # None / 空串 → ""（不加标记词，直接追加备注文本）
    notes_prefix: StrictStr | None

    @field_validator("notes_prefix")
    @classmethod
    def _normalize_notes_prefix(cls, value: str | None) -> str:
        return _normalize_prefix("pptx", value)

    # slide_source_prefix：SOURCE_CONTEXT 文案前缀，直接拼接在幻灯片序号之前；
    # 随 embedding 模型语言能力调整（如英文模型可改为 "slide "）
    slide_source_prefix: StrictStr


class HtmlSourceParams(_SourceParams):
    """HTML 数据源配置。"""

    # 是否保留超链接 URL
    include_links: bool = Field(strict=True)

    # 是否提取 HTML 表格
    include_tables: bool = Field(strict=True)

    # 图片占位标记词，产出 "[{image_prefix}: {alt}]"（alt 为 img 的 alt 文本）；
    # 随 embedding 模型语言能力调整（英文模型可改为 "image"）；
    # None / 空串 → 不输出图片占位（img 无 alt 时本来就不输出）
    image_prefix: StrictStr | None

    @field_validator("image_prefix")
    @classmethod
    def _normalize_image_prefix(cls, value: str | None) -> str:
        return _normalize_prefix("html", value)

    # 嵌套表格"归属"列的列头文案，与 doc.nested_table_owner_label 同口径；
    # 随模型语言调整（英文可改 "Owner"）；必填；空串合法——归属列列头渲染为空单元格
    nested_table_owner_label: StrictStr

    @field_validator("nested_table_owner_label")
    @classmethod
    def _normalize_owner_label(cls, value: str) -> str:
        return value.strip()
