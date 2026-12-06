# app/config/system/system_config_loader.py
"""
系统级配置加载器 —— 跨模块共享的路径和基础设置。

各模块不再自行硬编码路径，统一从 app.state.config.system_config 读取。
"""

import os
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from src.com.damon.ming.app.config.env import get_data_dir, get_log_dir
from src.com.damon.ming.utils.yaml_loader import load_yaml


@dataclass(frozen=True, kw_only=True)
class SystemConfig:
    """系统级配置（纯数据类）。两类路径策略可省略，未配置时为空。"""

    corpus_dir: str  # 知识库语料目录绝对路径
    background_task_review_path: Path  # 后台清理 review 日志路径
    whitelist: Collection[str]  # 加密豁免路径前缀，未配置时为空集合
    public_paths: Collection[str]  # 免认证路径，精确匹配


class SystemConfigLoader:
    """从 YAML 加载系统级配置，并校验配置路径为绝对路径。

    Returns:
        SystemConfig: 路径已解析，whitelist 和 public_paths 已校验。
    """

    def __init__(self):
        self._config_dir = os.path.dirname(os.path.abspath(__file__))

    def load(self) -> SystemConfig:
        raw = self._read_yaml()
        data_dir = Path(get_data_dir())

        corpus_dir = raw.get("corpus_dir")
        if not corpus_dir:
            raise ValueError(f"系统配置中 corpus_dir 不能为空 | dir={self._config_dir}")
        corpus_dir = self._expand_path_variables(corpus_dir, data_dir, "corpus_dir")
        corpus_path = Path(corpus_dir).expanduser()
        if not corpus_path.is_absolute():
            raise ValueError("系统配置中 corpus_dir 展开后必须是绝对路径")
        corpus_dir = str(corpus_path.resolve())

        review_path = raw.get("background_task_review_path")
        if not isinstance(review_path, str) or not review_path.strip():
            raise ValueError("系统配置中 background_task_review_path 不能为空")
        review_path = self._expand_path_variables(
            review_path,
            data_dir,
            "background_task_review_path",
            log_dir=Path(get_log_dir()),
        )
        review_path = Path(review_path).expanduser()
        if not review_path.is_absolute():
            raise ValueError(
                "系统配置中 background_task_review_path 展开后必须是绝对路径"
            )
        review_path = review_path.resolve()

        whitelist = self._parse_whitelist(raw.get("whitelist"))
        public_paths = self._parse_public_paths(raw.get("public_paths"))

        return SystemConfig(
            corpus_dir=corpus_dir,
            background_task_review_path=review_path,
            whitelist=whitelist,
            public_paths=public_paths,
        )

    @staticmethod
    def _expand_path_variables(
        value: object,
        data_dir: Path,
        name: str,
        *,
        log_dir: Path | None = None,
    ) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"系统配置中 {name} 必须是非空字符串")
        expanded = value
        if log_dir is not None:
            expanded = expanded.replace("${DATA_DIR}${LOG_DIR}", str(log_dir))
        expanded = expanded.replace("${DATA_DIR}", str(data_dir))
        if "${" in expanded:
            raise ValueError(f"系统配置中 {name} 包含未解析的变量: {expanded}")
        return expanded

    def _parse_whitelist(self, raw: object) -> Collection[str]:
        """解析可选加密豁免白名单，未配置返回 {}，已配置时校验格式。"""
        if raw is None:
            return {}
        if not isinstance(raw, (list, tuple)):
            raise ValueError("系统配置中 whitelist 必须是列表")

        whitelist = tuple(str(item) for item in raw)
        invalid = [item for item in whitelist if not item.startswith("/")]
        if invalid:
            raise ValueError(
                f"系统配置中 whitelist 条目必须以 / 开头：{', '.join(invalid)}"
            )

        return whitelist

    def _parse_public_paths(self, raw: object) -> Collection[str]:
        """解析可选免认证路径，未配置返回空集合，路径采用精确匹配。"""
        if raw is None:
            return frozenset()
        if not isinstance(raw, (list, tuple)):
            raise TypeError("系统配置中 public_paths 必须是列表")

        public_paths = tuple(str(item) for item in raw)
        invalid = [item for item in public_paths if not item.startswith("/")]
        if invalid:
            raise ValueError(
                f"系统配置中 public_paths 条目必须以 / 开头：{', '.join(invalid)}"
            )

        return public_paths

    def _read_yaml(self) -> dict:
        return load_yaml(self._config_dir)
