# app-server

FastAPI 后端服务 —— 认证、加密、RAG 问答、文件上传入库、摘要与视觉能力。
推理请求经 `InferenceRouter` / `EmbeddingRouter`（进程内角色路由）发往 `model-gateway`，
由网关按 api_key 分发到各 vLLM 实例。整体链路见[根 README](../README.md#推理服务架构)。

## 目录结构

```
app-server/
├── Dockerfile
├── docker-compose.yaml
├── requirements.txt
├── project.toml
└── src/com/damon/ming/
    ├── ai/                  # AI 模块（RAG + 推理 + 摘要 + 视觉）
    │   ├── errors/          # model-gateway 错误码与 OpenAI 异常适配
    │   ├── inference/       # InferenceRouter 角色路由 + vLLM 引擎
    │   ├── rag/             # RAG 全流程，rag_tool.py 为入口：
    │   │                    #   source/spliter/embedding/retriever/
    │   │                    #   rerank/constructor/summary/tokenizer…
    │   ├── summary/         # 文件摘要服务
    │   ├── vector_db/       # pgvector 向量存储
    │   └── vision/          # 视觉模型能力（图片描述）
    ├── app/                 # 应用配置 + 初始化
    │   ├── config/          # YAML 配置加载器（ai/ 下为推理与 RAG 配置）
    │   ├── tables/          # 全部业务表、索引、共享 metadata 和统一建表入口
    │   ├── encryption/      # 会话、应用密钥生命周期与 DB 存储，无会话密钥缓存
    │   └── app_initializer.py
    ├── background/          # 进程内周期任务调度器
    ├── corpus/              # 知识库语料目录
    ├── db/                  # 数据库连接池
    ├── debug/               # debug 模式开关
    ├── encryption/          # 可独立移植的加密原语和 KEK 工具
    │   ├── v1/              # AES/RSA/HMAC、字段加解密
    │   └── key_store/       # KEK 派生及会话密钥加解密工具
    ├── exception/           # 统一错误码
    ├── i18n/                # 多语言模块
    ├── limiter/             # 速率限制
    ├── log/                 # 日志
    ├── middleware/          # 中间件（加密/限流）
    ├── precheck/            # 启动预检
    ├── router/              # 路由层
    │   ├── account/         # 账号体系
    │   ├── corpus/          # 知识库目录
    │   ├── encryption/      # 密钥交换
    │   ├── history/         # 对话历史
    │   ├── rag/             # RAG 问答（含 SSE）
    │   ├── summary/         # 文件摘要
    │   └── upload/          # 文件上传（schema/service/store 分层）
    ├── schemas/             # 请求/响应 Schema
    ├── security/            # 安全原语（digest 等）
    ├── thread/              # 线程池管理器
    └── utils/               # 工具函数
```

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
| POST | `/api/corpus/upload/v1` | 文件上传 |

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

`inference-config.yaml` 只配置各推理角色的身份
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
| RAG 运行时 | `config/ai/rag/rag-runtime.yaml` | 流水线预算、并发与各角色调用参数；`rag.context_max_tokens` 为参考上下文 token 上限，`rag.execution_timeout` 为检索+推理总预算，`rag.max_concurrency` 为 `rag_sem` 并发上限 |
| RAG 模块参数 | `config/ai/rag/modules/*.yaml` | constructor / embedding / rerank / retriever / source / splitter / tokenizer / thread_pools 各模块配置，由 `rag-runtime.yaml` 的 `modules.include` 引用 |
| 加密 | `config/encryption/` | RSA 密钥大小、TTL |
| i18n | `config/i18n/` | 默认语言、支持语言列表 |
| 上传 | `config/upload/` | 文件类型白名单、大小限制 |
| 线程池预算 | `config/thread/thread-pool-config.yaml` | 配置全局及 RAG、数据库等资源组 worker 上限 |
| RAG 命名池分配 | `config/ai/rag/modules/thread_pools.yaml` | RAG 资源组内部 retrieval/document/rerank/vision/bm25 各池 worker 数 |
| 网关路由 | `../model-gateway/config/gateway.yaml` | api_key → upstream 映射 |

环境变量覆盖：
- `INFERENCE_SERVER` — 推理后端选择
- `INFERENCE_API_KEYS` — 各角色 api_key JSON
- `DB_PASSWORD` / `MASTER_KEY` — 敏感凭据

### Token 预算分配

主推理链路的 token 预算由三个参数共同约束，它们构成一条预算链，**必须同步调整**：

```
max_model_len ≥ system_prompt + labels + context_max_tokens + query + 模板开销 + max_tokens
```

| 参数 | 配置位置 | 作用 |
|---|---|---|
| `max_model_len` | `model-gateway/config/models.yaml` → 各模型 `max_model_len`（经 `model-gateway-models.env` 导出为 vLLM `--max-model-len`，app-server 启动时经 `/v1/internal/model-config` 读回） | vLLM 单次请求的总长度上限（prompt + 输出），硬约束；按模型分别配置 |
| `max_tokens` | `config/ai/rag/rag-runtime.yaml` → `rag.inference.options.max_tokens`（可选，调用方显式指定输出上限） | 主推理的**输出** token 上限 |
| `context_max_tokens` | `config/ai/rag/rag-runtime.yaml` → `rag.context_max_tokens`（当前 2048） | RAG 检索上下文的**输入** token 上限（章节拼接 + 全局摘要后的最终值） |

`query_max_chars`（同文件，当前 8000）限制用户输入字符数，是独立于 token 预算的资源保护。

**三者联动**：单独调大 `context_max_tokens` 而不动 `max_model_len`，会让 prompt 顶到 `max_model_len`，vLLM 截断输出或报错；单独调大 `max_tokens` 则挤压 RAG 上下文空间。调整 `system_prompt` 或标签文案后需重新核算固定开销（prompt 约几百 token，随版本变化，勿沿用旧估值）。

> reranker 的 `max_seq_len`（`config/ai/rag/modules/rerank.yaml`，各 role 分别配置）是**独立**参数，表示 reranker 单次打分的输入窗口，与 LLM token 预算无关。

## 开发指南

```bash
cd app-server
pip install -r requirements.txt
# 启动前确保 PostgreSQL 运行并配置 .env
python -m src.com.damon.ming.main
```

### Python 模型与公共能力复用

- API 请求模型继承 `src/com/damon/ming/schemas/request.py` 中的 `BaseBizRequest`，保留统一的 `extra="forbid"` 配置；不要为单个请求重复定义基础配置。
- API 响应模型按成功或失败类型继承 `src/com/damon/ming/schemas/response.py` 中的 `BaseSuccessResponse[T]` 或 `BaseFailedResponse[T]`；无业务结果时使用对应的 `EmptySuccessResponse` / `EmptyFailedResponse`。不要在路由或 feature 中重新包装一套响应信封。
- 字段优先使用 Pydantic 声明式约束（`Field(max_length=..., pattern=...)`、`Literal`、`StrictStr`）；声明式约束不足以表达时才使用 `field_validator` / `model_validator`。不要添加没有业务依据的限制，也不要重复实现已有的校验。
- **YAML 配置对象一律使用 Pydantic `BaseModel`**，规则见「配置说明 → YAML 配置解析约定」；配置类不再使用 dataclass + `__post_init__`。
- 非配置的内部值对象、快照可使用 dataclass：默认 `kw_only=True`，不可变对象用 `frozen=True`；仅在需要构造后规范化、派生字段或对象不变量校验时实现 `__post_init__`，没有这些需求时不添加空方法。
- 新增通用逻辑前先检查项目已有的 `util`、`security` 和公共模块。通用格式解析、编码、时间等技术能力复用 `util`；密码学、签名、随机令牌等安全能力复用 `security`；已有业务公共能力通过其所属模块复用。确需新增时放在职责合适的公共模块，避免调用方各自复制实现；`util` 和 `security` 不应反向依赖具体业务模块。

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
- `max_chunks_per_grouped_section`（当前 2）和 `max_chunks_per_heading_section`（当前 5）配置每个 `section_id` 最多归并的 chunk 数；`chunk_token_size`（768）与 `chunk_overlap`（60）控制 chunk 粒度，配置文件位于 `config/ai/rag/modules/splitter.yaml`。

```
用户查询
   │
   ▼
[Phase 0] 输入校验（query_max_chars=8000 字符上限，纯本地规则，微秒级）
   │ 超限 → 直接返回错误
   ▼
[Phase 1] 护栏检测（guardrail role，request_timeout=5s，超时 fail-open）
   │ 不通过 → 返回护栏拦截
   ▼
[Phase 2] RAG 检索（rag_sem 并发槽 + execution_timeout=120s 总预算，含等待槽）
   │
   ├── Dense 检索（pgvector 余弦相似度，dense_top_k=30）
   ├── Sparse 检索（BM25 + jieba 中文分词，sparse_top_k=30）
   └── Hybrid 融合（oversample → section 级去重 → rerank，retrieve_top_k=20，rerank top_k=5）
   │
   ▼
[Phase 3] 上下文构造（context_max_tokens=2048 预算，超限走全局摘要/截断）
   │ system prompt（纯净指令）+ user message（参考资料 + 问题）
   │ 参考资料标签与系统 prompt 分离，防模板注入
   ▼
[Phase 4] LLM 推理（InferenceRouter.stream → model-gateway → vLLM）
   │ 逐 token 输出，reasoning / content 分离（StreamToken.type）
   ▼
响应组装（SSE delta 事件流 / 非流式完整响应）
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
