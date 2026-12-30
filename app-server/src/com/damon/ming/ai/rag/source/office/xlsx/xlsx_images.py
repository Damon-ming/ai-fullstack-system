# app-server/src/com/damon/ming/ai/rag/source/office/xlsx/xlsx_images.py
"""XLSX 内嵌图片提取：drawing part 解析，锚定到单元格行。

openpyxl read_only 模式不加载图片，且本数据源要求流式读取不能换模式，
因此直接读 zip 内 part（与 xlsx_comments.py 同一思路）：

  sheet → xl/worksheets/_rels/sheetN.xml.rels 中 Type 以 "/drawing" 结尾
        → xl/drawings/drawingN.xml（twoCellAnchor/oneCellAnchor/absoluteAnchor）
        → <xdr:from><xdr:row> 锚定行（0 基，+1 对齐数据源 physical_row_num）
        → <a:blip r:embed> → drawing rels → xl/media/*

返回 {sheet_name: [(anchor_row, image_path), ...]}，
anchor_row 为 1 基物理行号；absoluteAnchor 无 from 标记时为 None。
"""

import posixpath
import zipfile

from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
    get_embedded_image_path,
)
from src.com.damon.ming.ai.rag.source.office.common.office_comment.xlsx_comments import (
    _local_name,
    _resolve_part,
)

# 可 OCR 的图片扩展名（小写，不带点）；EMF/WMF/SVG 等矢量图跳过
_OCR_IMAGE_EXTENSIONS = {
    "bmp",
    "gif",
    "jpeg",
    "jpg",
    "png",
    "tif",
    "tiff",
    "webp",
}

# <a:blip r:embed="rId"> 的关系命名空间属性名
_BLIP_EMBED_ATTR = (
    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
)

_ANCHOR_LOCAL_NAMES = {"twoCellAnchor", "oneCellAnchor", "absoluteAnchor"}


def _sheet_rids(workbook_root) -> dict[str, str]:
    """workbook.xml → {sheet_name: rId}（保持 workbook 中的 sheet 顺序）。"""
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    sheet_rids: dict[str, str] = {}
    for el in workbook_root.iter():
        if _local_name(el) != "sheet":
            continue
        name = el.get("name")
        rid = el.get(f"{{{rel_ns}}}id")
        if name and rid:
            sheet_rids[name] = rid
    return sheet_rids


def _rid_to_part(zf, names, parse_xml) -> dict[str, str]:
    """xl/_rels/workbook.xml.rels → {rId: worksheet part path}。"""
    rels_path = "xl/_rels/workbook.xml.rels"
    if rels_path not in names:
        return {}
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
    return rid_to_part


def _part_rels_path(part_path: str) -> str:
    """part 的 .rels 路径，如 xl/drawings/drawing1.xml → xl/drawings/_rels/drawing1.xml.rels。"""
    return posixpath.join(
        posixpath.dirname(part_path),
        "_rels",
        posixpath.basename(part_path) + ".rels",
    )


def _image_rels(zf, names, parse_xml, drawing_part: str) -> dict[str, str]:
    """drawing part 的 rels → {rId: media part path}（仅图片关系）。"""
    rels_path = _part_rels_path(drawing_part)
    if rels_path not in names:
        return {}
    rels: dict[str, str] = {}
    base_dir = posixpath.dirname(drawing_part)
    rels_root = parse_xml(zf.read(rels_path))
    for rel in rels_root.iter():
        if _local_name(rel) != "Relationship":
            continue
        rel_type = rel.get("Type") or ""
        target = rel.get("Target") or ""
        rid = rel.get("Id") or ""
        if rid and target and rel_type.endswith("/image"):
            rels[rid] = _resolve_part(base_dir, target)
    return rels


def _anchor_entries(
    drawing_root, image_rels_map: dict[str, str]
) -> list[tuple[int | None, str]]:
    """解析一个 drawing part，返回 [(anchor_row, media_part_path), ...]。

    anchor_row：<xdr:from><xdr:row> 为 0 基，加 1 对齐数据源的
    physical_row_num（表头为第 1 行）；absoluteAnchor 无标记返回 None。
    """
    entries: list[tuple[int | None, str]] = []
    for el in drawing_root.iter():
        if _local_name(el) not in _ANCHOR_LOCAL_NAMES:
            continue
        anchor_row: int | None = None
        for child in el:
            if _local_name(child) != "from":
                continue
            for marker in child:
                if _local_name(marker) == "row" and marker.text:
                    try:
                        anchor_row = int(marker.text.strip()) + 1
                    except ValueError:
                        anchor_row = None
                    break
            break
        for node in el.iter():
            if _local_name(node) != "blip":
                continue
            rid = node.get(_BLIP_EMBED_ATTR)
            media_part = image_rels_map.get(rid or "")
            if media_part:
                entries.append((anchor_row, media_part))
    return entries


def extract_sheet_images(
    file_path: str,
    output_dir: str,
    source_sha256: str,
    logger,
) -> dict[str, list[tuple[int | None, str]]]:
    """提取 XLSX 内嵌图片并落盘，返回 {sheet_name: [(anchor_row, image_path)]}。

    同一 media part 被多个锚点引用时只保留首个锚点（避免重复 OCR/落盘）。
    """
    result: dict[str, list[tuple[int | None, str]]] = {}
    try:
        with zipfile.ZipFile(file_path) as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names:
                return result

            from src.com.damon.ming.utils.defused_xml import parse_xml

            sheet_rids = _sheet_rids(parse_xml(zf.read("xl/workbook.xml")))
            if not sheet_rids:
                return result
            rid_to_part = _rid_to_part(zf, names, parse_xml)

            seen_media: set[str] = set()
            for sheet_index, (sheet_name, rid) in enumerate(sheet_rids.items()):
                sheet_part = rid_to_part.get(rid)
                if not sheet_part or sheet_part not in names:
                    continue

                # sheet rels 中 Type 以 "/drawing" 结尾的关系 → drawing part
                sheet_rels = _part_rels_path(sheet_part)
                if sheet_rels not in names:
                    continue
                drawing_parts: list[str] = []
                base_dir = posixpath.dirname(sheet_part)
                sheet_rels_root = parse_xml(zf.read(sheet_rels))
                for rel in sheet_rels_root.iter():
                    if _local_name(rel) != "Relationship":
                        continue
                    rel_type = rel.get("Type") or ""
                    target = rel.get("Target") or ""
                    if target and rel_type.endswith("/drawing"):
                        drawing_parts.append(_resolve_part(base_dir, target))
                if not drawing_parts:
                    continue

                entries: list[tuple[int | None, str]] = []
                for drawing_part in drawing_parts:
                    if drawing_part not in names:
                        continue
                    image_rels_map = _image_rels(zf, names, parse_xml, drawing_part)
                    if not image_rels_map:
                        continue
                    drawing_root = parse_xml(zf.read(drawing_part))
                    for anchor_row, media_part in _anchor_entries(
                        drawing_root, image_rels_map
                    ):
                        if media_part in seen_media or media_part not in names:
                            continue
                        ext = posixpath.splitext(media_part)[1].lstrip(".").lower()
                        if ext not in _OCR_IMAGE_EXTENSIONS:
                            logger.debug(
                                f"[XlsxDataSource] 跳过非图片/不支持 OCR 的"
                                f"嵌入对象 | sheet={sheet_name} | "
                                f"part={media_part} | ext={ext}"
                            )
                            continue
                        seen_media.add(media_part)
                        image_path = get_embedded_image_path(
                            source_path=file_path,
                            output_dir=output_dir,
                            source_sha256=source_sha256,
                            position_name="sheet",
                            position_number=sheet_index + 1,
                            image_number=len(entries) + 1,
                            extension=ext,
                        )
                        with open(image_path, "wb") as image_file:
                            image_file.write(zf.read(media_part))
                        entries.append((anchor_row, image_path))

                if entries:
                    result[sheet_name] = entries
    except Exception as e:
        logger.exception(f"[XlsxDataSource] 图片提取失败 | file={file_path} | {e!s}")
        return {}
    return result
