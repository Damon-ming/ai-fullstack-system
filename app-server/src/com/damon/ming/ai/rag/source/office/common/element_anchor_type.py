# app-server/src/com/damon/ming/ai/rag/source/office/common/element_anchor_type.py
"""元素锚点类型枚举与数据结构。

ELEMENT_ANCHORS 条目的 type 取值（跨 docx/xlsx/pptx 数据源共享）。
ElementAnchor dataclass 统一 {"type":..., "label":...} dict 结构。
"""

from dataclasses import dataclass
from enum import Enum


class ElementAnchorType(str, Enum):
    """ELEMENT_ANCHORS 条目的 type 取值（跨 docx/xlsx/pptx 数据源共享）。

    str 继承使枚举值可直接当字符串使用（比较、JSON 序列化均兼容）。
    """

    IMAGE = "image"  # 内嵌图片（OCR/VLM 文本块）
    TABLE = "table"  # 表格（Markdown 块）
    TEXTBOX = "textbox"  # DOCX 浮动文本框
    COMMENT = "comment"  # 批注/评论


@dataclass(frozen=True)
class ElementAnchor:
    """元素锚点：type 标识元素类别，label 是面向前端的定位描述。

    用于 metadata[ELEMENT_ANCHORS]，替代散落在各数据源中的
    {"type": ElementAnchorType.X, "label": str} dict 字面量。
    序列化为 dict 时调用 dataclasses.asdict() 或直接保持 dataclass。
    """

    type: ElementAnchorType
    label: str
