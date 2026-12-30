# app-server/src/com/damon/ming/ai/rag/source/office/common/office_comment/xlsx_comments.py
"""XLSX 批注提取：comments / threadedComments part 解析，锚定到单元格。

两套批注体系：
  - 批注/Note（老式黄色便签）：xl/comments*.xml，sheet rels 中
    Type 以 "/comments" 结尾；authorId 是内联 <authors> 的 0 基索引。
  - 评论/Comment（Excel 365 线程批注）：xl/threadedComments/*.xml +
    xl/persons/person.xml；threadedComment 元素以 id/parentId 连成回复链，
    personId 查 person.xml 的 displayName。同一线程的回复合并为根评论的
    replies（CommentReply 元组），输出为多轮对话缩进块而非独立行——
    保留问题—答复上下文，对 embedding 更友好。

Excel UI 层两种批注互斥（一个工作簿只会用其中一种），但现代 Excel 保存
线程评论时会额外写一份扁平副本到 comments.xml 供旧版读取。因此对用户
只暴露一个开关 include_comments：有 threaded part 取 threaded（不再读
镜像防双份），否则取 legacy——老文件的 Note 和新文件的线程评论都由
同一个开关覆盖，输出统一用 comment_context_prefix 作标记词。

openpyxl read_only 模式不加载批注，且本数据源要求流式读取不能换模式，
因此直接读 zip 内 part；sheet 与 part 的关联经
xl/worksheets/_rels/sheetN.xml.rels 建立。
"""

import posixpath
import re
import zipfile

from src.com.damon.ming.ai.rag.source.office.common.office_comment.anchor import (
    CommentAnchor,
    CommentReply,
    OfficeComment,
    format_reply_suffix,
)


def _local_name(el) -> str:
    """lxml 元素的 localname（不含命名空间）。"""
    from lxml import etree

    return etree.QName(el).localname


def _resolve_part(base_dir: str, target: str) -> str:
    """rels Target 归一化：绝对路径（"/xl/.."，openpyxl 写法）
    或相对 base_dir 的路径（"../comments1.xml"，Excel 写法）。"""
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(posixpath.join(base_dir, target))


def _element_text(el) -> str:
    """收集元素内文本：<t> 子元素 + <text> 的直接文本，排除 rPh（音标）子树。

    Excel 写 <text><r><t>，openpyxl 写 <text><t>，部分生成器写 <text>裸文本，
    三种都兼容。
    """
    parts: list[str] = []
    for node in el.iter():
        local = _local_name(node)
        if local == "text" and node.text:
            parts.append(node.text)
            continue
        if local != "t" or not node.text:
            continue
        if any(_local_name(a) == "rPh" for a in node.iterancestors()):
            continue
        parts.append(node.text)
    return "".join(parts).strip()


def _load_persons(zf, names, parse_xml) -> dict[str, str]:
    """xl/persons/person.xml → {personId: displayName}。"""
    path = "xl/persons/person.xml"
    if path not in names:
        return {}
    try:
        root = parse_xml(zf.read(path))
    except Exception:
        return {}
    persons: dict[str, str] = {}
    for el in root.iter():
        if _local_name(el) != "person":
            continue
        pid = el.get("id")
        name = el.get("displayName")
        if pid and name:
            persons[pid] = name
    return persons


def _collect_threaded_elements(zf, names, parse_xml) -> dict[str, dict]:
    """解析包内所有 xl/threadedComments/*.xml，返回 {part_path: [元素dict]}。

    元素 dict：{id, parentId, ref, personId, dT, text}。
    """
    parts: dict[str, list[dict]] = {}
    for part_path in sorted(names):
        if not (
            part_path.startswith("xl/threadedComments/")
            and part_path.endswith(".xml")
            and "/_rels/" not in part_path
        ):
            continue
        try:
            root = parse_xml(zf.read(part_path))
        except Exception:
            continue
        elements: list[dict] = []
        for el in root.iter():
            if _local_name(el) != "threadedComment":
                continue
            elements.append(
                {
                    "id": el.get("id") or "",
                    "parentId": el.get("parentId") or "",
                    "ref": el.get("ref") or "",
                    "personId": el.get("personId") or "",
                    "dT": el.get("dT") or "",
                    "text": _element_text(el),
                }
            )
        if elements:
            parts[part_path] = elements
    return parts


def _threaded_comments_for_sheet(
    sheet_name: str,
    sheet_part_paths: list[str],
    all_parts: dict[str, list[dict]],
    persons: dict[str, str],
    comment_context_prefix: str,
    reply_prefix: str,
) -> dict[int, list[OfficeComment]]:
    """把一个 sheet 的 threaded 评论按单元格行号归集。

    sheet rels 指向的 part 提供根评论（带 ref）；回复经全局
    parentId 索引挂到根下，锚点继承根的单元格，作者标注（回复）。
    """
    # 全局 id → 元素、parentId → 子元素
    by_id: dict[str, dict] = {}
    children: dict[str, list[dict]] = {}
    for elements in all_parts.values():
        for el in elements:
            if el["id"]:
                by_id[el["id"]] = el
            if el["parentId"]:
                children.setdefault(el["parentId"], []).append(el)

    def resolve_ref(el: dict) -> str:
        """元素自身 ref 优先；否则沿 parentId 链找最近祖先的 ref。"""
        cur = el
        seen: set[str] = set()
        while cur and cur["id"] not in seen:
            seen.add(cur["id"])
            if cur["ref"]:
                return cur["ref"]
            cur = by_id.get(cur["parentId"] or "")
        return ""

    def descendants(root_id: str) -> list[dict]:
        """BFS 收集根的全部后代回复，按 dT/id 稳定排序。"""
        result: list[dict] = []
        queue = list(children.get(root_id, []))
        while queue:
            el = queue.pop(0)
            result.append(el)
            queue.extend(children.get(el["id"], []))
        result.sort(key=lambda e: (e["dT"], e["id"]))
        return result

    comments_by_row: dict[int, list[OfficeComment]] = {}
    sort_counter = 0
    emitted_reply_ids: set[str] = set()

    def author_name(el: dict) -> str:
        return persons.get(el["personId"]) or (
            f"#{el['personId']}" if el["personId"] else "未知作者"
        )

    def emit_root(el: dict) -> None:
        """根评论 + 其全部后代回复合并为一条 OfficeComment。

        回复经 CommentReply 挂到根下：reply_to 取直接父级作者名（嵌套回复
        时是上一层回复者，而非根作者），由 format_comment_line 渲染为
        "↳ 作者（回复父级）: 内容" 的缩进块。同一线程只占一个锚点、
        一个 sort_key——它们本来就指向同一个单元格。
        """
        nonlocal sort_counter
        text = el["text"].strip()
        ref = resolve_ref(el)
        row_match = re.search(r"(\d+)$", ref) if ref else None
        if not row_match:
            return
        row_num = int(row_match.group(1))

        replies: list[CommentReply] = []
        for reply in descendants(el["id"]):
            if reply["id"]:
                emitted_reply_ids.add(reply["id"])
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
            # 根无文本（罕见）：回复降级为独立批注行，避免 "[tag] author: " 空头
            for reply in replies:
                standalone = OfficeComment(
                    author=f"{reply.author}{format_reply_suffix(reply_prefix, reply.reply_to)}",
                    text=reply.text,
                    anchor=CommentAnchor(label=f"{sheet_name}!{ref}", kind="cell"),
                    sort_key=sort_counter,
                    tag=comment_context_prefix,
                )
                sort_counter += 1
                comments_by_row.setdefault(row_num, []).append(standalone)
            return

        comment = OfficeComment(
            author=author_name(el),
            text=text,
            replies=tuple(replies),
            anchor=CommentAnchor(label=f"{sheet_name}!{ref}", kind="cell"),
            sort_key=sort_counter,
            tag=comment_context_prefix,
            reply_prefix=reply_prefix,
        )
        sort_counter += 1
        comments_by_row.setdefault(row_num, []).append(comment)

    for part_path in sheet_part_paths:
        for el in all_parts.get(part_path, []):
            if el["id"] in emitted_reply_ids:
                continue
            if el["parentId"]:
                # 回复元素：已并入根评论的 replies，不再单独输出
                continue
            emitted_reply_ids.add(el["id"])
            emit_root(el)

    return comments_by_row


def _legacy_comments_for_sheet(
    sheet_name: str,
    comments_root,
    comment_context_prefix: str,
) -> dict[int, list[OfficeComment]]:
    """解析传统 comments part，返回 {row_num: [OfficeComment, ...]}。"""
    comments_by_row: dict[int, list[OfficeComment]] = {}
    # 内联 authors：authorId 是该列表的 0 基索引
    authors: list[str] = []
    for el in comments_root.iter():
        if _local_name(el) == "author":
            authors.append("".join(el.itertext()).strip())

    for el in comments_root.iter():
        if _local_name(el) != "comment":
            continue
        ref = el.get("ref") or ""
        row_match = re.search(r"(\d+)$", ref)
        if not row_match:
            continue
        row_num = int(row_match.group(1))

        text = _element_text(el)
        if not text:
            continue

        try:
            author_id = int(el.get("authorId") or 0)
        except (TypeError, ValueError):
            author_id = 0
        author = (
            authors[author_id] if 0 <= author_id < len(authors) else f"#{author_id}"
        )
        comment = OfficeComment(
            author=author,
            text=text,
            tag=comment_context_prefix,
            anchor=CommentAnchor(label=f"{sheet_name}!{ref}", kind="cell"),
        )
        comments_by_row.setdefault(row_num, []).append(comment)
    return comments_by_row


def load_sheet_comments(
    file_path: str,
    logger,
    comment_context_prefix: str,
    reply_prefix: str,
    include_comments: bool = True,
) -> dict[str, dict[int, list[OfficeComment]]]:
    """解析批注，返回 {sheet_name: {row_num: [OfficeComment, ...]}}。

    锚点 label 为 "{sheet}!{cell_ref}"（如 "Sheet1!B2"），row_num 为
    单元格行号（与数据源的 physical_row_num 对齐，表头为第 1 行）。

    一个开关覆盖两种批注功能，输出标记词统一为 comment_context_prefix：
      - include_comments=False → 不提取任何批注
      - include_comments=True  → 每 sheet 独立判定：
          有 threaded part → 取线程评论（含回复链），不再读 comments.xml 镜像
          否则有 comments part → 取传统 Note（老文件唯一的批注形式）

    Excel UI 层两种批注互斥，所以有 threaded part 时 comments.xml 必然
    只是镜像，跳过它不会丢失真实 Note。
    """
    if not include_comments:
        return {}
    result: dict[str, dict[int, list[OfficeComment]]] = {}
    try:
        with zipfile.ZipFile(file_path) as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names:
                return result

            from src.com.damon.ming.utils.defused_xml import parse_xml

            REL_NS = (
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
            )
            workbook_root = parse_xml(zf.read("xl/workbook.xml"))
            sheet_rids: dict[str, str] = {}
            for el in workbook_root.iter():
                if _local_name(el) != "sheet":
                    continue
                name = el.get("name")
                rid = el.get(f"{{{REL_NS}}}id")
                if name and rid:
                    sheet_rids[name] = rid
            if not sheet_rids:
                return result

            # rId → worksheet part path
            rels_path = "xl/_rels/workbook.xml.rels"
            if rels_path not in names:
                return result
            rid_to_part: dict[str, str] = {}
            rels_root = parse_xml(zf.read(rels_path))
            for rel in rels_root.iter():
                if _local_name(rel) != "Relationship":
                    continue
                rel_type = rel.get("Type") or ""
                target = rel.get("Target") or ""
                rid = rel.get("Id") or ""
                if rid and target and rel_type.endswith("/worksheet"):
                    rid_to_part[rid] = _resolve_part("xl", target)

            # threaded 支持需要的全局数据（惰性：无 threaded part 不解析）
            persons: dict[str, str] | None = None
            all_threaded: dict[str, list[dict]] | None = None

            for sheet_name, rid in sheet_rids.items():
                sheet_part = rid_to_part.get(rid)
                if not sheet_part or sheet_part not in names:
                    continue
                # sheet rels：分拣 comments / threadedComments 两类目标
                sheet_rels = posixpath.join(
                    posixpath.dirname(sheet_part),
                    "_rels",
                    posixpath.basename(sheet_part) + ".rels",
                )
                if sheet_rels not in names:
                    continue
                comments_part = None
                threaded_part_paths: list[str] = []
                sheet_rels_root = parse_xml(zf.read(sheet_rels))
                for rel in sheet_rels_root.iter():
                    if _local_name(rel) != "Relationship":
                        continue
                    rel_type = rel.get("Type") or ""
                    target = rel.get("Target") or ""
                    if not target:
                        continue
                    # 注意顺序：先判 threadedComments，避免误吞
                    if rel_type.endswith("/threadedComments"):
                        threaded_part_paths.append(
                            _resolve_part(posixpath.dirname(sheet_part), target)
                        )
                    elif rel_type.endswith("/comments"):
                        comments_part = _resolve_part(
                            posixpath.dirname(sheet_part), target
                        )

                # 分支：threaded 优先；否则回退 legacy（老文件的 Note）
                if threaded_part_paths:
                    if persons is None:
                        persons = _load_persons(zf, names, parse_xml)
                    if all_threaded is None:
                        all_threaded = _collect_threaded_elements(zf, names, parse_xml)
                    comments_by_row = _threaded_comments_for_sheet(
                        sheet_name,
                        threaded_part_paths,
                        all_threaded,
                        persons,
                        comment_context_prefix,
                        reply_prefix=reply_prefix,
                    )
                elif comments_part and comments_part in names:
                    comments_root = parse_xml(zf.read(comments_part))
                    comments_by_row = _legacy_comments_for_sheet(
                        sheet_name, comments_root, comment_context_prefix
                    )
                else:
                    continue

                for row_num, comments in comments_by_row.items():
                    result.setdefault(sheet_name, {}).setdefault(row_num, []).extend(
                        comments
                    )
    except Exception as e:
        logger.exception(f"[XlsxDataSource] 批注解析失败 | file={file_path} | {e!s}")
        return {}
    return result
