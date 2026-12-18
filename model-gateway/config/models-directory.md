# model-gateway/config/models-directory.md
# 模型目录结构 —— 宿主机模型文件统一保存在 MODEL_ROOT_DIR 下
#
# Docker 挂载: ${DATA_DIR}${MODEL_ROOT_DIR} → ${MODEL_ROOT_DIR}
# MODEL_ROOT_DIR=/models 时，等价于 ${DATA_DIR}/models → /models。
#
# 项目根目录 .env 中配置 MODEL_ROOT_DIR 后，执行以下命令可补齐缺失模型：
#
#   python scripts/download-models.py --if-missing
#
# 当前下载清单对应的目录结构：
# <MODEL_ROOT_DIR>/
# ├── inference/              ← vLLM 推理模型（HuggingFace 格式）
# │   ├── Qwen2.5-0.5B-Instruct/
# │   ├── Qwen2.5-1.5B-Instruct/
# │   ├── Qwen2.5-3B-Instruct/
# │   ├── Qwen2.5-14B-Instruct/
# │   ├── Qwen2.5-32B-Instruct-AWQ/       ← 005 旧摘要服务
# │   ├── Qwen3-30B-A3B-Instruct-2507/     ← 006 摘要试用服务
# │   ├── Qwen3Guard-Gen-0.6B/
# │   └── Qwen2.5-VL-3B-Instruct/          ← VLM 图片描述服务（默认未启用容器）
# ├── embedding/              ← HuggingFace Hub 缓存
# │   ├── BAAI/
# │   │   └── bge-m3/
# │   └── Qwen/
# │       └── Qwen3-Embedding-4B/
# └── rerank/                 ← Rerank 模型
#     ├── bge-reranker-v2-m3/
#     └── Qwen3-Reranker-4B/
#
# app-server 的 summary tokenizer 从 inference/<model_name> 读取 tokenizer，
# 因此部署 Qwen3 摘要服务时需确保其本地目录也已下载。
