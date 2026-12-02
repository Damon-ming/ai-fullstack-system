# app-server/src/com/damon/ming/app/config/env.py
"""环境变量读取入口 —— 集中应用配置的环境变量读取与解析。

本模块是环境变量名的唯一定义点：变量名字符串只在这里出现，
其他模块一律通过 getter 取用，避免同一变量名散落到多处后难以查找。

职责边界：
  - 读取环境变量并做必要的基础格式解析；业务校验仍由对应模块负责
    （MASTER_KEY 长度校验由 precheck 负责）
  - 密钥类（MASTER_KEY）用 getter 而非模块级常量，避免被广泛 import 后泄漏
  - DB_* / INFERENCE_* 也由本模块读取，YAML 合并和业务校验仍由各 loader 负责
"""

import ipaddress
import os
from pathlib import Path, PurePosixPath

# ── 变量名（集中定义，唯一出处）────────────────────────────────────────
_VAR_MASTER_KEY = "MASTER_KEY"
_VAR_APP_ENV = "APP_ENV"
_VAR_CORS_ORIGINS = "CORS_ORIGINS"
_VAR_LOG_LEVEL = "LOG_LEVEL"
_VAR_DB_PREFIX = "DB_"
_VAR_INFERENCE_SERVER = "INFERENCE_SERVER"
_VAR_INFERENCE_GATEWAY_URL = "INFERENCE_GATEWAY_URL"
_VAR_TRUSTED_PROXY_CIDRS = "TRUSTED_PROXY_CIDRS"
_VAR_MODEL_ROOT_DIR = "MODEL_ROOT_DIR"
_VAR_DATA_DIR = "DATA_DIR"
_VAR_LOG_DIR = "LOG_DIR"

# APP_ENV 取值
ENV_DEBUG = "debug"
ENV_RELEASE = "release"

# LOG_LEVEL 默认值
DEFAULT_LOG_LEVEL = "DEBUG"


def get_master_key() -> str:
    """加密主密钥（必填，无默认值）。

    读取后注入 encryption 模块派生 KEK；启动前由 precheck 校验长度。
    """
    return os.environ.get(_VAR_MASTER_KEY, "")


def get_app_env() -> str:
    """环境标志：debug / release（默认 debug，已归一化为小写）。"""
    return os.environ.get(_VAR_APP_ENV, ENV_DEBUG).lower()


def get_cors_origins() -> list[str]:
    """Release 模式 CORS 允许来源（逗号分隔），已去除空白项。"""
    raw = os.environ.get(_VAR_CORS_ORIGINS, "")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def get_log_level() -> str:
    """日志级别：DEBUG / INFO / WARNING / ERROR / CRITICAL。

    默认 DEBUG，已归一化为大写。未知值由调用方（log 模块）回退处理。
    """
    return os.environ.get(_VAR_LOG_LEVEL, DEFAULT_LOG_LEVEL).upper()


def get_model_root_dir() -> str:
    """本地 AI 模型统一存储根目录（必填）。"""
    value = os.environ.get(_VAR_MODEL_ROOT_DIR)
    if value is None or not value.strip():
        raise ValueError(f"环境变量 {_VAR_MODEL_ROOT_DIR} 不能为空")
    return str(Path(value).expanduser().resolve())


def get_data_dir() -> str:
    """宿主机持久化数据根目录；该路径由 Compose 同路径挂载进 app-server。"""
    value = os.environ.get(_VAR_DATA_DIR)
    if value is None or not value.strip():
        raise ValueError(f"环境变量 {_VAR_DATA_DIR} 不能为空")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError(f"环境变量 {_VAR_DATA_DIR} 必须是绝对路径")
    return str(path.resolve())


def get_log_dir() -> str:
    """日志目录：DATA_DIR 拼接以 / 开头的 LOG_DIR 路径后缀。"""
    value = os.environ.get(_VAR_LOG_DIR)
    if value is None or not value.strip():
        raise ValueError(f"环境变量 {_VAR_LOG_DIR} 不能为空")
    suffix = value.strip()
    suffix_path = PurePosixPath(suffix)
    if (
        not suffix.startswith("/")
        or suffix.startswith("//")
        or suffix == "/"
        or ".." in suffix_path.parts
    ):
        raise ValueError(f"环境变量 {_VAR_LOG_DIR} 必须是以 / 开头的数据目录后缀")
    return str((Path(get_data_dir()) / Path(*suffix_path.parts[1:])).resolve())


def get_trusted_proxy_networks() -> tuple[
    ipaddress.IPv4Network | ipaddress.IPv6Network, ...
]:
    """可信反向代理网段，逗号分隔；未设置时仅信任本机回环地址。"""
    raw = os.environ.get(_VAR_TRUSTED_PROXY_CIDRS, "127.0.0.1/32,::1/128")
    values = [value.strip() for value in raw.split(",") if value.strip()]
    if not values:
        raise ValueError(f"环境变量 {_VAR_TRUSTED_PROXY_CIDRS} 不能为空")

    networks = tuple(ipaddress.ip_network(value, strict=False) for value in values)
    if any(network.prefixlen == 0 for network in networks):
        raise ValueError(f"环境变量 {_VAR_TRUSTED_PROXY_CIDRS} 不允许配置全地址网段")
    return networks


def get_db_override(field: str) -> str | None:
    """读取 DB_ + 字段名大写的覆盖值，未设置返回 None，保留空字符串供 loader 校验。"""
    return os.environ.get(f"{_VAR_DB_PREFIX}{field.upper()}")


def get_required_db_env_values() -> dict[str, str | None]:
    """读取启动预检所需的数据库变量，保留变量名供调用方报告缺失项。"""
    return {
        f"{_VAR_DB_PREFIX}{field.upper()}": get_db_override(field)
        for field in ("name", "user", "password")
    }


def get_inference_server() -> str:
    """推理后端类型；未设置或为空时使用 vllm，与 Compose 默认值一致。"""
    value = os.environ.get(_VAR_INFERENCE_SERVER, "").strip()
    return value or "vllm"


def get_inference_gateway_url() -> str:
    """推理网关地址，必填，无默认值。"""
    value = os.environ.get(_VAR_INFERENCE_GATEWAY_URL)
    if not value or not value.strip():
        raise ValueError(f"环境变量 {_VAR_INFERENCE_GATEWAY_URL} 未设置或为空")
    return value
