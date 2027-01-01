# app-server/src/com/damon/ming/ai/rag/source/pdf/comments.py
"""PDF 批注（/Text 便签）提取。

仅提取 PDF 的 /Text 类型便签批注（黄色便签，用户在 PDF 阅读器中添加的注释）。
复用 comment 模块的输出模型（OfficeComment / CommentAnchor / format_comment_line），
提取逻辑独立——PDF 的批注结构与 OOXML 不同，通过 pymupdf page.annots() 读取。
"""

from src.com.damon.ming.ai.rag.source.common.comment.anchor import (
    CommentAnchor,
    CommentAnchorKind,
    OfficeComment,
)


def collect_pdf_text_annots(
    page,
    _: int,
    tag: str,
) -> list[OfficeComment]:
    """提取页面 /Text 便签批注。

    Args:
        page: pymupdf Page 对象
        page_no: 当前页号（1-based）
        tag: 批注标记词（如 "评论"），由数据源从配置注入

    Returns:
        OfficeComment 列表，按 annot.number 稳定排序。
    """
    comments: list[OfficeComment] = []
    for annot in page.annots():
        if annot.type[1] != "Text":  # 只处理 /Text 便签
            continue

        content = annot.info.content
        if not content:
            continue

        rect = annot.rect
        anchor = CommentAnchor(
            label=f"({rect.x0:.0f},{rect.y0:.0f})",
            kind=CommentAnchorKind.COORD,
        )

        comments.append(
            OfficeComment(
                author=annot.info.author or "unknown",
                text=content,
                tag=tag,
                anchor=anchor,
                sort_key=annot.number,
            )
        )

    # 按 annot.number 稳定排序
    comments.sort(key=lambda c: c.sort_key)
    return comments
