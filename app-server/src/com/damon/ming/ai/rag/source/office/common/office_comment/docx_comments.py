# app-server/src/com/damon/ming/ai/rag/source/office/common/office_comment/docx_comments.py
"""DOCX 批注提取：comments.xml 解析 + commentRange 文字区间锚定。

批注内容在 word/comments.xml（文档级 part，python-docx 未建模）；
正文中 w:commentRangeStart/End 标记被批注的文字区间——
比 PPTX 坐标锚定更精确，锚点就是被批注的原文片段。
"""

from src.com.damon.ming.ai.rag.source.office.common.office_comment.anchor import (
    CommentAnchor,
    OfficeComment,
)

# 锚点原文展示长度上限（字符）
_ANCHOR_LABEL_MAX = 50


def load_comments_part(doc) -> bytes | None:
    """取 word/comments.xml part 的原始字节；python-docx 未建模批注。

    优先走 document part 的 comments 关系，兜底按 partname 全包扫描。
    """
    try:
        for rel in doc.part.rels.values():
            if rel.is_external or not rel.reltype.endswith("/comments"):
                continue
            return rel.target_part.blob
        for part in doc.part.package.iter_parts():
            if str(part.partname).endswith("/word/comments.xml"):
                return part.blob
    except Exception:
        pass
    return None


def parse_comments_xml(blob: bytes, tag: str) -> dict[int, OfficeComment]:
    """解析 comments.xml，返回 {comment_id: OfficeComment(author, text)}。

    content 按 w:p 分段、段内 w:t 拼接，w:tab→\\t、w:br/w:cr→\\n。
    锚点由 collect_comment_anchors 单独提供，parse 阶段 anchor=None。
    tag 为输出标记词，由调用方从配置注入。
    """
    from docx.oxml.ns import qn
    from lxml import etree
    from src.com.damon.ming.utils.defused_xml import parse_xml

    comments: dict[int, OfficeComment] = {}
    try:
        root = parse_xml(blob)
    except Exception:
        return comments

    for cmt in root.iter():
        if etree.QName(cmt).localname != "comment":
            continue
        try:
            cid = int(cmt.get(qn("w:id")) or 0)
        except (TypeError, ValueError):
            continue
        author = cmt.get(qn("w:author")) or ""

        paragraphs: list[str] = []
        for p in cmt.iter(qn("w:p")):
            parts: list[str] = []
            for node in p.iter():
                tag = node.tag if isinstance(node.tag, str) else ""
                if tag == qn("w:t") and node.text:
                    parts.append(node.text)
                elif tag in (qn("w:tab"),):
                    parts.append("\t")
                elif tag in (qn("w:br"), qn("w:cr")):
                    parts.append("\n")
            text = "".join(parts).strip()
            if text:
                paragraphs.append(text)
        content = "\n".join(paragraphs).strip()
        if content:
            comments[cid] = OfficeComment(
                author=author or "未知作者",
                text=content,
                tag=tag,
                sort_key=cid,
            )
    return comments


def collect_comment_anchors(body_element) -> tuple[dict[int, str], dict[int, int]]:
    """遍历 body 收集批注锚点（独立一次遍历，顶层段落计数口径与页码映射一致）。

    Returns:
        anchors: {comment_id: 被批注的文字片段（w:commentRangeStart~End 间文本）}
        anchor_para: {comment_id: 锚点所在顶层段落索引（body 直接子 w:p，-1 表示未知）}

    commentRangeStart/End 是 w:p 的子级标记，文档序遍历即可配对；
    区间内 w:t/w:tab/w:br/w:cr 累积为锚点文本。
    anchor_para 取 rangeStart 出现时"当前最近的顶层段落"——
    与表格页码映射同一近似口径（表格内锚点归入表格前段落）。
    """
    from docx.oxml.ns import qn

    open_ranges: dict[int, list[str]] = {}
    anchors: dict[int, str] = {}
    anchor_para: dict[int, int] = {}
    top_level_index = -1

    for element in body_element.iter():
        tag = element.tag if isinstance(element.tag, str) else ""

        if tag == qn("w:p") and element.getparent() is body_element:
            top_level_index += 1
        elif tag == qn("w:commentRangeStart"):
            try:
                cid = int(element.get(qn("w:id")) or 0)
            except (TypeError, ValueError):
                continue
            open_ranges.setdefault(cid, [])
            anchor_para.setdefault(cid, top_level_index)
        elif tag == qn("w:commentRangeEnd"):
            try:
                cid = int(element.get(qn("w:id")) or 0)
            except (TypeError, ValueError):
                continue
            parts = open_ranges.pop(cid, None)
            if parts is not None:
                span = "".join(parts)
                anchors[cid] = (anchors.get(cid, "") + span).strip()
        elif tag == qn("w:t") and element.text:
            for parts in open_ranges.values():
                parts.append(element.text)
        elif tag == qn("w:tab"):
            for parts in open_ranges.values():
                parts.append("\t")
        elif tag in (qn("w:br"), qn("w:cr")):
            for parts in open_ranges.values():
                parts.append("\n")

    return anchors, anchor_para


def format_anchor_label(anchor_text: str) -> str:
    """锚点原文 → 展示 label：压缩空白、截断、加引号。"""
    anchor = " ".join(anchor_text.split())
    if len(anchor) > _ANCHOR_LABEL_MAX:
        anchor = anchor[:_ANCHOR_LABEL_MAX] + "…"
    return f"“{anchor}”"


def build_page_comments(
    doc,
    body_element,
    page_by_paragraph: dict[int, int],
    comment_context_prefix: str,
) -> tuple[dict[int, list[OfficeComment]], int]:
    """提取全部批注并按页分组，返回 (page_no → [OfficeComment], 批注总数)。

    返回的是 OfficeComment 对象而非格式化字符串：调用方需要同时拿到
    正文行（进 text）和锚点（进 metadata），两者分开落位。
    page_by_paragraph 由调用方的页码映射阶段提供（顶层段落索引 → 页号）。
    comment_context_prefix 为输出标记词，由调用方从配置注入。
    """
    anchors, anchor_para = collect_comment_anchors(body_element)
    blob = load_comments_part(doc)
    contents = parse_comments_xml(blob, comment_context_prefix) if blob else {}

    page_comments: dict[int, list[OfficeComment]] = {}
    total = 0
    for cid, comment in contents.items():
        anchor_text = anchors.get(cid, "")
        anchor = (
            CommentAnchor(label=format_anchor_label(anchor_text), kind="text")
            if anchor_text
            else None
        )
        page_no = page_by_paragraph.get(anchor_para.get(cid, -1), 1)
        page_comments.setdefault(page_no, []).append(
            OfficeComment(
                author=comment.author,
                text=comment.text,
                tag=comment_context_prefix,
                anchor=anchor,
                sort_key=comment.sort_key,
            )
        )
        total += 1
    return page_comments, total
