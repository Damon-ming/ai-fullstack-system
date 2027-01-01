# app-server/src/com/damon/ming/ai/rag/source/office/common/anchor_label.py
"""元素锚点标签：宿主段落/行文本 → 定位用短摘要。

供 docx / xlsx 数据源生成 metadata[ELEMENT_ANCHORS] 的 label：
压缩空白 → 截断 ANCHOR_LABEL_MAX 字符 → 加省略号与中文引号。
明文短摘要供前端展示与模糊匹配，不做 hash/编码。
"""

# 锚点标签长度上限（字符）；20 字符足以让前端在页文本中唯一定位段落，
# 又不至于占用 metadata 容量
ANCHOR_LABEL_MAX = 20


def anchor_snippet(text: str | None) -> str:
    """文本 → 锚点标签：压缩空白、截断、加引号；空文本返回空串。"""
    snippet = " ".join((text or "").split())
    if not snippet:
        return ""
    if len(snippet) > ANCHOR_LABEL_MAX:
        snippet = snippet[:ANCHOR_LABEL_MAX] + "…"
    return f"“{snippet}”"
