# app-server/src/com/damon/ming/ai/rag/source/office/common/options.py
"""Office 数据源公共提取配置（doc / pptx / xlsx 共享）。

对应 source.yaml 的 office 节点：图片 / 批注开关与各类输出标记词。
由 DataSourceManager 从各格式配置节点（config.doc / config.pptx /
config.xlsx，YAML 锚点已展开公共字段）装配后，以 ``office`` 关键字
参数注入数据源构造函数，替代原先逐字段传参。

标记词字段在 params 层已归一为 ""（None → 不加标记）；此处 __post_init__
再兜底一次，保证直接构造时语义一致。
"""

from dataclasses import dataclass

from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    VisionImageExtractor,
)


@dataclass(frozen=True)
class OfficeExtractOptions:
    """Office 提取公共项 + 视觉服务句柄。

    图片文本提取门面（OCR + VLM），由 DataSourceManager 注入；
    None 时归一为 OCR-only 实例，数据源无需判空。
    """

    # 是否提取内嵌图片并 OCR
    include_images: bool

    # 是否提取批注（comments）
    include_comments: bool

    # 批注输出标记词；"" 表示不加标记
    comment_context_prefix: str

    # 线程评论回复标记词；"" 表示不加标记（"作者（被回复者）"）
    comment_reply_prefix: str

    # 图片 OCR/VLM 文本输出标记词；"" 表示不加标记
    image_prefix: str

    vision: VisionImageExtractor | None = None

    def __post_init__(self) -> None:
        # 标记词支持 None 直接构造，统一归一为 ""
        for field_name in (
            "comment_context_prefix",
            "comment_reply_prefix",
            "image_prefix",
        ):
            object.__setattr__(self, field_name, getattr(self, field_name) or "")
        # vision 缺省归一为 OCR-only 实例，保证 include_images 路径可用
        if self.vision is None:
            object.__setattr__(self, "vision", VisionImageExtractor())

    def format_image_text(self, text: str) -> str:
        """图片 OCR/VLM 文本块：有标记词时输出 \"[{prefix}]\\n{text}\"。"""
        if self.image_prefix:
            return f"[{self.image_prefix}]\n{text}"
        return text
