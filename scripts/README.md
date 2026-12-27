# scripts

部署辅助脚本 —— 一键部署入口与模型下载工具。
根 README 的「一键部署」一节描述整体流程；推理后端切换见[根 README](../README.md#推理后端切换)。

## 文件

| 文件 | 说明 |
|------|------|
| `deploy.sh` | 一键部署：生成 Compose 模型参数 → 按需下载模型 → `docker compose down --remove-orphans` → `up -d --build` |
| `download-models.sh` | `download-models.py` 的 shell 包装，转发参数（`--all` / `--vllm` / `--embedding` / `--rerank` 等） |
| `download-models.py` | 模型清单与下载逻辑本体（Python，跨平台）；下载源固定 `https://hf-mirror.com`，模型根目录取 `.env` 的 `MODEL_ROOT_DIR` |

## deploy.sh 行为

```bash
bash scripts/deploy.sh
```

1. `bash model-gateway/prepare-env.sh` —— 先生成 Compose 插值需要的 `MAX_MODEL_LEN` 环境变量
   （Compose 解析文件时就需要这些变量，早于任何容器启动）
2. `python3 scripts/download-models.py --if-missing` —— 按持久化标记补齐缺失模型，已下载的不重复
3. `docker compose down --remove-orphans` 释放旧容器显存
4. `docker compose up -d --build --remove-orphans` 构建并启动

环境变量：`SERVER_BUILD_ENV` / `FRONTEND_BUILD_ENV`（默认 1，控制是否重建镜像）、
`INFERENCE_SERVER`（透传推理后端选择）。脚本通过 `sudo` 执行 Docker Compose；
若 Docker 用户组权限已配置且当前用户已重新登录，可按需去掉 `sudo`。

依赖：宿主机 Python 3 + PyYAML + huggingface-hub（`python3 -m pip install PyYAML huggingface-hub`，只需一次）。

## download-models.py 用法

```bash
python3 scripts/download-models.py                # 下载全部
python3 scripts/download-models.py --inference    # 仅推理模型
python3 scripts/download-models.py --vlm          # 仅 VLM 模型
python3 scripts/download-models.py --embedding    # 仅 Embedding 模型
python3 scripts/download-models.py --rerank       # 仅 Rerank 模型
python3 scripts/download-models.py --upgrade-if-missing  # 仅补齐升级模型
```

模型清单在脚本内维护（`INFERENCE_MODELS` 等常量），与 `model-gateway/config/models.yaml`
的模型名保持一致；下载成功后在持久化模型目录写标记，后续部署自动跳过。
