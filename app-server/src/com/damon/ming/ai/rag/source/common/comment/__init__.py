# app-server/src/com/damon/ming/ai/rag/source/common/comment/__init__.py
"""批注（comments）输出模型：共享锚点与输出约定。

- anchor: CommentAnchor / OfficeComment / format_comment_line（共享输出约定）
- 各格式提取实现各归其位：office 模块的 docx/pptx/xlsx_comments、pdf 模块的 pdf_comments
"""

from src.com.damon.ming.ai.rag.source.common.comment.anchor import (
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
