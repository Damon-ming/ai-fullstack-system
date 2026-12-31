# app-server/src/com/damon/ming/ai/rag/source/office/common/office_comment/__init__.py
"""Office 批注（comments）提取：统一锚点模型 + 按格式的独立提取器。

- anchor: CommentAnchor / OfficeComment / format_comment_line（共享输出约定）
- pptx_comments / xlsx_comments / docx_comments: 各格式提取实现
"""

from src.com.damon.ming.ai.rag.source.office.common.office_comment.anchor import (
    CommentAnchor,
    CommentAnchorKind,
    CommentReply,
    OfficeComment,
    append_comment_blocks,
    comment_anchor_labels,
    format_comment_line,
    format_comment_lines,
    format_reply_suffix,
)

__all__ = [
    "CommentAnchor",
    "CommentAnchorKind",
    "CommentReply",
    "OfficeComment",
    "append_comment_blocks",
    "comment_anchor_labels",
    "format_comment_line",
    "format_comment_lines",
    "format_reply_suffix",
]
