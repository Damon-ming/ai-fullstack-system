# app-server/src/com/damon/ming/ai/rag/source/office/docx/doc_extract.py
"""DOCX 纯提取：段落/标题、表格（含嵌套表格递归）、浮动文本框、内嵌图片。

只做"从 docx 对象 / OOXML 树中取出结构化内容"，不感知分页、锚点归属、
Document 渲染与 metadata——这些编排职责留在 doc_data_source.py。
返回值均为 list / dict / 元组等纯数据，由调用方决定如何落到 Document。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    get_embedded_image_path,
)
from src.com.damon.ming.ai.rag.source.common.markdown_table import (
    format_markdown_table,
)
from src.com.damon.ming.log import pin

logger = pin("DocExtract")

if TYPE_CHECKING:
    from docx.document import Document as DocxDocumentType

# 文本框内容块类型：text=段落文本、table=Markdown表格、
# image=a:blip 的 r:embed 关系ID（路径/OCR 由调用方映射）、
# comment=commentRangeStart 的 w:id（批注内容由调用方映射）
TextboxBlockKind = Literal["text", "table", "image", "comment"]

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


def _iter_block_content(container_element):
    """迭代容器内的块级内容（w:p 段落、w:tbl 表格），递归穿透 w:sdt / w:customXml。

    Yields:
        (kind, element) 元组，kind 为 "p" 或 "tbl"。
    """
    from docx.oxml.ns import qn

    for child in container_element:
        if not isinstance(child.tag, str):
            continue
        if child.tag == qn("w:p"):
            yield ("p", child)
        elif child.tag == qn("w:tbl"):
            yield ("tbl", child)
        elif child.tag == qn("w:sdt"):
            sdt_content = child.find(qn("w:sdtContent"))
            if sdt_content is not None:
                yield from _iter_block_content(sdt_content)
        elif child.tag == qn("w:customXml"):
            yield from _iter_block_content(child)


def _paragraph_text(p_element) -> str:
    """从 w:p 元素提取文本，处理 w:t / w:tab / w:br / w:cr。

    跳过 w:txbxContent 子树内的文本：浮动文本框内容由
    extract_textboxes 单独提取并渲染为独立块，这里拼入单元格
    文本会造成同一内容输出两次。
    """
    from docx.oxml.ns import qn

    txbx_tag = qn("w:txbxContent")
    parts: list[str] = []
    for node in p_element.iter():
        if not isinstance(node.tag, str):
            continue
        # 文本框子树内的节点整体跳过（w:t / w:tab / w:br / w:cr 都不算）
        if any(ancestor.tag == txbx_tag for ancestor in node.iterancestors()):
            continue
        if node.tag == qn("w:t") and node.text:
            parts.append(node.text)
        elif node.tag == qn("w:tab"):
            parts.append("\t")
        elif node.tag in (qn("w:br"), qn("w:cr")):
            parts.append("\n")
    return "".join(parts).strip()


def _render_table_recursive(
    tbl_element, context: str = "", owner_label: str = "归属"
) -> str:
    """将 w:tbl 元素递归渲染为 Markdown，嵌套表格作为独立块追加在父表格后。

    只遍历直接子 w:tr / w:tc，不受嵌套表格干扰。
    嵌套表格的 Markdown 不塞进单元格（会被 escape_markdown_cell 转义），
    而是收集到 extra_blocks，在父表格渲染完成后追加。
    单元格内 w:p 文本用 \\n 连接，嵌套表格不进单元格文本。

    Args:
        tbl_element: w:tbl OOXML 元素
        context: 归属上下文（如 "华东·Q1"），非空时给当前表格加"归属"列。
                 外层表格传 ""（无归属），嵌套表格传累积的行列头链。
        owner_label: "归属"列的列头文案（可配置，随模型语言调整）。
    """
    from docx.oxml.ns import qn

    # Pass 1: 收集表格结构，记录每个单元格的文本和嵌套表格
    table_grid: list[list[dict]] = []  # [{"text": str, "nested_tbls": list}]
    for tr in tbl_element:
        if not (isinstance(tr.tag, str) and tr.tag == qn("w:tr")):
            continue
        row_cells: list[dict] = []
        for tc in tr:
            if not (isinstance(tc.tag, str) and tc.tag == qn("w:tc")):
                continue
            cell_parts: list[str] = []
            nested_tbls: list = []
            for kind, elem in _iter_block_content(tc):
                if kind == "p":
                    text = _paragraph_text(elem)
                    if text:
                        cell_parts.append(text)
                elif kind == "tbl":
                    nested_tbls.append(elem)
            row_cells.append(
                {
                    "text": "\n".join(cell_parts) if cell_parts else "",
                    "nested_tbls": nested_tbls,
                }
            )
        if row_cells:
            table_grid.append(row_cells)

    if not table_grid:
        return ""

    # 提取首行文本作为列头（用于计算嵌套表格的列归属）
    header_texts = [cell["text"] for cell in table_grid[0]]

    # Pass 2: 渲染行，处理嵌套表格（计算归属上下文并递归）
    rows: list[list[str]] = []
    extra_blocks: list[str] = []
    for r_idx, row_cells in enumerate(table_grid):
        row_texts: list[str] = []
        for c_idx, cell in enumerate(row_cells):
            row_texts.append(cell["text"])
            for nested_tbl in cell["nested_tbls"]:
                # 计算嵌套表格的归属上下文：累积 context + 行头 + 列头
                parts: list[str] = []
                if context:
                    parts.append(context)
                # 行头：同行第一列（当前列不是第一列时）
                if c_idx > 0 and row_cells:
                    rh = row_cells[0]["text"]
                    if rh:
                        parts.append(rh)
                # 列头：首行同列（当前行不是第一行时）
                if r_idx > 0 and c_idx < len(header_texts):
                    ch = header_texts[c_idx]
                    if ch:
                        parts.append(ch)
                nested_context = "·".join(parts)
                nested_md = _render_table_recursive(
                    nested_tbl, nested_context, owner_label
                )
                if nested_md:
                    extra_blocks.append(nested_md)
        rows.append(row_texts)

    if not rows:
        return ""

    # 如果有归属上下文，给当前表格加"归属"列
    if context:
        rows[0].insert(0, owner_label)
        for i in range(1, len(rows)):
            rows[i].insert(0, context)

    table_md = format_markdown_table(rows[0], rows[1:])
    if extra_blocks:
        table_md += "\n\n" + "\n\n".join(extra_blocks)
    return table_md


def extract_tables(
    doc: DocxDocumentType, owner_label: str = "归属"
) -> list[tuple[str, int]]:
    """提取 Word 表格并返回（表格文本, 锚点段落索引）。

    返回列表中的每个元素是 (markdown_table_text, paragraph_index)，
    paragraph_index 是表格前最后一个顶层段落的索引（0-based），
    作为锚点：表格文本插到该段落之后、下一个块级元素之前，
    保持与原文档的顺序一致。文档以表格开头时锚点为 -1。

    嵌套表格（单元格内的 w:tbl）通过 _render_table_recursive 递归渲染，
    作为独立 Markdown 块追加在父表格后，不再被 cell.text 压平成纯文本。
    """
    tables: list[tuple[str, int]] = []

    # 遍历 body 直接子元素，记录表格前最近的顶层段落
    body_elements = list(doc.element.body)

    current_para_idx = -1  # 当前段落索引（body 直接子 w:p，即顶层段落）

    for element in body_elements:
        if element.tag.endswith("}p"):  # w:p 元素
            current_para_idx += 1
        elif element.tag.endswith("}tbl"):  # w:tbl 元素（仅顶层，嵌套表格在单元格内）
            table_text = _render_table_recursive(element, owner_label=owner_label)
            if table_text:
                tables.append((table_text, current_para_idx))

    return tables


def _iter_table_cells_with_context(tbl_element):
    """迭代表格的单元格，yield (tc_element, context)。

    context 是该单元格的归属上下文（行头·列头），用于传递给单元格内
    文本框表格的嵌套渲染。行头取同行第一列文本，列头取首行同列文本。
    首行/首列本身是表头，不产生上下文。
    """
    from docx.oxml.ns import qn

    # Pass 1: 收集表格结构
    rows: list[list[dict]] = []
    for tr in tbl_element:
        if not (isinstance(tr.tag, str) and tr.tag == qn("w:tr")):
            continue
        cells: list[dict] = []
        for tc in tr:
            if not (isinstance(tc.tag, str) and tc.tag == qn("w:tc")):
                continue
            text_parts: list[str] = []
            for kind, elem in _iter_block_content(tc):
                if kind == "p":
                    t = _paragraph_text(elem)
                    if t:
                        text_parts.append(t)
            cells.append(
                {
                    "element": tc,
                    "text": "\n".join(text_parts) if text_parts else "",
                }
            )
        if cells:
            rows.append(cells)

    if not rows:
        return

    # Pass 2: 计算每个单元格的上下文
    header_texts = [c["text"] for c in rows[0]]
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row):
            parts: list[str] = []
            # 行头：同行第一列（当前列不是第一列时）
            if c_idx > 0 and row:
                rh = row[0]["text"]
                if rh:
                    parts.append(rh)
            # 列头：首行同列（当前行不是第一行时）
            if r_idx > 0 and c_idx < len(header_texts):
                ch = header_texts[c_idx]
                if ch:
                    parts.append(ch)
            context = "·".join(parts)
            yield (cell["element"], context)


def extract_textbox_content(
    txbx_element, context: str = "", owner_label: str = "归属"
) -> list[tuple[TextboxBlockKind, str | int]]:
    """提取一个 w:txbxContent 内的有序内容块。

    遍历 txbxContent 的直接子元素（w:p / w:tbl），按文档顺序产出内容块：
      ("text", "段落文本")       ← w:p 的 w:t 拼接，标题样式不解析
      ("table", "markdown表格")   ← w:tbl 转 Markdown
      ("image", r_id)            ← w:p 内 a:blip 的 r:embed 关系ID
      ("comment", cid)           ← w:p 内 commentRangeStart 的 w:id

    文本框内图片只记录 r_id，路径与 OCR 文本由调用方从全局图片提取结果映射；
    文本框内批注只记录 cid，批注内容由调用方从全局批注结果映射。
    w:t 拼接正文，w:tab→\\t、w:br/w:cr→\\n（与批注解析同规则）。

    Args:
        context: 归属上下文（如 "华东·Q1"），文本框在表格单元格里时
                 由 extract_textboxes 传入，透传给 _render_table_recursive
                 让文本框内表格也能带归属列。文本框在普通段落里时为 ""。
        owner_label: "归属"列的列头文案，透传给 _render_table_recursive。
    """
    from docx.oxml.ns import qn

    blocks: list[tuple[TextboxBlockKind, str | int]] = []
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
            # 表格 → Markdown（递归处理嵌套表格，与 extract_tables 共用 _render_table_recursive）
            table_text = _render_table_recursive(child, context, owner_label)
            if table_text:
                blocks.append(("table", table_text))
    return blocks


def extract_textboxes(
    body_element,
    owner_label: str,
) -> tuple[
    dict[int, list[list[tuple[TextboxBlockKind, str | int]]]],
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

    textbox_map: dict[int, list[list[tuple[TextboxBlockKind, str | int]]]] = {}
    textbox_image_r_ids: set[str] = set()
    textbox_comment_cids: set[int] = set()
    top_idx = -1  # 当前最近的顶层段落索引（body 直接子 w:p）

    for child in body_element:
        tag = child.tag if isinstance(child.tag, str) else ""
        if tag == qn("w:p"):
            top_idx += 1
            # 顶层段落里的文本框：无表格上下文，context=""。
            # w:txbxContent 深埋在 w:r/w:drawing 子树里，需 iter 查找
            # （与表格单元格分支同理）；此前直接把 w:p 当文本框传入，
            # extract_textbox_content 只看直接子节点，导致段落级
            # 浮动文本框全部漏提。
            textboxes_to_process = [
                (txbx, "") for txbx in child.iter(qn("w:txbxContent"))
            ]
        elif tag == qn("w:tbl"):
            # 表格里的文本框：按单元格遍历，传递行列头上下文
            textboxes_to_process = []
            for tc_element, cell_context in _iter_table_cells_with_context(child):
                for txbx in tc_element.iter(qn("w:txbxContent")):
                    textboxes_to_process.append((txbx, cell_context))
        else:
            # sectPr / sdt / bookmark 等不含顶层段落，跳过
            # （sdt 内段落与 doc.paragraphs 口径一致地不展开）
            continue
        # 同文去重：Word 的浮动文本框以 mc:AlternateContent 双写
        # （Choice 的 wps:txbx + Fallback 的 v:textbox，内容相同），
        # iter 会命中两次，按块列表去重只保留首份。
        seen_block_keys: set[tuple[tuple[str, str | int], ...]] = set()
        for txbx, txbx_context in textboxes_to_process:
            blocks = extract_textbox_content(
                txbx, context=txbx_context, owner_label=owner_label
            )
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


def extract_images_from_docx(
    document, output_dir: str, source_path: str, source_sha256: str
) -> list[tuple[str, int, str]]:
    """提取 DOCX 正文（含表格、文本框）中的图片及其段落序号和关系ID。

    Args:
        document: 已加载的 python-docx 文档。
        output_dir: 图片保存目录。
        source_path: DOCX 文件路径，用于生成来源目录名。
        source_sha256: DOCX 文件 SHA256，用于区分同名文档。

    Returns:
        (保存的图片路径, 0-based 段落序号, r:embed 关系ID) 列表。
        关系ID 供调用方将图片映射回文本框等嵌套容器。
    """
    images: list[tuple[str, int, str]] = []
    try:
        from docx.oxml.ns import qn

        body_paragraphs = list(document.element.body.iter(qn("w:p")))
        for paragraph_index, paragraph in enumerate(body_paragraphs):
            for image_index, image_element in enumerate(paragraph.xpath(".//a:blip")):
                relationship_id = image_element.get(qn("r:embed"))
                if not relationship_id:
                    continue
                image_part = document.part.related_parts.get(relationship_id)
                if image_part is None:
                    continue

                ext = Path(str(image_part.partname)).suffix.lstrip(".") or "png"
                image_path = get_embedded_image_path(
                    source_path=source_path,
                    output_dir=output_dir,
                    source_sha256=source_sha256,
                    position_name="paragraph",
                    position_number=paragraph_index + 1,
                    image_number=image_index + 1,
                    extension=ext,
                )
                with open(image_path, "wb") as image_file:
                    image_file.write(image_part.blob)
                images.append((image_path, paragraph_index, relationship_id))

    except Exception as e:
        logger.exception(f"[DocExtract] DOCX 图片提取失败: {source_path} | error={e!s}")

    return images
