# app-server/src/com/damon/ming/ai/rag/source/common/markdown_style.py
"""清除 Markdown 字符级样式标记（加粗/斜体/删除线），保留结构语法。

pymupdf4llm 等解析器会把 PDF 中的粗体、斜体、删除线文字转换为
**bold** / *italic* / ~~strike~~ 标记。这类标记对 embedding 与 BM25
检索是噪声（稀释语义 token、污染词频统计），与 DOCX 等纯文本路径
行为不一致，入库前统一清除。

仅清除字符级样式，保留结构性语法：
  - 标题 #~###### 前缀
  - 表格 | ... | 与分隔行
  - 列表 - / * / 1. 行首标记

误伤防护：
  - 行内代码 `code` 中的符号受保护；
  - `_` 仅识别为词边界处的样式标记（snake_case_name 不受影响）；
  - 样式内容不含换行、不以标记符号开头/结尾（a*b*c*d 连续星号不受影响）；
  - 未闭合的孤立标记原样保留。
"""

import re

# 加粗：**bold**、__bold__。
# 前置断言排除 ASCII 标识符字符（a**b 不算样式）与 * 本身（避免 ** 被
# * 抢先部分匹配）；不排除中文等 Unicode 字符（\w 在 Python 匹配汉字，
# 若用 \w 会导致 中文**加粗** 无法识别）。
_BOLD_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_*])((?:\*\*|__))(?!\s)([^*_\n]+?(?<![*_]))\1"
)

# 斜体/下划线：*italic* 与 _italic_。
# `_` 版本要求开启标记位于行首或空白后（词内下划线如 snake_case 不算样式）；
# `*` 版本允许紧跟中文等非标点字符（中文文本无词边界，如 中文*斜体*结尾）。
_ITALIC_STAR_PATTERN = re.compile(r"(?<![A-Za-z0-9_*])(\*)(?!\s)([^*\n]+?(?<![*\s]))\1")
_ITALIC_UNDERSCORE_PATTERN = re.compile(
    r"(?:(?<=^)|(?<=\s))(_)(?!\s)([^_\n]+?(?<![_\s]))\1"
)

# 删除线：~~strike~~
_STRIKE_PATTERN = re.compile(r"(?<![A-Za-z0-9_~])(~~)(?!\s)([^~\n]+?(?<!~))\1")

# 高亮：==text==（部分解析器输出）
_HIGHLIGHT_PATTERN = re.compile(r"==(?!\s)([^=\n]+?)(?<!\s)==")

# 行内代码 `code`：其中的 * _ ~ 是代码本身，不视为样式标记
_INLINE_CODE_PATTERN = re.compile(r"`[^`\n]*`")


def strip_inline_styles(text: str) -> str:
    """清除文本中的行内样式标记（加粗/斜体/删除线/高亮），保留结构语法。

    行内代码（`...`）受保护，其中的符号不会被当作样式标记清除。
    未闭合的孤立标记（如单独的 *）原样保留，避免误删正文符号。
    """
    if not text:
        return text

    # 保护行内代码：替换为占位符，样式清除后还原
    codes: list[str] = []

    def _protect(match: re.Match[str]) -> str:
        codes.append(match.group(0))
        return f"\x00CODE{len(codes) - 1}\x00"

    text = _INLINE_CODE_PATTERN.sub(_protect, text)

    # 先清除加粗（** 优先于 * 匹配），再清除斜体、删除线、高亮
    text = _BOLD_PATTERN.sub(r"\2", text)
    text = _ITALIC_STAR_PATTERN.sub(r"\2", text)
    text = _ITALIC_UNDERSCORE_PATTERN.sub(r"\2", text)
    text = _STRIKE_PATTERN.sub(r"\2", text)
    text = _HIGHLIGHT_PATTERN.sub(r"\1", text)

    # 还原行内代码
    for idx, code in enumerate(codes):
        text = text.replace(f"\x00CODE{idx}\x00", code)

    return text
