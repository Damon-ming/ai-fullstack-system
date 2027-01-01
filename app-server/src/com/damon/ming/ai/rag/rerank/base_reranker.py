# app-server/src/com/damon/ming/ai/rag/rerank/base_reranker.py
"""
重排器抽象层 —— 纯技术模块，支持多种重排引擎。

提供：
  - BaseReranker:   重排器抽象基类，定义 rerank() 接口
  - RerankerParams: 纯数据类，参数由上层配置注入

配置由 AppInitializer 注入，manager 负责装配。

引擎注册表由各实现类通过 @register_reranker 自动注册。
"""

import threading
from abc import ABC, abstractmethod

from llama_index.core.schema import TextNode
from src.com.damon.ming.ai.rag.rerank.params import RerankerParams
from src.com.damon.ming.log import pin

logger = pin("BaseReranker")


def resolve_max_seq_len(model_name: str, configured: int) -> int:
    """业务配置的窗口上限不得超过模型架构支持的最大位置数。

    yaml 的 max_seq_len 是业务工作点（可小于官方上限做性能权衡）；
    超过模型 config.json 里 max_position_embeddings 时截断到官方值。
    config 缺少该字段时不做校验。
    """
    from transformers import AutoConfig

    max_token_len = getattr(
        AutoConfig.from_pretrained(model_name), "max_position_embeddings", None
    )
    if max_token_len is None or configured <= max_token_len:
        return configured
    logger.warning(
        "[Rerank] max_seq_len=%d 超过模型上限 %d，已按模型上限截断",
        configured,
        max_token_len,
    )
    return max_token_len


class BaseReranker(ABC):
    """重排抽象基类，所有 Reranker 实现遵循统一接口。"""

    def __init__(self, params: RerankerParams):
        self.params = params

    @abstractmethod
    def rerank(
        self,
        query: str,
        nodes: list[TextNode],
        cancel_event: threading.Event | None = None,
        *,
        top_k: int | None = None,
    ) -> list[TextNode]:
        """
        对候选文档进行重排序。

        :param query: 用户原始查询
        :param nodes: 召回得到的候选TextNode列表
        :param cancel_event: 协作取消信号。实现方应在循环中定期检查，
                            已设置时立即返回空列表（不写入任何分数）。
        :param top_k: 本轮最终保留数量；None 使用初始化配置。
        :return: 重排后的TextNode（在metadata写入重排分数 _rerank_score）
        """
