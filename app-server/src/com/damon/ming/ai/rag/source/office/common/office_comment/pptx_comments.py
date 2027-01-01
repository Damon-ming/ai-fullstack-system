# app-server/src/com/damon/ming/ai/rag/source/office/common/office_comment/pptx_comments.py
"""PPTX 批注提取：comments / threadedComments part 解析 + 形状包围盒锚定。

python-pptx 不对 comments 建模：批注存在 slide 关系指向的
ppt/comments/commentN.xml，作者在 commentAuthors.xml。
锚定模型是 <p:pos> 坐标点 → 顶层形状包围盒命中（近似定位）。

现代 PowerPoint 的线程评论（含回复）走另一套 part：
slide rels 的 /threadedComment 关系 → ppt/threadedComments/threadedCommentN.xml，
作者 personId 查 ppt/persons/person.xml 的 displayName，parentId 连成回复链。
与 xlsx 同理：有 threaded part 的幻灯片只取线程评论（comments part 此时
只是兼容镜像），否则取 legacy 扁平批注。threadedComment 没有 pos 坐标，
锚点为 None（整页批注块追加在页尾）。
"""

from src.com.damon.ming.ai.rag.source.office.common.office_comment.anchor import (
    CommentAnchor,
    CommentAnchorKind,
    CommentReply,
    OfficeComment,
    format_reply_suffix,
)
from src.com.damon.ming.log import pin

logger = pin("PptxComments")


def load_comment_authors(prs) -> dict[str, str]:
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


def _extract_comments_from_slide(slide, authors: dict[str, str]) -> list[dict]:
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
    skipped = 0
    for shape in slide.shapes:
        try:
            left, top = shape.left, shape.top
            width, height = shape.width, shape.height
        except AttributeError:
            # 形状缺 xfrm 定位信息（占位符/部分组合形状），跳过
            skipped += 1
            continue
        if left is None or top is None or width is None or height is None:
            continue
        name = shape.name or "Shape"
        bounds.append(
            (name, int(left), int(top), int(left) + int(width), int(top) + int(height))
        )
    if skipped:
        logger.debug(f"[PptxComments] 跳过无定位信息的形状 | count={skipped}")
    return bounds


def load_persons(prs) -> dict[str, str]:
    """解析 ppt/persons/person.xml，返回 {personId: displayName}；无此 part 返回 {}。

    线程评论的作者表，python-pptx 未建模，按 partname 全包扫描取 blob。
    """
    try:
        from lxml import etree
        from src.com.damon.ming.utils.defused_xml import parse_xml

        blob = None
        for part in prs.part.package.iter_parts():
            if str(part.partname).endswith("/persons/person.xml"):
                blob = part.blob
                break
        if not blob:
            return {}

        persons: dict[str, str] = {}
        root = parse_xml(blob)
        for el in root.iter():
            if etree.QName(el).localname != "person":
                continue
            person_id = el.get("id")
            name = el.get("displayName")
            if person_id and name:
                persons[person_id] = name
        return persons
    except Exception as e:
        logger.debug(f"[PptxDataSource] 批注人员表解析失败: {e!s}")
        return {}


def _extract_threaded_comments(slide) -> list[dict]:
    """从幻灯片提取线程评论元素 [{id, parentId, personId, dT, text}]。

    slide rels 中 reltype 以 "/threadedComment" 结尾的关系指向
    ppt/threadedComments/threadedCommentN.xml；text 提取规则与
    legacy comments 一致（text 子树下 t 拼接、br 换行）。
    """
    elements: list[dict] = []
    try:
        from lxml import etree
        from src.com.damon.ming.utils.defused_xml import parse_xml

        for rel in slide.part.rels.values():
            if rel.is_external or not rel.reltype.endswith("/threadedComment"):
                continue
            try:
                root = parse_xml(rel.target_part.blob)
            except Exception as e:
                logger.debug(f"[PptxDataSource] 线程批注 XML 解析失败: {e!s}")
                continue

            for el in root.iter():
                if etree.QName(el).localname != "threadedComment":
                    continue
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
                elements.append(
                    {
                        "id": el.get("id") or "",
                        "parentId": el.get("parentId") or "",
                        "personId": el.get("personId") or "",
                        "dT": el.get("dT") or "",
                        "text": "".join(text_parts).strip(),
                    }
                )
    except Exception as e:
        logger.exception(f"[PptxDataSource] 线程批注提取失败: {e!s}")
    return elements


def _build_threaded_comments(
    elements: list[dict],
    persons: dict[str, str],
    comment_context_prefix: str,
    reply_prefix: str,
) -> list[OfficeComment]:
    """把一页幻灯片的线程评论元素合并为 OfficeComment 列表。

    结构与 xlsx threaded 路径一致：无 parentId 的元素为根评论，回复经
    全局 parentId 索引挂到根下，reply_to 取直接父级作者名，BFS 按
    dT/id 稳定排序；整条线程共享一个 sort_key 与（空）锚点。
    """
    by_id: dict[str, dict] = {}
    children: dict[str, list[dict]] = {}
    for el in elements:
        if el["id"]:
            by_id[el["id"]] = el
        if el["parentId"]:
            children.setdefault(el["parentId"], []).append(el)

    def descendants(root_id: str) -> list[dict]:
        result: list[dict] = []
        queue = list(children.get(root_id, []))
        while queue:
            el = queue.pop(0)
            result.append(el)
            queue.extend(children.get(el["id"], []))
        result.sort(key=lambda e: (e["dT"], e["id"]))
        return result

    def author_name(el: dict) -> str:
        return persons.get(el["personId"]) or (
            f"#{el['personId']}" if el["personId"] else "Unknown"
        )

    comments: list[OfficeComment] = []
    sort_counter = 0
    emitted: set[str] = set()
    ordered = sorted(elements, key=lambda e: (e["dT"], e["id"]))

    for el in ordered:
        if el["id"] in emitted or el["parentId"]:
            continue
        emitted.add(el["id"])
        text = el["text"].strip()
        replies: list[CommentReply] = []
        for reply in descendants(el["id"]):
            if reply["id"]:
                emitted.add(reply["id"])
            reply_text = reply["text"].strip()
            if not reply_text:
                continue
            parent = by_id.get(reply["parentId"] or "")
            replies.append(
                CommentReply(
                    author=author_name(reply),
                    reply_to=author_name(parent) if parent else "",
                    text=reply_text,
                )
            )
        if not text:
            # 根无文本（罕见）：回复降级为独立批注行
            for reply in replies:
                comments.append(
                    OfficeComment(
                        author=f"{reply.author}{format_reply_suffix(reply_prefix, reply.reply_to)}",
                        text=reply.text,
                        tag=comment_context_prefix,
                        sort_key=sort_counter,
                    )
                )
                sort_counter += 1
            continue
        comments.append(
            OfficeComment(
                author=author_name(el),
                text=text,
                replies=tuple(replies),
                tag=comment_context_prefix,
                sort_key=sort_counter,
                reply_prefix=reply_prefix,
            )
        )
        sort_counter += 1
    return comments


def collect_slide_comments(
    slide,
    authors: dict[str, str],
    comment_context_prefix: str,
    reply_prefix: str,
    persons: dict[str, str] | None = None,
) -> list[OfficeComment]:
    """提取一页幻灯片的全部批注，按坐标锚定形状。

    pos 命中形状包围盒 → anchor=形状名；未命中/无坐标 → 无锚点。
    多个形状命中时取后出现者（幻灯片中后绘制的形状在上层）。
    comment_context_prefix 为输出标记词，reply_prefix 为回复标记词，
    均由调用方从配置注入；persons 为线程评论人员表（load_persons 结果）。

    分流规则与 xlsx 一致：slide rels 有 /threadedComment 关系 → 只取
    线程评论（comments part 此时只是兼容镜像）；否则取 legacy 扁平批注。
    """
    threaded = _extract_threaded_comments(slide)
    if threaded:
        return _build_threaded_comments(
            threaded, persons or {}, comment_context_prefix, reply_prefix
        )

    raw_comments = _extract_comments_from_slide(slide, authors)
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
            CommentAnchor(label=shape_name, kind=CommentAnchorKind.SHAPE)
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
