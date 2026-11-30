"""根据重排结果构造来源定位信息。"""

from pathlib import Path
from typing import Any

from src.com.damon.ming.ai.rag.knowledge.metadata_keys import (
    FILE_ID,
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    HEADING_PATH,
    LINE_START,
    PAGE,
    PAGE_START,
    ROW_START,
    SECTION_ID,
    SHEET_NAME,
    SLIDE_INDEX,
)
from src.com.damon.ming.ai.rag.reference.models import RagReference


def _metadata_positive_int(metadata: dict[str, Any], key: str) -> int | None:
    value = metadata.get(key)
    return value if type(value) is int and value > 0 else None


def _metadata_non_negative_int(metadata: dict[str, Any], key: str) -> int | None:
    value = metadata.get(key)
    return value if type(value) is int and value >= 0 else None


def build_references(raw_nodes, ranked_nodes) -> tuple[RagReference, ...]:
    """按重排后的 section 顺序生成各类文件的定位信息。"""
    hits_by_section: dict[tuple[str, str], Any] = {}
    for node in raw_nodes:
        metadata = node.metadata
        file_name = metadata.get(FILE_NAME) or metadata.get(FILE_PATH) or ""
        file_type = Path(str(file_name)).suffix.lower()
        if file_type not in {
            ".pdf",
            ".doc",
            ".docx",
            ".csv",
            ".xlsx",
            ".pptx",
            ".md",
            ".html",
            ".htm",
            ".txt",
        }:
            continue

        file_sha256 = metadata.get(FILE_SHA256)
        section_id = metadata.get(SECTION_ID)
        if not file_sha256 or not section_id:
            continue

        key = (str(file_sha256), str(section_id))
        existing = hits_by_section.get(key)
        if existing is None or (node.score or 0) > (existing.score or 0):
            hits_by_section[key] = node

    references: list[RagReference] = []
    for ranked_node in ranked_nodes:
        metadata = ranked_node.metadata
        file_sha256 = metadata.get(FILE_SHA256)
        section_id = metadata.get(SECTION_ID)
        if not file_sha256 or not section_id:
            continue

        hit = hits_by_section.get((str(file_sha256), str(section_id)))
        if hit is None:
            continue

        hit_metadata = hit.metadata
        file_name = str(hit_metadata.get(FILE_NAME) or "")
        if not file_name:
            continue

        file_type = Path(file_name).suffix.lower()
        page_start = None
        row_start = None
        sheet_name = None
        slide_index = None
        heading_path = None
        line_start = None
        if file_type in {".pdf", ".doc", ".docx"}:
            page_start = _metadata_positive_int(
                hit_metadata, PAGE_START
            ) or _metadata_positive_int(hit_metadata, PAGE)
        elif file_type in {".csv", ".xlsx"}:
            row_start = _metadata_positive_int(hit_metadata, ROW_START)
            if file_type == ".xlsx":
                value = hit_metadata.get(SHEET_NAME)
                sheet_name = value if isinstance(value, str) and value else None
        elif file_type == ".pptx":
            slide_index = _metadata_non_negative_int(hit_metadata, SLIDE_INDEX)
        elif file_type in {".md", ".html", ".htm"}:
            value = hit_metadata.get(HEADING_PATH)
            if isinstance(value, str) and value.strip():
                heading_path = value.strip()
        elif file_type == ".txt":
            line_start = _metadata_positive_int(hit_metadata, LINE_START)

        references.append(
            RagReference(
                file_id=(
                    str(hit_metadata[FILE_ID]) if hit_metadata.get(FILE_ID) else None
                ),
                file_name=file_name,
                page_start=page_start,
                row_start=row_start,
                sheet_name=sheet_name,
                slide_index=slide_index,
                heading_path=heading_path,
                line_start=line_start,
                snippet=" ".join(hit.text.split())[:20],
            )
        )

    return tuple(references)
