# app-server/src/com/damon/ming/ai/rag/source/office/common/office_comment/pptx_comments.py
"""PPTX 批注提取：comments part 解析 + 形状包围盒锚定。

python-pptx 不对 comments 建模：批注存在 slide 关系指向的
ppt/comments/commentN.xml，作者在 commentAuthors.xml。
锚定模型是 <p:pos> 坐标点 → 顶层形状包围盒命中（近似定位）。
"""

from src.com.damon.ming.ai.rag.source.office.common.office_comment.anchor import (
    CommentAnchor,
    OfficeComment,
)


def load_comment_authors(prs, logger) -> dict[str, str]:
    """解析 commentAuthors.xml，返回 {authorId: name}；无作者表返回 {}。

    python-pptx 不对 commentAuthors 建模，返回的是基础 Part，
    .blob 即原始 XML 字节，用 defusedxml 解析（返回 lxml 元素）。
    """
    try:
        from lxml import etree
        from pptx.opc.constants import RELATIONSHIP_TYPE as RT
        from src.com.damon.ming.utils.defused_xml import parse_xml

        blob = None
        for rel in prs.part.rels.values():
            if rel.reltype == RT.COMMENT_AUTHORS and not rel.is_external:
                blob = rel.target_part.blob
                break
        if blob is None:
            # 兜底：作者表可能不在 presentation 直接关系上，全包按 partname 扫
            for part in prs.part.package.iter_parts():
                if str(part.partname).endswith("/commentAuthors.xml"):
                    blob = part.blob
                    break
        if not blob:
            return {}

        authors: dict[str, str] = {}
        root = parse_xml(blob)
        for el in root.iter():
            if etree.QName(el).localname != "cmAuthor":
                continue
            author_id = el.get("id")
            name = el.get("name")
            if author_id is not None and name:
                authors[author_id] = name
        return authors
    except Exception as e:
        logger.exception(f"[PptxDataSource] 批注作者表解析失败: {e!s}")
        return {}


def _extract_comments_from_slide(
    slide, authors: dict[str, str], logger
) -> list[dict]:
    """从幻灯片提取批注原始条目 [{idx, x, y, author, text}]（x/y 为 EMU 或 None）。

    批注存在 slide 关系指向的 comments part（ppt/comments/commentN.xml），
    python-pptx 未建模该 content type，related_part 返回基础 Part，.blob 为原始 XML。
    """
    comments: list[dict] = []
    try:
        from lxml import etree
        from src.com.damon.ming.utils.defused_xml import parse_xml

        for rel in slide.part.rels.values():
            if rel.is_external or not rel.reltype.endswith("/comments"):
                continue
            try:
                root = parse_xml(rel.target_part.blob)
            except Exception as e:
                logger.debug(f"[PptxDataSource] 批注 XML 解析失败: {e!s}")
                continue

            for el in root.iter():
                if etree.QName(el).localname != "cm":
                    continue
                x = y = None
                pos = next(
                    (
                        child
                        for child in el.iter()
                        if etree.QName(child).localname == "pos"
                    ),
                    None,
                )
                if pos is not None:
                    try:
                        x = int(pos.get("x"))
                        y = int(pos.get("y"))
                    except (TypeError, ValueError):
                        x = y = None

                # p:text 内是 a:p/a:r/a:t 富文本，a:br 表示换行
                text_parts: list[str] = []
                text_el = next(
                    (
                        child
                        for child in el.iter()
                        if etree.QName(child).localname == "text"
                    ),
                    None,
                )
                if text_el is not None:
                    for node in text_el.iter():
                        local = etree.QName(node).localname
                        if local == "t" and node.text:
                            text_parts.append(node.text)
                        elif local == "br":
                            text_parts.append("\n")
                text = "".join(text_parts).strip()

                author_id = el.get("authorId") or ""
                try:
                    idx = int(el.get("idx") or 0)
                except (TypeError, ValueError):
                    idx = 0
                comments.append(
                    {
                        "idx": idx,
                        "x": x,
                        "y": y,
                        "author": authors.get(author_id) or f"#{author_id}",
                        "text": text,
                    }
                )
    except Exception as e:
        logger.exception(f"[PptxDataSource] 批注提取失败: {e!s}")
    return comments


def _shape_bounds(slide) -> list[tuple[str, int, int, int, int]]:
    """收集幻灯片顶层形状的包围盒 (name, left, top, right, bottom)，单位 EMU。

    GROUP 形状只取整体 bounds（子形状坐标是组坐标系，不换算）。
    无 xfrm 或尺寸非法的形状跳过。
    """
    bounds: list[tuple[str, int, int, int, int]] = []
    for shape in slide.shapes:
        try:
            left, top = shape.left, shape.top
            width, height = shape.width, shape.height
        except Exception:
            continue
        if left is None or top is None or width is None or height is None:
            continue
        name = shape.name or "形状"
        bounds.append(
            (name, int(left), int(top), int(left) + int(width), int(top) + int(height))
        )
    return bounds


def collect_slide_comments(
    slide,
    authors: dict[str, str],
    logger,
    comment_context_prefix: str,
) -> list[OfficeComment]:
    """提取一页幻灯片的全部批注，按坐标锚定形状。

    pos 命中形状包围盒 → anchor=形状名；未命中/无坐标 → 无锚点。
    多个形状命中时取后出现者（幻灯片中后绘制的形状在上层）。
    comment_context_prefix 为输出标记词，由调用方从配置注入。
    """
    raw_comments = _extract_comments_from_slide(slide, authors, logger)
    if not raw_comments:
        return []
    bounds = _shape_bounds(slide)

    comments: list[OfficeComment] = []
    for raw in sorted(raw_comments, key=lambda c: c["idx"]):
        text = raw["text"]
        if not text:
            continue
        shape_name = None
        x, y = raw["x"], raw["y"]
        if x is not None and y is not None:
            for name, left, top, right, bottom in reversed(bounds):
                if left <= x < right and top <= y < bottom:
                    shape_name = name
                    break
        anchor = (
            CommentAnchor(label=shape_name, kind="shape")
            if shape_name
            else None
        )
        comments.append(
            OfficeComment(
                author=raw["author"],
                text=text,
                tag=comment_context_prefix,
                anchor=anchor,
                sort_key=raw["idx"],
            )
        )
    return comments
