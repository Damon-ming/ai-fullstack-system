# app-server/src/com/damon/ming/ai/rag/source/office/xlsx/xlsx_extract.py
"""XLSX 纯提取辅助：单元格文本化、行列裁剪、行距计算。

只做无状态纯函数，不感知 sheet 遍历、行分批、锚点归属与 Document
渲染——这些编排职责留在 xlsx_data_source.py；图片提取在
xlsx_images.py，批注提取在 common/office_comment/xlsx_comments.py。
"""


def cell_to_text(value: object) -> str:
    """单元格值 → 文本；None → 空串，其余 str() 化。"""
    if value is None:
        return ""
    return str(value)


def trim_trailing_empty(cells: list[str]) -> list[str]:
    """裁掉尾部连续空单元格（就地修改并返回同一列表）。"""
    while cells and cells[-1] == "":
        cells.pop()
    return cells


def row_distance(row: int, row_start: int, row_end: int) -> int:
    """锚点行到批次行区间的距离（区间内为 0）。"""
    if row < row_start:
        return row_start - row
    if row > row_end:
        return row - row_end
    return 0
