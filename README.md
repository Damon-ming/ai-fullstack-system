# AI Fullstack System

基于知识库的 AI 问答全栈系统 — 多用户并发、端到端加密、多推理后端切换。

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
├── app-server/                  # FastAPI 后端
│   ├── Dockerfile
│   ├── docker-compose.yaml
│   ├── requirements.txt
│   └── src/com/damon/ming/
│       ├── ai/                  # AI 模块（RAG + 推理 + 摘要 + 视觉）
│       │   ├── errors/          # model-gateway 错误码与 OpenAI 异常适配
│       │   ├── inference/       # InferenceRouter 角色路由 + vLLM 引擎
│       │   ├── rag/             # RAG 全流程，rag_tool.py 为入口：
│       │   │                    #   source/spliter/embedding/retriever/
│       │   │                    #   rerank/constructor/summary/tokenizer…
│       │   ├── summary/         # 文件摘要服务
│       │   ├── vector_db/       # pgvector 向量存储
│       │   └── vision/          # 视觉模型能力（图片描述）
│       ├── app/                 # 应用配置 + 初始化
│       │   ├── config/          # YAML 配置加载器（ai/ 下为推理与 RAG 配置）
│       │   ├── tables/          # 全部业务表、索引、共享 metadata 和统一建表入口
│       │   ├── encryption/      # 会话、应用密钥生命周期与 DB 存储，无会话密钥缓存
│       │   └── app_initializer.py
│       ├── db/                  # 数据库连接池
│       ├── encryption/          # 可独立移植的加密原语和 KEK 工具
│       │   ├── v1/              # AES/RSA/HMAC、字段加解密
│       │   └── key_store/       # KEK 派生及会话密钥加解密工具
│       ├── exception/           # 统一错误码
│       ├── i18n/                # 多语言模块
│       ├── middleware/          # 中间件（加密/限流）
│       ├── router/              # 路由层
│       │   ├── account/         # 账号体系
│       │   ├── chat/            # 聊天 + SSE
│       │   ├── encryption/      # 密钥交换
│       │   ├── history/         # 对话历史
│       │   ├── knowledge/       # 知识库目录
│       │   └── upload/          # 文件上传
│       ├── schemas/             # 请求/响应 Schema
│       ├── thread/              # 线程池管理器
│       ├── utils/               # 工具函数
│       └── vector_db/           # PGVector 存储
├── model-gateway/           # 推理网关
│   ├── Dockerfile
│   ├── docker-compose.yaml
│   ├── prepare-env.sh          # 生成 Compose 所需的模型环境变量
│   ├── src/com/damon/ming/model_gateway/
│   │   ├── gateway.py           # 应用入口
│   │   ├── config.py            # 配置加载
│   │   ├── model_config.py      # 内部模型配置接口
│   │   ├── proxy.py             # 请求代理
│   │   ├── error_schema.py      # 统一错误响应
│   │   ├── export_model_env.py  # 模型环境变量导出脚本
│   │   └── upstream_error.py    # 上游错误映射
│   ├── config/
│   │   ├── gateway.yaml         # 路由表
│   │   └── docker/
│   │       ├── basic/                     # 基础模型服务
│   │       │   ├── vllm-inference.yaml
│   │       │   ├── vllm-summary.yaml
│   │       │   └── vllm-embedding.yaml
│   │       ├── upgrade/                   # 升级模型服务
│   │       │   ├── vllm-inference.yaml
│   │       │   ├── vllm-summary.yaml
│   │       │   └── vllm-embedding.yaml
│   │       ├── maximum/
│   │       │   └── vllm-summary.yaml     # Qwen2.5-32B AWQ 摘要
│   │       ├── vllm-common.yaml
│   │       └── vllm-guardrail.yaml
│   └── requirements.txt
├── web-app/                     # React 前端
│   ├── Dockerfile
│   ├── docker-compose.yaml
│   ├── nginx.conf
│   ├── package.json
│   └── src/
└── scripts/                     # 部署辅助脚本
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

`model-gateway/config/models.yaml` 维护各模型的 `max_model_len`。启动前需要从该文件生成供 Compose 插值的 `model-gateway/model-gateway-models.env`；app-server 启动时则通过 model-gateway 接口读取同一份模型配置。

## 一键部署

### 前置条件

- Docker Engine 20.10+
- Docker Compose v2.20.3+
- NVIDIA Container Toolkit（vLLM 模式需要）

完成 `.env` 配置后，执行 `bash scripts/deploy.sh` 一键生成 Compose 模型参数、首次下载模型、构建并启动服务。该脚本需要宿主机 Python 3、PyYAML 和 huggingface-hub；首次下载成功后会在持久化模型目录写入标记，后续部署不会重复下载。前端和后端依赖由各自 Dockerfile 在构建镜像时安装。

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

当前配置选择 Qwen2.5-14B 主推理、Qwen2.5-3B 摘要、Qwen3-Embedding-4B 和 Qwen3-Reranker-4B。`bash scripts/deploy.sh` 会按独立下载标记补齐升级模型，并启用对应 vLLM profile。旧 BGE embedding 和 reranker 的配置与 `get_bge_m3()`、`get_bge_reranker_v2_m3()` 方法仍保留。

```bash
# 需要手动预下载时使用；一键部署也会按需下载
python3 scripts/download-models.py --upgrade-if-missing

# 在 model-gateway/docker-compose.yaml 的 include 中选择需要的模型文件，无需启用 profile。
# 检查当前所选服务的 Compose 配置
docker compose config --quiet
```

要切回 BGE，将 `rag_tool.py` 中的 `get_qwen3_embedding_4b()` 改为 `get_bge_m3()`，将 `modules/rerank.yaml` 的 `active_role` 改为 `bge_reranker_v2_m3`，并在 `model-gateway/docker-compose.yaml` 中选择旧的 inference 与 embedding Compose 文件，移除单独的 guardrail include（旧 inference 文件已经包含它）。主推理和摘要在 `inference-config.yaml` 选择对应的旧模型与 API key。app-server 启动时通过所选 embedding role 的网关 key 检查上游模型就绪，无需在 Compose 中依赖具体模型容器。pgvector 只使用 `rag_documents` 一张表；切换 embedding 模型前须停止 app-server 并删除该表，重启时会按新模型维度重建并对语料重新生成向量。只清空表数据不会改变 `vector(1024)` 或 `halfvec(2560)` 的列类型。

Qwen3 embedding 原生输出 2560 维，建表时使用 pgvector `halfvec(2560)` 与 HNSW；BGE-M3 使用 `vector(1024)`。Qwen3 reranker 使用 causal LM 的 yes/no 打分，旧 BGE 保持原有 CrossEncoder 实现。部署到单卡时，需要按实际显存核对各 vLLM 容器与 app-server 本地 reranker 的总占用。

## API 概览

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/account/login/v1` | 登录获取 token |
| POST | `/api/account/logout/v1` | 撤销当前设备的 token |
| GET | `/api/encryption/key/v1` | 获取 RSA 公钥 |
| POST | `/api/encryption/session/v1` | 注册 AES 会话 |
| POST | `/api/llm/rag/answer/v1` | 非流式 RAG 问答 |
| POST | `/api/llm/rag/stream/v1` | 流式 RAG 问答（SSE） |
| GET | `/api/history/list/v1` | 历史记录列表 |
| GET | `/api/history/v1/{id}` | 历史记录详情 |
| DELETE | `/api/history/v1/{id}` | 删除历史记录 |
| GET | `/api/knowledge/tree/v1` | 知识库目录树 |
| POST | `/api/files/upload/v1` | 文件上传 |

受保护请求需携带：
- `Authorization: Bearer <token>`
- `X-Client-UA: <UA>|<lang>|<platform>|<screen>|<timezone>`

不在加密白名单中的请求还需按加密协议提交密文、版本及签名字段；详见下文。

## 安全设计

| 层面 | 实现 |
|------|------|
| 应用层加密 | RSA-OAEP 密钥交换（debug 2048 / release 4096）+ AES-GCM + HMAC-SHA256 |
| 签名防重放 | nonce 缓存（10min TTL，LRU 10000 上限） |
| 会话绑定 | 每次登录生成内部 session_id；token 摘要与 UA 设备指纹共同定位会话，加密密钥绑定内部 session_id |
| 会话密钥存储 | 强制 DB 持久化，每次查询直查 DB，无内存会话密钥缓存；存储不可用时直接报错 |
| 字段加密密钥 | 数据密钥和盲索引密钥存入 `field_encryption_keys`，启动时加载到进程缓存；当前尚未接入敏感字段读写 |
| 速率限制 | slowapi 全端点 per-IP 限流 |
| 输入验证 | 独立护栏模型，超时 fail-open |
| 数据隔离 | 多用户共享知识库，对话历史按稳定的 user_id 隔离 |
| 审计日志 | 上传操作记录到 upload_records 表 |

账号、加密会话、历史记录及上传审计的读写使用 SQLAlchemy Core，复用
`app/tables` 中的表定义；UPSERT 保留 PostgreSQL 方言，事务与行锁由存储层显式管理。
向量检索及建表迁移继续使用专用 SQL。上传审计表的 `created_at` 列由启动建表流程
幂等补齐，已有记录的补列默认时间为迁移执行时的数据库时间。

## 认证与请求校验链

本文记录当前服务端实现。账号支持多设备登录：`users.user_id` 是 PostgreSQL 自增的 `BIGINT` 主键，每次设备登录产生独立的内部 `session_id` 和一个客户端会话 `token`。客户端不接收 `user_id`、`session_id` 或 `device_id`。自增 ID 可直观看出账号创建顺序；序列可能有空号，准确用户量应查询 `SELECT COUNT(*) FROM users`。

### 登录与会话建立

1. `POST /api/account/login/v1` 是公开接口。请求需带手机号、密码及 `X-Client-UA`；后者至少要有原始 UA、平台和屏幕信息。已有账号使用 Argon2id 校验密码，未注册手机号自动注册。
2. 服务端从 `X-Client-UA` 的浏览器核心标识、平台、屏幕尺寸计算 `device_id`。它是设备指纹，不是客户端需要保存的凭据。语言、时区和浏览器版本不参与此指纹。
3. 服务端为本次登录创建内部 `session_id`，生成随机 `token`，在 `sessions` 表仅保存 token 的 SHA-256 摘要。会话的初始闲置期限为 7 天。同一用户、同一 `device_id` 再次登录时，旧会话过期；不同设备的会话独立。
4. 响应只下发 `token` 和 `is_new`。客户端后续通过 `Authorization: Bearer <token>` 发送凭据，并继续上报 `X-Client-UA`。没有 access/refresh 双 token，也没有刷新接口。

### 每次受保护请求

请求进入顺序为 **Context → I18n → Auth → Encryption → 路由**；响应反向返回。`/ping` 和 `/health` 在中间件栈外短路。

认证关卡按以下顺序执行；任一关失败即返回 401，不进入后续关卡：

```text
Authorization: Bearer <token> 是否存在
    ↓
X-Client-UA 是否包含有效的 UA、平台、屏幕信息
    ↓
服务端从 X-Client-UA 计算 device_id
    ↓
计算 SHA-256(token)，查 sessions 是否同时满足：
    token 摘要匹配 → device_id 匹配 → expires_at > 当前时间
    ↓
原子续期：expires_at = 当前时间 + 7 天
    ↓
取出 user_id 和内部 session_id，进入加密处理链及业务路由
```

`device_id` 是服务端计算的值，客户端不提交它；`user_id` 和 `session_id` 也是服务端从会话中读取，并非另外两项客户端凭据。登录和 RSA 公钥接口是认证公开路径，不走这条链。

1. `ContextMiddleware` 解析 Bearer token、`X-Client-UA` 和加密协议头，放入本次请求的 `request.state`。
2. `AuthMiddleware` 对公开路径 `/api/account/login/v1`、`/api/encryption/key/v1` 放行。其他路径必须带 token，且 `X-Client-UA` 必须能计算设备指纹。
3. 服务端计算 `sha256_hex(token)`，在 `sessions` 中匹配 **token 摘要 + 本次设备指纹 + 未过期的会话**。三者必须同时成立。匹配成功的同一数据库操作把 `expires_at` 更新为当前时间加 7 天；匹配失败返回 401，且不会续期。客户端系统时间不参与服务端过期判断。
4. 匹配成功后，服务端从会话得到 `user_id` 和内部 `session_id`，写入当前请求的 `client` 上下文。业务表用 `user_id` 关联数据；加密会话用内部 `session_id` 校验归属。二者均不是客户端额外提供的身份凭据。
5. 认证通过后才进入加密处理链。即使后续业务或加密处理失败，认证成功时完成的 7 天续期已经提交。连续 7 天没有通过认证的请求，再次访问时会得到 401，需重新登录。当前没有 90 天绝对过期限制。

### 加密处理链

**认证白名单与加密白名单是两回事。**加密白名单在 `system-config.yaml` 中按路径前缀匹配；例如 `/api/encryption` 下的公钥接口和 AES 会话注册接口都明文放行，但后者仍须通过 token 认证。资料读取、历史接口、退出接口等也在加密白名单中，仍按各自的认证规则处理。

对于不在加密白名单内的请求：

1. release 模式要求客户端开启加密；随后校验加密版本和签名版本。debug 模式在未开启加密时允许明文放行。
2. 客户端可先获取 RSA 公钥，再把自己生成的 AES 密钥用 RSA-OAEP 加密，提交到 `POST /api/encryption/session/v1`。RSA 用于**建立 AES 会话**，不在每次业务请求中执行。AES 会话绑定服务端内部 `session_id`，注册新密钥时替换该会话的旧密钥。
3. 对加密的 JSON 或 FormData 请求，服务端根据 `keyId` 和内部 `session_id` 查找有效 AES 会话，使用 AES-GCM 解密，验证从 AES 密钥派生的 HMAC-SHA256 请求签名及时间戳，再检查 nonce 是否重复。nonce 缓存为进程内缓存。通过后将请求交给路由；JSON 和 SSE 响应按相应策略加密。

AES、RSA、HMAC 是加密协议的不同环节，**不是每个接口都执行的三道额外登录校验**。加密白名单接口不走上述解密验签链。

### 退出与边界

`POST /api/account/logout/v1` 需要有效 token，服务端将当前内部会话过期；该设备的 token 随即失效。其他设备会话不受影响。

UA 指纹来自客户端提供的信息。SHA-256 让摘要难以直接反推，但浏览器、平台和屏幕尺寸可被猜测或模仿；因此设备指纹只能辅助限制明显不一致的请求，**不能证明请求一定来自原设备**。若 token 与相同 UA 信息一起泄露，仍可能发生冒用。当前实现没有设备私钥签名或按 IP 强绑定。

## 配置说明

### YAML 配置解析约定

所有 YAML 配置解析统一使用 **pydantic `BaseModel` + `model_validate`**，
不再使用 `@dataclass(frozen=True, kw_only=True)` + `__post_init__` 手写校验。

原因：dataclass 只能声明字段，校验必须手写，且无法拒绝未知字段；
pydantic 用声明式约束完成同样的严格校验，写错字段名或类型在启动时即报错。

标准写法：

```python
class OcrParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    device: Literal["cpu", "gpu"]
    vlm_fallback_threshold: int = Field(gt=0, strict=True)
```

必须遵守：

| 规则 | 写法 | 作用 |
|---|---|---|
| 不可变 | `ConfigDict(frozen=True)` | 等价 dataclass 的 `frozen=True` |
| 拒绝未知字段 | `ConfigDict(extra="forbid")` | 字段名拼错启动即报错（dataclass 做不到） |
| 拒绝 inf/nan | `ConfigDict(allow_inf_nan=False)` | 含 float 的模型必须加 |
| 整数 | `Field(gt=0, strict=True)` 或 `ge=0` | 拒绝 `"50"`、`1.0`、`True` |
| 字符串 | `StrictStr` + 非空 `field_validator` | 拒绝数字被转成字符串 |
| 布尔 | `Field(strict=True)` | 拒绝 `"true"`、`1` |
| 枚举 | `Literal[...]` | 等价手写 `value in {...}` |
| 跨字段/业务校验 | `field_validator` / `model_validator` | 替代 `__post_init__` |
| 对外入口 | `from_mapping(raw)` 内部调用 `model_validate` | 保持 loader 调用方式不变 |

注意：pydantic 默认是 lax 模式，会做隐式类型转换（`"50"` → `50`、`"true"` → `True`）。
不加 `strict=True` 会比原手写校验更宽松，因此 `strict=True` 是硬要求。

变量占位符（`${MODEL_DIR}`、`${model.max_model_len}`）必须先展开，再交给 `model_validate`；
pydantic 不参与占位符解析。

`app-server` 的 `inference-config.yaml` 只配置各推理角色的身份
（`api_key`、`model_name`、`max_model_len`），生成参数由业务配置提供
（RAG 见 `rag-runtime.yaml` 的 `rag.{inference,guardrail,vision}`，摘要见 `summary-config.yaml`）。
推理模型的 `model_name`、vLLM 的
`--served-model-name`、`model-gateway/config/models.yaml` 中的键和
`inference/` 下的本地目录名保持一致。
网关只按 API key 路由，不会改写请求中的模型名。

所有配置通过 YAML 文件管理，零硬编码：

| 配置 | 路径 | 说明 |
|------|------|------|
| 系统配置 | `config/system/` | corpus_dir 等路径 |
| 数据库 | `config/db/` | 连接池参数 |
| RAG 运行时 | `config/rag/rag-runtime.yaml` | 流水线资源、模型参数和并发控制；`rag.pipeline.shared_inference` 为共享推理并发限制，`rag.transport.sse.retry_ms` 为 SSE 重试间隔 |
| 加密 | `config/encryption/` | RSA 密钥大小、TTL |
| i18n | `config/i18n/` | 默认语言、支持语言列表 |
| 上传 | `config/upload/` | 文件类型白名单、大小限制 |
| 线程池预算 | `config/thread/thread-pool-config.yaml` | 配置全局及 RAG、数据库等资源组 worker 上限 |
| AI 线程池分配 | `ai/config/thread/ai-thread-pool-config.yaml` | 配置 AI 资源组内部各命名线程池的 worker 分配 |
| 推理网络超时 | `config/rag/rag-runtime.yaml` → `rag.transport.inference.timeout_seconds` | 推理客户端网络超时，独立于流水线执行预算 |
| 网关路由 | `model-gateway/config/gateway.yaml` | api_key → upstream 映射 |

环境变量覆盖：
- `INFERENCE_SERVER` — 推理后端选择
- `INFERENCE_API_KEYS` — 各角色 api_key JSON
- `DB_PASSWORD` / `MASTER_KEY` — 敏感凭据

### Token 预算分配

主推理链路的 token 预算由三个参数共同约束，它们构成一条预算链，**必须同步调整**：

```
max_model_len ≥ system_prompt + labels + max_context_tokens + query + 模板开销 + max_tokens
```

| 参数 | 当前值 | 配置位置 | 作用 |
|---|---|---|---|
| `max_model_len` | 2048 | `model-gateway/config/docker/basic/vllm-inference.yaml` → `--max-model-len` | vLLM 单次请求的总长度上限（prompt + 输出），硬约束 |
| `max_tokens` | 1024 | `app-server/src/com/damon/ming/app/config/rag/rag-runtime.yaml` → `rag.roles.inference.options.max_tokens` | 主推理的**输出** token 上限 |
| `max_context_tokens` | 512 | `app-server/src/com/damon/ming/router/rag/rag_router.py` → `MAX_CONTEXT_TOKEN_BUDGET` | RAG 检索上下文的**输入** token 上限（章节拼接 + 全局摘要后的最终值） |

固定开销（zh_CN）：system prompt ≈ 230 token、参考资料/问题标签 ≈ 10 token、聊天模板 ≈ 15 token；query 未设上限。

当前合计 ≈ 1840 token，余量约 200 token。**三者联动**：单独调大 `max_context_tokens` 而不动 `max_model_len`，会让 prompt 顶到 `max_model_len`，vLLM 截断输出或报错；单独调大 `max_tokens` 则挤压 RAG 上下文空间。

> reranker 的 `max_seq_len`（`app-server/src/com/damon/ming/ai/config/rerank/rerank-config.yaml`）是**独立**参数，表示 reranker 单次打分的输入窗口，由 `max_windows_per_node` 配合决定单 section 的覆盖上限，与 LLM token 预算无关。

## 开发指南

### 后端（app-server）

```bash
cd app-server
pip install -r requirements.txt
# 启动前确保 PostgreSQL 运行并配置 .env
python -m src.com.damon.ming.main
```

#### Python 模型与公共能力复用

- API 请求模型继承 `src/com/damon/ming/schemas/request.py` 中的 `BaseBizRequest`，保留统一的 `extra="forbid"` 配置；不要为单个请求重复定义基础配置。
- API 响应模型按成功或失败类型继承 `src/com/damon/ming/schemas/response.py` 中的 `BaseSuccessResponse[T]` 或 `BaseFailedResponse[T]`；无业务结果时使用对应的 `EmptySuccessResponse` / `EmptyFailedResponse`。不要在路由或 feature 中重新包装一套响应信封。
- 字段优先使用 Pydantic 声明式约束（`Field(max_length=..., pattern=...)`、`Literal`、`StrictStr`）；声明式约束不足以表达时才使用 `field_validator` / `model_validator`。不要添加没有业务依据的限制，也不要重复实现已有的校验。
- **YAML 配置对象一律使用 Pydantic `BaseModel`**，规则见「配置说明 → YAML 配置解析约定」；配置类不再使用 dataclass + `__post_init__`。
- 非配置的内部值对象、快照可使用 dataclass：默认 `kw_only=True`，不可变对象用 `frozen=True`；仅在需要构造后规范化、派生字段或对象不变量校验时实现 `__post_init__`，没有这些需求时不添加空方法。
- 新增通用逻辑前先检查项目已有的 `util`、`security` 和公共模块。通用格式解析、编码、时间等技术能力复用 `util`；密码学、签名、随机令牌等安全能力复用 `security`；已有业务公共能力通过其所属模块复用。确需新增时放在职责合适的公共模块，避免调用方各自复制实现；`util` 和 `security` 不应反向依赖具体业务模块。

### 前端（web-app）

```bash
cd web-app
pnpm install
pnpm dev          # 开发服务器
pnpm build        # 生产构建
```

### 网关（model-gateway）

```bash
cd model-gateway
pip install -r requirements.txt
python -m uvicorn src.com.damon.ming.model_gateway.gateway:app --host 0.0.0.0 --port 8080
```

### 添加新推理后端

1. 在 `model-gateway/config/docker/` 新建模型服务配置（容器编排）
2. `model-gateway/config/gateway.yaml` 添加路由条目（`api_key` → `upstream`）
3. `model-gateway/config/models.yaml` 登记模型规格（`max_model_len` 等）
4. `app-server` 的 `inference-config.yaml` 在 `roles` 下添加角色身份（`api_key` / `model_name` / `max_model_len`）
5. 在调用方的业务配置中提供调用参数：RAG 相关角色放 `rag-runtime.yaml` 的 `rag.{inference,guardrail,vision}`，摘要放 `summary-config.yaml`
6. `.env` 设置 `INFERENCE_SERVER={name}` 部署

## 并发控制模型

三层隔离设计，避免多用户请求互相阻塞：

### 第 1 层：信号量（asyncio.Semaphore）

| 信号量 | 来源配置 | 保护目标 |
|--------|----------|----------|
| `rag_sem` | `rag.max_concurrency`（默认 3） | RAG Phase 2 全流程：检索、上下文构造和主推理 |
| `summary_sem` | `summary.max_concurrency`（默认 2） | 文件摘要任务 |

推理路由 `InferenceRouter` 不持有全局推理信号量，并发由各入口自己声明。
护栏检测是每请求一次的轻量调用，由 `request_timeout` 限制，不单独占用上述信号量。
信号量在 `lifespan` 内创建，绑定到正确的事件循环。

### 第 2 层：模块级锁

| 锁 | 类型 | 保护目标 |
|----|------|----------|
| `_build_lock` | `threading.Lock` | BM25 索引原子替换 |
| `_nonce_cache_lock` | `asyncio.Lock` | nonce 重放缓存一致性 |
| CrossEncoder 批次锁 | `threading.Lock` | 重排模型 per-batch 隔离 |
| BM25 检索锁 | `threading.Lock` | 检索查询快照一致性 |

### 第 3 层：线程池隔离

```
ThreadPoolManager（进程单例）
├── retrieval  pool(4)    ← HybridRetriever 稠密+稀疏并发
├── document   pool(8)    ← PDF 加载 / 文档分割
├── rerank     pool(2)    ← CrossEncoder 重排专用（与 retrieval 隔离）
├── vision     pool(4)    ← 图片 VLM 描述并发（OCR 仍串行）
└── bm25       pool(1)    ← BM25 全量重建（串行，防检索池饿死）
```

应用配置控制资源组和全局 worker 预算；需要多个命名池的资源组可在 `groups` 下嵌套声明各池 worker 数，线程管理器启动时统一创建。AI 配置直接以线程池名称映射 worker 数，控制 RAG 组内部的命名池分配。当前 RAG 池容量合计 19，与 rag 预算一致；I/O 组预算 4，上传和文件下载各使用独立的 2 worker 池，避免下载与上传互相占用线程。各模块通过 `ThreadPoolManager` 获取线程池，管理器统一校验预算、统计并在关闭时回收。主推理和摘要使用异步调用，分别受 `rag_sem` / `summary_sem` 限流，不配置专用线程池。BM25 池仅用于后台串行重建，BM25 查询使用 retrieval 池。

## RAG 流水线

### 文档分块层级

知识文件进入索引前，会先按来源边界或 Markdown 标题组织，再切成可独立嵌入的 chunk：

```mermaid
flowchart TD
    F[文件] --> P[来源文档 / 页面]
    P --> G[有 section_group 时<br/>按 slide、batch 等来源边界分组]
    P --> U[没有 section_group 时<br/>有标题按标题组织，无标题按页分组]
    G --> H[Markdown 标题章节或整段文本]
    U --> H
    H --> S[section_id 分组]
    S --> C1[chunk_id：单个 chunk]
    S --> C2[chunk_id：单个 chunk]
    S --> C3[chunk_id：单个 chunk]
```

- `section_group` 是数据源提供的边界，例如 PPT 的 slide 或 XLSX/CSV 的 batch；它不是标题。没有该标记时，Splitter 使用 Markdown 标题；没有标题时按页分组。
- `section_id` 是重建文本时归并 chunk 的分组标识。同一个 `section_group` 或标题章节可以对应多个 `section_id`。
- `chunk_id` 唯一标识一个 chunk；`section_seq` 表示它在所属 `section_id` 中的顺序。
- `max_grouped_chunks_per_section` 和 `max_headed_chunks_per_section` 配置每个 `section_id` 最多归并的 chunk 数，当前分别为 2 和 5，配置文件位于 `app-server/src/com/damon/ming/ai/rag/spliter/config/splitter-config.yaml`。

```
用户查询
   │
   ▼
[Phase 0] 输入校验（纯本地规则，零 IO，微秒级）
   │ 不通过 → 直接返回错误
   ▼
[Phase 1] 护栏检测（独立超时 5s，guardrail_sem=2，超时 fail-open）
   │ 不通过 → 返回护栏拦截
   ▼
[Phase 2] RAG 检索（retrieval_sem=3，execution_timeout_seconds=30 秒预算内，不含前置护栏）
   │
   ├── Dense 检索（pgvector 余弦相似度）
   ├── Sparse 检索（BM25 + jieba 中文分词）
   └── Hybrid 融合（oversample → section 级去重 → rerank）
   │
   ▼
[Phase 3] 上下文构造
   │ system prompt（纯净指令）+ user message（参考资料 + 问题）
   │ 参考资料标签与系统 prompt 分离，防模板注入
   ▼
[Phase 4] LLM 推理（infer_sem=16）
   │ LiteLLM / Ollama / vLLM 后端
   │ 结构化 JSON 输出（Pydantic schema 约束）
   ▼
响应组装（SSE delta 事件流 / 非流式完整 JSON）
```

## 摘要服务（SummaryService）

摘要服务负责把超长文本压缩到模型窗口可接受的范围，供 RAG 上下文构造和文件综合摘要复用。对外提供两个入口：

| 入口 | 用途 | 合并结果够短时 |
|------|------|---------------|
| `run_summary` | 生成一段摘要 | 必过最终 LLM，输出连贯文字 |
| `compress_context` | 压缩上下文 | 跳过最终 LLM，直接返回拼接文本 |

### 流程说明

#### 整体流程

```
摘要(text, request_output_tokens)
│
├─ 第一步：二分查找 max_output_tokens
│     搜索区间: [min_output_tokens, min(request_output_tokens, W(window-size))]
│     循环二分，找最大的输出预算使输入空间 ≥ min_input_tokens
│     ├─ 找到 → max_output_tokens = best
│     │     └─ best < request_output_tokens 时打 warning（要求被压缩了）
│     └─ 找不到 → 抛 ValueError（窗口装不下「提示词 + min_input_tokens + min_output_tokens」）
│
├─ 第二步：算 max_input_tokens
│     W(window-size) − max_output_tokens − 提示词 − context_margin_ratio(容错量) = max_input_tokens
│
├─ 第三步：原文 token 数 ≤ max_input_tokens？
│     ├─ 是 → 单段摘要（一次 LLM 调用）
│     └─ 否 → 分段摘要（单层）
│
└─ 分段摘要（单层）：
      ├─ max_input_tokens 作为所有段合并的压缩目标
      │
      ├─ 循环切段（直到所有段都放得下为止）:
      │     │
      │     ├─ 初始段大小 = 假设 每段的 max_output_tokens = min_output_tokens 时的输入上限
      │     │     （每段输出预算越小 → 该段输入空间越大 → 段可以切得越大）
      │     │
      │     ├─ ① 按章节/段落/句子边界切段，每段带前一段末尾约 context_overlap_ratio(10%) 作上下文
      │     │     → 得到段数 N
      │     │
      │     ├─ ② 分配每段 max_output_tokens（每次循环重新计算）:
      │     │     每段 max_output_tokens = max_input_tokens / N（均分，余数给前几段）
      │     │
      │     ├─ ③ 校验每段能否放进窗口:
      │     │     该段输入（原文段+上下文）≤ _input_limit(该段 max_output_tokens)
      │     │     ├─ 全部放得下 → 跳出循环
      │     │     └─ 有放不下 → 段大小减小，回到①重新切段
      │     │           └─ 段大小减到1还放不下 → 抛 ValueError 中止
      │     │
      │     └─ 循环直到 ③ 全部放得下
      │
      ├─ 并发调用模型，每段独立生成摘要
      │     max_output_tokens_segment1 + max_output_tokens_segment2 + ... ≤ max_input_tokens
      │     每段结果截断到各自的 max_output_tokens
      │     某段失败 → 打 warning，抛异常中止所有
      │
      ├─ 拼接所有段摘要，用换行符连接
      │     ├─ 每段摘要已 ≤ 各自的 max_output_tokens
      │     └─ 如果拼接结果 > max_input_tokens → 截断到 max_input_tokens + warning 日志
      │
      ├─ 开关为「压缩上下文」且中间摘要 ≤ max_output_tokens？
      │     ├─ 是 → 直接返回拼接文本，不调模型
      │     └─ 否 ↓
      │
      └─ 最终汇总（只调一次）
            中间摘要 + 提示词 → 一次模型调用进行 summary
            ├─ 失败 → 抛异常
            └─ 成功 →
                 ├─ 结果 ≤ max_output_tokens → 直接返回
                 └─ 结果 > max_output_tokens → 截断到 max_output_tokens + warning 日志
```

### 图形流程图

```mermaid
flowchart TD
    A["摘要(text, request_output_tokens)"] --> B{"二分查找 max_output_tokens<br/>区间: [min_output_tokens, min(request_output_tokens, W)]"}
    B -->|"找到 best"| C{"best < request_output_tokens?"}
    C -->|"是"| D["打 warning：要求被压缩"]
    C -->|"否"| E["max_output_tokens = best"]
    D --> E
    B -->|"找不到"| F["抛 ValueError"]
    E --> G["算 max_input_tokens<br/>W − max_output_tokens − 提示词 − 容错量"]
    G --> H{"原文 token 数 ≤ max_input_tokens?"}
    H -->|"是"| I["单段摘要<br/>一次 LLM 调用"]
    H -->|"否"| J["分段摘要（单层）"]
    I --> K{"LLM 成功?"}
    K -->|"失败"| L["抛异常"]
    K -->|"成功"| M{"结果 ≤ max_output_tokens?"}
    M -->|"是"| N["直接返回"]
    M -->|"否"| O["截断到 max_output_tokens<br/>+ warning 日志"]
    O --> N
    J --> P["循环切段直到所有段放得下"]
    P --> Q["并发调用模型<br/>每段独立生成摘要"]
    Q --> R{"某段失败?"}
    R -->|"是"| S["抛异常中止所有"]
    R -->|"否"| T["拼接所有段摘要"]
    T --> U{"拼接结果 > max_input_tokens?"}
    U -->|"是"| V["截断到 max_input_tokens<br/>+ warning 日志"]
    U -->|"否"| W{"compress_context<br/>且结果 ≤ max_output_tokens?"}
    V --> W
    W -->|"是"| X["直接返回拼接文本"]
    W -->|"否"| Y["最终汇总<br/>一次 LLM 调用"]
    Y --> Z{"LLM 成功?"}
    Z -->|"失败"| AA["抛异常"]
    Z -->|"成功"| AB{"结果 ≤ max_output_tokens?"}
    AB -->|"是"| AC["直接返回"]
    AB -->|"否"| AD["截断到 max_output_tokens<br/>+ warning 日志"]
    AD --> AC
```

### 关键参数

| 参数 | 配置位置 | 说明 |
|------|---------|------|
| `min_input_tokens` | `summary-config.yaml` → `pipeline.min_input_tokens` | 输入空间最低保障，默认 256 |
| `min_output_tokens` | `summary-config.yaml` → `pipeline.min_output_tokens` | 输出预算最低值，默认 256 |
| `context_margin_ratio` | `summary-config.yaml` → `pipeline.context_margin_ratio` | 容错量比例，默认 0.02 |
| `context_overlap_ratio` | `summary-config.yaml` → `pipeline.context_overlap_ratio` | 分段上下文重叠比例，默认 0.1 |
| `max_summary_token` | `summary-config.yaml` → `max_summary_token` | 文件摘要的 request_output_tokens，默认 512 |

### 失败策略

- **LLM 调用失败** → 直接抛异常，不做截断兜底
- **窗口不足**（`_fit_output_budget` 返回 `None`）→ 抛 `ValueError`
- **分段放不下**（`segment_size` 缩到 1 还不行）→ 抛 `ValueError`
- **截断只发生在 LLM 返回结果超过 `max_output_tokens` 时**

## 加密协议

### 密钥交换流程

```
客户端                              服务端
  │                                   │
  ├── GET /api/encryption/key/v1 ───→ │
  │←──── RSA 公钥 (PEM) ──────────────┤
  │                                   │
  │  生成 AES-256 密钥                 │
  │  RSA-OAEP 加密 AES 密钥            │
  │                                   │
  ├── POST /api/encryption/session/v1 →│
  │  { encryptedAesKey } + Bearer token│
  │                                   ├── RSA 解密 → AES 密钥
  │                                   ├── 生成 key_id
  │                                   └── 撤销同一 session_id 旧密钥
  │←──── { keyId, expiresIn } ────────┤
  │                                   │
  │  后续请求：AES-GCM 加密 body       │
  │  + HMAC-SHA256 签名               │
  │  + nonce 重放防护                 │
```

### 请求签名

```
签名内容 = 解密后的 body (排除 signature/timestamp/nonce)
签名密钥 = HKDF(session.aes_key, sign_context)
JSON 加密请求：signature / timestamp / nonce 位于解密后的 body。
FormData 加密请求：signature / timestamp / nonce 位于表单字段。
timestamp 容差为 ±5 分钟；nonce 由进程内缓存去重约 10 分钟。
```

### 错误码体系

9 位分段式数字码：`A BB CCC DDD`

| 位 | 含义 | 示例 |
|----|------|------|
| A (第1位) | 结果位 | 1=成功, 2=失败 |
| BB (2-3位) | 系统位 | 00=当前服务 |
| CCC (4-6位) | 业务模块 | 002=加密, 003=认证, 005=Chat |
| DDD (7-9位) | 具体错误 | 001=超时, 002=格式错误 |

```
100000000 = 成功
200002001 = 加密模块 — AES 密钥格式错误
200002006 = 加密模块 — 会话过期/无效
200002009 = 加密模块 — 请求重放拦截
200002010 = 加密模块 — 空 nonce 拒绝
200003001 = 认证模块 — 缺少 Token
200005001 = Chat 模块 — 请求超时
200007001 = 系统 — 数据库故障
200007007 = 系统 — 文件系统故障
```

### 词条定义与多语言规范

- 与服务端接口请求/响应相关、需要展示给用户的词条由服务端维护，包括参数校验、认证授权、业务规则和接口处理失败等提示；服务端根据请求携带的 `X-Language` 返回对应语言的安全文案。
- 错误码是稳定的机器可读标识，前端可据此执行登录失效、跳转等控制逻辑；前端不得解析错误文案来判断业务状态。
- `biz-common/net` 只返回错误来源和状态码，不生成用户可见文案。`biz-common/net-messages` 只根据客户端错误码或无结构化 API 错误体时的 HTTP 状态码提供对应的前端词条；Feature 负责组合状态与词条并选择展示方式。服务端业务错误码不由前端词条库翻译。
- 服务端返回的 `error_msg` 是经过脱敏、可面向用户展示的文案，不得包含堆栈、SQL、密钥或其他内部调试信息。详细错误和调试上下文只写入服务端日志。
- 服务端接口文案应覆盖配置支持的语言（当前为 `zh_CN`、`zh_HK`、`en_US`）。接口失败时，前端负责选择 Toast、对话框等展示方式，并优先展示服务端返回的 `error_msg`，不得把服务端日志或原始异常直接展示给用户。
- 仅由前端本地交互产生、与接口请求/响应无关的文案（如按钮、菜单、弹窗标题和纯客户端校验提示）由前端维护，并通过前端 i18n 覆盖支持的语言。
- 请求未到达服务端或没有可用 API 错误响应时，Feature 可使用 `biz-common/net-messages` 提供的本地化网络兜底文案；该兜底不替代服务端的接口业务错误文案。

## SSE 协议

W3C EventSource 标准格式，事件流：

```
event: start                    ← 连接建立，立即发送（信号量外）
data: {"model": "Qwen2.5-7B"}

event: delta                    ← LLM 逐 token 输出
data: {"content": "你好"}

event: reasoning                ← 思考过程（reasoning 模型）
data: {"content": "让我想想..."}

event: delta
data: {"content": "，"}

event: done                     ← 结束包
data: {}

event: error                    ← 异常时替代 done
data: {"code": 200005001, "message": "请求超时"}
```

所有错误路径（校验失败、护栏拦截、超时、未知异常）都通过 SSE error 事件返回，不裸断连。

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

## 前端架构设计

### 依赖层次

```
app → features → {ui-common, data-layer(可选), biz-common, store, i18n} → core
```

- **biz-common** 是项目所有公共业务逻辑的封装模块
- **data-layer** 是可选中间层：提供 TanStack Query 的 queryFactory 和 DataApiResponse 统一解包。需要 Query 缓存/解包的模块走 data-layer，不需要的（如 encryption）直接走 biz-common-net-api
- **features 之间通过 api/ 层互相依赖**，不能直接 import 其他 feature 的具体实现
- **biz-common 内部同级子模块可以按职责单向依赖**，例如 `net → storage`；biz-common 与 i18n、store 之间仍保持模块边界
- **data-layer → biz-common/net-api** 是唯一的跨组例外：data-layer 的职责是对 netClient 进行 Query 解包封装，因此依赖 `@ming/biz-common-net-api` 获取 `netClient` 和 `BizResult` 类型。这是组合关系，非业务耦合
- 所有网络调用必须走 **biz-common/net-api** 或 **data-layer**（app、features 均适用）
- **除网络模块外，app 和 features 可以直接调用 biz-common 和 core 模块**
- **app 和 features 可以直接依赖 ui-common**；ui-common 只提供跨 feature 的展示组件，不包含业务能力
- **core 层可被任意层直接依赖**（纯技术能力，与业务无关）
- 避免循环依赖

### 模块职责

#### features 三层分离

| 层 | 职责 | 禁止 |
|----|------|------|
| **api/** | 网络请求（dataApi / netClient）、打印日志、LocalStorage 读写、返回原始 DataApiResponse | 业务逻辑、数据转换、字段映射、响应解包 |
| **hook/** | 业务逻辑、数据转换、状态管理、编排 api 层 | 直调 `@ming/data-layer` 或 `@ming/biz-common-net-*`、UI 渲染 |
| **ui/** | 纯页面展示 | 业务逻辑、数据转换、格式化计算 |

#### api/ 层细则

- 网络请求和持久化（LocalStorage）的原始入口，每个 feature 的 api/ 仅包含**本模块**的网络请求和存储原语 re-export，不引用其他 feature 的 `-api`
- 网络请求只能通过 `@ming/data-layer` 和 `@ming/biz-common-net-api` 进行
- api/ 层只做 **原始读写（透传）**：
  - 网络：发请求，返回原始 `DataApiResponse`，不解包、不转换、不做业务判断
  - 存储：re-export 存储原语（如 `getSessionContext`），不附加任何逻辑
- **禁止在 api/ 层做业务编排**——不含条件判断、不含"有缓存就跳过"、不含"失败了怎么办"
- `request` / `response` 为请求服务端的入参/出参或本地存储的 bean

#### hook/ 层细则

- **所有涉及存储读写的业务决策都在 hook/ 层**：何时读缓存、何时调 API、何时写缓存、失败如何处理
- **hook/ 层可包含 UI 相关的业务逻辑和展示工具函数**：消息格式化、时间格式化、traceId 截断等供 UI 直接渲染的函数，放在 hook/ 层而非 ui/ 层。ui/ 层只做 JSX 渲染和样式绑定
- 同模块下 ui 与 hook 之间的通讯类型（非网络请求）放在 `hook/types.ts`
- 通过 api/ 层提供的接口调用网络请求和持久化，不直接依赖存储实现（如 `@ming/biz-common-storage`）
- **hook/ 层是跨模块业务调用的唯一发起层**——通过 `@ming/feature-x-api` 获取其他模块的业务能力（hooks / 函数）；不直接 import `@ming/biz-common-net-api` 或 `@ming/data-layer`，需要的工具函数由本模块的 `api/` 层 re-export（如 `isFailure`、`EncryptionSession`），hook/ 层从 `../api` 获取，保持 api/hook 边界完整

#### ui/ 层细则

- 可直接读取 **i18n**（`t` 函数），无需通过 hook 层
- **store 的读取必须通过 hook/ 层**：store selector 可能包含业务派生逻辑（computed、derived state），且 store API 可能变更；hook/ 层封装 store 订阅，ui/ 层只消费 hook 返回的数据和 action，不直接 import store
- 可直接导入其他模块 `-api` 暴露的**纯展示组件**进行页面组合（如 `ChatChatroom`、`ChatDrawer` 等无业务逻辑的 UI 组件）
- **跨模块业务能力**（hooks / 函数）通过 hook 层透传获得，ui/ 层不直接调用其他模块 `-api` 中的业务逻辑

#### ui-common 公共展示层

- `ui-common` 位于 `web-app/src/packages/ui-common`，包名为 `@ming/ui-common`
- 只放跨 feature 可复用的视觉原语，例如 `Dialog`、`Button`、`TextField`、`Icon` 和动效样式
- `ui-common` 不得依赖 feature、hook、store、API、i18n 或 biz-common；组件通过 props 接收文案、状态和回调
- 领域 UI（如聊天消息、历史记录、语料树）留在各自 feature 的 `ui/`，不要为了复用而搬入 ui-common
- 设计 token 和基础动效由 ui-common 样式集中维护，feature 可以组合组件并传入少量布局 className


### 跨模块通信

#### 跨模块调用链路

```
ui/ → hook/ → {module}-api/ → 目标模块
```

核心原则：**api/ 层是"能力原子"（能做什么），hook/ 层是"业务编排"（什么时候做、做了之后怎么办）。**

- 跨模块**业务能力调用**（hooks / 函数）必须通过 **模块 -api** 层进行，在 **hook/** 层发起，不直接在 UI 层发起
- **不能**直接依赖另一个 feature 模块的具体实现；复用其他模块的页面也必须通过该模块的 `-api` 层暴露
- `-api` 是纯透通讯道，**不做任何业务逻辑处理**，只透传具体模块的能力。透传方式可以是 `re-export`（`export { fn } from`）或**签名一致的薄包装**（`export const fn = (...args) => origFn(...args)`），两者等价
- UI 层可以直接导入其他模块 `-api` 暴露的**纯展示组件**（无业务逻辑）进行页面组合，不视为跨模块业务调用

#### 模块间信息通信 — 通过 store 订阅通知

- 所有模块间的 **UI 状态同步**（当前选中的会话、弹窗开关、上传进度等）都通过 `@ming/store` 模块
- store 是**推模式**的跨模块通信渠道：模块 A 更新 store → 模块 B/C 通过订阅自动收到通知
- store 与 `-api` 是互补关系：`-api` 用于**拉模式**的业务能力调用（"帮我做某事"），store 用于**推模式**的状态广播（"某个状态变了"）

### 目录规范

```
features/{module}/
├── src/
│   ├── api/                # 纯透传：网络请求 + 存储原语 re-export（按需）
│   │   ├── index.ts
│   │   ├── {module}.api.ts
│   │   ├── types/          # request / response / bean
│   │   └── {module}-query.ts  # query/mutation hooks (queryFactory 在此)
│   ├── hook/               # 业务编排：状态管理 + 存储决策 + 数据转换（必须）
│   │   ├── index.ts
│   │   ├── {Module}Hook.ts
│   │   └── types.ts        # 模块内部 UI↔Hook 通讯类型
│   ├── ui/                 # 纯展示（按需）
│   │   ├── index.ts
│   │   └── {Module}.tsx
│   └── locales/            # 多语言词条（按需）
│       ├── en.json
│       └── zh.json
```

```
features/{module}-api/      # 跨模块通信中间件
└── src/
    ├── index.ts
    └── api/
        └── {module}-api.api.ts  # 纯透传（re-export 或签名一致的薄包装）
```

```
web-app/src/packages/ui-common/
├── package.json
└── src/
    ├── index.ts
    ├── styles.css
    └── ui/                   # 通用展示原语，不承载业务状态
```

> **按需原则**：`api/` 和 `ui/` 目录根据模块实际职责决定是否创建。
> - **无 api/**：模块无网络请求或持久化需求，数据全部来自其他模块（如 `chat` 作为主页面仅编排其他 feature，hook/ 层通过跨模块 `-api` 获取能力）。
> - **无 ui/**：模块无独立页面，UI 由其他模块组合消费（如 `upload`、`encryption`、`history` 的组件被 `chat-drawer` 组合使用）。

## 公共能力归属

#### 基础能力模块（core）

纯技术能力，与业务无关，可被任意层直接调用，无需通过中间层。核心原则是只跟技术有关，不包含任何业务逻辑：

core 层没有聚合包，按子包直接引用：

- `@ming/core-log` — 日志
- `@ming/core-encryption` — 加密原语
- `@ming/core-util` — 通用工具
- `@ming/core-network` — 网络基础
- `@ming/core-storage` — 存储基础能力

#### 公共展示模块

- `@ming/ui-common` — 跨 feature 的通用展示组件、图标和基础动效；不包含业务状态与 API 调用

#### 公共业务模块

业务相关的公共封装，供 features 和 app 层复用：

- `@ming/biz-common` — 公共业务逻辑
  - `@ming/biz-common-net-api` — 网络公共业务对外调用的 api 模块
  - `@ming/biz-common-storage` — 存储抽象层
  - `@ming/biz-common-net` — 网络请求客户端
  - `@ming/biz-common-debug` — 调试工具
- `@ming/data-layer` — HTTP 客户端 + TanStack QueryFactory
- `@ming/store` — 全局状态管理
- `@ming/i18n` — 国际化

## UI 设计规范

### 视觉基础

- 全站使用统一的 slate 中性色、蓝色主操作色、rose 错误色；圆角、边框、阴影和动效基础样式集中在 `@ming/ui-common`。
- 页面优先使用舒适留白：表单字段之间约 `20px`，卡片内部约 `24–32px`，同组控件间距约 `8–12px`；小屏适当收紧并保证内容不横向溢出。
- 内容层级通过字号、字重、间距和轻量边框表达，避免同一视图里堆叠多层强阴影或过多强调色。
- 图标统一使用 `@ming/ui-common` 的线性 SVG `Icon`；避免 emoji、字符画或混用不同风格的图标。

### 组件与交互

- 跨 feature 的通用弹窗、按钮、输入框使用 `Dialog`、`Button`、`TextField` 等公共组件；组件文案由 feature 的 i18n 提供，通用组件不写业务词条。
- 按钮使用语义化 `button` 和明确的 `primary`、`secondary`、`danger`、`ghost` 变体；所有交互控件需有 hover、focus-visible、disabled 状态。
- 表单使用语义化 `label`、可见错误提示和清晰的键盘焦点状态；弹窗使用 `role`、`aria-modal`、标题关联和背景点击关闭（适用时）。
- 动效用于表达打开、聚焦和状态变化，时长保持轻量；遵守 `prefers-reduced-motion`，避免影响操作与阅读。
- 通用组件只处理展示和无障碍结构；数据读取、业务判断、提交、关闭策略等仍由 feature hook 或调用方控制。

### 复用边界

- 同一视觉模式被多个 feature 使用且语义一致时，再抽入 ui-common；单 feature 的领域组件保留在 feature 内。
- 抽取时提供小而清楚的 props API，不把整段业务 JSX 或可变 className 组合器变成通用组件。

## License

MIT
