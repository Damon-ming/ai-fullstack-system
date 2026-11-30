"""RAG 上下文及检索来源的数据模型。"""

from dataclasses import dataclass
from typing import Literal, TypeAlias

ReferenceLocationType: TypeAlias = Literal["page", "row", "slide", "line"]


@dataclass(frozen=True)
class RagReferenceLocation:
    """单条来源定位；start 的单位由 type 指定。"""

    type: ReferenceLocationType
    start: int
    sheet_name: str | None = None


@dataclass(frozen=True)
class RagReference:
    """单条检索来源；定位字段随来源格式逐步扩展。"""

    file_id: str | None
    file_name: str
    location: RagReferenceLocation | None
    heading_path: str | None
    snippet: str


@dataclass(frozen=True)
class RagContext:
    """供推理使用的上下文及其检索来源。"""

    text: str
    references: tuple[RagReference, ...]
