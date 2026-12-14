# app-server/src/com/damon/ming/ai/rag/embedding/BaseEmbeddingService.py
"""
Embedding 服务接口，只定义上层需要的向量化能力。

模型参数和文本预处理由具体实现与输入策略处理。
"""

from abc import ABC, abstractmethod
from typing import Any

from src.com.damon.ming.ai.rag.embedding.params import EmbeddingParams


class BaseEmbeddingService(ABC):
    """Embedding 服务抽象基类，用于文本向量化。"""

    def __init__(self, params: EmbeddingParams) -> None:
        self.params = params

    @property
    @abstractmethod
    def max_document_tokens(self) -> int:
        """扣除 tokenizer 特殊 token 和前缀后，单个文档块可用的 token 数。"""
        ...

    @property
    def dimension(self) -> int:
        """获取模型输出向量的维度。"""
        return self.params.dimension

    def get_tokenizer(self) -> Any | None:
        """返回模型实际使用的 tokenizer；无法提供时返回 None。"""
        return None

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """向量化查询文本。"""
        ...

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """按输入顺序向量化文档文本。"""
        ...

    @abstractmethod
    def get_model_info(self) -> dict:
        """获取模型信息（用于监控和调试）"""
        ...


# 引擎注册表（类定义之后）
_name_to_class: dict[str, type[BaseEmbeddingService]] = {}


def register_engine(name: str) -> callable:
    """注册 embedding 引擎实现，用于运行时按名称解析。"""

    def decorator(cls: type[BaseEmbeddingService]) -> type[BaseEmbeddingService]:
        if name in _name_to_class:
            raise ValueError(f"Embedding 引擎 '{name}' 已注册")
        _name_to_class[name] = cls
        return cls

    return decorator


def resolve_engine(engine: str) -> type[BaseEmbeddingService]:
    """根据引擎名称解析实现，未注册的引擎明确报错。"""
    if engine not in _name_to_class:
        available = list(_name_to_class.keys())
        raise ValueError(f"未知 embedding 引擎: '{engine}'. 可用: {available}")
    return _name_to_class[engine]


def list_engines() -> list[str]:
    """列出所有已注册的引擎名称。"""
    return list(_name_to_class.keys())
