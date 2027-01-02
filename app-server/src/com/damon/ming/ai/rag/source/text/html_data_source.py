# app-server/src/com/damon/ming/ai/rag/source/text/html_data_source.py
"""
HTML 数据源 —— 纯同步实现，线程编排由上层 RagChoreographer 负责。

使用 BeautifulSoup (lxml) 解析 HTML 文件，提取正文内容。

工业级特性：
  - 智能正文提取：移除 script/style/nav/footer/aside 等非内容元素，
    优先从 article/main/role=main 等语义标签提取正文
  - 标题层级保留：识别 h1~h6，将标题层级写入 metadata
  - 链接保留：将超链接文本和 URL 组合为 "文本 (URL)" 格式
  - 表格提取：HTML 表格格式化为 Markdown 表格
  - 列表序号保留：ol 输出 "1. " 序号，ul 输出 "- "（支持 ol@start / li@value）
  - 表单控件过滤：form 内的 input/select/textarea/button/option 不提取
    （控件的选项/预填/按钮文字是交互残留），仅保留 label/legend 等说明文本

可配置项由 DataSourceManager 注入：
  - html.include_links: 是否保留超链接 URL
  - html.include_tables: 是否提取 HTML 表格
  - html.image_prefix: 图片占位标记词，产出 "[{image_prefix}: {alt}]"；
    随模型语言调整，留空则不输出图片占位
  - html.nested_table_owner_label: 嵌套表格"归属"列的列头文案，
    随模型语言调整，空串则归属列列头渲染为空单元格

page 语义：整个 HTML 文件为一页（PAGE=1）。
"""

import os
import re
from typing import TYPE_CHECKING

from llama_index.core import Document

if TYPE_CHECKING:
    from bs4 import BeautifulSoup, Tag

from src.com.damon.ming.ai.metadata_keys import (
    FILE_NAME,
    FILE_PATH,
    FILE_SHA256,
    PAGE,
    SOURCE_REF_ID,
    TOTAL_PAGES,
)
from src.com.damon.ming.ai.rag.source import register_engine
from src.com.damon.ming.ai.rag.source.base import LocalDirectoryDataSource
from src.com.damon.ming.ai.rag.source.common.markdown_table import format_markdown_table
from src.com.damon.ming.ai.rag.source.params import HtmlSourceParams
from src.com.damon.ming.utils.text_decode import decode_text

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

# 表单交互控件标签：位于 form 内时不提取（控件的选项/预填/按钮文字是交互残留，
# 不是正文）；label/legend 不在此列，作为字段说明保留。
_FORM_CONTROL_TAGS = frozenset(
    ["input", "select", "textarea", "button", "option", "optgroup"]
)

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
class LocalHtmlDataSource(LocalDirectoryDataSource):
    """HTML 文件加载实现，同步处理。

    上层 RagChoreographer 使用 asyncio.to_thread 或 ThreadPoolExecutor
    将本类的调用提交到线程池，本类不感知线程环境。
    """

    _log_tag = "HtmlDataSource"
    _logger_name = "LocalHtmlDataSource"
    _extensions = (".html", ".htm")
    _skip_warning = "跳过非HTML/不存在文件"
    _extra_stats = (("total_pages", 0), ("total_tables", 0))
    _summary_fields = (("total_pages", "总页数"), ("total_tables", "总表格"))

    def __init__(
        self,
        folder_path: str,
        params: HtmlSourceParams,
    ):
        super().__init__(folder_path)

        self._include_links = params.include_links
        self._include_tables = params.include_tables
        self._image_prefix = params.image_prefix or ""
        self._nested_table_owner_label = params.nested_table_owner_label or ""

    def _read_html_file(self, file_path: str) -> str:
        """按 UTF-8 → GB18030 解码 HTML；解码失败由单文件处理逻辑记录为失败。"""
        with open(file_path, "rb") as f:
            return decode_text(f.read())

    @staticmethod
    def _inside_form(elem: "Tag") -> bool:
        """判断元素是否位于 form 内（含嵌套 form 的任意深度）。"""
        from bs4 import Tag

        for parent in elem.parents:
            if not isinstance(parent, Tag):
                continue
            if parent.name == "form":
                return True
        return False

    @staticmethod
    def _is_within_main_content(elem: "Tag") -> bool:
        """判断元素是否位于正文容器内（用于保留 article 内部的 header）。"""
        from bs4 import Tag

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
    def _remove_non_content_elements(cls, soup: "BeautifulSoup") -> None:
        """移除非内容元素（script, style, nav, footer 等）。

        正文容器内的 header 保留（常见于 article > header > h1）。
        """
        from bs4 import Comment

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
    def _extract_main_content(soup: "BeautifulSoup") -> "Tag":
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

    def _extract_tables_from_soup(self, content_elem: "Tag") -> list[str]:
        """从 HTML 元素中提取表格，格式化为 Markdown 表格。

        顶层表格逐行渲染；单元格内嵌套的表格独立渲染为额外表格块，
        追加在父表格之后，并带"归属"列标明它在外层表格中的行列位置
        （与 DOCX 的 _render_table_recursive 语义一致）。
        """

        tables: list[str] = []
        for table_elem in content_elem.find_all("table"):
            # 只渲染顶层表格；嵌套表格由父表递归渲染时单独输出
            if table_elem.find_parent("table") is not None:
                continue
            tables.append(self._render_html_table(table_elem))
        return [t for t in tables if t]

    def _render_html_table(self, table_elem: "Tag", context: str = "") -> str:
        """渲染单个 HTML 表格为 Markdown；嵌套表格独立成块追加在父表格后。

        嵌套表格不塞进单元格（否则单元格里的 | 与换行会被转义成不可读文本），
        而是收集到 extra_blocks，在父表格渲染完成后追加；此时该子表在外层
        表格中的位置已不可见，故用 context 累积的"归属"列补回（行头·列头）。

        Args:
            table_elem: HTML <table> 元素
            context: 归属上下文（如 "East·Q1"），非空时给当前表格加"归属"列。
                     顶层表格传 ""，嵌套表格传父级累积的归属链。

        Returns:
            Markdown 表格文本；无有效数据行时返回 ""。
        """
        from bs4 import Tag

        rows: list[list[str]] = []
        row_cell_elems: list[list[Tag]] = []
        extra_blocks: list[str] = []

        # Pass 1：只收集属于当前表格的行（排除嵌套表格内的 tr）。
        # 单元格文本剔除嵌套表格内容——子表随后独立成块输出，避免重复。
        for tr in table_elem.find_all("tr"):
            if tr.find_parent("table") is not table_elem:
                continue
            cells = tr.find_all(["th", "td"], recursive=False)
            if not cells:
                continue
            rows.append([self._cell_text(cell) for cell in cells])
            row_cell_elems.append(cells)

        if not rows:
            return ""

        header_texts = rows[0]

        # Pass 2：嵌套表格独立渲染，计算归属上下文（context + 行头 + 列头）
        for r_idx, row_cells in enumerate(rows):
            for c_idx, cell_el in enumerate(row_cell_elems[r_idx]):
                for child in cell_el.children:
                    if not (isinstance(child, Tag) and child.name == "table"):
                        continue
                    parts: list[str] = []
                    if context:
                        parts.append(context)
                    # 行头：同行第一列（当前列不是第一列时）
                    if c_idx > 0 and row_cells[0]:
                        parts.append(row_cells[0])
                    # 列头：首行同列（当前行不是第一行时）
                    if r_idx > 0 and c_idx < len(header_texts) and header_texts[c_idx]:
                        parts.append(header_texts[c_idx])
                    nested_md = self._render_html_table(child, "·".join(parts))
                    if nested_md:
                        extra_blocks.append(nested_md)

        # 有归属上下文时给当前表格加"归属"列
        if context:
            rows[0].insert(0, self._nested_table_owner_label)
            for i in range(1, len(rows)):
                rows[i].insert(0, context)

        table_md = format_markdown_table(rows[0], rows[1:])
        if extra_blocks:
            table_md += "\n\n" + "\n\n".join(extra_blocks)
        return table_md

    @staticmethod
    def _cell_text(cell: "Tag") -> str:
        """单元格自身文本；嵌套表格内的文字不并入（子表独立成块输出）。

        无嵌套表格时走 get_text(strip=True) 快路径（保持原有拼接口径）；
        有嵌套表格时逐个文本节点判断归属——向上找到当前单元格前若先遇到
        <table>，说明该文字属于嵌套表格，跳过。
        """
        from bs4 import Tag

        if cell.find("table") is None:
            return cell.get_text(strip=True)

        parts: list[str] = []
        for node in cell.find_all(string=True):
            for parent in node.parents:
                if parent is cell:
                    text = str(node).strip()
                    if text:
                        parts.append(text)
                    break
                if isinstance(parent, Tag) and parent.name == "table":
                    break
        return "".join(parts)

    def _element_to_text(self, elem: "Tag") -> tuple[str, int | None]:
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

    @staticmethod
    def _trim_around_line_breaks(text: str) -> str:
        """去掉换行两侧的空格/制表符，等价于 "[ \\t]*\\n[ \\t]*" → "\\n"。

        不用正则实现：`X*\\nX*` 这类"量词 + 换行 + 量词"结构在同一行内出现
        连续空白时，引擎会在每个起始位置贪婪吃掉空白再失败回退，最坏是
        超线性复杂度。按行切分逐行去首尾空白再拼回是严格的 O(n)。
        """
        if "\n" not in text:
            return text
        return "\n".join(line.strip(" \t") for line in text.split("\n"))

    def _inline_text(self, elem: "Tag") -> str:
        """提取元素的内联文本，处理链接、图片和换行。"""
        text = "".join(self._render_inline(child) for child in elem.children)
        text = re.sub(r"[ \t]+", " ", text)
        text = self._trim_around_line_breaks(text)
        return text.strip()

    def _render_inline(self, node) -> str:
        """递归渲染内联节点，避免父子节点重复收集文本。"""
        from bs4 import Comment, NavigableString, Tag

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
            if not alt:
                return ""
            if self._image_prefix:
                return f"[{self._image_prefix}: {alt}]"
            return f"[{alt}]"
        if name == "a":
            inner = self._inline_text(node)
            if not inner:
                return ""
            if self._include_links:
                href = (node.get("href") or "").strip()
                if href and href not in ("#", "javascript:void(0)"):
                    return f"{inner} ({href})"
            return inner
        # form 内的交互控件不提取（select/textarea/button 是内联元素，
        # 会走到这里；option 由父控件一并跳过，无需单列）
        if name in _FORM_CONTROL_TAGS and self._inside_form(node):
            return ""
        return "".join(self._render_inline(child) for child in node.children)

    def _render_block(self, elem, lines: list[str], heading_levels: list[int]) -> None:
        """递归渲染块级元素，按文档顺序写入 lines。"""
        from bs4 import Comment, NavigableString, Tag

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
        # form 内的交互控件不提取：input 的 value/placeholder、select 的选项、
        # textarea 的预填内容、button 的文字都是表单交互残留，不是正文；
        # 仅保留 label/legend 等说明文本（字段名本身有检索价值）。
        # 这些控件在正文里单独出现（无 form 包裹）时不受影响。
        if name in _FORM_CONTROL_TAGS and self._inside_form(elem):
            return
        if name in ("img", "a", "br"):
            text = self._render_inline(elem)
            text = re.sub(r"[ \t]+", " ", text)
            text = self._trim_around_line_breaks(text).strip()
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

    @staticmethod
    def _int_attr(elem: "Tag", name: str, default: int) -> int:
        """读取列表的整数属性（ol@start / li@value），非法值回退默认。"""
        raw = (elem.get(name) or "").strip()
        if not raw:
            return default
        try:
            return int(raw)
        except ValueError:
            return default

    def _render_list(self, list_elem: Tag, lines: list[str], depth: int) -> None:
        """递归渲染列表，支持嵌套列表。

        有序列表（ol）输出 "1. " / "2. " 序号，无序列表（ul）输出 "- "。
        序号必须在这里补回：HTML 的 ol 序号由浏览器按 li 位置自动渲染，
        DOM 文本里并不存在，直接用 get_text 会彻底丢失顺序语义。
        支持 ol@start 起始号与 li@value 改号（分段续编、法律条文常见）。
        """
        from bs4 import Tag

        ordered = list_elem.name == "ol"
        current = self._int_attr(list_elem, "start", 1) - 1
        for li in list_elem.find_all("li", recursive=False):
            if ordered:
                # li@value 覆盖当前序号，否则顺延
                value = self._int_attr(li, "value", 0)
                current = value if value else current + 1

            parts: list[str] = []
            nested_lists: list = []
            for child in li.children:
                if isinstance(child, Tag) and child.name in ("ul", "ol"):
                    nested_lists.append(child)
                else:
                    parts.append(self._render_inline(child))
            item_text = "".join(parts)
            item_text = re.sub(r"[ \t]+", " ", item_text)
            item_text = self._trim_around_line_breaks(item_text).strip()
            if item_text:
                marker = f"{current}. " if ordered else "- "
                lines.append(f"{'  ' * depth}{marker}{item_text}")
            for nested in nested_lists:
                self._render_list(nested, lines, depth + 1)

    def _process_single_file(self, file_path: str) -> list[Document]:
        """处理单个 HTML 文件"""
        file_name = os.path.basename(file_path)
        file_sha256 = self._get_file_sha256(file_path)
        html_content = self._read_html_file(file_path)

        if not html_content.strip():
            self.logger.warning(f"[HtmlDataSource] 空文件: {file_name}")
            return []

        # 解析 HTML（懒加载 bs4）
        from bs4 import BeautifulSoup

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

        docs = [
            Document(
                text=full_text,
                metadata={
                    FILE_NAME: file_name,
                    FILE_PATH: file_path,
                    FILE_SHA256: file_sha256,
                    SOURCE_REF_ID: file_sha256,
                    PAGE: 1,
                    TOTAL_PAGES: 1,
                    "heading_level": heading_level,
                },
            )
        ]

        self._stats["total_pages"] += 1
        self._stats["total_tables"] += len(table_texts)

        self.logger.info(
            f"[HtmlDataSource] 读取成功 | file={file_name} | "
            f"pages=1 | tables={len(table_texts)} | "
            f"sha256={file_sha256[:8]}..."
        )
        return docs
