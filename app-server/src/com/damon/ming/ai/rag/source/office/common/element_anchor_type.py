# app-server/src/com/damon/ming/ai/rag/source/office/common/element_anchor_type.py
"""元素锚点类型枚举。

ELEMENT_ANCHORS 条目的 type 取值（跨 docx/xlsx/pptx 数据源共享）。
"""

from enum import Enum


class ElementAnchorType(str, Enum):
    """ELEMENT_ANCHORS 条目的 type 取值（跨 docx/xlsx/pptx 数据源共享）。

    str 继承使枚举值可直接当字符串使用（比较、JSON 序列化均兼容）。
    """

    IMAGE = "image"  # 内嵌图片（OCR/VLM 文本块）
    TABLE = "table"  # 表格（Markdown 块）
    TEXTBOX = "textbox"  # DOCX 浮动文本框
    COMMENT = "comment"  # 批注/评论
