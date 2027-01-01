# app-server/src/com/damon/ming/ai/rag/source/office/common/office_comment/docx_comments.py
"""DOCX 批注提取：comments.xml 解析 + commentRange 文字区间锚定。

批注内容在 word/comments.xml（文档级 part，python-docx 未建模）；
正文中 w:commentRangeStart/End 标记被批注的文字区间——
比 PPTX 坐标锚定更精确，锚点就是被批注的原文片段。

线程评论（Word 2013+ 的回复功能）：comments.xml 里根评论和回复都是
普通 w:comment（回复没有自己的 commentRange），父子关系在
word/commentsExtended.xml（别名 commentsExtensible.xml）的
w15:comment@paraIdParent ↔ w:comment@paraId 上建立。旧版文件没有
该 part，所有批注按扁平 Note 处理。
"""

from src.com.damon.ming.ai.rag.source.office.common.office_comment.anchor import (
    CommentAnchor,
    CommentReply,
    OfficeComment,
    format_reply_suffix,
)
from src.com.damon.ming.log import pin

logger = pin("DocxComments")

# 锚点原文展示长度上限（字符）
_ANCHOR_LABEL_MAX = 20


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
        logger.debug("DOCX 批注 part 查找失败，按无批注处理")
    return None


def _attr_local(attrs: dict, localname: str) -> str:
    """按 localname 取属性值，兼容带命名空间的属性名（{ns}paraId / w14:paraId）。"""
    for name, value in attrs.items():
        if name.rsplit("}", 1)[-1].rsplit(":", 1)[-1] == localname:
            return value or ""
    return ""


def parse_comments_xml(
    blob: bytes, tag: str
) -> tuple[dict[int, OfficeComment], dict[int, str]]:
    """解析 comments.xml，返回 ({comment_id: OfficeComment}, {comment_id: paraId})。

    content 按 w:p 分段、段内 w:t 拼接，w:tab→\\t、w:br/w:cr→\\n。
    锚点由 collect_comment_anchors 单独提供，parse 阶段 anchor=None。
    tag 为输出标记词，由调用方从配置注入。
    paraId 是线程评论的父子链节点 id（commentsExtended.xml 引用它），
    旧版文件可能没有该属性 → 值为空串，不影响扁平输出。
    """
    from docx.oxml.ns import qn
    from lxml import etree
    from src.com.damon.ming.utils.defused_xml import parse_xml

    comments: dict[int, OfficeComment] = {}
    para_ids: dict[int, str] = {}
    try:
        root = parse_xml(blob)
    except Exception:
        logger.warning("DOCX comments.xml 解析失败，批注将被跳过")
        return comments, para_ids

    for cmt in root.iter():
        if etree.QName(cmt).localname != "comment":
            continue
        try:
            cid = int(cmt.get(qn("w:id")) or 0)
        except (TypeError, ValueError):
            continue
        author = cmt.get(qn("w:author")) or ""
        para_ids[cid] = _attr_local(cmt.attrib, "paraId")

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
    return comments, para_ids


def load_threading_parents(doc) -> dict[str, str]:
    """解析线程批注父子关系，返回 {paraId: paraIdParent}；无此 part 返回 {}。

    Word 2013+ 的回复链存放在 word/commentsExtended.xml（部分版本写作
    commentsExtensible.xml），w15:comment 元素以 paraId / paraIdParent
    属性互相引用；w:comment 本体的 paraId 属性与之一一对应。
    旧版文件没有该 part → 空 dict，所有批注按扁平 Note 处理。
    """
    try:
        blob = None
        for part in doc.part.package.iter_parts():
            name = str(part.partname)
            if "commentsExt" in name and name.endswith(".xml"):
                blob = part.blob
                break
        if not blob:
            return {}

        from lxml import etree
        from src.com.damon.ming.utils.defused_xml import parse_xml

        root = parse_xml(blob)
        parents: dict[str, str] = {}
        for el in root.iter():
            if etree.QName(el).localname != "comment":
                continue
            pid = _attr_local(el.attrib, "paraId")
            if pid:
                parents[pid] = _attr_local(el.attrib, "paraIdParent")
        return parents
    except Exception:
        logger.debug("DOCX 线程批注父子关系解析失败，按扁平批注处理")
        return {}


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
    comment_context_prefix: str,
    reply_prefix: str,
) -> tuple[dict[int, list[OfficeComment]], int]:
    """提取全部批注并按锚点段落分组，返回 ({段落索引: [OfficeComment]}, 批注总数)。

    返回的是 OfficeComment 对象而非格式化字符串：调用方需要同时拿到
    正文行（进 text）和锚点（进 metadata），两者分开落位。
    键是 body 顶层段落索引（与 doc.paragraphs 同口径），调用方把批注块
    插到该段落正后方；键 -1 表示锚点段落未知，由调用方回退处理
    （docx 数据源放到第 1 页末尾）。
    comment_context_prefix 为输出标记词，reply_prefix 为回复标记词，
    均由调用方从配置注入。

    线程评论合并：commentsExtended*.xml 存在时，w:comment@paraId 经
    paraIdParent 链归并到根评论的 replies（回复没有自己的
    commentRange，锚点与页码继承根评论）；父链断裂的回复降级为
    独立批注行。无 threading part 的旧版文件全部按扁平 Note 输出。
    """
    anchors, anchor_para = collect_comment_anchors(body_element)
    blob = load_comments_part(doc)
    contents: dict[int, OfficeComment] = {}
    para_ids: dict[int, str] = {}
    if blob:
        contents, para_ids = parse_comments_xml(blob, comment_context_prefix)
    thread_parents = load_threading_parents(doc)

    # paraId → cid 反查；cid → 根 cid（沿父链上溯，断链返回 None）
    paraid_to_cid = {pid: cid for cid, pid in para_ids.items() if pid}

    def root_cid_of(cid: int) -> int | None:
        seen: set[int] = set()
        cur = cid
        while cur not in seen:
            seen.add(cur)
            pid = para_ids.get(cur, "")
            parent_pid = thread_parents.get(pid, "") if pid else ""
            if not parent_pid:
                return cur
            nxt = paraid_to_cid.get(parent_pid)
            if nxt is None:
                return None
            cur = nxt
        return None

    # 第一遍：划分根评论与回复，回复按"根 cid"归组
    reply_groups: dict[int, list[tuple[int, CommentReply]]] = {}
    reply_cids: set[int] = set()
    orphan_replies: list[tuple[int, OfficeComment]] = []
    for cid, comment in contents.items():
        pid = para_ids.get(cid, "")
        if not pid or not thread_parents.get(pid):
            continue  # 非回复：根评论或旧版扁平批注
        root = root_cid_of(cid)
        if root is None or root == cid:
            # 父链断裂 / 自指：降级为独立批注行，保留（回复）标注
            reply_cids.add(cid)
            orphan_replies.append(
                (
                    cid,
                    OfficeComment(
                        author=f"{comment.author}{format_reply_suffix(reply_prefix, '')}",
                        text=comment.text,
                        tag=comment_context_prefix,
                        sort_key=cid,
                    ),
                )
            )
            continue
        reply_cids.add(cid)
        # reply_to 取直接父级作者名（嵌套回复时是上一层回复者）
        pid_parent = thread_parents.get(pid, "")
        parent_cid = paraid_to_cid.get(pid_parent)
        parent_author = contents[parent_cid].author if parent_cid in contents else ""
        reply_groups.setdefault(root, []).append(
            (
                cid,
                CommentReply(
                    author=comment.author,
                    reply_to=parent_author,
                    text=comment.text,
                ),
            )
        )

    para_comments: dict[int, list[OfficeComment]] = {}
    total = 0

    def emit(comment: OfficeComment, cid: int) -> None:
        nonlocal total
        anchor_text = anchors.get(cid, "")
        anchor = (
            CommentAnchor(label=format_anchor_label(anchor_text), kind="text")
            if anchor_text
            else None
        )
        para_idx = anchor_para.get(cid, -1)
        para_comments.setdefault(para_idx, []).append(
            OfficeComment(
                author=comment.author,
                text=comment.text,
                tag=comment_context_prefix,
                anchor=anchor,
                sort_key=comment.sort_key,
                replies=comment.replies,
                reply_prefix=comment.reply_prefix,
            )
        )
        total += 1

    for cid, comment in contents.items():
        if cid in reply_cids:
            continue
        replies = tuple(reply for _, reply in sorted(reply_groups.get(cid, [])))
        merged = OfficeComment(
            author=comment.author,
            text=comment.text,
            tag=comment_context_prefix,
            sort_key=comment.sort_key,
            replies=replies,
            reply_prefix=reply_prefix,
        )
        emit(merged, cid)

    for cid, comment in sorted(orphan_replies):
        emit(comment, cid)

    return para_comments, total
