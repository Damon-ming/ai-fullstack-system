# AI Fullstack System

基于知识库的 AI 问答全栈系统 — 多用户并发、端到端加密、多推理后端切换。

## 模块文档

| 模块 | README | 职责 |
|------|--------|------|
| app-server | [app-server/README.md](app-server/README.md) | FastAPI 后端：认证、加密、RAG 问答、文件入库、摘要、视觉 |
| model-gateway | [model-gateway/README.md](model-gateway/README.md) | 推理网关：api_key 路由反向代理、SSE 透传、错误归一 |
| web-app | [web-app/README.md](web-app/README.md) | React 前端：架构分层、模块规范、UI 设计 |
| scripts | [scripts/README.md](scripts/README.md) | 部署脚本：deploy.sh 一键部署、模型下载 |

## 架构总览

```
┌─────────────────────────────────────────────────────────┐
│                      客户端浏览器                         │
│         React SPA (Tailwind + TanStack Query)           │
│                   RSA + AES-GCM 加密                     │
└─────────────────────┬───────────────────────────────────┘
                      │ HTTPS
                      ▼
┌─────────────────────────────────────────────────────────┐
│                  Nginx (web-app)                        │
│              前端静态资源 + 反向代理                      │
└─────────────────────┬───────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────────────┐
│               FastAPI 后端 (app-server)                  │
│  ┌─────────┐ ┌──────────┐ ┌──────────┐ ┌─────────────┐ │
│  │ 加密中间件│ │ 速率限制 │ │ 输入验证 │ │ 多语言 i18n │ │
│  └─────────┘ └──────────┘ └──────────┘ └─────────────┘ │
│  ┌─────────────────────────────────────────────────────┐│
│  │              RAG Pipeline (RagChoreographer)         ││
│  │  检索(Dense+Sparse+Hybrid) → 重排 → LLM 推理        ││
│  └─────────────────────────────────────────────────────┘│
│  线程池: document_pool / retrieval_pool / rerank_pool    │
│  推理路由: InferenceRouter / EmbeddingRouter              │
│  信号量: rag_sem=3 / summary_sem=2                        │
└──────────┬──────────────────┬───────────────────────────┘
           │                  │
           │ HTTP             │ 文件上传 / 知识库管理
           │                  ▼
           ▼           ┌─────────────┐
┌──────────────────┐   │ PostgreSQL  │
│  model-gateway   │   │  + pgvector │
│ api_key→upstream │   │ 用户/会话/  │
│ SSE 透传+错误归一 │   │ 历史/审计   │
└────────┬─────────┘   └─────────────┘
         │
    ┌────┴────────────┬────────────┬───────────┬───────────┐
    ▼                ▼            ▼           ▼           ▼
vllm-inferences-* vllm-inferences-* vllm-guardrail vllm-embeddings-* vllm-vision
  主推理池          摘要池           (护栏)        embedding 池  (视觉)
  多实例           多实例                          BGE-M3/      Qwen2.5-VL-3B
                                             Qwen3-Emb
```

## 推理服务架构

app-server 内部按角色路由：`InferenceRouter` 管生成式推理（inference / summary / guardrail / vision 四个 role），
`EmbeddingRouter` 管 embedding（bge_m3 / qwen3_embedding_4b）。两者都是进程内门面，
对外只经 `model-gateway` 一个反向代理容器，网关按 api_key 分发到各 vLLM 实例。
注意区分两个 "gateway"：`InferenceRouter` / `EmbeddingRouter` 是 app-server 进程内的角色路由，
`model-gateway` 是独立容器里的 HTTP 反向代理。

```
┌─ app-server（FastAPI 业务进程）────────────────────────────────────────┐
│                                                                          │
│  L1 业务消费层   rag_core / preflight / summary_service / vision_service │
│                  只声明 role：get_inference() / get_guardrail() / ...     │
│                        │                                                 │
│  L2 角色门面层   InferenceRouter ──► RoleInference（generate/stream）     │
│                  model_name · context_window · options()                 │
│                        │                                                 │
│  L3 引擎抽象层   BaseInferenceService(ABC) ◄── register_engine("vllm")    │
│                  VLLMInference：num_ctx→max_tokens，reason→模板变量       │
│                  StreamToken(type=reasoning|content)                     │
│                        │                                                 │
│  L4 协议客户端   openai.AsyncOpenAI ──► http://model-gateway:8080/v1      │
└────────────────────────┬───────────────────────────────────────────────┘
                         │  ai-network
┌─ model-gateway（独立容器）▼──────────────────────────────────────────────┐
│  L5 反向代理     proxy.py  /{path:path}  全路径透传                       │
│                  api_key ─► routes[api_key].upstream                     │
│                  换 Authorization 为 upstream_key                         │
│                  stream? → _forward_stream : _forward_buffered            │
│                  SSE 分帧 → 只改写 vLLM error 事件 → 稳定错误码             │
│  L6 内部接口     GET /v1/internal/model-config ← models.yaml              │
└──────────┬──────────────┬──────────────┬──────────────┬──────────────────┘
           ▼              ▼              ▼              ▼
   vllm-inferences-*  vllm-inferences-*  vllm-embeddings-*  vllm-guardrail  vllm-vision
   主推理池            摘要池             embedding 池       Qwen3Guard     Qwen2.5-VL-3B
   (1.5B/14B…)        (3B/30B/32B…)     (BGE-M3/Qwen3)    (护栏)          (视觉)
```

### 请求链路

以 `inference` role 为例，一次 chat 请求的完整路径：

```
app-server (VLLMInference)
  │  AsyncOpenAI(base_url="http://model-gateway:8080/v1", api_key="ak_inference_001")
  │  POST /v1/chat/completions  {model: "Qwen2.5-1.5B-Instruct", messages: [...]}
  ▼
model-gateway (proxy.py)
  │  1. 从 Authorization: Bearer ak_inference_001 提取 api_key
  │  2. 查 gateway.yaml: ak_inference_001 → upstream=http://vllm-inferences-001:8000
  │     upstream_key=uk_inference_001
  │  3. 换掉 Authorization 为 upstream_key，转发请求（path 原样透传）
  ▼
vllm-inferences-001 (vLLM)
  │  用 uk_inference_001 鉴权，按请求体里的 model 字段加载对应模型
  ▼
返回 OpenAI 兼容响应（非流式）或 SSE 流（stream=true）
```

## 核心特性

- **端到端加密**：RSA-OAEP + AES-GCM，HMAC-SHA256 签名，nonce 重放防护
- **多用户并发**：三层并发控制（信号量 + 模块锁 + 线程池），多用户共享知识库
- **混合检索**：Dense (pgvector) + Sparse (BM25) + Hybrid，section 级去重
- **推理后端**：vLLM；可扩展其他后端
- **多语言 i18n**：react-i18next 前端 + 后端 X-Language 协商
- **流式 SSE**：W3C EventSource 协议，start/delta/done/error 事件
- **护栏系统**：独立小模型实时安全检测，超时 fail-open

## 目录结构

```
ai-fullstack-system/
├── docker-compose.yaml          # 一键部署入口（include 聚合）
├── .env                         # 环境变量（不入库）
├── .env.example                 # 环境变量模板
├── app-server/                  # FastAPI 后端 → [app-server/README.md](app-server/README.md)
│   └── src/com/damon/ming/      #   ai/ app/ db/ encryption/ router/ …（详见模块 README）
├── model-gateway/               # 推理网关 → [model-gateway/README.md](model-gateway/README.md)
│   ├── config/gateway.yaml      #   路由表（api_key → upstream）
│   ├── config/models.yaml       #   模型规格（max_model_len / dimension）
│   └── config/docker/           #   vLLM 容器编排片段
├── web-app/                     # React 前端 → [web-app/README.md](web-app/README.md)
│   ├── Dockerfile / nginx.conf / package.json
│   └── src/                     #   features/ packages/ app/（架构详见模块 README）
└── scripts/                     # 部署脚本 → [scripts/README.md](scripts/README.md)
    ├── deploy.sh                #   一键部署
    └── download-models.*        #   模型下载
```

## 部署环境要求

### 软件依赖

| 组件 | 最低版本 | 说明 |
|------|---------|------|
| Docker Engine | 20.10+ | 容器运行时 |
| Docker Compose | v2.20.3+ | 根 Compose 使用 `include`（`docker compose`，非 `docker-compose`） |
| NVIDIA Driver | 535+（推荐 575.51+） | vLLM 0.17.0 embedding 镜像使用 CUDA 12.9 |
| NVIDIA Container Toolkit | v1.14+ | GPU 容器调度 |

### 硬件要求（vLLM 模式）

| 资源 | 最低 | 推荐 | 说明 |
|------|------|------|------|
| GPU | 1× 72GB VRAM | 1× 72GB+ VRAM | 当前 maximum 32B AWQ 摘要与 RAG 模型共用 |
| GPU 型号 | NVIDIA RTX PRO 5000 72GB | A100 / H100 80GB | 支持 CUDA + Tensor Core |
| CPU | 8 核 | 16 核+ | 多路推理调度 |
| 内存 | 16 GB | 32 GB+ | 多个 vLLM 进程共享 |
| 磁盘 | 50 GB | 100 GB+ | 模型权重 + 知识库 |

### GPU 显存分配（vLLM 模式）

| 实例 | 模型 | gpu-memory-utilization | 16 GB GPU 的配置预算 |
|------|------|----------------------|-------------------|
| vllm-inferences-001（主推理） | Qwen2.5-1.5B-Instruct | 0.15 | ~11.0 GB |
| vllm-inferences-005（摘要） | Qwen2.5-32B-Instruct-AWQ | 0.65 | ~47.7 GB |
| vllm-guardrail | Qwen3Guard-Gen-0.6B | 0.05 | ~3.7 GB |
| vllm-embeddings-001 | BAAI/bge-m3 | 0.08 | ~5.9 GB |
| **vLLM 配额合计** | | **0.93** | **~68.3 GB** |

主推理、摘要、护栏和 embedding 分别使用独立 vLLM 服务，RAG reranker 也会使用 GPU。当前配置为 72GB GPU 预留约 7% 配额空间；仍需观察实际显存占用，必要时继续下调各实例的 `gpu-memory-utilization`。

### 宿主机目录结构

```
${DATA_DIR}/                          # 默认 /root/damon
├── postgres/                         # PostgreSQL 数据目录
├── models/                           # vLLM 模型权重（vLLM 模式）
│   └── inference/
│       ├── Qwen2.5-0.5B-Instruct/
│       ├── Qwen2.5-1.5B-Instruct/
│       ├── Qwen2.5-32B-Instruct-AWQ/
│       └── Qwen3Guard-Gen-0.6B/
├── chroma/                           # Chroma 向量缓存
├── knowledge/                        # 上传知识库文件
└── logs/                             # LOG_DIR=/logs
    ├── app.log                        # 后端运行日志
    └── background_task_review.txt    # 后台清理删除记录
```

后台知识库清理安排在北京时间（UTC+8）每日 04:00。调度器启动约 30 秒后开始轮询，之后每 5 分钟轮询一次；清理在到点后的下一轮执行，繁忙时可能受队列和线程池负载影响而延后。启动时已到或超过 04:00 则安排次日，不立即补扫；成功完成后安排下一个 04:00，任务抛出异常时由调度器下一轮重试。周期任务只删除超过 24 小时的 `.tmp` 文件，以及能确认来源文档已不存在、符合生成规则的 PDF/DOCX/PPTX 提取图片目录；来源不明、近期生成或包含其他文件的目录会保留。另一项启动清理会立即删除遗留 `.tmp` 文件，不受周期任务的 24 小时保留期限制。每次成功删除都会追加一行 JSONL 到 `background_task_review.txt`，记录时间、相对路径、原因和条目数。

### 容器镜像

| 服务 | 基础镜像 | Python | 说明 |
|------|---------|--------|------|
| app-server | python:3.11-slim | 3.11 | FastAPI 后端 |
| model-gateway | python:3.11-slim | 3.11 | 模型推理与 embedding 网关 |
| web-app (builder) | node:22-alpine | — | 前端构建 |
| web-app (serve) | nginx:alpine | — | 前端静态资源 |
| postgres | pgvector/pgvector:0.8.7-pg16-bookworm | — | PostgreSQL 16 + pgvector 数据库 |
| vllm-inferences-001/002、vllm-guardrail | vllm/vllm-openai:v0.17.0 | — | 主推理池 / 摘要池 / 护栏池 |
| vllm-embeddings-001 | vllm/vllm-openai:v0.17.0 | — | BGE-M3 pooling embedding |

### 健康检查

所有服务均配置 healthcheck：

| 服务 | 检查方式 | 间隔 | 超时 | 重试 | 启动宽限期 |
|------|---------|------|------|------|-----------|
| postgres | `pg_isready` | 5s | 3s | 10 | 10s |
| app-server | `GET /ping` | 10s | 5s | 5 | 30s |
| model-gateway | `GET /docs` | 10s | 5s | 3 | — |
| vllm-inferences-001/002 | `GET /health` | 15s | 10s | 3 | 120~300s |
| vllm-guardrail | `GET /health` | 15s | 10s | 3 | 180s |
| vllm-embeddings-001 | `GET /health` | 15s | 10s | 3 | 300s |

vLLM 实例的 `start_period` 根据模型大小设定（7B 模型 300s，小模型 120s），确保模型加载期间不被判定为不健康。

### 启动顺序

```
postgres (healthy)
    ↓
model-gateway (healthy) ←── vLLM pools 独立启动，无 depends_on
    ↓
app-server (depends_on: postgres + model-gateway)
    ↓
web-app (独立启动)
```

`model-gateway/config/models.yaml` 维护各模型的 `max_model_len`，是模型窗口的唯一来源：
启动前由 `prepare-env.sh` 生成供 Compose 插值的 `model-gateway-models.env`；
app-server 启动时通过 model-gateway 接口读取同一份模型配置。

## 一键部署

### 前置条件

- Docker Engine 20.10+
- Docker Compose v2.20.3+
- NVIDIA Container Toolkit（vLLM 模式需要）

完成 `.env` 配置后，执行 `bash scripts/deploy.sh` 一键生成 Compose 模型参数、首次下载模型、构建并启动服务。该脚本需要宿主机 Python 3、PyYAML 和 huggingface-hub；首次下载成功后会在持久化模型目录写入标记，后续部署不会重复下载。前端和后端依赖由各自 Dockerfile 在构建镜像时安装。脚本细节见 [scripts/README.md](scripts/README.md)。

### 部署步骤

```bash
# 1. 克隆项目
git clone <repo-url> && cd ai-fullstack-system

# 2. 配置环境变量
cp .env.example .env
# 编辑 .env，设置 DB_PASSWORD、MASTER_KEY 等

# 3. 安装部署脚本和模型下载需要的 Python 依赖（只需安装一次）
python3 -m pip install PyYAML huggingface-hub

# 4. 首次自动下载模型、构建应用镜像并启动服务（需要 GPU）
bash scripts/deploy.sh

# 5. 查看日志
sudo docker compose logs -f app-server

# 6. 停止所有服务
sudo docker compose down
```

后续更新代码仍执行 `bash scripts/deploy.sh`；下载标记存在时会跳过模型下载。需要手动重新下载或补充模型时，执行 `bash scripts/download-models.sh`。部署脚本通过 `sudo` 执行 Docker Compose；如果 Docker 用户组权限已配置且当前用户已重新登录，可按需调整 `scripts/deploy.sh` 去掉 `sudo`。

### 端口分配

| 宿主机端口 | 服务 | 容器内端口 | 说明 |
|-----------|------|-----------|------|
| 80 | web-app | 80 | 前端入口 |
| 5432 | postgres | 5432 | 数据库（可选暴露） |

以下仅容器内访问（不映射宿主机）：
- `8000` — app-server
- `8080` — model-gateway
- `8000` — vLLM inference、summary、guardrail、embedding pools（仅容器网络可访问）

## 推理后端切换

通过 `INFERENCE_SERVER` 环境变量统一控制：

| 值 | 适用场景 | 需要 GPU |
|---|---|---|
| `vllm`（默认） | 推理与 embedding | ✅ |
| `sglang` | 预留扩展 | ✅ |

切换推理后端通过 `.env` 配置；当前模型窗口启动参数按 vLLM 接入，其他后端需补充对应的读取规则。

vLLM 的 `--max-model-len` 从 `model-gateway/config/models.yaml` 导出；修改模型窗口后，需重新生成 `model-gateway/model-gateway-models.env` 并重启对应服务。app-server 启动时从 model-gateway 接口读取同一份模型窗口，用于推理请求和 embedding 输入长度校验。

Embedding 固定由独立的 vLLM 服务运行，并通过 model-gateway 路由；`INFERENCE_SERVER` 只选择生成推理后端。

### 模型切换与旧模型调试

升级配置选择 Qwen2.5-14B 主推理、Qwen2.5-3B 摘要、Qwen3-Embedding-4B 和 Qwen3-Reranker-4B。`bash scripts/deploy.sh` 会按独立下载标记补齐升级模型，并启用对应 vLLM profile。旧 BGE embedding 和 reranker 的配置与 `get_bge_m3()`、`get_bge_reranker_v2_m3()` 方法仍保留；当前生效角色以 `inference-config.yaml` 与 `app/config/ai/rag/modules/*.yaml`（`active_role` / `roles`）为准。

```bash
# 需要手动预下载时使用；一键部署也会按需下载
python3 scripts/download-models.py --upgrade-if-missing

# 在 model-gateway/docker-compose.yaml 的 include 中选择需要的模型文件，无需启用 profile。
# 检查当前所选服务的 Compose 配置
docker compose config --quiet
```

要切回 BGE，将 `ai/rag/rag_tool.py` 中 `embedding_router` 的 `get_qwen3_embedding_4b()` 改为 `get_bge_m3()`，将 `app/config/ai/rag/modules/rerank.yaml` 的 `active_role` 改为 `bge_reranker_v2_m3`，并在 `model-gateway/docker-compose.yaml` 中选择旧的 inference 与 embedding Compose 文件，移除单独的 guardrail include（旧 inference 文件已经包含它）。主推理和摘要在 `inference-config.yaml` 选择对应的旧模型与 API key。app-server 启动时通过所选 embedding role 的网关 key 检查上游模型就绪，无需在 Compose 中依赖具体模型容器。pgvector 只使用 `rag_documents` 一张表；切换 embedding 模型前须停止 app-server 并删除该表，重启时会按新模型维度重建并对语料重新生成向量。只清空表数据不会改变 `vector(1024)` 或 `halfvec(2560)` 的列类型。

Qwen3 embedding 原生输出 2560 维，建表时使用 pgvector `halfvec(2560)` 与 HNSW；BGE-M3 使用 `vector(1024)`。Qwen3 reranker 使用 causal LM 的 yes/no 打分，旧 BGE 保持原有 CrossEncoder 实现。部署到单卡时，需要按实际显存核对各 vLLM 容器与 app-server 本地 reranker 的总占用。

### 添加新推理后端 / 新模型实例

1. 在 `model-gateway/config/docker/` 新建模型服务配置（容器编排）
2. `model-gateway/config/gateway.yaml` 添加路由条目（`api_key` → `upstream`）
3. `model-gateway/config/models.yaml` 登记模型规格（`max_model_len` 等）
4. `app-server` 的 `inference-config.yaml` 在 `roles` 下添加角色身份（`api_key` / `model_name` / `max_model_len`）
5. 在调用方的业务配置中提供调用参数：RAG 相关角色放 `rag-runtime.yaml` 的 `rag.{inference,guardrail,vision}`，摘要放 `summary-config.yaml`
6. `.env` 设置 `INFERENCE_SERVER={name}` 部署

## 技术栈

| 层 | 技术 |
|----|------|
| 前端 | React 18 + TypeScript + Tailwind CSS v4 + TanStack Query |
| 后端 | FastAPI + SQLAlchemy + Pydantic |
| 数据库 | PostgreSQL + pgvector |
| 检索 | BM25 + vLLM BGE-M3 Embedding + Hybrid |
| 推理 | vLLM，其他后端可扩展 |
| 加密 | cryptography (RSA-OAEP + AES-GCM + HMAC) |
| 部署 | Docker Compose + Nginx |
| i18n | react-i18next + 后端 X-Language 协商 |
| 限流 | slowapi |

## License

MIT
