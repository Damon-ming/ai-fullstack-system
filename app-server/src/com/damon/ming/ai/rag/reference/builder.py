# app-server/src/com/damon/ming/ai/rag/reference/builder.py
"""根据重排结果构造来源定位信息。"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.com.damon.ming.ai.rag.corpus.metadata_keys import (
    CONTENT_TYPE,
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
from src.com.damon.ming.ai.rag.reference.models import (
    RagReference,
    RagReferenceLocation,
)
from src.com.damon.ming.log import pin

logger = pin("ReferenceBuilder")


def _metadata_positive_int(metadata: dict[str, Any], key: str) -> int | None:
    value = metadata.get(key)
    return value if type(value) is int and value > 0 else None


def _metadata_non_negative_int(metadata: dict[str, Any], key: str) -> int | None:
    value = metadata.get(key)
    return value if type(value) is int and value >= 0 else None


class ReferenceBuilder:
    """使用 source 模块的扩展名路由配置构造引用。"""

    def __init__(self) -> None:
        self._extension_engine_map: dict[str, str] | None = None

    def initialize(self, extension_engine_map: Mapping[str, str] | None) -> None:
        """注入启动时解析好的扩展名到数据源类型映射。"""
        if self._extension_engine_map is not None:
            raise RuntimeError("ReferenceBuilder 已经初始化")
        self._extension_engine_map = {
            extension.lower(): engine
            for extension, engine in (extension_engine_map or {}).items()
        }

    def build(self, raw_nodes, ranked_nodes) -> tuple[RagReference, ...]:
        """按重排后的 section 顺序生成各类文件的定位信息。"""
        if self._extension_engine_map is None:
            raise RuntimeError("ReferenceBuilder 尚未初始化")

        hits_by_section: dict[tuple[str, str], Any] = {}
        for node in raw_nodes:
            metadata = node.metadata
            file_name = metadata.get(FILE_NAME) or metadata.get(FILE_PATH) or ""
            file_type = Path(str(file_name)).suffix.lower()
            if file_type not in self._extension_engine_map:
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
            source_engine = self._extension_engine_map.get(file_type)
            snippet_text = " ".join(hit.text.split())
            snippet = snippet_text[:40]
            if len(snippet_text) > 40:
                snippet += "..."

            location = None
            if source_engine in {"pdf", "doc"}:
                page_start = _metadata_positive_int(
                    hit_metadata, PAGE_START
                ) or _metadata_positive_int(hit_metadata, PAGE)
                if page_start is not None:
                    location = RagReferenceLocation(
                        type="page",
                        start=page_start,
                    )
                elif source_engine == "doc":
                    logger.debug(
                        "DOC/DOCX 引用缺少页码 | file=%s | content_type=%s "
                        "| page=%r | page_start=%r | snippet=%s",
                        file_name,
                        hit_metadata.get(CONTENT_TYPE),
                        hit_metadata.get(PAGE),
                        hit_metadata.get(PAGE_START),
                        snippet,
                    )
            elif source_engine in {"csv", "xlsx"}:
                row_start = _metadata_positive_int(hit_metadata, ROW_START)
                sheet_name = None
                if source_engine == "xlsx":
                    value = hit_metadata.get(SHEET_NAME)
                    sheet_name = value if isinstance(value, str) and value else None
                if row_start is not None:
                    location = RagReferenceLocation(
                        type="row",
                        start=row_start,
                        sheet_name=sheet_name,
                    )
            elif source_engine == "pptx":
                slide_index = _metadata_non_negative_int(hit_metadata, SLIDE_INDEX)
                if slide_index is not None:
                    location = RagReferenceLocation(
                        type="slide",
                        start=slide_index,
                    )
            elif source_engine in {"md", "html"}:
                value = hit_metadata.get(HEADING_PATH)
                if isinstance(value, str) and value.strip():
                    location = RagReferenceLocation(
                        type="heading",
                        path=value.strip(),
                    )
            elif source_engine == "text":
                line_start = _metadata_positive_int(hit_metadata, LINE_START)
                if line_start is not None:
                    location = RagReferenceLocation(
                        type="line",
                        start=line_start,
                    )

            references.append(
                RagReference(
                    file_id=(
                        str(hit_metadata[FILE_ID])
                        if hit_metadata.get(FILE_ID)
                        else None
                    ),
                    file_name=file_name,
                    location=location,
                    snippet=snippet,
                )
            )

        return tuple(references)
