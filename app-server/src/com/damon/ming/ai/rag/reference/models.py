"""RAG 上下文及检索来源的数据模型。"""

from dataclasses import dataclass
from typing import Literal, TypeAlias

CoordinateLocationType: TypeAlias = Literal["page", "row", "slide", "line"]
ReferenceLocationType: TypeAlias = CoordinateLocationType | Literal["heading"]


@dataclass(frozen=True, kw_only=True)
class RagReferenceLocation:
    """单条来源定位；字段含义由 type 决定。"""

    type: ReferenceLocationType
    start: int | None = None
    path: str | None = None
    sheet_name: str | None = None


@dataclass(frozen=True, kw_only=True)
class RagReference:
    """单条检索来源；定位字段随来源格式逐步扩展。"""

    file_id: str | None
    file_name: str
    location: RagReferenceLocation | None
    snippet: str


@dataclass(frozen=True, kw_only=True)
class RagContext:
    """供推理使用的上下文及其检索来源。"""

    text: str
    references: tuple[RagReference, ...]
