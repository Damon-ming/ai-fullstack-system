#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# Compose needs these model-length variables while it parses the files, before
# any container (including model-gateway) can start.
python3 model-gateway/export_model_env.py

# 默认仅启动 32B AWQ summary 服务，让它使用 GPU。
compose_profiles="maximum"
python3 scripts/download-models.py --if-missing

compose_env=(
  "SERVER_BUILD_ENV=${SERVER_BUILD_ENV:-1}"
  "FRONTEND_BUILD_ENV=${FRONTEND_BUILD_ENV:-1}"
  "COMPOSE_PROFILES=${compose_profiles}"
)
if [[ ${INFERENCE_SERVER+x} ]]; then
  compose_env+=("INFERENCE_SERVER=${INFERENCE_SERVER}")
fi

# 确保旧 profile 的模型容器退出并释放显存；down 不删除数据库或模型卷。
if [[ ${INFERENCE_SERVER+x} ]]; then
  sudo env "INFERENCE_SERVER=${INFERENCE_SERVER}" docker compose down
else
  sudo docker compose down
fi

exec sudo env "${compose_env[@]}" docker compose up -d --build --remove-orphans
