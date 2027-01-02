# app-server/src/com/damon/ming/ai/rag/spliter/semantic_splitter.py
"""语义分块器 —— 面向无标题扁平文本的句子级语义切分。

适用场景：txt / 无 Markdown 标题的文档。此类文档经
MarkdownNodeParser 后只有一个整篇 section，TokenTextSplitter 按
token 硬切会把话题切在句中，chunk 语义不纯、embedding 质量差。

本模块先按句子边界切分，计算相邻句 embedding 余弦相似度，在相似度
低于阈值处断开（视为话题切换点），再把语义段贪心合并到 chunk 大小
预算内。只影响索引侧分块质量；检索、重排、向量库 schema 均不变。

与 TokenTextSplitter 的差异：产出的相邻 chunk 不重叠
（RECONSTRUCTION_SKIP_CHARS 为 0），chunk 边界由语义决定而非 token 数。
"""

import math
import re
from collections.abc import Callable

from llama_index.core import Document
from llama_index.core.node_parser import TokenTextSplitter
from llama_index.core.schema import TextNode
from src.com.damon.ming.log import pin

# 句子终止符：中文标点 + 换行 + 英文 ". " 后空白。
# 英文句点要求后随空白，避免把小数（3.14）和缩写（Mr.）误切。
_SENTENCE_END_RE = re.compile(r"[。！？!?；;…]+|\n+|(?<=[.!?])\s+")


class SemanticSplitter:
    """句子级语义分块器。

    Args:
        embed_documents: 文档侧 embedding 入口（同步，内部自行分批），
            与 chunk 入库使用同一实现，保证相似度空间一致。
        count_tokens: token 计数函数（含 tokenizer 异常回退）。
        similarity_threshold: 相邻句余弦相似度低于该值视为切分点，(0, 1)。
        max_sentences: 单个 section 的句子数上限，超过则放弃语义切分
            回退 token 硬切（控制索引耗时）。
    """

    def __init__(
        self,
        embed_documents: Callable[[list[str]], list[list[float]]],
        count_tokens: Callable[[str], int],
        similarity_threshold: float,
        max_sentences: int,
    ) -> None:
        if not 0.0 < similarity_threshold < 1.0:
            raise ValueError("semantic_split_threshold 必须在 (0, 1) 区间")
        if type(max_sentences) is not int or max_sentences <= 0:
            raise ValueError("semantic_max_sentences 必须是正整数")
        self._embed_documents = embed_documents
        self._count_tokens = count_tokens
        self._threshold = similarity_threshold
        self._max_sentences = max_sentences
        self.logger = pin("SemanticSplitter")

    @staticmethod
    def _split_sentences(text: str) -> list[tuple[int, int, str]]:
        """按终止符切句，返回 [(char_start, char_end, sentence_text)]。

        句子区间连续覆盖原文（含终止符本身），纯空白片段被丢弃；
        chunk 按句子区间切片取原文，因此偏移与原文严格对齐。
        """
        sentences: list[tuple[int, int, str]] = []
        start = 0
        for match in _SENTENCE_END_RE.finditer(text):
            end = match.end()
            segment = text[start:end]
            if segment.strip():
                sentences.append((start, end, segment))
            start = end
        if start < len(text):
            segment = text[start:]
            if segment.strip():
                sentences.append((start, len(text), segment))
        return sentences

    @staticmethod
    def _cosine(a: list[float], b: list[float], norm_a: float, norm_b: float) -> float:
        if math.isclose(norm_a, 0.0, rel_tol=1e-09, abs_tol=1e-09) or math.isclose(
            norm_b, 0.0, rel_tol=1e-09, abs_tol=1e-09
        ):
            return 0.0
        return sum(x * y for x, y in zip(a, b)) / (norm_a * norm_b)

    @staticmethod
    def _norm(vec: list[float]) -> float:
        return math.sqrt(sum(x * x for x in vec))

    def split(
        self,
        text: str,
        limit: int,
        token_splitter: TokenTextSplitter,
    ) -> list[TextNode] | None:
        """对单个 section 文本做语义分块。

        Args:
            text: section 原文。
            limit: chunk token 上限（与 token_splitter 的 chunk_size 一致）。
            token_splitter: 兜底切分器，用于单句超限或估算误差的回退。

        Returns:
            TextNode 列表（start_char_idx/end_char_idx 相对 text）；
            无法语义分块时返回 None，由调用方回退 token 硬切。
        """
        sentences = self._split_sentences(text)
        if len(sentences) < 2:
            return None
        if len(sentences) > self._max_sentences:
            self.logger.warning(
                "[SemanticSplitter] 句子数 %d 超过上限 %d，回退 token 切分",
                len(sentences),
                self._max_sentences,
            )
            return None

        sentence_texts = [s[2] for s in sentences]
        try:
            embeddings = self._embed_documents(sentence_texts)
        except Exception:
            self.logger.exception(
                "[SemanticSplitter] 句子 embedding 失败，回退 token 切分"
            )
            return None
        if len(embeddings) != len(sentences):
            self.logger.warning(
                "[SemanticSplitter] embedding 数量不一致 | expected=%d | got=%d，"
                "回退 token 切分",
                len(sentences),
                len(embeddings),
            )
            return None

        norms = [self._norm(e) for e in embeddings]

        # 相邻句相似度低于阈值 → 话题切换点
        groups: list[tuple[int, int]] = []
        group_start = 0
        for i in range(len(sentences) - 1):
            sim = self._cosine(embeddings[i], embeddings[i + 1], norms[i], norms[i + 1])
            if sim < self._threshold:
                groups.append((group_start, i + 1))
                group_start = i + 1
        groups.append((group_start, len(sentences)))

        sentence_tokens = [self._count_tokens(s[2]) for s in sentences]

        nodes: list[TextNode] = []
        for group_start, group_end in groups:
            self._pack_group(
                text,
                sentences,
                sentence_tokens,
                group_start,
                group_end,
                limit,
                token_splitter,
                nodes,
            )

        self.logger.info(
            "[SemanticSplitter] 分块完成 | sentences=%d | groups=%d | chunks=%d",
            len(sentences),
            len(groups),
            len(nodes),
        )
        return nodes or None

    def _pack_group(
        self,
        text: str,
        sentences: list[tuple[int, int, str]],
        sentence_tokens: list[int],
        group_start: int,
        group_end: int,
        limit: int,
        token_splitter: TokenTextSplitter,
        out: list[TextNode],
    ) -> None:
        """把一个语义段内的句子贪心合并为不超过 limit 的 chunk。"""
        i = group_start
        while i < group_end:
            j = i
            total = 0
            # 至少装一句；句 token 计数按句求和，与拼接后整体计数存在
            # 少量偏差，由 _emit_range 的二次校验兜底。
            while j < group_end:
                next_tokens = sentence_tokens[j]
                if j > i and total + next_tokens > limit:
                    break
                total += next_tokens
                j += 1
            self._emit_range(text, sentences, i, j, limit, token_splitter, out)
            i = j

    def _emit_range(
        self,
        text: str,
        sentences: list[tuple[int, int, str]],
        start_idx: int,
        end_idx: int,
        limit: int,
        token_splitter: TokenTextSplitter,
        out: list[TextNode],
    ) -> None:
        """把 sentences[start_idx:end_idx] 对应的原文区间产出为 chunk。"""
        char_start = sentences[start_idx][0]
        char_end = sentences[end_idx - 1][1]
        chunk_text = text[char_start:char_end]
        if not chunk_text.strip():
            return

        # 句 token 求和是估算，拼接后 BPE 边界可能让实际计数略超 limit；
        # 单句本身超限时同样落到这里。统一回退 token 硬切保证上限。
        actual_tokens = self._count_tokens(chunk_text)
        if actual_tokens > limit:
            self.logger.warning(
                "[SemanticSplitter] 合并后 chunk 超限，回退 token 硬切 | "
                "tokens=%d | limit=%d | char_range=[%d, %d)",
                actual_tokens,
                limit,
                char_start,
                char_end,
            )
            for node in token_splitter.get_nodes_from_documents(
                [Document(text=chunk_text)]
            ):
                node.start_char_idx = char_start + (node.start_char_idx or 0)
                node.end_char_idx = char_start + (node.end_char_idx or len(node.text))
                out.append(node)
            return

        node = TextNode(text=chunk_text)
        node.start_char_idx = char_start
        node.end_char_idx = char_end
        out.append(node)
