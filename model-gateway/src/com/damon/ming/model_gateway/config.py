"""model-gateway 的 YAML 配置读取和结构校验。"""

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import yaml


@dataclass(frozen=True, kw_only=True)
class GatewayConfig:
    """启动时加载的路由表和模型配置。"""

    routes: dict[str, dict[str, str]]
    models: dict[str, dict[str, int]]


def load_gateway_config(
    config_path: str,
    model_config_path: str,
) -> GatewayConfig:
    """读取并校验网关路由配置和模型元数据。"""
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"网关配置文件不存在: {config_path}")

    with open(config_path, "r", encoding="utf-8") as config_file:
        cfg = yaml.safe_load(config_file)

    if not isinstance(cfg, dict):
        raise TypeError(f"配置格式错误，根节点必须是映射: {config_path}")

    routes = cfg.get("routes")
    if not isinstance(routes, dict) or not routes:
        raise ValueError(f"配置格式错误，缺少 routes: {config_path}")

    if not os.path.exists(model_config_path):
        raise FileNotFoundError(f"模型配置文件不存在: {model_config_path}")
    with open(model_config_path, "r", encoding="utf-8") as config_file:
        model_cfg = yaml.safe_load(config_file)

    if not isinstance(model_cfg, dict):
        raise TypeError(f"模型配置格式错误，根节点必须是映射: {model_config_path}")

    models = model_cfg.get("models")
    if not isinstance(models, dict) or not models:
        raise ValueError(f"模型配置格式错误，缺少 models: {model_config_path}")

    loaded_models: dict[str, dict[str, int]] = {}
    for model_name, model_config in models.items():
        if not isinstance(model_name, str) or not model_name.strip():
            raise ValueError("models 中的模型名称必须是非空字符串")
        if not isinstance(model_config, dict):
            raise TypeError(f"models.{model_name} 必须是映射")

        max_model_len = model_config.get("max_model_len")
        if type(max_model_len) is not int or max_model_len < 2:
            raise ValueError(
                f"models.{model_name}.max_model_len 必须是大于等于 2 的整数"
            )

        loaded_model = {"max_model_len": max_model_len}
        if "dimension" in model_config:
            dimension = model_config["dimension"]
            if type(dimension) is not int or dimension <= 0:
                raise ValueError(f"models.{model_name}.dimension 必须是正整数")
            loaded_model["dimension"] = dimension
        loaded_models[model_name] = loaded_model

    loaded_routes: dict[str, dict[str, str]] = {}
    for route_index, (api_key, route_config) in enumerate(routes.items(), start=1):
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("路由配置中的 api_key 必须是非空字符串")
        api_key = api_key.strip()
        if api_key in loaded_routes:
            raise ValueError("路由配置中的 api_key 去除首尾空格后重复")
        if not isinstance(route_config, dict):
            raise TypeError(f"第 {route_index} 条路由配置必须是映射")

        upstream = route_config.get("upstream")
        upstream_key = route_config.get("upstream_key")
        if not isinstance(upstream, str) or not upstream.strip():
            raise ValueError(f"第 {route_index} 条路由缺少有效的 upstream")
        upstream = upstream.strip().rstrip("/")
        parsed_upstream = urlsplit(upstream)
        if (
            parsed_upstream.scheme not in {"http", "https"}
            or not parsed_upstream.netloc
            or parsed_upstream.username
            or parsed_upstream.password
            or parsed_upstream.query
            or parsed_upstream.fragment
        ):
            raise ValueError(
                f"第 {route_index} 条路由的 upstream 必须是有效的 HTTP(S) 基础地址"
            )
        if not isinstance(upstream_key, str) or not upstream_key.strip():
            raise ValueError(
                f"第 {route_index} 条路由缺少 upstream_key，"
                "每个实例必须配置独立密钥（P0-4 安全要求）"
            )

        loaded_routes[api_key] = {
            "upstream": upstream,
            "upstream_key": upstream_key.strip(),
        }

    return GatewayConfig(routes=loaded_routes, models=loaded_models)
