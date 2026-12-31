# app-server/src/com/damon/ming/ai/rag/source/office/docx/doc_extract.py
"""DOCX 纯提取：段落/标题、表格、浮动文本框。

只做"从 docx 对象 / OOXML 树中取出结构化内容"，不感知分页、锚点归属、
Document 渲染与 metadata——这些编排职责留在 doc_data_source.py。
返回值均为 list / dict / 元组等纯数据，由调用方决定如何落到 Document。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from src.com.damon.ming.ai.rag.source.common.markdown_table import (
    format_markdown_table,
)

if TYPE_CHECKING:
    from docx.document import Document as DocxDocumentType

# 匹配 Word 内置标题样式的正则：Heading 1 ~ Heading 9
_HEADING_PATTERN = re.compile(r"^Heading\s+(\d+)$", re.IGNORECASE)


def extract_paragraphs(doc: DocxDocumentType) -> list[tuple[str, int | None]]:
    """提取段落文本和标题层级。

    Returns:
        list of (text, heading_level)
        heading_level 为 None 表示普通段落，1-9 表示标题层级。
    """
    results: list[tuple[str, int | None]] = []
    for para in doc.paragraphs:
        text = para.text.strip()

        # 检测标题样式
        heading_level = None
        style_name = para.style.name if para.style else ""
        match = _HEADING_PATTERN.match(style_name)
        if match:
            heading_level = int(match.group(1))

        results.append((text, heading_level))

    return results


def extract_tables(doc: DocxDocumentType) -> list[tuple[str, int]]:
    """提取 Word 表格并返回（表格文本, 锚点段落索引）。

    返回列表中的每个元素是 (markdown_table_text, paragraph_index)，
    paragraph_index 是表格前最后一个顶层段落的索引（0-based），
    作为锚点：表格文本插到该段落之后、下一个块级元素之前，
    保持与原文档的顺序一致。文档以表格开头时锚点为 -1。
    """

    tables: list[tuple[str, int]] = []

    # 遍历 body 直接子元素，记录表格前最近的顶层段落
    body_elements = list(doc.element.body)

    current_para_idx = -1  # 当前段落索引（body 直接子 w:p，即顶层段落）
    table_count = 0  # 已遍历到的表格数，即当前表格在 doc.tables 中的索引

    for element in body_elements:
        if element.tag.endswith("}p"):  # w:p 元素
            # 更新当前段落索引
            current_para_idx += 1
        elif element.tag.endswith("}tbl"):  # w:tbl 元素
            table_count_before = table_count
            table_count += 1

            if table_count_before < len(doc.tables):
                table = doc.tables[table_count_before]
                if table and table.rows:
                    rows: list[list[str]] = [
                        [cell.text for cell in row.cells] for row in table.rows
                    ]
                    if rows:
                        table_text = format_markdown_table(rows[0], rows[1:])
                        tables.append((table_text, current_para_idx))

    return tables


def extract_textbox_content(txbx_element) -> list[tuple[str, str | int]]:
    """提取一个 w:txbxContent 内的有序内容块。

    遍历 txbxContent 的直接子元素（w:p / w:tbl），按文档顺序产出内容块：
      ("text", "段落文本")       ← w:p 的 w:t 拼接，标题样式不解析
      ("table", "markdown表格")   ← w:tbl 转 Markdown
      ("image", r_id)            ← w:p 内 a:blip 的 r:embed 关系ID
      ("comment", cid)           ← w:p 内 commentRangeStart 的 w:id

    文本框内图片只记录 r_id，路径与 OCR 文本由调用方从全局图片提取结果映射；
    文本框内批注只记录 cid，批注内容由调用方从全局批注结果映射。
    w:t 拼接正文，w:tab→\\t、w:br/w:cr→\\n（与批注解析同规则）。
    """
    from docx.oxml.ns import qn
    from src.com.damon.ming.ai.rag.source.common.markdown_table import (
        format_markdown_table,
    )

    blocks: list[tuple[str, str | int]] = []
    for child in txbx_element:
        tag = child.tag if isinstance(child.tag, str) else ""
        if tag == qn("w:p"):
            parts: list[str] = []
            for node in child.iter():
                node_tag = node.tag if isinstance(node.tag, str) else ""
                if node_tag == qn("w:t") and node.text:
                    parts.append(node.text)
                elif node_tag == qn("w:tab"):
                    parts.append("\t")
                elif node_tag in (qn("w:br"), qn("w:cr")):
                    parts.append("\n")
            text = "".join(parts).strip()
            if text:
                blocks.append(("text", text))
            # 图片：记录 r:embed 关系ID，路径与 OCR 由全局提取映射
            for blip in child.iter(qn("a:blip")):
                r_id = blip.get(qn("r:embed"))
                if r_id:
                    blocks.append(("image", r_id))
            # 批注：记录 w:id，批注内容由全局批注映射
            for crs in child.iter(qn("w:commentRangeStart")):
                try:
                    cid = int(crs.get(qn("w:id")) or 0)
                except (TypeError, ValueError):
                    continue
                if cid > 0:
                    blocks.append(("comment", cid))
        elif tag == qn("w:tbl"):
            # 表格 → Markdown
            rows: list[list[str]] = []
            for tr in child.findall(qn("w:tr")):
                cells: list[str] = []
                for tc in tr.findall(qn("w:tc")):
                    cell_parts: list[str] = []
                    for p in tc.findall(qn("w:p")):
                        for node in p.iter():
                            node_tag = node.tag if isinstance(node.tag, str) else ""
                            if node_tag == qn("w:t") and node.text:
                                cell_parts.append(node.text)
                            elif node_tag in (qn("w:br"), qn("w:cr")):
                                cell_parts.append("\n")
                    cell_text = "".join(cell_parts).strip()
                    cells.append(cell_text)
                rows.append(cells)
            if rows:
                table_text = format_markdown_table(rows[0], rows[1:])
                if table_text:
                    blocks.append(("table", table_text))
    return blocks


def extract_textboxes(
    body_element,
) -> tuple[
    dict[int, list[list[tuple[str, str | int]]]],
    set[int],
    set[str],
]:
    """提取文档中所有浮动文本框（w:txbxContent）内容块，按宿主顶层段落归集。

    doc.paragraphs 只含 body 顶层 w:p，文本框内容在 w:txbxContent 深层
    子树里需要单独遍历。锚点口径与表格/图片/批注一致：
      - 文本框在顶层段落的 run 里 → 归入该段落索引
      - 文本框在表格单元格里   → 归入表格前最近的顶层段落
      - 文档以表格开头          → 锚点 -1，由调用方回退第 1 页末尾

    Returns:
        (textbox_map, textbox_image_r_ids, textbox_comment_cids)
        textbox_map: {top_level_paragraph_index: [ [blocks, blocks, ...] ]}
            每个文本框的块列表作为一个子列表，便于按文本框计数和渲染。
            每个 block 是 ("text"|"table"|"image"|"comment", data) 元组。
        textbox_image_r_ids: 文本框内图片的 r:embed 关系ID 集合，
            供调用方从段落级图片中移除（避免重复渲染）。
        textbox_comment_cids: 文本框内批注的 comment id 集合，
            供调用方从段落级批注中移除（避免重复渲染）。

    mc:AlternateContent 双写的同文副本按块列表去重，只保留一份。
    """
    from docx.oxml.ns import qn

    textbox_map: dict[int, list[list[tuple[str, str | int]]]] = {}
    textbox_image_r_ids: set[str] = set()
    textbox_comment_cids: set[int] = set()
    top_idx = -1  # 当前最近的顶层段落索引（body 直接子 w:p）

    for child in body_element:
        tag = child.tag if isinstance(child.tag, str) else ""
        if tag == qn("w:p"):
            top_idx += 1
        elif tag != qn("w:tbl"):
            # sectPr / sdt / bookmark 等不含顶层段落，跳过
            # （sdt 内段落与 doc.paragraphs 口径一致地不展开）
            continue
        # w:p 与 w:tbl 的子树都可能包含文本框；tbl 内文本框锚定到
        # 表格前最近段落（top_idx 此时即该值，与表格锚点同规则）
        # 同文去重：Word 的浮动文本框以 mc:AlternateContent 双写
        # （Choice 的 wps:txbx + Fallback 的 v:textbox，内容相同），
        # iter 会命中两次，按块列表去重只保留首份。
        seen_block_keys: set[tuple[tuple[str, str | int], ...]] = set()
        for txbx in child.iter(qn("w:txbxContent")):
            blocks = extract_textbox_content(txbx)
            if not blocks:
                continue
            block_key = tuple(blocks)
            if block_key in seen_block_keys:
                continue
            seen_block_keys.add(block_key)
            textbox_map.setdefault(top_idx, []).append(blocks)
            # 收集文本框内图片 r_id 和批注 cid
            for kind, data in blocks:
                if kind == "image":
                    textbox_image_r_ids.add(data)  # type: ignore[arg-type]
                elif kind == "comment":
                    textbox_comment_cids.add(data)  # type: ignore[arg-type]

    return textbox_map, textbox_image_r_ids, textbox_comment_cids
