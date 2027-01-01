# app-server/src/com/damon/ming/ai/rag/source/office/pptx/pptx_extract.py
"""PPTX 纯提取：形状文本、表格、幻灯片内嵌图片字节 + OCR。

只做"从 pptx 对象 / XML 中取出结构化内容"，不感知 slide→Document 的
合并、分页 metadata——这些编排职责留在 pptx_data_source.py。
图片 OCR 通过调用方注入的 vision 服务完成，提取函数不感知具体实现。
"""

from src.com.damon.ming.ai.rag.source.common.markdown_table import (
    format_markdown_table,
)
from src.com.damon.ming.log import pin

logger = pin("PptxExtract")

# 可 OCR 的图片 content_type 到扩展名映射；其他嵌入对象（音视频、矢量图等）跳过
_IMAGE_CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/pjpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/bmp": "bmp",
    "image/x-ms-bmp": "bmp",
    "image/tiff": "tiff",
    "image/webp": "webp",
}


def extract_text_from_shapes(shapes) -> list[str]:
    """从幻灯片形状中提取文本（文本框、占位符等）。"""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    texts: list[str] = []
    for shape in shapes:
        if shape.has_text_frame:
            for para in shape.text_frame.paragraphs:
                text = para.text.strip()
                if text:
                    texts.append(text)
        # 递归处理组合形状（group shapes）
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            sub_texts = extract_text_from_shapes(shape.shapes)
            texts.extend(sub_texts)
    return texts


def extract_tables_from_shapes(shapes) -> list[tuple[str, str]]:
    """从幻灯片形状中提取表格，返回 [(shape_name, markdown), ...]。

    shape_name 用于 ELEMENT_ANCHORS 的表格锚点 label；无名称时为空串。
    """
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    tables: list[tuple[str, str]] = []
    for shape in shapes:
        if shape.has_table:
            table = shape.table
            rows: list[list[str]] = [
                [cell.text for cell in row.cells] for row in table.rows
            ]
            if not rows:
                continue

            tables.append((shape.name or "", format_markdown_table(rows[0], rows[1:])))

        # 递归处理组合形状（group shapes）
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            sub_tables = extract_tables_from_shapes(shape.shapes)
            tables.extend(sub_tables)

    return tables


def extract_images_from_slide(
    slide,
    output_dir: str,
    slide_idx: int,
    source_path: str,
    source_sha256: str,
    vision,
) -> tuple[list[str], list[str], list[str]]:
    """从幻灯片中提取图片，OCR 返回 (文本列表, 路径列表, 锚点label列表)。

    python-pptx 不直接提供图片提取接口，
    通过遍历 slide 的 XML 找 <a:blip> 元素获取图片 rId，
    再从 package 中提取原始字节。
    锚点 label 为图片所在形状名（供 ELEMENT_ANCHORS），取不到为空串。

    Args:
        vision: 图片 OCR/VLM 服务门面（提供 extract_texts）
    """
    image_paths: list[str] = []
    image_texts: list[str] = []
    image_anchor_labels: list[str] = []

    try:
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        from pptx.oxml.ns import qn
        from src.com.damon.ming.ai.rag.source.common.image_text_extractor import (
            get_embedded_image_path,
        )

        # 只匹配 <a:blip r:embed="..."> 并去重，避免重复图片/非图片嵌入对象
        embed_attr = qn("r:embed")

        # rId → 宿主形状名：供图片锚点 label；组合作形状递归下钻，
        # 非组形状的 _element.iter 不会包含其他形状的 blip
        rid_names: dict[str, str] = {}

        def _collect_shape_names(shapes) -> None:
            for shape in shapes:
                if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                    _collect_shape_names(shape.shapes)
                    continue
                for blip in shape._element.iter(qn("a:blip")):
                    rid = blip.get(embed_attr)
                    if rid and rid not in rid_names:
                        rid_names[rid] = shape.name or ""

        _collect_shape_names(slide.shapes)

        seen_r_ids: set[str] = set()
        blip_embeds: list[str] = []
        for elem in slide._element.iter(qn("a:blip")):
            r_id = elem.get(embed_attr)
            if r_id and r_id not in seen_r_ids:
                seen_r_ids.add(r_id)
                blip_embeds.append(r_id)

        if not blip_embeds:
            return image_texts, image_paths, image_anchor_labels

        for r_id in blip_embeds:
            image_number = len(image_paths) + 1
            try:
                try:
                    image_part = slide.part.related_part(r_id)
                except KeyError:
                    continue

                content_type = (
                    image_part.content_type
                    if hasattr(image_part, "content_type")
                    else ""
                )
                normalized_type = content_type.lower().split(";")[0].strip()
                ext = _IMAGE_CONTENT_TYPE_EXTENSIONS.get(normalized_type)
                if ext is None:
                    logger.debug(
                        f"[PptxDataSource] 跳过非图片/不支持 OCR 的嵌入对象 | "
                        f"slide={slide_idx + 1} | rId={r_id} | "
                        f"content_type={content_type}"
                    )
                    continue

                image_bytes = image_part.blob
                image_path = get_embedded_image_path(
                    source_path=source_path,
                    output_dir=output_dir,
                    source_sha256=source_sha256,
                    position_name="slide",
                    position_number=slide_idx + 1,
                    image_number=image_number,
                    extension=ext,
                )

                with open(image_path, "wb") as f:
                    f.write(image_bytes)

                image_paths.append(image_path)
                image_anchor_labels.append(rid_names.get(r_id, ""))

            except Exception as e:
                logger.debug(
                    f"[PptxDataSource] 图片提取失败 slide{slide_idx + 1} "
                    f"img{image_number}: {e!s}"
                )
                continue

        # OCR + VLM：OCR 串行，VLM 使用 vision 池并发（并发封装在 vision 门面内）
        image_texts = [text for text in vision.extract_texts(image_paths) if text]

    except Exception as e:
        logger.exception(f"[PptxDataSource] 图片提取失败 slide{slide_idx + 1}: {e!s}")

    return image_texts, image_paths, image_anchor_labels
