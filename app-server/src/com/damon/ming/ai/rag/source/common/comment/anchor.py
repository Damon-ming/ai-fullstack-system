# app-server/src/com/damon/ming/ai/rag/source/common/comment/anchor.py
"""Office 批注（comments）的统一锚点与输出格式。

三个格式的批注锚定模型不同——PPTX 是形状坐标包围盒、XLSX 是单元格引用、
DOCX 是 commentRange 文字区间——提取逻辑各自独立（见同目录
pptx_comments / xlsx_comments / docx_comments）；本模块只统一
"锚点描述 + 输出行格式"，不做提取层抽象。
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum


# 批注锚点类型：shape=PPTX 形状名、cell=XLSX "{sheet}!{ref}"、text=DOCX 被批注原文
class CommentAnchorKind(str, Enum):
    """批注锚点类型枚举。

    str 继承使枚举值可直接当字符串使用（比较、JSON 序列化均兼容）。
    """

    SHAPE = "shape"  # PPTX 形状名
    CELL = "cell"  # XLSX "{sheet}!{cell_ref}"
    TEXT = "text"  # DOCX 被批注原文
    COORD = "coord"  # PDF /Text 便签坐标锚点


@dataclass(frozen=True)
class CommentAnchor:
    """批注锚点。

    label 是面向阅读的完整锚点描述，格式细节由产出方决定：
      - pptx: 形状名（如 "正文框"）
      - xlsx: "{sheet}!{cell_ref}"（如 "Sheet1!B2"）
      - docx: "被批注原文..."（含引号，已截断）
    kind 仅作标识（CommentAnchorKind），当前无消费方分支，预留给
    前端/调试按锚点类型区分展示；空串表示未标注。
    """

    label: str
    kind: CommentAnchorKind | str = ""


@dataclass(frozen=True)
class CommentReply:
    """线程评论中的一条回复。

    reply_to 是被回复者的显示名（直接父级作者）：根作者的下级回复即根作者名，
    嵌套回复则是上一层回复者名；父级元素缺失时为空串，输出退化为 "（回复）"。
    """

    author: str
    reply_to: str
    text: str


@dataclass(frozen=True)
class OfficeComment:
    """一条批注：作者 + 正文 + 可选锚点 + 排序键 + 标记词 + 线程回复。

    sort_key 由产出方决定语义：pptx 用 cm@idx、xlsx 用行内顺序、
    docx 用 comment@id；仅用于稳定排序，不跨格式比较。

    tag 是输出标记词（如 "批注"/"评论"），由数据源从配置注入：
    xlsx 区分批注/Note 与评论/Comment，其余格式各只有一套批注。

    replies 仅 xlsx threaded comment 使用：同一单元格上的多轮讨论合并为
    一条记录，回复按时间序挂在根评论下；其余格式恒为空 tuple。

    reply_prefix 是回复标记词（如 "回复"），仅 threaded comment 的根评论
    需要，由数据源从 office.comment_reply_prefix 配置注入；默认空串表示
    未配置（replies 为空时该值无意义，legacy/扁平批注不受影响）。
    """

    author: str
    text: str
    tag: str
    anchor: CommentAnchor | None = None
    sort_key: int = 0
    replies: tuple[CommentReply, ...] = ()
    reply_prefix: str = ""


def format_reply_suffix(reply_prefix: str, reply_to: str) -> str:
    """回复作者的后缀标注："（回复Alice）" / "（回复）" / ""。

    reply_to 为空时退化为纯标记词（prefix 先 strip 尾随空格，避免
    "reply to " 这类带空格的词条产出 "（reply to ）"）；
    reply_prefix 也为空时无可标注，返回空串。
    """
    if reply_to:
        return f"（{reply_prefix}{reply_to}）" if reply_prefix else f"（{reply_to}）"
    marker = reply_prefix.strip()
    return f"（{marker}）" if marker else ""


def format_comment_line(comment: OfficeComment) -> str:
    """统一输出行：'[tag] 作者: 内容'；线程回复逐行缩进追加为一个块。

    带 replies 的线程评论渲染为多行：

        [评论] Alice: 这个数字对吗？
          ↳ Bob（回复Alice）: 对，已核对 Q3 报表
          ↳ Alice（回复Bob）: 口径是含税的吗

    整块作为一个 \\n\\n 分段追加到批次文本末尾——同一单元格的多轮讨论合并为一段，
    embedding 时问题与答复保持上下文，不会被拆成语义残缺的独立行。

    锚点不进索引文本——`[评论@S!A3]` 这类字符串对向量语义是噪声，还会占用
    chunk 预算。锚点由数据源写入 metadata[ELEMENT_ANCHORS]（type=comment），
    与本块顺序对应，供前端定位使用。docx/pptx/legacy xlsx 的批注 replies 为空，输出不变。
    """
    lines = [f"[{comment.tag}] {comment.author}: {comment.text}"]
    for reply in comment.replies:
        suffix = format_reply_suffix(comment.reply_prefix, reply.reply_to)
        lines.append(f"  ↳ {reply.author}{suffix}: {reply.text}")
    return "\n".join(lines)


def format_comment_lines(comments: Iterable[OfficeComment]) -> list[str]:
    """批量渲染批注为文本块列表（每条批注一个块，块间由调用方 \\n\\n 拼接）。"""
    return [format_comment_line(comment) for comment in comments]


def comment_anchor_labels(comments: Iterable[OfficeComment]) -> list[str]:
    """提取批注锚点 label 列表（无锚点的批注跳过），供 metadata[ELEMENT_ANCHORS]。"""
    return [
        comment.anchor.label
        for comment in comments
        if comment.anchor is not None and comment.anchor.label
    ]


def append_comment_blocks(
    text: str, comments: Iterable[OfficeComment]
) -> tuple[str, list[str]]:
    """把一组批注以 \\n\\n 分段追加到 text 末尾。

    Returns:
        (追加后的文本, 锚点 label 列表)；批注为空时原样返回 (text, [])。
    """
    comment_list = list(comments)
    lines = format_comment_lines(comment_list)
    if not lines:
        return text, []
    block = "\n\n".join(lines)
    new_text = f"{text}\n\n{block}" if text else block
    return new_text, comment_anchor_labels(comment_list)
