# app-server/src/com/damon/ming/ai/rag/source/xlsx_data_source.py
"""
Excel (XLSX) 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

与 CSV 数据源的核心差异：
  - 多 sheet 支持：每个 sheet 独立生成一组 Document（page_index 跨 sheet 递增）
  - 使用 openpyxl read_only 模式流式逐行读取，避免整本工作簿常驻内存
  - 空单元格自动填充为空字符串
  - 公式结果读取缓存值（openpyxl 的 data_only=True）

page 语义：每个 sheet 的每个 batch = 一"页"，sheet_name 写入 metadata。
"""

import os

from llama_index.core import Document
from src.com.damon.ming.ai.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    ROW_END,
    ROW_START,
    SECTION_GROUP,
    SHEET_NAME,
    SOURCE_CONTEXT,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import LocalDirectoryDataSource
from src.com.damon.ming.ai.rag.source.csv_data_source import section_group_batch
from src.com.damon.ming.ai.rag.source.markdown_table import format_markdown_table


@register_engine("xlsx")
class LocalXlsxDataSource(LocalDirectoryDataSource):
    """Excel (XLSX) 数据源，按 sheet × 行分批打包为 Document。"""

    _log_tag = "XlsxDataSource"
    _logger_name = "LocalXlsxDataSource"
    _extensions = (".xlsx",)
    _skip_warning = "跳过非Excel/不存在文件"
    _extra_stats = (("total_rows", 0), ("total_sheets", 0))
    _summary_fields = (("total_sheets", "sheets"), ("total_rows", "总行数"))

    def __init__(
        self,
        folder_path: str,
        batch_rows: int,
        source_context_prefix: str,
    ):
        super().__init__(folder_path)
        self._batch_rows = batch_rows
        self._source_context_prefix = source_context_prefix

    @staticmethod
    def _cell_to_text(value: object) -> str:
        if value is None:
            return ""
        return str(value)

    @staticmethod
    def _trim_trailing_empty(cells: list[str]) -> list[str]:
        while cells and cells[-1] == "":
            cells.pop()
        return cells

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 XLSX 文件（流式逐 sheet、逐行读取）"""
        file_name = os.path.basename(file_path)

        from openpyxl import load_workbook

        file_sha256 = self._get_file_sha256(file_path)
        docs: list[Document] = []
        global_page_index = 0
        total_rows_all = 0
        total_sheets = 0

        workbook = load_workbook(file_path, read_only=True, data_only=True)
        try:
            for sheet_name in workbook.sheetnames:
                worksheet = workbook[sheet_name]
                rows_iter = worksheet.iter_rows(values_only=True)
                header_row = next(rows_iter, None)
                if header_row is None:
                    continue

                headers = self._trim_trailing_empty(
                    [self._cell_to_text(cell) for cell in header_row]
                )
                if not headers:
                    continue

                batch_rows: list[list[str]] = []
                last_valid_row = 1  # 表头是第1行
                data_row_count = 0  # 实际有数据的行数
                has_data = False

                def flush_batch(
                    row_start: int,
                    row_end: int,
                    sheet_name: str = sheet_name,
                    headers: list = headers,
                ) -> None:
                    nonlocal global_page_index, batch_rows
                    if not batch_rows:
                        return
                    table_text = format_markdown_table(headers, batch_rows)
                    docs.append(
                        Document(
                            text=table_text,
                            metadata={
                                FILE_NAME: file_name,
                                FILE_PATH: file_path,
                                FILE_SHA256: file_sha256,
                                SOURCE_REF_ID: file_sha256,
                                PAGE: global_page_index + 1,
                                ROW_START: row_start,
                                ROW_END: row_end,
                                SHEET_NAME: sheet_name,
                                SOURCE_CONTEXT: self._source_context_prefix + sheet_name,
                                SECTION_GROUP: section_group_batch(global_page_index),
                            },
                        )
                    )
                    global_page_index += 1
                    batch_rows = []

                for physical_row_num, row_values in enumerate(
                    rows_iter, start=2
                ):  # start=2 因为表头是第1行
                    row_cells = self._trim_trailing_empty(
                        [self._cell_to_text(cell) for cell in row_values]
                    )
                    if not row_cells:
                        # 空行跳过，保持物理行号连续
                        continue

                    batch_rows.append(row_cells)
                    last_valid_row = physical_row_num
                    data_row_count += 1
                    has_data = True

                    if len(batch_rows) >= self._batch_rows:
                        flush_batch(
                            last_valid_row - len(batch_rows) + 1, last_valid_row
                        )

                # 处理最后一批
                if batch_rows:
                    flush_batch(last_valid_row - len(batch_rows) + 1, last_valid_row)

                if has_data:
                    total_sheets += 1
                total_rows_all += data_row_count
        finally:
            workbook.close()

        if not docs:
            self.logger.warning(f"[XlsxDataSource] 空文件/无有效 sheet: {file_name}")
            return []

        total_pages = global_page_index
        # 回填 total_pages
        for doc in docs:
            doc.metadata[TOTAL_PAGES] = total_pages

        self._stats["total_rows"] += total_rows_all
        self._stats["total_sheets"] += total_sheets

        self.logger.info(
            f"[XlsxDataSource] 读取成功 | file={file_name} | "
            f"sheets={total_sheets} | rows={total_rows_all} | "
            f"batches={total_pages} | sha256={file_sha256[:8]}..."
        )
        return docs
