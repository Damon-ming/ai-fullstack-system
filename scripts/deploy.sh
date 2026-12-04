#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# Compose needs these model-length variables while it parses the files, before
# any container (including model-gateway) can start.
python3 model-gateway/export_model_env.py

# 默认启动未标记 profile 的基础推理、摘要、BGE-M3 embedding 和 RAG 服务。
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
