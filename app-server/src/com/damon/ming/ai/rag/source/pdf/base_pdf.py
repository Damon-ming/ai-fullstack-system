"""
PDF 解析器抽象基类 —— 所有 PDF 解析策略实现继承此类。

契约：
    parse(file_path: str) -> list[Document]
    所有子类输出统一格式的 Document 列表，下游 RAG pipeline 不感知具体解析策略。
"""

from abc import ABC, abstractmethod

from llama_index.core import Document
from src.com.damon.ming.security.digest import sha256_file


class BasePdfParser(ABC):
    """PDF 解析器抽象接口。

    新增 PDF 解析策略只需：
        1. 继承此类，实现 parse()
        2. 在 pdf/__init__.py 的路由函数中加一条规则

    opened_doc 为路由阶段已打开的 pymupdf.Document，供子类复用，
    避免同一文件被重复打开。子类负责在 parse() 结束后关闭它；
    若未传入则自行打开。pymupdf.Document 非线程安全，仅在当前线程内使用。
    """

    def __init__(self, opened_doc=None):
        self.opened_doc = opened_doc

    @staticmethod
    def _get_file_sha256(file_path: str) -> str:
        return sha256_file(file_path)

    def close(self) -> None:
        """关闭路由阶段打开的 doc 句柄（若由本解析器持有）。"""
        if self.opened_doc is not None:
            try:
                self.opened_doc.close()
            finally:
                self.opened_doc = None

    @abstractmethod
    def parse(self, file_path: str) -> list[Document]:
        """解析单个 PDF 文件为 Document 列表。

        Args:
            file_path: PDF 文件的绝对路径。

        Returns:
            解析后的 Document 列表。解析失败返回空列表。
        """
