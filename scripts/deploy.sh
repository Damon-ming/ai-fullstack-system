#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# Compose needs these model-length variables while it parses the files, before
# any container (including model-gateway) can start.
python3 model-gateway/src/com/damon/ming/model_gateway/export_model_env.py

# 长上下文摘要测试期间只启动 32B 摘要 vLLM；embedding 服务暂时禁用。
python3 scripts/download-models.py --if-missing

compose_env=(
  "SERVER_BUILD_ENV=${SERVER_BUILD_ENV:-1}"
  "FRONTEND_BUILD_ENV=${FRONTEND_BUILD_ENV:-1}"
)
if [[ ${INFERENCE_SERVER+x} ]]; then
  compose_env+=("INFERENCE_SERVER=${INFERENCE_SERVER}")
fi
if [[ ${COMPOSE_PROFILES+x} ]]; then
  compose_env+=("COMPOSE_PROFILES=${COMPOSE_PROFILES}")
fi

# 停止旧服务并移除当前配置之外的 profile 容器；不删除数据库或模型卷。
sudo env "${compose_env[@]}" docker compose down --remove-orphans

exec sudo env "${compose_env[@]}" docker compose up -d --build --remove-orphans
