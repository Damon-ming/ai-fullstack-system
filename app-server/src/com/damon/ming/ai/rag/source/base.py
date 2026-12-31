# app-server/src/com/damon/ming/ai/rag/source/base.py
"""
数据源抽象基类与本地目录数据源模板。

BaseDataSource 定义统一接口；
LocalDirectoryDataSource 收拢各本地数据源重复的初始化、文件校验、统计和日志骨架。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from llama_index.core import Document
from src.com.damon.ming.log import pin
from src.com.damon.ming.security.digest import sha256_file

# 解析产物（PDF/DOCX/PPTX 内嵌图片）的统一目录名
IMAGES_DIR_NAME = "images"


# 文件加载失败原因：empty=空文件/无有效内容，parse_failed=解析异常
SourceLoadErrorReason = Literal["empty", "parse_failed"]


@dataclass(frozen=True, kw_only=True)
class SourceLoadError:
    """单个文件加载失败的记录，区分空文件与解析异常。"""

    file_path: str
    reason: SourceLoadErrorReason
    error: str = ""


@dataclass(frozen=True, kw_only=True)
class SourceLoadResult:
    """数据源加载结果：成功文档 + 逐文件错误。"""

    documents: list[Document] = field(default_factory=list)
    errors: list[SourceLoadError] = field(default_factory=list)


class BaseDataSource(ABC):
    """数据源抽象：统一数据目录，并负责加载原始文档。"""

    def __init__(self, folder_path: str) -> None:
        """初始化数据源目录，所有实现类共享此构造约定。"""
        self.folder_path = folder_path

    @abstractmethod
    def load_files(self, file_paths: list[str]) -> SourceLoadResult:
        pass


class LocalDirectoryDataSource(BaseDataSource):
    """本地目录数据源模板。

    子类通过类属性声明日志标签、扩展名和统计字段，只需实现 `_process_single_file()`。
    """

    _log_tag: str = ""
    _logger_name: str = ""
    _extensions: tuple[str, ...] = ()
    _skip_warning: str = "跳过不支持的文件"
    _extra_stats: tuple[tuple[str, int], ...] = ()
    _summary_fields: tuple[tuple[str, str], ...] = ()

    def __init__(self, folder_path: str) -> None:
        super().__init__(folder_path)
        self.logger = pin(self._logger_name)
        self._ensure_dir_exists()
        self._stats = self._build_stats(0)

    def _ensure_dir_exists(self) -> None:
        path = Path(self.folder_path)
        existed = path.exists()
        path.mkdir(parents=True, exist_ok=True)
        if not existed:
            self.logger.info(f"[{self._log_tag}] 创建知识库目录: {self.folder_path}")

    @staticmethod
    def _get_file_sha256(file_path: str) -> str:
        return sha256_file(file_path)

    def _is_supported_suffix(self, suffix: str) -> bool:
        return suffix in self._extensions

    def _build_stats(self, total_files: int) -> dict[str, int]:
        stats = {
            "total_files": total_files,
            "success_files": 0,
            "failed_files": 0,
        }
        stats.update(self._extra_stats)
        return stats

    def load_files(self, file_paths: list[str]) -> SourceLoadResult:
        """加载指定文件：校验扩展名 → 重置统计 → 逐个解析 → 汇总结果与错误。"""
        self.logger.info(f"[{self._log_tag}] 加载指定文件 count={len(file_paths)}")
        files: list[str] = []
        for fp in file_paths:
            p = Path(fp).resolve()
            if p.exists() and self._is_supported_suffix(p.suffix.lower()):
                files.append(str(p))
            else:
                self.logger.warning(f"[{self._log_tag}] {self._skip_warning}: {fp}")

        if not files:
            return SourceLoadResult()

        self._stats = self._build_stats(len(files))

        all_docs: list[Document] = []
        errors: list[SourceLoadError] = []
        for file_path in files:
            try:
                docs = self._process_single_file(file_path)
            except Exception as exc:
                self._stats["failed_files"] += 1
                self.logger.exception(
                    f"[{self._log_tag}] 读取失败 | file={Path(file_path).name} | "
                    f"error={exc!s}"
                )
                errors.append(
                    SourceLoadError(
                        file_path=file_path,
                        reason="parse_failed",
                        error=str(exc),
                    )
                )
                continue

            if not docs:
                errors.append(SourceLoadError(file_path=file_path, reason="empty"))
                continue

            self._stats["success_files"] += 1
            all_docs.extend(docs)

        fields = " | ".join(
            f"{label}={self._stats[key]}" for key, label in self._summary_fields
        )
        extra = f" | {fields}" if fields else ""
        self.logger.info(
            f"[{self._log_tag}] 指定文件加载完成 | "
            f"总文件={self._stats['total_files']} | "
            f"成功={self._stats['success_files']} | "
            f"失败={self._stats['failed_files']}{extra} | "
            f"总Document={len(all_docs)}"
        )
        return SourceLoadResult(documents=all_docs, errors=errors)

    @abstractmethod
    def _process_single_file(self, file_path: str) -> list[Document]:
        pass
