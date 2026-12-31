# app-server/src/com/damon/ming/ai/rag/source/office/common/ooxml_zip.py
"""OOXML zip 包导航的公共助手。

xlsx 的批注（office_comment/xlsx_comments.py）与图片（xlsx/xlsx_images.py）
都因 openpyxl read_only 模式不暴露 comments / drawing 等 part，直接读 zip
内 XML；本模块统一 "workbook → sheet → .rels → 目标 part" 的解析样板：

  xl/workbook.xml ──rId──▶ xl/_rels/workbook.xml.rels ──▶ xl/worksheets/sheetN.xml
  sheetN.xml ──rels──▶ sheetN.xml.rels ──▶ comments / threadedComments / drawing part

所有函数只依赖 zipfile + lxml，不引入 openpyxl/python-pptx 对象模型。
"""

import posixpath

# officeDocument relationships 命名空间：workbook/sheet 元素上的 r:id 属性
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def local_name(el) -> str:
    """lxml 元素的 localname（不含命名空间）。"""
    from lxml import etree

    return etree.QName(el).localname


def resolve_part(base_dir: str, target: str) -> str:
    """rels Target 归一化：绝对路径（"/xl/.."，openpyxl 写法）
    或相对 base_dir 的路径（"../comments1.xml"，Excel 写法）。"""
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(posixpath.join(base_dir, target))


def part_rels_path(part_path: str) -> str:
    """part 的 .rels 路径：
    xl/worksheets/sheet1.xml → xl/worksheets/_rels/sheet1.xml.rels。"""
    return posixpath.join(
        posixpath.dirname(part_path),
        "_rels",
        posixpath.basename(part_path) + ".rels",
    )


def iter_relationships(rels_root):
    """遍历 .rels 根元素，产出 (rel_type, target, rid) 三元组。

    调用方按 rel_type 后缀自行过滤（"/worksheet"、"/comments"、
    "/threadedComments"、"/drawing"、"/image" 等）。
    """
    for rel in rels_root.iter():
        if local_name(rel) != "Relationship":
            continue
        yield (
            rel.get("Type") or "",
            rel.get("Target") or "",
            rel.get("Id") or "",
        )


def workbook_sheet_rids(workbook_root) -> dict[str, str]:
    """workbook.xml → {sheet_name: rId}（保持 workbook 中的 sheet 顺序）。"""
    sheet_rids: dict[str, str] = {}
    for el in workbook_root.iter():
        if local_name(el) != "sheet":
            continue
        name = el.get("name")
        rid = el.get(f"{{{REL_NS}}}id")
        if name and rid:
            sheet_rids[name] = rid
    return sheet_rids


def worksheet_rid_to_part(zf, names, parse_xml) -> dict[str, str]:
    """xl/_rels/workbook.xml.rels → {rId: worksheet part path}。"""
    rels_path = "xl/_rels/workbook.xml.rels"
    if rels_path not in names:
        return {}
    rid_to_part: dict[str, str] = {}
    rels_root = parse_xml(zf.read(rels_path))
    for rel_type, target, rid in iter_relationships(rels_root):
        if rid and target and rel_type.endswith("/worksheet"):
            rid_to_part[rid] = resolve_part("xl", target)
    return rid_to_part
