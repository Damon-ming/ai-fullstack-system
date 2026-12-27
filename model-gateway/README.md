# model-gateway

vLLM API 网关 —— 按 api_key 路由的 OpenAI 兼容反向代理。
不感知业务语义，只做「路由 key → upstream」查表、Authorization 换 key、SSE 透传与错误归一。
与 app-server 进程内的 `InferenceRouter` / `EmbeddingRouter` 是两个不同层次的 "gateway"，
整体链路见[根 README](../README.md#推理服务架构)。

## 目录结构

```
model-gateway/
├── Dockerfile
├── docker-compose.yaml          # 网关 + 按 INFERENCE_SERVER include 的 vLLM 编排
├── prepare-env.sh               # 生成 Compose 插值用的模型环境变量
├── model-gateway-models.env     # 由 export_model_env.py 生成，不入库
├── requirements.txt
├── src/com/damon/ming/model_gateway/
│   ├── gateway.py               # FastAPI 应用入口（lifespan 连接池 + 异常处理）
│   ├── config.py                # gateway.yaml / models.yaml 加载与校验
│   ├── model_config.py          # 内部模型配置接口
│   ├── proxy.py                 # 全路径透传代理（核心）
│   ├── sse.py                   # SSE 分帧、错误事件构造与归一
│   ├── upstream_error.py        # 上游错误 → Gateway.* 稳定错误码
│   ├── error_schema.py          # 错误响应数据结构（GatewayErrorCode）
│   └── export_model_env.py      # models.yaml → .env 导出脚本
└── config/
    ├── gateway.yaml             # 路由表（api_key → upstream + upstream_key）
    ├── models.yaml              # 模型固定规格（max_model_len / dimension）
    ├── models-directory.md      # 模型目录说明
    └── docker/                  # vLLM 容器编排片段
        ├── basic/               #   基础模型服务
        ├── upgrade/             #   升级模型服务
        ├── maximum/             #   大显存模型服务
        ├── vllm-common.yaml     #   公共继承配置
        ├── vllm-guardrail.yaml  #   护栏模型
        └── vllm-vision.yaml     #   视觉语言模型
```

## 配置文件

### `config/gateway.yaml` — 路由表

```yaml
routes:
  ak_inference_001:                  # app-server 侧使用的路由 key
    upstream: http://vllm-inferences-001:8000   # vLLM 实例地址
    upstream_key: uk_inference_001              # 转发给上游的鉴权 key
```

- 路由层不感知业务语义，只认 `api_key → upstream` 映射；每个 vLLM 实例只加载一个模型。
- 每个实例使用**独立的 upstream_key**（P0-4 安全要求），单 key 泄露不扩散。
- 启动时 `load_gateway_config` 做结构校验：upstream 必须是合法 HTTP(S) 基础地址，
  upstream_key 必填，api_key 去空格后不可重复。

### `config/models.yaml` — 模型固定规格

```yaml
models:
  Qwen2.5-1.5B-Instruct:
    max_model_len: 4096
  BAAI/bge-m3:
    max_model_len: 8192
    dimension: 1024        # 仅 embedding 模型需要
```

这是**模型窗口的唯一来源**，同时派生三处：

1. `export_model_env.py` → `model-gateway-models.env` → Compose 插值 → vLLM `--max-model-len`
2. `GET /v1/internal/model-config` → app-server 启动时拉取，填充各推理 role 的 `max_model_len`
3. `gateway.yaml` 路由表中的模型名与 `models.yaml` 的键、`--served-model-name`、本地目录名保持一致

修改模型窗口后需重新生成 env 并重启对应服务：`python -m src.com.damon.ming.model_gateway.export_model_env`（或 `prepare-env.sh`）。

### `config/docker/` — vLLM 容器编排

按部署档位组织（basic / upgrade / maximum），`vllm-common.yaml` 提供公共继承配置。
`docker-compose.yaml` 通过 `include` + `INFERENCE_SERVER` 环境变量选择启用哪些实例；
当前实际启用哪些实例以 `docker-compose.yaml` 的 include 列表为准（大量实例默认注释停用）。

## 接口

### `ANY /v1/{path:path}` — OpenAI 兼容代理（proxy.py）

全路径透传，不解析请求体：

1. 从 `Authorization: Bearer <key>` 提取 api_key，查 `gateway.yaml` 路由表；无效 → `401 Gateway.INVALID_API_KEY`
2. 请求体限制 10 MiB；`stream: true` 走 `_forward_stream`，否则 `_forward_buffered`（ConnectError 重试一次）
3. 换掉 Authorization 为该路由的 `upstream_key`，转发到 `upstream + 原始 path + query`
4. 响应头过滤 hop-by-hop 头；SSE 响应按帧透传，**只改写 error 事件**为统一错误格式

### `GET /v1/internal/model-config` — 内部模型配置（model_config.py）

返回 `models.yaml` 的 models 段（`max_model_len` / `dimension`），供 app-server 启动时读取。
不走 api_key 鉴权，仅靠容器网络隔离（ai-network 内可达）。

## 错误码体系

对外错误为统一结构 `{"error": {"code": "Gateway.XXX", "message": "..."}}`，
HTTP 与 SSE error 事件共用（`error_schema.py`）：

| code | 触发场景 |
|------|---------|
| `Gateway.INVALID_API_KEY` | api_key 不在路由表 |
| `Gateway.BODY_TOO_LARGE` | 请求体 > 10 MiB |
| `Gateway.INVALID_REQUEST` | Content-Length 非法 / 上游 400/422 |
| `Gateway.CONTEXT_LIMIT` | 上游 context length 超限 |
| `Gateway.TIMEOUT` | 上游超时（12000s） |
| `Gateway.RATE_LIMITED` | 上游 429 |
| `Gateway.UNAVAILABLE` | 上游连接失败 / 503 |
| `Gateway.UPSTREAM_ERROR` | 其他上游异常 |
| `Gateway.MODEL_ERROR` | 未识别的上游错误 |
| `Gateway.NOT_READY` | 连接池未就绪 |
| `Gateway.INTERNAL_ERROR` | 网关内部错误 |

上游 vLLM 的原始错误由 `upstream_error.py` 归一为上述稳定错误码；
SSE 流中只替换 error 事件，token 帧原样透传。

**注意**：`GatewayErrorCode` 在本服务（`error_schema.py`）与 app-server
（`ai/errors/gateway_error.py`）各有一份相同的 Literal 拷贝，是两服务间唯一的强类型契约，
新增错误码需两侧同步。

## SSE 处理

- 按 `\n\n` / `\r\n\r\n` 分帧（`sse.py: take_sse_frame`），支持任意 TCP 分块
- `normalize_sse_frame` 只替换 `event: error` 或 body 含 `error` 的帧；普通 token 原样透传
- 网关自身产生的错误（超时/连接失败）以 `event: error` + 统一 JSON 体注入流尾，不裸断连

## 本地运行

```bash
cd model-gateway
pip install -r requirements.txt
python -m uvicorn src.com.damon.ming.model_gateway.gateway:app --host 0.0.0.0 --port 8080
```

配置文件路径在 `gateway.py` 中硬编码为 `/etc/gateway/gateway.yaml` 和 `/etc/gateway/models.yaml`
（Docker 中 bind mount 只读挂载）；本地运行需自行准备该路径或调整常量。

## 添加新推理后端 / 新模型实例

完整流程见[根 README → 推理后端切换](../README.md#推理后端切换)。网关侧涉及：

1. `config/docker/` 新建或启用模型服务 Compose 片段（`--served-model-name` 与 `models.yaml` 键一致，`--api-key` 用独立 upstream_key）
2. `config/models.yaml` 登记模型规格（`max_model_len`，embedding 加 `dimension`）
3. `config/gateway.yaml` 添加 `ak_* → upstream + upstream_key` 路由
4. 重新生成 `model-gateway-models.env`（`prepare-env.sh`）
5. app-server 侧在 `inference-config.yaml` 的 `roles` 下添加角色身份（`api_key` / `model_name`）

## 安全注意事项

- **网关→上游为明文 HTTP**（`http://vllm-*:8000`）：限于 Docker ai-network 内部，不经宿主机/公网；
  上公网或多租户前需评估 mTLS / 服务网格。
- **路由配置含明文 key**：`gateway.yaml` 通过 bind mount 只读挂载，不烘焙进镜像层。
- **无入口限流**：网关未按 api_key 限流/限并发，靠网络隔离 + 上游 `max_num_seqs` 兜底；
  对外开放前需补 API key 级限流。
- **`/docs` 暴露**：FastAPI 默认 Swagger UI 可访问路由/schema；当前仅内网可达，上公网前应关闭。
- **无 CPU/内存 limits**：Compose 未配 `deploy.resources.limits`，单租户可控，多租户前需补。
