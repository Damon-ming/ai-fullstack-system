# app-server/src/com/damon/ming/ai/rag/source/pdf/pdf_comments.py
"""PDF 批注（/Text 便签 + 文本标注）提取。

提取两类"用户添加的文字"：
  1. /Text 便签批注（黄色便签，用户在 PDF 阅读器中添加的注释）
  2. 文本标注（FreeText 可拖拽文本框）——阅读器"添加文本"工具拖出
     的文本框，视觉上可覆盖正文但内部是独立标注对象，文字完整
     存储不受覆盖影响

复用 comment 模块的输出模型（OfficeComment / CommentAnchor / format_comment_line），
提取逻辑独立——PDF 的批注结构与 OOXML 不同，通过 pymupdf page.annots() 读取。
"""

import re

from src.com.damon.ming.ai.rag.source.common.comment.anchor import (
    CommentAnchor,
    CommentAnchorKind,
    OfficeComment,
)

# 富文本 FreeText 的 /RC（xtml）里剥标签用
_XTML_TAG_PATTERN = re.compile(r"<[^>]+>")


def _annot_info(annot, key: str, default: str = "") -> str:
    """读取 annot.info 字段，兼容 dict / 属性两种形态。

    pymupdf 不同版本 Annot.info 的返回类型不一致（1.28.x 为 dict，
    旧版为属性访问对象），统一按 dict 取值、AttributeError 兜底。
    """
    info = annot.info
    if isinstance(info, dict):
        return info.get(key) or default
    return getattr(info, key, None) or default


def collect_pdf_text_annots(
    page,
    _: int,
    tag: str,
    doc=None,
    text_annot_tag: str | None = None,
    include_comments: bool = True,
    include_annots: bool = True,
) -> list[OfficeComment]:
    """提取页面 /Text 便签批注 + 文本标注（FreeText），两类独立开关。

    Args:
        page: pymupdf Page 对象
        page_no: 当前页号（1-based）
        tag: 便签批注标记词（如 "注释"），由数据源从配置注入
        doc: 已打开的 pymupdf Document（富文本 FreeText 的 /RC 读取用，
            可传 page.parent 复用；None 时跳过 /RC 降级读取）
        text_annot_tag: 文本标注标记词（如 "备注"）；None 时与便签共用
            tag（兼容旧行为），空串表示不加标记词
        include_comments: 是否提取 /Text 便签批注
        include_annots: 是否提取 /FreeText 文本标注

    Returns:
        OfficeComment 列表，按 annot.number 稳定排序。
    """
    if text_annot_tag is None:
        text_annot_tag = tag

    comments: list[OfficeComment] = []
    # annot.number 在 pymupdf 1.28 已移除，用遍历序号做稳定排序键
    for sort_key, annot in enumerate(page.annots()):
        annot_type = annot.type[1]
        if annot_type == "Text":
            if not include_comments:
                continue
            content = _annot_info(annot, "content")
            annot_tag = tag
        elif annot_type == "FreeText":
            if not include_annots:
                continue
            content = _text_annot_content(annot, doc)
            annot_tag = text_annot_tag
        else:
            continue

        if not content:
            continue

        rect = annot.rect
        anchor = CommentAnchor(
            label=f"({rect.x0:.0f},{rect.y0:.0f})",
            kind=CommentAnchorKind.COORD,
        )

        comments.append(
            OfficeComment(
                author=_annot_info(annot, "title", "unknown"),
                text=content,
                tag=annot_tag,
                anchor=anchor,
                sort_key=sort_key,
            )
        )

    # 按 annot.number 稳定排序
    comments.sort(key=lambda c: c.sort_key)
    return comments


def format_pdf_comment_blocks(comments: list[OfficeComment]) -> list[str]:
    """PDF 专属批注块格式化：标记词/作者同行、内容换行。

    与共享 format_comment_lines 的单行式不同，PDF 批注块渲染为：

        [备注] unknown:
        补充：乙方已确认交付时间
        明天要交

        [备注] Alice:
        Hello

        [注释] Alice:
        这条金额需要复核

    规则：
      - 标记词 + 作者在同一行（[标记词] 作者:），内容从下一行起
        （保留内容自身换行）；标记词不编号
      - 块间由调用方 \\n\\n 拼接（与 format_comment_lines 约定一致）
    """
    blocks: list[str] = []
    for comment in comments:
        header = f"[{comment.tag}] {comment.author}:"
        blocks.append(f"{header}\n{comment.text}" if comment.text else header)
    return blocks


def text_annot_contents(page, doc=None, include_annots: bool = True) -> list[str]:
    """收集页面上文本标注（FreeText）的文字内容列表。

    供调用方做内容去重：pymupdf 的 page.get_text() / 整页渲染会把
    文本标注内容一并输出（标注外观被合并进页面文本/渲染），而批注
    提取又会独立输出一份——调用方按内容匹配剔除重复。

    与 collect_pdf_text_annots 同一内容口径：普通 FreeText 取
    /Contents，富文本 FreeText 取 /RC 剥标签后的文本。

    Args:
        page: pymupdf Page 对象
        doc: 已打开的 pymupdf Document（富文本 FreeText 的 /RC 读取用，
            可传 page.parent 复用；None 时跳过 /RC 降级读取）
        include_annots: 是否提取文本标注；False 时返回空列表（不去重，
            文本标注内容随页面文本流保留在正文中）
    """
    contents = []
    if not include_annots:
        return contents
    for annot in page.annots():
        if annot.type[1] == "FreeText":
            content = _text_annot_content(annot, doc)
            if content:
                contents.append(content)
    return contents


def strip_text_annot_lines(page_text: str, annot_contents: list[str]) -> str:
    """从页面文本中剔除与文本标注内容重复的行（内容去重）。

    仅剔除"行 strip 后与标注内容的某一行完全一致"的行——标注渲染进
    页面文本时按行拆分（多行文本框在 get_text 里也是逐行出现），而
    annot_contents 是整段含 \\n；部分重叠的行保留（可能是正文被标注
    盖住一角，行主体仍是正文内容）。
    """
    if not annot_contents or not page_text:
        return page_text

    target_lines: set[str] = set()
    for content in annot_contents:
        for line in content.splitlines():
            if line.strip():
                target_lines.add(line.strip())

    kept_lines: list[str] = []
    for line in page_text.splitlines():
        if line.strip() in target_lines:
            continue
        kept_lines.append(line)
    return "\n".join(kept_lines)


def _text_annot_content(annot, doc) -> str:
    """提取文本标注（FreeText）的文字内容。

    读取顺序：
      1. /Contents —— 普通 FreeText 的直接文本
      2. /RC（xtml 富文本）—— 富文本 FreeText 的 /Contents 为空，
         文字在 /RC 里，剥掉 xtml 标签后返回

    富文本降级（/RC 也拿不到）时返回空串，该标注跳过——不渲染
    AP 外观流，避免把页面渲染噪声（如缺字体时的占位符）当正文。
    """
    content = _annot_info(annot, "content")
    if content:
        return content

    if doc is None or annot.xref is None:
        return ""
    try:
        rc = doc.xref_get_key(annot.xref, "RC")
    except Exception:
        return ""
    if rc[0] != "string" or not rc[1]:
        return ""
    return _XTML_TAG_PATTERN.sub("", rc[1]).strip()
