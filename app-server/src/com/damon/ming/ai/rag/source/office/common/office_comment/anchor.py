# app-server/src/com/damon/ming/ai/rag/source/office/common/office_comment/anchor.py
"""Office 批注（comments）的统一锚点与输出格式。

三个格式的批注锚定模型不同——PPTX 是形状坐标包围盒、XLSX 是单元格引用、
DOCX 是 commentRange 文字区间——提取逻辑各自独立（见同目录
pptx_comments / xlsx_comments / docx_comments）；本模块只统一
"锚点描述 + 输出行格式"，不做提取层抽象。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class CommentAnchor:
    """批注锚点。

    label 是面向阅读的完整锚点描述，格式细节由产出方决定：
      - pptx: 形状名（如 "正文框"）
      - xlsx: "{sheet}!{cell_ref}"（如 "Sheet1!B2"）
      - docx: "“被批注原文…”"（含引号，已截断）
    kind 仅作标识："shape" | "cell" | "text"。
    """

    label: str
    kind: str = ""


@dataclass(frozen=True)
class OfficeComment:
    """一条批注：作者 + 正文 + 可选锚点 + 排序键 + 标记词。

    sort_key 由产出方决定语义：pptx 用 cm@idx、xlsx 用行内顺序、
    docx 用 comment@id；仅用于稳定排序，不跨格式比较。

    tag 是输出标记词（如 "批注"/"评论"），由数据源从配置注入：
    xlsx 区分批注/Note 与评论/Comment，其余格式各只有一套批注。
    """

    author: str
    text: str
    tag: str
    anchor: CommentAnchor | None = None
    sort_key: int = 0


def format_comment_line(comment: OfficeComment) -> str:
    """统一输出行：'[{tag}] 作者: 内容'。

    锚点不进索引文本——`[评论@S!A3]` 这类字符串对向量语义是噪声，还会占用
    chunk 预算。锚点由数据源写入 metadata[COMMENT_ANCHORS]，与本行顺序对应，
    供前端定位使用。
    """
    return f"[{comment.tag}] {comment.author}: {comment.text}"
