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
import threading
from pathlib import Path

from llama_index.core import Document
from src.com.damon.ming.ai.rag.corpus.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    PAGE_INDEX,
    ROW_END,
    ROW_START,
    SECTION_GROUP,
    SHEET_NAME,
    SOURCE_CONTEXT,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import BaseDataSource
from src.com.damon.ming.ai.rag.source.markdown_table import format_markdown_table
from src.com.damon.ming.log import pin
from src.com.damon.ming.security.digest import sha256_file

logger = pin("LocalXlsxDataSource")


@register_engine("xlsx")
class LocalXlsxDataSource(BaseDataSource):
    """Excel (XLSX) 数据源，按 sheet × 行分批打包为 Document。"""

    def __init__(
        self,
        folder_path: str,
        batch_rows: int,
    ):
        super().__init__(folder_path)
        self.logger = pin("LocalXlsxDataSource")
        self._ensure_dir_exists()

        self._batch_rows = batch_rows

        # 实例级别锁
        self._stats_lock = threading.Lock()

        self._stats = {
            "total_files": 0,
            "success_files": 0,
            "failed_files": 0,
            "total_rows": 0,
            "total_sheets": 0,
        }

    def _ensure_dir_exists(self) -> None:
        if not os.path.exists(self.folder_path):
            os.makedirs(self.folder_path)
            self.logger.info(f"[XlsxDataSource] 创建知识库目录: {self.folder_path}")

    @staticmethod
    def _get_file_sha256(file_path: str) -> str:
        return sha256_file(file_path)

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

        try:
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
                    sheet_row_count = 0

                    def flush_batch() -> None:
                        nonlocal global_page_index, batch_rows
                        if not batch_rows:
                            return
                        table_text = format_markdown_table(headers, batch_rows)
                        row_start = sheet_row_count - len(batch_rows) + 1
                        row_end = sheet_row_count
                        docs.append(
                            Document(
                                text=table_text,
                                metadata={
                                    FILE_NAME: file_name,
                                    FILE_PATH: file_path,
                                    FILE_SHA256: file_sha256,
                                    SOURCE_REF_ID: file_sha256,
                                    PAGE: global_page_index + 1,
                                    PAGE_INDEX: global_page_index,
                                    ROW_START: row_start,
                                    ROW_END: row_end,
                                    SHEET_NAME: sheet_name,
                                    SOURCE_CONTEXT: f"工作表 {sheet_name}",
                                    SECTION_GROUP: f"batch:{global_page_index}",
                                },
                            )
                        )
                        global_page_index += 1
                        batch_rows = []

                    for row_values in rows_iter:
                        row_cells = self._trim_trailing_empty(
                            [self._cell_to_text(cell) for cell in row_values]
                        )
                        if not row_cells:
                            continue
                        batch_rows.append(row_cells)
                        sheet_row_count += 1
                        if len(batch_rows) >= self._batch_rows:
                            flush_batch()
                    flush_batch()

                    if sheet_row_count:
                        total_sheets += 1
                    total_rows_all += sheet_row_count
            finally:
                workbook.close()

            if not docs:
                self.logger.warning(
                    f"[XlsxDataSource] 空文件/无有效 sheet: {file_name}"
                )
                return []

            total_pages = global_page_index
            # 回填 total_pages
            for doc in docs:
                doc.metadata[TOTAL_PAGES] = total_pages

            with self._stats_lock:
                self._stats["success_files"] += 1
                self._stats["total_rows"] += total_rows_all
                self._stats["total_sheets"] += total_sheets

            self.logger.info(
                f"[XlsxDataSource] 读取成功 | file={file_name} | "
                f"sheets={total_sheets} | rows={total_rows_all} | "
                f"batches={total_pages} | sha256={file_sha256[:8]}..."
            )
            return docs

        except Exception as e:
            with self._stats_lock:
                self._stats["failed_files"] += 1

            self.logger.exception(
                f"[XlsxDataSource] 读取失败 | file={file_name} | error={e!s}",
            )
            return []

    def load_documents(self, reset_stats: bool = True) -> list[Document]:
        """加载目录下所有 XLSX 文件（同步）"""
        self.logger.info(f"[XlsxDataSource] 开始加载目录: {self.folder_path}")

        xlsx_files = []
        for root, _, files in os.walk(self.folder_path):
            for fname in files:
                if fname.lower().endswith(".xlsx"):
                    xlsx_files.append(os.path.abspath(os.path.join(root, fname)))

        if not xlsx_files:
            self.logger.warning(
                f"[XlsxDataSource] 目录中没有 Excel 文件: {self.folder_path}"
            )
            return []

        if reset_stats:
            with self._stats_lock:
                self._stats = {
                    "total_files": len(xlsx_files),
                    "success_files": 0,
                    "failed_files": 0,
                    "total_rows": 0,
                    "total_sheets": 0,
                }

        all_docs = []
        for file_path in xlsx_files:
            docs = self._process_single_file(file_path)
            all_docs.extend(docs)

        with self._stats_lock:
            self.logger.info(
                f"[XlsxDataSource] 加载完成 | "
                f"总文件={self._stats['total_files']} | "
                f"成功={self._stats['success_files']} | "
                f"失败={self._stats['failed_files']} | "
                f"sheets={self._stats['total_sheets']} | "
                f"总行数={self._stats['total_rows']} | "
                f"总Document={len(all_docs)}"
            )

        return all_docs

    def load_specific_files(
        self, file_paths: list[str], reset_stats: bool = True
    ) -> list[Document]:
        """加载指定的 XLSX 文件列表，用于增量上传（同步）"""
        self.logger.info(f"[XlsxDataSource] 加载指定文件 count={len(file_paths)}")
        xlsx_files = []
        for fp in file_paths:
            p = Path(fp).resolve()
            if p.exists() and p.suffix.lower() == ".xlsx":
                xlsx_files.append(str(p))
            else:
                self.logger.warning(f"[XlsxDataSource] 跳过非Excel/不存在文件: {fp}")

        if not xlsx_files:
            return []

        if reset_stats:
            with self._stats_lock:
                self._stats = {
                    "total_files": len(xlsx_files),
                    "success_files": 0,
                    "failed_files": 0,
                    "total_rows": 0,
                    "total_sheets": 0,
                }

        all_docs = []
        for file_path in xlsx_files:
            docs = self._process_single_file(file_path)
            all_docs.extend(docs)

        with self._stats_lock:
            self.logger.info(
                f"[XlsxDataSource] 指定文件加载完成 | "
                f"总文件={self._stats['total_files']} | "
                f"成功={self._stats['success_files']} | "
                f"失败={self._stats['failed_files']} | "
                f"sheets={self._stats['total_sheets']} | "
                f"总行数={self._stats['total_rows']} | "
                f"总Document={len(all_docs)}"
            )

        return all_docs

    def get_stats(self) -> dict:
        """获取加载统计信息"""
        with self._stats_lock:
            return self._stats.copy()
