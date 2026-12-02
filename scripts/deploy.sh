#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

# Compose needs these model-length variables while it parses the files, before
# any container (including model-gateway) can start.
python3 model-gateway/export_model_env.py

# Download models on the first deployment; successful downloads are marked in
# the persistent models directory so later code deployments do not repeat it.
python3 scripts/download-models.py --if-missing
python3 scripts/download-models.py --upgrade-if-missing

compose_env=(
  "SERVER_BUILD_ENV=${SERVER_BUILD_ENV:-1}"
  "FRONTEND_BUILD_ENV=${FRONTEND_BUILD_ENV:-1}"
  "COMPOSE_PROFILES=upgrade-inference,upgrade-summary,upgrade-embedding"
)
if [[ ${INFERENCE_SERVER+x} ]]; then
  compose_env+=("INFERENCE_SERVER=${INFERENCE_SERVER}")
fi

exec sudo env "${compose_env[@]}" docker compose up -d --build --remove-orphans
