# app-server/src/com/damon/ming/ai/rag/source/html_data_source.py
"""
HTML 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

使用 BeautifulSoup (lxml) 解析 HTML 文件，提取正文内容。

工业级特性：
  - 智能正文提取：移除 script/style/nav/footer/aside 等非内容元素，
    优先从 article/main/role=main 等语义标签提取正文
  - 标题层级保留：识别 h1~h6，将标题层级写入 metadata
  - 链接保留：将超链接文本和 URL 组合为 "文本 (URL)" 格式
  - 表格提取：HTML 表格格式化为 Markdown 表格
  - 预分块：超大正文按自然边界切分

可配置项由 DataSourceManager 注入：
  - html_source.pre_chunk: 预分块配置
  - html_source.include_links: 是否保留超链接 URL
  - html_source.include_tables: 是否提取 HTML 表格

page 语义：整个 HTML 文件为一页，超大正文按 pre_chunk 切分后 page_index 递增。
"""

import os
import re
import threading
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from llama_index.core import Document
from src.com.damon.ming.ai.rag.corpus.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    PAGE_INDEX,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import BaseDataSource
from src.com.damon.ming.ai.rag.source.markdown_table import format_markdown_table
from src.com.damon.ming.log import pin
from src.com.damon.ming.security.digest import sha256_file
from src.com.damon.ming.utils.text_decode import decode_text

logger = pin("LocalHtmlDataSource")

# 非内容标签：解析时直接移除
_NON_CONTENT_TAGS = frozenset(
    [
        "script",
        "style",
        "noscript",
        "iframe",
        "svg",
        "canvas",
        "nav",
        "footer",
        "header",
        "aside",
        "menu",
    ]
)

# 渲染阶段跳过的标签（header 已由移除阶段按正文容器判断，渲染时不再跳过）
_RENDER_SKIP_TAGS = _NON_CONTENT_TAGS - {"header"}

# 正文容器选择器（按优先级）
_CONTENT_SELECTORS = [
    "article",
    "main",
    '[role="main"]',
    ".content",
    "#content",
    ".article",
    "#article",
    ".post",
    "#post",
]

# 标题标签
_HEADING_TAGS = frozenset(["h1", "h2", "h3", "h4", "h5", "h6"])

# 块级标签：决定按块递归还是整体作为内联文本处理
_BLOCK_TAGS = _HEADING_TAGS | frozenset(
    [
        "html",
        "body",
        "main",
        "article",
        "section",
        "div",
        "header",
        "footer",
        "aside",
        "nav",
        "p",
        "ul",
        "ol",
        "li",
        "pre",
        "blockquote",
        "figure",
        "figcaption",
        "dl",
        "dt",
        "dd",
        "form",
        "fieldset",
        "address",
        "details",
        "summary",
        "table",
        "hr",
    ]
)


@register_engine("html")
class LocalHtmlDataSource(BaseDataSource):
    """HTML 文件加载实现，同步处理。

    上层 RagChoreographer 使用 asyncio.to_thread 或 ThreadPoolExecutor
    将本类的调用提交到线程池，本类不感知线程环境。
    """

    def __init__(
        self,
        folder_path: str,
        pre_chunk_config,
        include_links: bool,
        include_tables: bool,
    ):
        super().__init__(folder_path)
        self.logger = pin("LocalHtmlDataSource")
        self._ensure_dir_exists()

        self._pre_chunk_config = pre_chunk_config
        self._include_links = include_links
        self._include_tables = include_tables

        # 实例级别锁
        self._stats_lock = threading.Lock()

        # 统计信息（线程安全）
        self._stats = {
            "total_files": 0,
            "success_files": 0,
            "failed_files": 0,
            "total_pages": 0,
            "total_tables": 0,
        }

    def _ensure_dir_exists(self) -> None:
        if not os.path.exists(self.folder_path):
            os.makedirs(self.folder_path)
            self.logger.info(f"[HtmlDataSource] 创建知识库目录: {self.folder_path}")

    @staticmethod
    def _get_file_sha256(file_path: str) -> str:
        return sha256_file(file_path)

    def _read_html_file(self, file_path: str) -> str:
        """按 UTF-8 → GB18030 解码 HTML；解码失败由单文件处理逻辑记录为失败。"""
        with open(file_path, "rb") as f:
            return decode_text(f.read())

    @staticmethod
    def _is_within_main_content(elem: Tag) -> bool:
        """判断元素是否位于正文容器内（用于保留 article 内部的 header）。"""
        for parent in elem.parents:
            if not isinstance(parent, Tag):
                continue
            if parent.name in ("article", "main") or parent.get("role") == "main":
                return True
            classes = parent.get("class") or []
            if any(name in {"content", "article", "post"} for name in classes):
                return True
            if parent.get("id") in {"content", "article", "post"}:
                return True
        return False

    @classmethod
    def _remove_non_content_elements(cls, soup: BeautifulSoup) -> None:
        """移除非内容元素（script, style, nav, footer 等）。

        正文容器内的 header 保留（常见于 article > header > h1）。
        """
        for tag_name in _NON_CONTENT_TAGS:
            for elem in soup.find_all(tag_name):
                if getattr(elem, "decomposed", False):
                    continue
                if tag_name == "header" and cls._is_within_main_content(elem):
                    continue
                elem.decompose()

        # 移除 HTML 注释
        for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
            comment.extract()

    @staticmethod
    def _extract_main_content(soup: BeautifulSoup) -> Tag:
        """智能提取正文容器。

        优先从语义标签查找，否则回退到 body。
        """
        for selector in _CONTENT_SELECTORS:
            elem = soup.select_one(selector)
            if elem and elem.get_text(strip=True):
                return elem

        # 回退到 body
        if soup.body:
            return soup.body

        return soup

    def _extract_tables_from_soup(self, content_elem: Tag) -> list[str]:
        """从 HTML 元素中提取表格，格式化为 Markdown 表格。"""
        tables: list[str] = []
        for table_elem in content_elem.find_all("table"):
            # 嵌套表格由子表自身处理，避免子表行混入父表
            if table_elem.find_parent("table") is not None:
                continue

            rows: list[list[str]] = []
            for tr in table_elem.find_all("tr"):
                # 只收集属于当前表格的行（排除嵌套表格内的行）
                if tr.find_parent("table") is not table_elem:
                    continue
                cells = [
                    cell.get_text(strip=True)
                    for cell in tr.find_all(["th", "td"], recursive=False)
                ]
                if cells:
                    rows.append(cells)

            if not rows:
                continue

            tables.append(format_markdown_table(rows[0], rows[1:]))

        return tables

    def _element_to_text(self, elem: Tag) -> tuple[str, int | None]:
        """将 HTML 元素转为结构化文本（按 DOM 树递归，每个节点只处理一次）。

        Returns:
            (text, heading_level)
            heading_level 为 None 表示非标题，1-6 表示 h1~h6。
        """
        lines: list[str] = []
        heading_levels: list[int] = []
        self._render_block(elem, lines, heading_levels)
        text = "\n".join(lines).strip()
        min_heading = min(heading_levels) if heading_levels else None
        return text, min_heading

    @staticmethod
    def _normalize_inline_text(text: str) -> str:
        return re.sub(r"\s+", " ", text.replace("\xa0", " "))

    def _inline_text(self, elem: Tag) -> str:
        """提取元素的内联文本，处理链接、图片和换行。"""
        text = "".join(self._render_inline(child) for child in elem.children)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        return text.strip()

    def _render_inline(self, node) -> str:
        """递归渲染内联节点，避免父子节点重复收集文本。"""
        if isinstance(node, Comment):
            return ""
        if isinstance(node, NavigableString):
            return self._normalize_inline_text(str(node))
        if not isinstance(node, Tag):
            return ""

        name = node.name
        if name in _RENDER_SKIP_TAGS or name == "table":
            return ""
        if name == "br":
            return "\n"
        if name == "img":
            alt = (node.get("alt") or "").strip()
            return f"[图片: {alt}]" if alt else ""
        if name == "a":
            inner = self._inline_text(node)
            if not inner:
                return ""
            if self._include_links:
                href = (node.get("href") or "").strip()
                if href and href not in ("#", "javascript:void(0)"):
                    return f"{inner} ({href})"
            return inner
        return "".join(self._render_inline(child) for child in node.children)

    def _render_block(self, elem, lines: list[str], heading_levels: list[int]) -> None:
        """递归渲染块级元素，按文档顺序写入 lines。"""
        if isinstance(elem, Comment):
            return
        if isinstance(elem, NavigableString):
            text = self._normalize_inline_text(str(elem)).strip()
            if text:
                lines.append(text)
            return
        if not isinstance(elem, Tag):
            return

        name = elem.name
        if name in _RENDER_SKIP_TAGS or name in ("table", "hr"):
            return
        if name in ("img", "a", "br"):
            text = self._render_inline(elem)
            text = re.sub(r"[ \t]+", " ", text)
            text = re.sub(r" *\n *", "\n", text).strip()
            if text:
                lines.append(text)
            return
        if name in _HEADING_TAGS:
            text = self._inline_text(elem)
            if text:
                level = int(name[1])
                heading_levels.append(level)
                lines.append(f"{'#' * level} {text}")
            return
        if name == "p":
            text = self._inline_text(elem)
            if text:
                lines.append(text)
            return
        if name in ("ul", "ol"):
            self._render_list(elem, lines, 0)
            return
        if name == "pre":
            text = elem.get_text().strip("\n")
            if text.strip():
                lines.append(text)
            return
        if name in ("dt", "dd"):
            text = self._inline_text(elem)
            if text:
                lines.append(text)
            return

        has_block_child = any(
            isinstance(child, Tag) and child.name in _BLOCK_TAGS
            for child in elem.children
        )
        if has_block_child:
            for child in elem.children:
                self._render_block(child, lines, heading_levels)
            return

        text = self._inline_text(elem)
        if text:
            lines.append(text)

    def _render_list(self, list_elem: Tag, lines: list[str], depth: int) -> None:
        """递归渲染列表，支持嵌套列表。"""
        for li in list_elem.find_all("li", recursive=False):
            parts: list[str] = []
            nested_lists: list[Tag] = []
            for child in li.children:
                if isinstance(child, Tag) and child.name in ("ul", "ol"):
                    nested_lists.append(child)
                else:
                    parts.append(self._render_inline(child))
            item_text = "".join(parts)
            item_text = re.sub(r"[ \t]+", " ", item_text)
            item_text = re.sub(r" *\n *", "\n", item_text).strip()
            if item_text:
                lines.append(f"{'  ' * depth}- {item_text}")
            for nested in nested_lists:
                self._render_list(nested, lines, depth + 1)

    def _pre_chunk_text(self, text: str) -> list[str]:
        """按配置的自然边界优先级预分块。"""
        cfg = self._pre_chunk_config
        if not cfg.enabled or len(text) <= cfg.chunk_chars:
            return [text]

        chunk_size = cfg.chunk_chars
        boundaries = cfg.boundaries

        chunks: list[str] = []
        pos = 0
        text_len = len(text)

        while pos < text_len:
            end = min(pos + chunk_size, text_len)

            if end < text_len:
                split_pos = self._find_split_pos(text, pos, end, boundaries)
                end = split_pos

            chunks.append(text[pos:end])

            if end >= text_len:
                break

            pos = end

        return [c for c in chunks if c.strip()]

    @staticmethod
    def _find_split_pos(
        text: str, start: int, end: int, boundaries: tuple[str, ...]
    ) -> int:
        """在 [start, end] 范围内找最佳切分点。"""
        mid = start + (end - start) // 2

        for sep in boundaries:
            if sep == "":
                return end

            search_region = text[mid:end]
            last_idx = search_region.rfind(sep)
            if last_idx != -1:
                return mid + last_idx + len(sep)

        return end

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 HTML 文件"""
        file_name = os.path.basename(file_path)

        try:
            file_sha256 = self._get_file_sha256(file_path)
            html_content = self._read_html_file(file_path)

            if not html_content.strip():
                self.logger.warning(f"[HtmlDataSource] 空文件: {file_name}")
                return []

            # 解析 HTML
            soup = BeautifulSoup(html_content, "lxml")

            # 移除非内容元素
            self._remove_non_content_elements(soup)

            # 提取正文容器
            content_elem = self._extract_main_content(soup)

            # 提取正文文本
            main_text, heading_level = self._element_to_text(content_elem)

            if not main_text:
                self.logger.warning(f"[HtmlDataSource] 无正文内容: {file_name}")
                return []

            # 提取表格
            table_texts: list[str] = []
            if self._include_tables:
                table_texts = self._extract_tables_from_soup(content_elem)

            # 合并文本
            full_text = main_text
            for tbl in table_texts:
                full_text += f"\n\n{tbl}"

            full_text = full_text.strip()
            if not full_text:
                return []

            # 预分块
            sub_texts = self._pre_chunk_text(full_text)

            docs: list[Document] = []
            for idx, chunk_text in enumerate(sub_texts):
                doc = Document(
                    text=chunk_text,
                    metadata={
                        FILE_NAME: file_name,
                        FILE_PATH: file_path,
                        FILE_SHA256: file_sha256,
                        SOURCE_REF_ID: file_sha256,
                        PAGE: idx + 1,
                        PAGE_INDEX: idx,
                        "heading_level": heading_level,
                    },
                )
                docs.append(doc)

            total_pages = len(docs)
            for doc in docs:
                doc.metadata[TOTAL_PAGES] = total_pages

            # 更新统计
            with self._stats_lock:
                self._stats["success_files"] += 1
                self._stats["total_pages"] += total_pages
                self._stats["total_tables"] += len(table_texts)

            self.logger.info(
                f"[HtmlDataSource] 读取成功 | file={file_name} | "
                f"pages={total_pages} | tables={len(table_texts)} | "
                f"sha256={file_sha256[:8]}..."
            )
            return docs

        except Exception as e:
            with self._stats_lock:
                self._stats["failed_files"] += 1

            self.logger.exception(
                f"[HtmlDataSource] 读取失败 | file={file_name} | error={e!s}",
            )
            return []

    def load_documents(self, reset_stats: bool = True) -> list[Document]:
        """加载目录下所有 HTML 文件（同步）"""
        self.logger.info(f"[HtmlDataSource] 开始加载目录: {self.folder_path}")

        html_files = []
        for root, _, files in os.walk(self.folder_path):
            for fname in files:
                if fname.lower().endswith((".html", ".htm")):
                    html_files.append(os.path.abspath(os.path.join(root, fname)))

        if not html_files:
            self.logger.warning(
                f"[HtmlDataSource] 目录中没有 HTML 文件: {self.folder_path}"
            )
            return []

        if reset_stats:
            with self._stats_lock:
                self._stats = {
                    "total_files": len(html_files),
                    "success_files": 0,
                    "failed_files": 0,
                    "total_pages": 0,
                    "total_tables": 0,
                }

        all_docs = []
        for file_path in html_files:
            docs = self._process_single_file(file_path)
            all_docs.extend(docs)

        with self._stats_lock:
            self.logger.info(
                f"[HtmlDataSource] 加载完成 | "
                f"总文件={self._stats['total_files']} | "
                f"成功={self._stats['success_files']} | "
                f"失败={self._stats['failed_files']} | "
                f"总页数={self._stats['total_pages']} | "
                f"总表格={self._stats['total_tables']} | "
                f"总Document={len(all_docs)}"
            )

        return all_docs

    def load_specific_files(
        self, file_paths: list[str], reset_stats: bool = True
    ) -> list[Document]:
        """加载指定的 HTML 文件列表，用于增量上传（同步）"""
        self.logger.info(f"[HtmlDataSource] 加载指定文件 count={len(file_paths)}")

        html_files = []
        for fp in file_paths:
            p = Path(fp).resolve()
            if p.exists() and p.suffix.lower() in (".html", ".htm"):
                html_files.append(str(p))
            else:
                self.logger.warning(f"[HtmlDataSource] 跳过非HTML/不存在文件: {fp}")

        if not html_files:
            return []

        if reset_stats:
            with self._stats_lock:
                self._stats = {
                    "total_files": len(html_files),
                    "success_files": 0,
                    "failed_files": 0,
                    "total_pages": 0,
                    "total_tables": 0,
                }

        all_docs = []
        for file_path in html_files:
            docs = self._process_single_file(file_path)
            all_docs.extend(docs)

        with self._stats_lock:
            self.logger.info(
                f"[HtmlDataSource] 指定文件加载完成 | "
                f"总文件={self._stats['total_files']} | "
                f"成功={self._stats['success_files']} | "
                f"失败={self._stats['failed_files']} | "
                f"总页数={self._stats['total_pages']} | "
                f"总表格={self._stats['total_tables']} | "
                f"总Document={len(all_docs)}"
            )

        return all_docs

    def get_stats(self) -> dict:
        """获取加载统计信息"""
        with self._stats_lock:
            return self._stats.copy()
