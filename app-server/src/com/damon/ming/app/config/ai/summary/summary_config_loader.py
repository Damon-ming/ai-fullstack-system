"""读取并缓存应用侧摘要 YAML 配置。"""

from pathlib import Path
from typing import Any

from src.com.damon.ming.utils.yaml_loader import load_yaml


class SummaryConfigLoader:
    def __init__(self) -> None:
        self._config_path = Path(__file__).resolve().parent / "summary-config.yaml"
        self._config: dict[str, Any] | None = None

    def load(self) -> int:
        if self._config is None:
            self._config = load_yaml(self._config_path)
        max_summary_token = self._config.get("max_summary_token")
        if type(max_summary_token) is not int or not 0 < max_summary_token <= 4096:
            raise ValueError("summary.max_summary_token 必须是 1 到 4096 之间的整数")
        return max_summary_token
