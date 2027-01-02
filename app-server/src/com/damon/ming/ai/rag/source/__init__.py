# app-server/src/com/damon/ming/ai/rag/source/__init__.py
"""
数据源抽象层 —— 引擎懒注册 + 解析接口。

添加新数据源：
  1. 新建引擎类，继承 BaseDataSource
  2. 在 _ENGINE_MODULES 中登记引擎名 → 模块路径
  3. 使用 @register_engine("name") 装饰器
  4. 首次 resolve_source("name") 时才会 import 对应模块（触发注册）
"""

import importlib

from src.com.damon.ming.ai.rag.source.base import BaseDataSource
from src.com.damon.ming.ai.rag.source.config import SourceConfig

# ── 引擎注册表（必须在实现类 import 之前定义）──────────────────────
_name_to_class: dict[str, type[BaseDataSource]] = {}

# 引擎名 → 模块路径；首次 resolve 时按需 import，避免启动期加载全部重型依赖
_ENGINE_MODULES: dict[str, str] = {
    "csv": "src.com.damon.ming.ai.rag.source.csv.csv_data_source",
    "docx": "src.com.damon.ming.ai.rag.source.office.docx.doc_data_source",
    "html": "src.com.damon.ming.ai.rag.source.text.html_data_source",
    "image": "src.com.damon.ming.ai.rag.source.image.image_data_source",
    "md": "src.com.damon.ming.ai.rag.source.text.markdown_data_source",
    "pdf": "src.com.damon.ming.ai.rag.source.pdf.pdf_data_source",
    "pptx": "src.com.damon.ming.ai.rag.source.office.pptx.pptx_data_source",
    "text": "src.com.damon.ming.ai.rag.source.text.text_data_source",
    "xlsx": "src.com.damon.ming.ai.rag.source.office.xlsx.xlsx_data_source",
}


def register_engine(name: str):
    """数据源引擎注册装饰器。

    使用方式：
        @register_engine("pdf")
        class LocalPDFDataSource(BaseDataSource):
            ...

    装饰时校验继承关系并加入注册表。
    """

    def decorator(cls: type[BaseDataSource]):
        if not issubclass(cls, BaseDataSource):
            raise TypeError(
                f"{cls.__name__} 必须继承 BaseDataSource 才能注册为数据源引擎"
            )
        if name in _name_to_class:
            raise ValueError(f"数据源引擎重复注册: '{name}'")
        _name_to_class[name] = cls
        return cls

    return decorator


def resolve_source(engine: str) -> type[BaseDataSource]:
    """根据引擎名解析数据源实现类（首次命中时按需加载模块）。"""
    if engine not in _name_to_class:
        module_path = _ENGINE_MODULES.get(engine)
        if module_path is None:
            raise ValueError(
                f"未知数据源引擎: '{engine}'，可用引擎: {list(_ENGINE_MODULES.keys())}"
            )
        importlib.import_module(module_path)
    if engine not in _name_to_class:
        raise ValueError(f"模块 {module_path} 已加载，但未注册引擎 '{engine}'")
    return _name_to_class[engine]


def list_engines() -> list[str]:
    """列出所有已声明的数据源引擎名（不触发模块加载）。"""
    return list(_ENGINE_MODULES.keys())


__all__ = [
    "BaseDataSource",
    "SourceConfig",
    "list_engines",
    "register_engine",
    "resolve_source",
]
