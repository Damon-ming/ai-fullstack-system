#!/usr/bin/env bash
set -euo pipefail

MODULE_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$MODULE_ROOT"

python3 -m src.com.damon.ming.model_gateway.export_model_env
