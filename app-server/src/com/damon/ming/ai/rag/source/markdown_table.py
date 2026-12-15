"""Markdown 表格单元格转义与拼接工具。"""


def escape_markdown_cell(value: object) -> str:
    """转义单元格文本，避免 | 和换行破坏 Markdown 表格结构。"""
    if value is None:
        return ""
    text = str(value).strip()
    text = text.replace("|", "\\|")
    return text.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")


def format_markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    """将表头和数据行格式化为 Markdown 表格文本。"""
    if not headers:
        return ""

    header_cells = [escape_markdown_cell(header) for header in headers]
    escaped_rows = [[escape_markdown_cell(cell) for cell in row] for row in rows]
    col_count = max(
        len(header_cells),
        max((len(row) for row in escaped_rows), default=0),
    )
    header_cells.extend([""] * (col_count - len(header_cells)))
    for row in escaped_rows:
        row.extend([""] * (col_count - len(row)))

    lines = [
        "| " + " | ".join(header_cells) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in escaped_rows)
    return "\n".join(lines)
