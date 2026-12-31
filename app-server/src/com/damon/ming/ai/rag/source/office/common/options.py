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
from typing import Any


@dataclass(frozen=True)
class OfficeExtractOptions:
    """Office 提取公共项 + 视觉服务句柄。

    vision_service / vision_pool 不是 yaml 配置项，由 DataSourceManager
    在运行时注入（gpu 设备才有 vision_service）。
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

    vision_service: Any = None
    vision_pool: Any = None

    def __post_init__(self) -> None:
        # 标记词支持 None 直接构造，统一归一为 ""
        for field_name in (
            "comment_context_prefix",
            "comment_reply_prefix",
            "image_prefix",
        ):
            object.__setattr__(self, field_name, getattr(self, field_name) or "")

    def format_image_text(self, text: str) -> str:
        """图片 OCR/VLM 文本块：有标记词时输出 \"[{prefix}]\\n{text}\"。"""
        if self.image_prefix:
            return f"[{self.image_prefix}]\n{text}"
        return text
