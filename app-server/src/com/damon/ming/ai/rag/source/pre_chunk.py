# app-server/src/com/damon/ming/ai/rag/source/pre_chunk.py
"""按自然边界预分块的公共工具。"""

from __future__ import annotations


def split_by_boundaries(
    text: str, chunk_chars: int, boundaries: tuple[str, ...]
) -> list[tuple[str, int]]:
    """按边界优先级将文本切分为若干块，返回 (块文本, 原文字符起始偏移) 列表。

    策略：按边界优先级依次尝试，找到第一个能切分的边界就切；
    空字符串 "" 作为兜底表示按固定长度硬切。空白块会被过滤。
    """
    chunks: list[tuple[str, int]] = []
    pos = 0
    text_len = len(text)

    while pos < text_len:
        end = min(pos + chunk_chars, text_len)
        if end < text_len:
            end = _find_split_pos(text, pos, end, boundaries)
        chunks.append((text[pos:end], pos))
        if end >= text_len:
            break
        pos = end

    return [chunk for chunk in chunks if chunk[0].strip()]


def _find_split_pos(
    text: str, start: int, end: int, boundaries: tuple[str, ...]
) -> int:
    """在 [start, end] 范围内找最佳切分点。

    搜索范围限定在后半区 [mid, end]，保证块大小不过小。
    按边界优先级依次尝试，返回找到的最右切分点 + 1（即下个块的起始）。
    """
    mid = start + (end - start) // 2

    for sep in boundaries:
        if sep == "":
            # 字符级兜底：在 end 处硬切
            return end

        search_region = text[mid:end]
        last_idx = search_region.rfind(sep)
        if last_idx != -1:
            return mid + last_idx + len(sep)

    return end
