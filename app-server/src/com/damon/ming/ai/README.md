# RAG 模块（ai/rag）

RAG 全流程实现，`rag_tool.py` 中的 `RagChoreographer` 是进程级单例容器和检索线程编排层。
对外入口：

- **检索问答**：`build_rag_context(query, ...)` → 返回 `RagContext`（参考文本 + 引用），供路由层组装 SSE/非流式响应。
- **索引入库**：`rag.index` property 直接暴露内部 `KnowledgeIndexService`，向量/BM25 写入、删除和索引对账都在这一层；
- **文档加载**：`load_source_files` 在 document 池中按数据源配置解析指定文件（摘要等旁路使用）。

> 摘要压缩（`ai/summary/`）和摘要分词器是被 RAG 复用的独立模块，在本文档中说明其在检索链路中的角色；实现细节以 `ai/summary/` 为准。

线程模型：全局线程预算由 `app/config/thread` 控制，RAG 内部命名池分配由 `rag-runtime.yaml` 的 `modules/thread_pools.yaml` 控制；异步 AI 函数（如 `SummaryService.compress_context`）直接调用，取消由 `asyncio.CancelledError` 穿透所有 await 层。

## 检索链路（问答）

### 总流程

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
   └── Hybrid 融合（oversample → section 级去重，retrieve_top_k=20）
   │
   ├── 章节重构（SectionReconstructor：同 section_id 的 chunk 归并为完整章节，
   │   批量回库一次 OR 查询拉全量分片）
   ├── rerank 重排（rerank 池，top_k=5）
   │
   ▼
[Phase 3] 参考引用构建（reference/：ranked_nodes → RagReference 定位信息）
   │
   ▼
[Phase 4] 上下文构造（context_max_tokens=2048 预算，超限走全局摘要/截断）
   │ system prompt（纯净指令）+ user message（参考资料 + 问题）
   │ 参考资料标签与系统 prompt 分离，防模板注入
   ▼
[Phase 5] LLM 推理（InferenceRouter.stream → model-gateway → vLLM）
   │ 逐 token 输出，reasoning / content 分离（StreamToken.type）
   ▼
响应组装（SSE delta 事件流 / 非流式完整响应）
```

> Phase 0/1/5 在路由层与 `rag_tool.py` 之外；`build_rag_context` 覆盖 Phase 2 的检索、重构、重排，以及 Phase 3 的引用构建和 Phase 4 的拼接与超限摘要（预算内部分）。

### Hybrid 融合编排（retriever/）

`HybridRetriever.retrieve` 是 Phase 2 的核心：稠密（pgvector 向量）与稀疏（BM25 关键词）两路并发召回，RRF 融合后按 section 去重，必要时循环扩大召回窗口。

```
入口：retrieve(query, metadata_filter, cancel_event)
配置：retrieve_top_k=20, dense_top_k=30, sparse_top_k=30,
      dense_weight=0.7, sparse_weight=0.3, fuse_k=40,
      max_mult=5, rrf_mult=2, dedup_by_section=True

multiplier = 1
sparse_pool = 未取           # BM25 候选池（只取一次）

┌─ while multiplier <= 5 ─────────────────────────────────────────┐
│                                                                  │
│  ① 计算本轮两路召回数                                            │
│     cur_dense_top_k  = dense_top_k  × multiplier   → 30,60,90,120,150 │
│     cur_sparse_top_k = sparse_top_k × multiplier   → 30,60,90,120,150 │
│                                                                  │
│  ② 并发提交（提交到 retrieval 线程池）                            │
│     dense_future  = dense.retrieve_with_score(                   │
│                        query, cur_dense_top_k,                   │
│                        dedup_by_section=True,                    │
│                        metadata_filter)                          │
│         └─ embed_query → pgvector 余弦相似度 → 可选 section 去重    │
│                                                                  │
│     sparse_future = sparse.get_ranked_candidates(   ← 仅首轮      │
│                        query, sparse_top_k × max_mult)           │
│         └─ BM25 只算分一次，取 30×5=150 个排序候选，之后复用        │
│                                                                  │
│  ③ asyncio.wait(FIRST_COMPLETED) 等两路完成                       │
│     ├─ dense 完成且 cancel_event 置位 → 取消 sparse，返回 []       │
│     ├─ dense 失败 → 打 warning，用 sparse 兜底                    │
│     └─ sparse 失败 → 打 warning，用 dense 兜底                    │
│                                                                  │
│  ④ sparse.prepare_candidates(sparse_pool, cur_sparse_top_k, ...) │
│     截前 cur_sparse_top_k → metadata_filter 过滤 → section 去重    │
│                                                                  │
│  ⑤ RRF 融合（rrf.py）                                            │
│     rrf_top_k = retrieve_top_k × rrf_mult = 20 × 2 = 40           │
│     score(node) = Σ  weight_i / (fuse_k + rank_i)                 │
│                  = 0.7/(40+rank_dense) + 0.3/(40+rank_sparse)     │
│     按 node_id 去重累计 → 降序取前 40 个 (node, score)             │
│                                                                  │
│  ⑥ dedup_by_section=False → 直接返回前 retrieve_top_k(20)，结束    │
│                                                                  │
│  ⑦ dedup_by_section=True：                                        │
│     deduped = dedup_by_section(fused_40, retrieve_top_k=20)       │
│     ├─ len(deduped) ≥ 20 → 返回前 20，结束                      │
│     └─ len(deduped) < 20  → multiplier += 1，回到 ①               │
│           （dense 每轮重查 pgvector；sparse 复用 150 候选池，        │
│             只是把截取窗口从 30 扩到 60/90/120/150）                 │
│                                                                  │
└──────────────────────────────────────────────────────────────────┘

兜底：multiplier 超过 5 仍凑不够 20 个 section
      → 返回 deduped 里已有的（可能 <20，诚实返回）
```

#### 各轮次参数变化

`multiplier` 只扩大两路**召回深度**（dense/sparse 的 top_k），RRF 融合后的截取数 `rrf_top_k=40` 和最终交付数 `retrieve_top_k=20` **固定不变**——后续轮次只是让 40 个名额的竞争更充分，而非扩大输出窗口。

| 轮次 | multiplier | dense_top_k | sparse 截取 | RRF 融合后取 | section 去重后 |
|---|---|---|---|---|---|
| 1 | 1 | 30 | 30 | 40 | 若 ≥20 → 返回 |
| 2 | 2 | 60 | 60 | 40 | 若 ≥20 → 返回 |
| 3 | 3 | 90 | 90 | 40 | 若 ≥20 → 返回 |
| 4 | 4 | 120 | 120 | 40 | 若 ≥20 → 返回 |
| 5 | 5 | 150 | 150 | 40 | 兜底返回 |

### 章节重构（SectionReconstructor）

混合检索命中的是 chunk 级节点；送给 rerank 和 LLM 之前，需要把同一 `section_id` 下的所有 chunk 归并成完整章节。`SectionReconstructor`（`constructor/`）只做这一次合并，不含摘要逻辑，线程编排由 `RagChoreographer` 负责。

```
reconstruct_sections_to_nodes(vector_store, hit_nodes)
│
├─ ① 提取章节键：从 hit_nodes.metadata 收集 (file_sha256, section_id) 去重
│
├─ ② 批量回库：N 个章节键 → N 个 metadata filter
│     → vector_store.get_by_metadata_batch(filters) 一次 OR 查询拉全量 chunk
│     （把 N 次向量查询合并为 1 次，查询提交到 retrieval 线程池）
│
├─ ③ 分组：返回的 chunk 按 (file_sha256, section_id) 分组
│
└─ ④ 合并：每个 section_id 生成一个 TextNode
      ├─ 按 section_seq 排序
      ├─ 每块裁掉开头 reconstruction_skip_chars 个字符
      │   （splitter 入库时记录的与前一块重叠的前缀长度，避免拼接重复）
      └─ metadata 取首块白名单字段（file/section/header/heading 等）
```

`merge_nodes_to_text` 在拼接阶段（rerank 之后）使用：把多个章节 node 拼成 LLM 输入文本，每个 node 前按 `constructor.yaml` 的 `source_label_template` / `heading_label_template` 附加 `[Source: ...]` / `[Section: ...]` 标签，标题路径用 `heading_separator`（`" > "`）连接。配置由 `ConstructorConfig`（pydantic，`extra="forbid"`）校验，模板必须包含 `{value}` 占位符。

### 重排（rerank/）

#### rerank() 主流程

```
入口：rerank(query, nodes, cancel_event, top_k=None)
配置：top_k=5, window_overlap=128, max_windows_per_node=5,
      score_threshold=0.5, include_heading=true, batch_size=16

① 窗口展开（每个 node → 1..N 个打分文本）
   for node in nodes:
     ├─ prefix = _heading_prefix(node)
     │    include_heading 开启且 metadata 有 heading_path
     │    → "[章节 > 路径]\n" 前缀；无 heading（如 PDF）→ 空串
     │
     └─ windows = _split_into_windows(node.text, prefix, ...)
          ├─ window_overlap=0 → 整段一条（truncate 兜底）
          ├─ token_ids ≤ window_size → 一条
          └─ 否则按 step = window_size - overlap 滑窗
               窗口数 > max_windows_per_node
               → _uniform_sample_indices 均匀采样（保首尾）+ warning
               window_size = max_seq_len - query_tokens - prefix_tokens
                             - pair_special_tokens   # 保证不超长截断

② 批量打分 model.score_pairs(query, all_texts, cancel_event)
   ├─ 按 batch_size 分批；批次间检查 cancel_event → 返回 []
   ├─ _infer_lock 串行化 tokenizer + GPU 推理（控制显存峰值，
   │   允许 rerank 线程交替持锁）
   ├─ cancel → 返回 []，rerank 短路返回 []
   └─ ※ score_pairs 内部因引擎而异（rerank 主流程两者一致）：
        cross_encoder = pair 编码 + sigmoid(logit)
        qwen3        = chat 模板 + P(yes) softmax（见下方引擎对比表）

③ 按 node 聚合：node_score = max(窗口分数)
   （任一窗口高度相关即认为该 section 相关）

④ 排序 + 阈值过滤 + 截断
   scored_pairs 按 score 降序
   → score_threshold 过滤（score ≥ 0.5）
   → 取前 top_k
```

#### 两个引擎实现

| | `cross_encoder`（BGE-Reranker-v2-M3） | `qwen3`（Qwen3-Reranker-4B） |
|---|---|---|
| 模型 | `AutoModelForSequenceClassification`，logits 经 sigmoid → [0,1] | `AutoModelForCausalLM`，取最后位置 yes/no token softmax 的 P(yes) |
| 输入构造 | tokenizer 直接编码 `[query, doc]` pair | 手工拼 system/user/assistant 模板（`<Instruct>/<Query>/<Document>`），prefix/suffix token 预算计入 `pair_special_token_count` |
| padding | 右填充（默认），读全序列分类 logit，方向无所谓 | **左填充（必须）**：`padding_side="left"`，因果 LM 只读最后一个位置的 logits，右填充会让末位全是 PAD；`pad_token` 缺失时用 `eos_token` 兜底 |
| dtype | 默认（fp32） | cuda 上强制 `float16`，cpu 上 `float32` |
| 显存/速度 | ~2B 分类模型，batch_size=16，显存占用小 | 4B 自回归模型逐 token 前向，batch_size=4，更吃显存、更慢 |
| 注册 | `@register_reranker("cross_encoder")` | `@register_reranker("qwen3")` |

切换引擎只需改 `rerank.yaml` 的 `active_role`（或给 role 换 `engine`），代码零改动——这就是注册表 + params 注入设计的目的。

### 参考引用构建（reference/）

`ReferenceBuilder`（`reference/`）在 rerank 之后、`merge_nodes_to_text` 拼接之前运行：
它不解析文件，只把 `ranked_nodes`（top_k=5）的 `(file_sha256, section_id)` 回查到
raw hit 的 metadata，按扩展名把定位字段翻译成 `RagReference`，随 `RagContext` 返回给路由层。

```mermaid
flowchart TD
    RN["ranked_nodes (top_k=5)"] --> KEY["metadata: file_sha256 + section_id"]
    KEY --> HIT["hit = hits_by_section[(sha256, section_id)]<br/>取 hit.metadata"]
    HIT --> EXT["file_name → extract 扩展名"]
    EXT --> ENG{"source_engine"}

    ENG -->|pdf / doc| P["type=page<br/>start = PAGE_START or PAGE"]
    ENG -->|csv / xlsx| R["type=row<br/>start = ROW_START<br/>xlsx 附 SHEET_NAME"]
    ENG -->|pptx| S["type=slide<br/>start = SLIDE_INDEX"]
    ENG -->|md / html| H["type=heading<br/>path = HEADING_PATH"]
    ENG -->|text| L["type=line<br/>start = LINE_START"]

    P & R & S & H & L --> LOC["RagReferenceLocation"]
    ENG -.->|字段缺失/类型不符| NOL["location = None"]

    LOC & NOL --> SNIP["snippet = hit.text 截取前40字符"]
    SNIP --> REF["RagReference<br/>file_id / file_name / location / snippet"]
```

- `hits_by_section` 在遍历 `raw_nodes` 时构建，同 `(file_sha256, section_id)` 多个 chunk
  只保留 score 最高的 hit——引用坐标取 chunk 级 metadata（`page_start`/`row_start`/
  `slide_index`/`heading_path`/`line_start`），而非合并后 section node 的白名单子集。
- 扩展名 → `source_engine` 的映射由 `source_manager.get_extension_engine_map()`
  （`source.yaml`）注入；不在映射中的文件在建表阶段已被过滤，不产生引用。
- 定位字段缺失或类型不符（如非正整数页码、空标题路径）时 `location=None`，
  引用仍保留 `file_name` 与 `snippet`。

### 摘要压缩（SummaryService）

检索链路 Phase 4 在 `context_max_tokens` 超限时调用摘要服务。`SummaryService` 实现在独立模块 `ai/summary/`（`summary_service.py`），RAG 超限压缩（`compress_context`）与文件综合摘要（`run_summary`）共用。

摘要服务负责把超长文本压缩到模型窗口可接受的范围。对外提供两个入口：

| 入口 | 用途 | 合并结果够短时 |
|------|------|---------------|
| `run_summary` | 生成一段摘要 | 必过最终 LLM，输出连贯文字 |
| `compress_context` | 压缩上下文 | 跳过最终 LLM，直接返回拼接文本 |

#### 流程说明

##### 整体流程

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

#### 图形流程图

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

#### 关键参数

| 参数 | 配置位置 | 说明 |
|------|---------|------|
| `min_input_tokens` | `summary-config.yaml` → `pipeline.min_input_tokens` | 输入空间最低保障，默认 256 |
| `min_output_tokens` | `summary-config.yaml` → `pipeline.min_output_tokens` | 输出预算最低值，默认 256 |
| `context_margin_ratio` | `summary-config.yaml` → `pipeline.context_margin_ratio` | 容错量比例，默认 0.02 |
| `context_overlap_ratio` | `summary-config.yaml` → `pipeline.context_overlap_ratio` | 分段上下文重叠比例，默认 0.1 |
| `max_summary_token` | `summary-config.yaml` → `max_summary_token` | 文件摘要的 request_output_tokens，默认 512 |

#### 失败策略

- **LLM 调用失败** → 直接抛异常，不做截断兜底
- **窗口不足**（`_fit_output_budget` 返回 `None`）→ 抛 `ValueError`
- **分段放不下**（`segment_size` 缩到 1 还不行）→ 抛 `ValueError`
- **截断只发生在 LLM 返回结果超过 `max_output_tokens` 时**

## 索引链路（入库）

### 文档分块（StructuredDocumentSplitter）

入库侧把 source 解析出的「按页 Document 列表」切成带 metadata 的 TextNode chunk，产出三级结构：**文件 → 逻辑单元 → section → chunk**。先确定「逻辑单元」边界，再在单元内按标题切 section，最后把超长 section 切成 chunk。

层级总览：

```mermaid
flowchart TD
    F["文件（file_sha256）"] --> B{"逻辑单元边界<br/>（按优先级取第一个命中）"}
    B -->|"① 有 SECTION_GROUP"| G1["按 slide / batch 等来源边界分组"]
    B -->|"② 无显式边界、有 Markdown 标题"| G2["整文件合并为一个逻辑单元"]
    B -->|"③ 无显式边界、无标题"| G3["每页一个单元（page:N）"]
    G1 --> M["MarkdownNodeParser 按标题切 section<br/>（无标题时整单元为一个 section）"]
    G2 --> M
    G3 --> M
    M --> S{"section tokens ≤ chunk_token_size?"}
    S -->|"是"| C1["单个 chunk<br/>section_seq = 0"]
    S -->|"否"| TB{"含 Markdown 表格?"}
    TB -->|"是"| TBL["表格感知切分<br/>表格段按行切+重复表头<br/>普通段走 TokenTextSplitter"]
    TB -->|"否"| SEM{"semantic_chunking 开启?"}
    SEM -->|"是"| SE["语义分块<br/>按句子 embedding 相似度断句<br/>贪心合并到 chunk 预算"]
    SEM -->|"否"| T["TokenTextSplitter 硬切"]
    TBL --> D
    SE --> SE2{"切分成功?"}
    SE2 -->|"是"| D
    SE2 -->|"否（句子<2 / >3000 /<br/>embedding 失败 / 单句超限）"| T
    T --> D
    D{"chunk 数超过<br/>max_chunks_per_* 上限?"}
    D -->|"否"| C2["挂在原 section_id 下<br/>seq 从 0 连续编号"]
    D -->|"是"| C3["拆成派生 section_id_0 / _1 / …<br/>每组 seq 重新从 0 计数"]
```

超限 section 的切分策略选择（按优先级）：

1. **含 Markdown 表格** → 表格感知切分（`TableAwareSplitter`）：表格段按行切+重复表头，普通文本段走 `TokenTextSplitter`
2. **无表格 + `semantic_chunking` 开启** → 语义分块（`SemanticSplitter`）：按句子 embedding 相似度断句，贪心合并到 chunk 预算
3. **语义分块失败回退**（句子 <2 / 句子 >3000 / embedding 调用失败 / 合并后单 chunk 超 768）→ 回退 `TokenTextSplitter` 硬切
4. **无表格 + `semantic_chunking` 关闭** → 直接 `TokenTextSplitter` 硬切

三个标识的分工：

| 标识 | 含义 | 生成规则 |
|------|------|---------|
| `section_group` | 数据源显式边界（slide/batch），**不是标题**；`page:N` 兜底分组也存在这里 | source 层写入 metadata |
| `section_id` | 章节重建时归并 chunk 的分组键 | `section_{file_sha256}_{sha256(section_group:text 或 text)[:32]}`；超 chunk 数上限时追加 `_0/_1/…` 派生 |
| `chunk_id` | 唯一标识一个 chunk | `chunk_{file_sha256}_{sha256(section_id:section_seq:text)[:32]}` |
| `section_seq` | chunk 在所属 `section_id` 内的序号 | 组内从 0 开始；派生组各自重新计数 |

两个 chunk 数上限按逻辑单元类型取值（`spliter.py`）：带 `SECTION_GROUP` 的单元用 `max_chunks_per_grouped_section`（当前 2），纯标题章节用 `max_chunks_per_heading_section`（当前 5）；`chunk_token_size`（768）与 `chunk_overlap`（60）控制粒度，配置在 `config/ai/rag/modules/splitter.yaml`。

实现位于 `spliter/`（`spliter.py` + `table_splitter.py`），纯同步实现、不感知线程池；调用方通过 document_pool 提交执行——增量入库在 `corpus/index_service.py`（`ingest_files` 按文件粒度调 `split`），启动对账在 `corpus/bootstrap.py`（按 file_sha256 分组调 `split`）。

```
split(docs)
│
├─ ① _merge_documents_by_file (**把「页」重新组织成「逻辑文档」**)：同一 file_sha256 的页面 Document 合并为逻辑文档
│     ├─ 按 PAGE 排序
│     ├─ 判断全文是否含 Markdown 标题（^#{1,6}）
│     │    ├─ 有标题 → 按 SECTION_GROUP 分逻辑组（group=None 的页归入无组）
│     │    └─ 无标题 → 无 group 的页退化为 page:N 独立章节
│     ├─ 组内页面文本用 "\n\n" 拼接，记录 (字符偏移 → 页码) 映射表
│     └─ 合并 metadata：file_* / SECTION_GROUP / SOURCE_METADATA_KEYS /
│          LINE_START（按首行缩进换算为行号）
│
├─ ② _process_single_document：逐个合并文档
│     ├─ MarkdownNodeParser 按标题切 section（自动保留 HEADER_PATH 标题链）
│     └─ 每个 section：
│          ├─ section_id = section_{file_sha256}_{sha256(section_group:text 或 text)[:32]}
│          ├─ tokens ≤ chunk_token_size → 整节一个 chunk（section_seq=0）
│          └─ tokens > chunk_token_size → 超大章节分割：
│               ├─ TableAwareSplitter.find_table_blocks 检测 Markdown 表格区域
│               ├─ 含表格 → 表格感知切分（table_splitter.py）：
│               │     普通文本段走 TokenTextSplitter；表格段整块保留，
│               │     超限表格按行拆分、每个子表重复表头+分隔行，
│               │     节点标 CONTENT_TYPE="table"
│               ├─ 无表格 → TokenTextSplitter（chunk_token_size / chunk_overlap）
│               ├─ 子块数超过 max_chunks_per_{grouped,heading}_section 时
│               │   拆成派生 section_id_{group_index}，seq 取模归位，
│               │   每组首块 reconstruction_skip_chars=0
│               ├─ 相邻块计算 reconstruction_skip_chars
│               │   （由字符偏移推出重叠前缀，校验文本一致后才写入；
│               │    表格块跳过该计算）——这就是 constructor 重建时
│               │    裁掉重复前缀的依据
│               └─ _attach_metadata：chunk_id / section_id / section_seq /
│                    char_start/end / total_chunks_in_section /
│                    page_start/end（偏移映射回页码）/ token_count /
│                    heading_path（由 header_path 复制）
│
└─ ③ 回填 source_details 到所有节点，按 char_start 换算逐节点 LINE_START
```

**`_merge_documents_by_file`**：source 解析后每页是一个 `Document`，但一个章节/话题会跨页，分块需要的是按逻辑章节的文本而不是物理页。这步做三件事：

1. **页 → 逻辑文档**(把「页」重新组织成「逻辑文档」)：先按 `file_sha256` 聚合、按 `PAGE` 排序，再决定分组边界
   - 有 `SECTION_GROUP`（PPT 的 slide、XLSX/CSV 的 batch 等数据源显式边界）→ 按 group 分；
   - 没有 group 但全文有 Markdown 标题 → 归入无组，由后面的 `MarkdownNodeParser` 按标题切；
   - 既没有 group 也没有标题 → 退化为 `page:N`，每页独立成章，防止无结构文档被错误合并。

   如果不做这步直接对每页调 `MarkdownNodeParser`，标题识别会按页截断——第 1 页末尾的 `## 章节A` 和第 2 页开头的正文会被当成两个 section。
2. **偏移 → 页码映射**：组内页面用 `"\n\n"` 拼接时记录每页字符区间，后面 chunk 的 `char_start/char_end` 靠 `_lookup_page` 反查出 `page_start`/`page_end`——chunk 级别的页码定位全靠这张表。
3. **metadata 归一化**：统一取首个页面的 `file_*`、`SECTION_GROUP`、`SOURCE_METADATA_KEYS`，并把 `LINE_START` 按首行缩进换算成正确行号。

**TableAwareSplitter**：Markdown 表格的语义依赖完整结构——`表头行 + 分隔行 + 数据行`，通用 `TokenTextSplitter` 按 token 任意下刀，会把表格切成「行不完整」或「数据行脱离表头」的碎片，模型无法理解列含义。因此 `find_table_blocks` 先用正则圈出表格字符区间，`split` 时把表格段和普通文本段分开走不同策略：

- **普通文本段**：走 `TokenTextSplitter` 按 token 切分；
- **表格段**：能放下就整块保留；超限时 `_split_table_with_header` 按**行**切分，且每个子表格都重复表头+分隔行，保证每个 chunk 自带列定义、语义自洽。

两个配套处理：节点标 `CONTENT_TYPE="table"` 供下游识别；`RECONSTRUCTION_SKIP_CHARS` 直接写入表头长度（`len(header_block)+1`），因为这是已知值，不像普通文本块需要由字符偏移推算——章节重构拼接时会把重复表头裁掉，避免同一 section 内每个表格 chunk 都带一遍表头。

**SemanticSplitter**（`semantic_splitter.py`，`splitter.yaml` 的 `semantic_chunking` 开关，默认开）：无表格的超长 section 先走句子级语义切分——按中英文句子边界切句，逐句过 `embed_documents`（与 chunk 入库同一 embedding 空间）算相邻句余弦相似度，低于 `semantic_split_threshold`（0.5）处断开为话题段，再把每个话题段贪心合并到 `chunk_token_size` 预算内。主要惠及 txt 等无标题扁平文本（整篇只有一个 section，token 硬切会切在话题中间）。兜底：句子数 <2、超过 `semantic_max_sentences`（3000）、embedding 失败、或合并后仍超限，均回退 `TokenTextSplitter` 硬切。产出 chunk 不重叠（`RECONSTRUCTION_SKIP_CHARS=0`），`start/end_char_idx` 与原文严格对齐。

要点：

- `chunk_id = chunk_{file_sha256}_{sha256(section_id:section_seq:text)[:32]}`，同时写入 `node.node_id`。
- 派生 `section_id_{group_index}` 的设计使超限章节在重建时按组分别成段，不会合并回原始 section（见 `splitter.yaml` 注释）。
- 启动时 `chunk_token_size` 被 `min(配置值, embedder.max_document_tokens)` 收紧，`chunk_overlap` 被 `min(overlap, chunk_size - 1)` 收紧（`manager.py`）。
- `_count_tokens` 在 tokenizer 异常时回退 `len(text)//2` 保守估算，避免漏拆超大章节。
- `split()` 本身无内部并行；并行由上层按文件/按 sha 粒度提交到 document_pool。

### 启动全量入库

#### 系统启动流程

```mermaid
flowchart TD
    A[系统启动] --> B[磁盘全量扫描 Corpus]
    B --> C{文件遍历解析}
    C -->|解析成功| D[Documents + 扫描到的文件路径]
    C -->|解析失败| E[标记失败<br/>记录到 parse_failed_paths<br/>计算 SHA 避免误删已有向量]

    D --> F{逐 doc 检查 SHA}
    F -->|有 SHA| G[加入 documents_by_sha 分组]
    F -->|缺 SHA| H[标记失败<br/>记录到 missing_sha_paths<br/>计算 SHA 避免误删已有向量]

    G --> I[splitter.split 按 SHA 分块 → chunks]

    I --> J{分块结果}
    J -->|成功| K[nodes.extend chunks<br/>收集 chunk]
    J -->|失败| L[IndexSyncFailure<br/>该 SHA 全部 chunk 不入库]

    E --> M
    H --> M
    K --> M
    L --> M

    M[磁盘 - vectordb sha 对账] --> O{对账跳过分支}
    O -->|查询失败 sha is None| P[跳过对账]
    O -->|sha为空| P
    O -->|继续| Q{库有 磁盘无 / 磁盘有 库无}
    Q -->|库有 磁盘无| R[delete_by_metadata 清理孤立向量]
    Q -->|磁盘有 库无| S[补录到 vectordb]

    S --> T{补录异常?}
    T -->|是| U[查 current_shas 二次确认]
    U --> V1[current_shas存在 → 已提交]
    U --> V2[IndexSyncFailure → 未提交]
    T -->|否| V[bm25将所有nodes内存全量重建]

    V1 --> V
    V2 --> V

    V --> W[生成对账结果<br/>nodes 分块节点<br/><br/>discovered_file_paths 扫描路径<br/><br/>index_failures 分块/补录失败<br/><br/>parse_failed_paths 解析失败路径<br/><br/>missing_sha_paths 缺 SHA 路径]
    W --> X[KnowledgeIndexService 初始化<br/><br/>self._nodes BM25 语料快照<br/><br/>startup_index_failures 供恢复消费]
    X --> Y[recover_startup<br/>SHA 驱动一轮对账 + 审计同步]
```

#### recover_startup 流程

```mermaid
flowchart TD
    A[recover_startup] --> B[获取<br/><br/>processing upload_records<br/><br/>vectordb SHA<br/><br/>bootstrap 对账结果]

    B --> C{逐条审核<br/>状态=processing<br/>的record}

    C --> D{file_path 在磁盘?}
    D -->|否| E{SHA 在 vectordb?}
    E -->|是| F{删 vectordb 向量}
    F -->|成功| F1[status=failed<br/>stage=bootstrap_disk_missing_vector]
    F -->|失败| F2[status=failed<br/>stage=bootstrap_delete_vector_fail]
    E -->|否| G[status=failed<br/>stage=bootstrap_disk_missing]

    D -->|是| H{SHA 在 vectordb?}
    H -->|否| I[入库失败<br/>删磁盘文件]
    I --> I1{磁盘删除结果}
    I1 -->|deleted| I2[status=failed<br/>stage=bootstrap_index_fail]
    I1 -->|转 tmp| I3[status=failed<br/>stage=bootstrap_index_fail_tmp]
    I1 -->|failed| I4[status=failed<br/>stage=bootstrap_index_fail_disk_fail]

    H -->|是| J{vectordb 路径一致?}
    J -->|一致| K[status=indexed<br/>确认已入库]
    J -->|不一致| L{磁盘有其他同 SHA 文件?}
    L -->|有| M[删当前磁盘所有其他相同文件<br/>status=duplicate]
    L -->|无| N[指向当前文件<br/>status=indexed]

    C -->|file_path 为空| O[解析失败<br/>status=failed<br/>stage=bootstrap_parse_fail]

    I2 --> P[处理 bootstrap 失败文件<br/>parse_failed_paths + missing_sha_paths<br/>删磁盘 + 更新审计]
    I3 --> P
    I4 --> P
    O --> P

    P --> Q[处理 bootstrap入库失败的文件]
    Q --> Q1{SHA 已经在 vectordb?}
    Q1 -->|是| Q2[status=indexed<br/>补全审计]
    Q1 -->|否| Q3[删磁盘文件]
    Q3 --> Q4{磁盘删除结果}
    Q4 -->|deleted| Q5[status=failed<br/>stage=bootstrap_split_fail]
    Q4 -->|转 tmp| Q6[status=failed<br/>stage=bootstrap_split_fail_tmp]
    Q4 -->|failed| Q7[status=failed<br/>stage=bootstrap_split_fail_disk_fail]

    Q2 --> R[清理 BM25 内存语料]
    Q5 --> R
    Q6 --> R
    Q7 --> R
```

#### 三种失败的最终去向

| 场景 | bootstrap 标记 | recover_startup 处理 | error_stage |
|---|---|---|---|
| 解析失败 | `parse_failed_paths` | 找 processing record → 删磁盘 + 审计 | `bootstrap_parse_fail` / `bootstrap_parse_fail_tmp` / `bootstrap_parse_fail_disk_fail` |
| 缺 SHA 跳过 | `missing_sha_paths` | 同上 | `bootstrap_missing_sha` / `bootstrap_missing_sha_tmp` / `bootstrap_missing_sha_disk_fail` |
| 分块失败 | `index_failures` | SHA 在 vectordb → 补全 `indexed`；不在 → 删磁盘 + `failed` | `bootstrap_split_fail` / `bootstrap_split_fail_tmp` / `bootstrap_split_fail_disk_fail` |
| 补录失败 | `index_failures` | 同上 | 同上 |
| 磁盘文件缺失 + vectordb 有向量 | — | 删 vectordb 向量 | `bootstrap_disk_missing_vector` / `bootstrap_delete_vector_fail` |
| 磁盘文件缺失 + vectordb 也没有 | — | 直接标失败 | `bootstrap_disk_missing` |
| 入库失败 + 磁盘删除成功 | — | 删磁盘文件 | `bootstrap_index_fail` |
| 入库失败 + 磁盘转 tmp | — | 删磁盘文件改名 tmp | `bootstrap_index_fail_tmp` |
| 入库失败 + 磁盘删除彻底失败 | — | 删磁盘文件 | `bootstrap_index_fail_disk_fail` |

**error_stage 区分规则**：
- `bootstrap_disk_missing`：磁盘文件不存在，vectordb 也没有向量（纯审计缺失）
- `bootstrap_disk_missing_vector`：磁盘文件不存在，vectordb 有向量已清理
- `bootstrap_delete_vector_fail`：尝试删 vectordb 向量但失败
- `bootstrap_parse_fail` / `bootstrap_missing_sha` / `bootstrap_split_fail` / `bootstrap_index_fail`：磁盘删除成功（deleted）时的业务失败原因
- `bootstrap_parse_fail_tmp` / `bootstrap_missing_sha_tmp` / `bootstrap_split_fail_tmp` / `bootstrap_index_fail_tmp`：磁盘文件转 tmp 时的业务失败原因
- `bootstrap_parse_fail_disk_fail` / `bootstrap_missing_sha_disk_fail` / `bootstrap_split_fail_disk_fail` / `bootstrap_index_fail_disk_fail`：磁盘删除彻底失败（删除+转tmp都失败）时的业务失败原因

### 上传审计状态机（upload_records）

```
                 ┌─────────────┐
   批次/单文件 ──▶│  processing │  ← create_upload_records 先写（审计表不可用则不写盘）
                 └──────┬──────┘
        ┌───────────────┼────────────────┬──────────────┐
        ▼               ▼                ▼              ▼
   ┌─────────┐    ┌──────────┐    ┌───────────┐   ┌──────────┐
   │ rejected│    │  failed  │    │ duplicate │   │ indexed  │
   └─────────┘    └──────────┘    └───────────┘   └──────────┘
   类型/大小/      解析失败/        同 SHA 已存在，      向量写入成功
   内容/批次       处理异常/        复用现有向量        file_sha256 入库
   校验失败        取消/启动恢复
                   失败/孤儿清理

   另：indexed ──▶ deleted（用户主动删除，corpus_router）
```

#### status 值

| status | 含义 | 触发 |
|--------|------|------|
| `processing` | 初始态，文件尚未到终态 | `create_upload_records` 批量写入 |
| `rejected` | 校验拒绝，未写盘 | 类型/大小/内容/批次级校验失败 |
| `failed` | 处理失败（含取消、启动恢复） | 解析失败、向量入库失败、异常、取消、启动恢复 |
| `duplicate` | 同 SHA 已存在，复用向量 | `ingest_files` 返回 `already_indexed` |
| `indexed` | 成功入库 | `ingest_files` 返回 `indexed` |
| `deleted` | 用户主动删除 | `corpus_router` 删除接口 |

#### error_stage 值

**upload 运行时**（`upload_service.py`）：

| error_stage | 含义 |
|-------------|------|
| `request_validation` | 批次级校验失败（文件数/总大小超限） |
| `type_validation` | 文件类型不在白名单 |
| `size_validation` | 文件大小超限 |
| `content_validation` | 文件内容校验失败（魔数/格式检查） |
| `parse` | 文件解析失败（source_manager 无法解析） |
| `upload` | 上传处理异常（非校验类错误） |
| `request_cancelled` | 请求被取消（CancelledError） |

**bootstrap 启动恢复**（`upload_recovery_service.py`）：

| error_stage | 含义 |
|-------------|------|
| `bootstrap_parse_fail` | 解析失败，磁盘删除成功 |
| `bootstrap_parse_fail_tmp` | 解析失败，磁盘转 tmp |
| `bootstrap_parse_fail_disk_fail` | 解析失败，磁盘删除彻底失败 |
| `bootstrap_missing_sha` | 缺 SHA，磁盘删除成功 |
| `bootstrap_missing_sha_tmp` | 缺 SHA，磁盘转 tmp |
| `bootstrap_missing_sha_disk_fail` | 缺 SHA，磁盘删除彻底失败 |
| `bootstrap_split_fail` | 分块失败，磁盘删除成功 |
| `bootstrap_split_fail_tmp` | 分块失败，磁盘转 tmp |
| `bootstrap_split_fail_disk_fail` | 分块失败，磁盘删除彻底失败 |
| `bootstrap_index_fail` | 入库失败（SHA 不在 vectordb），磁盘删除成功 |
| `bootstrap_index_fail_tmp` | 入库失败，磁盘转 tmp |
| `bootstrap_index_fail_disk_fail` | 入库失败，磁盘删除彻底失败 |
| `bootstrap_disk_missing` | 磁盘文件不存在，vectordb 也没有向量 |
| `bootstrap_disk_missing_vector` | 磁盘文件不存在，vectordb 有向量已清理 |
| `bootstrap_delete_vector_fail` | 尝试删 vectordb 向量但失败 |
| `bootstrap_update_path_fail` | vectordb 路径修复失败 |

**error_stage 命名规则**：
- 无后缀：磁盘删除成功（`deleted`）
- `_tmp` 后缀：磁盘文件转 tmp（删除失败但改名成功）
- `_disk_fail` 后缀：磁盘删除彻底失败（删除+转tmp都失败）
- `bootstrap_` 前缀：启动恢复阶段产生；无前缀：upload 运行时产生

### ingest_files 入库流程

```
rag.index.ingest_files
│
├─ ① 文件解析 _load_documents()
│   └─ DataSourceManager.load_files()
│       ├─ 按扩展名分发到数据源（pdf/docx/pptx/xlsx/csv/html/md/text/image）
│       ├─ 逐文件解析 → list[Document]
│       └─ 单个文件解析失败 → errors（reason=empty/parse_failed）
│
├─ ② 按文件分组 + 文档分割
│   ├─ docs_by_path 分组
│   ├─ splitter.split(docs) → list[TextNode]
│   └─ 分割失败 → skipped（reason=parse_failed）
│
├─ ③ Embedding 向量化
│   └─ embedder.embed_documents(node_text) → node.embedding = vector
│
├─ ④ _write_files() 写入向量库
│   └─ 对每个 (nodes, file_sha256):
│       │
│       └─ sha_advisory_lock(file_sha256)
│           │
│           └─ _write_file_if_absent()
│               │
│               ├─ get_by_metadata({file_sha256})
│               │   │
│               │   ├─ 已存在 → skipped.append({reason: "already_indexed"})
│               │   │           return 0
│               │   │
│               │   └─ 不存在 ↓
│               │
│               ├─ 补充 metadata
│               │
│               ├─ vector_store.add_documents(nodes)
│               │   │
│               │   ├─ 成功 → indexed.append({file_sha256, chunks})
│               │   │         new_nodes.extend(nodes)
│               │   │         return 0
│               │   │
│               │   └─ 失败 → failed_count += 1
│               │           return 1
│               │
│               └─ failed_count > 0 → raise VectorIngestFailure
│
├─ ⑤ BM25 索引重建（异步，不阻塞）
│   └─ submit_to_pool(bm25_pool, bm25_index.build, snapshot)
│
└─ 返回 {"indexed": [...], "skipped": [...]}
    │
    └─ UploadService 判定状态:
        ├─ file_sha256 in indexed → status=indexed 
        ├─ reason=already_indexed → 删当前磁盘文件 → status=duplicate 
        ├─ reason=empty/parse_failed → 删磁盘文件 → status=failed 
        └─ 异常/取消 → 删向量 + 删磁盘文件 → status=failed 
```

#### 失败类型对照表

| 失败阶段 | 记录位置 | reason / error_stage | 最终 status |
|---------|---------|---------------------|------------|
| 文件解析失败 | `skipped` 列表 | `reason=empty` 或 `parse_failed` | failed |
| 文档分割失败 | `skipped` 列表 | `reason=parse_failed` | failed |
| 向量库写入失败 | 不记录 skipped，只累计 `failed_count` | 无 reason，抛 `VectorIngestFailure` → `error_stage=upload` | failed |
| SHA 已存在 | `skipped` 列表 | `reason=already_indexed` | duplicate |

## Embedding 服务（embedding/）

embedding 模块只负责「文本 → 向量」，不感知检索、分块、入库。对外只暴露 `BaseEmbeddingService` 接口（`embed_query` / `embed_documents` / `max_document_tokens` / `dimension` / `get_tokenizer`），上层（retriever、index_service、rag_tool）只面向接口编程。

### 流程

```
┌──────────────────────────────────────────────────────────────┐
│ 配置层  modules/embedding.yaml                                 │
│                                                               │
│  roles:                                                       │
│    bge_m3             → BAAI/bge-m3        batch=32           │
│    qwen3_embedding_4b → Qwen3-Embedding    batch=16           │
└──────────────────────────┬───────────────────────────────────┘
                           ▼
┌──────────────────────────────────────────────────────────────┐
│ 初始化                                                         │
│                                                               │
│  ① OpenAI(base_url→model-gateway, api_key, timeout=60s)       │
│  ② max_document_tokens =                                      │
│       max_model_len − 特殊token数 − passage_prefix token数 − 8│
│       → splitter 最大分块长度                                  │
└──────────────────────────┬───────────────────────────────────┘
                           ▼
        ┌──────────────────┴──────────────────┐
        ▼                                     ▼
┌───────────────────────┐           ┌───────────────────────────┐
│ 文档入库                │           │ 查询检索                    │
│                        │           │                            │
│ embed_documents(texts) │           │ embed_query(query)         │
│  └─ 按 batch_size 切批  │           │  └─ 拼 query_prefix + text  │
│  └─ 拼 passage_prefix   │           │                            │
│  └─ 一批一次 HTTP       │           │  └─ 单条 HTTP              │
│     input=[t1..tN]      │           │                            │
│  └─ 按 item.index 排序  │           │                            │
│  └─ 校验 数量==批大小    │           │                            │
│                        │           │                            │
│ → node.embedding       │           │ → query_vector            │
│ → pgvector 入库        │           │ → pgvector 稠密检索         │
└───────────────────────┘           └───────────────────────────┘
```

### 关键约定
- **窗口预算**：`max_document_tokens` = 模型窗口 − 特殊 token − 前缀 token − 8 token 边界余量，启动时算出并回传 splitter 收紧 `chunk_token_size`，防止块内文本被 embedding 模型静默截断。
- **排序与数量校验**：vLLM 不保证返回顺序与输入一致，`embed_documents` 按 `item.index` 排序取向量，并校验每批返回数量等于请求数量，防止错位向量静默入库。



## 线程池

RAG 不自建线程池：`RagThreadPools`（`thread_pools/`）在 `AppInitializer` 授权的 RAG `ThreadPoolGroup` 资源组内，按 `modules/thread_pools.yaml` 的 worker 数创建 5 个命名池，组件通过 `get_*_pool()` 获取：

| 池 | worker | 承载任务 | 主要使用方 |
|---|---|---|---|
| `retrieval` | 4 | 检索 IO 与章节回库查询 | HybridRetriever、SectionReconstructor |
| `document` | 8 | 文档解析、分块、embedding、向量写入 | DataSourceManager、StructuredDocumentSplitter、KnowledgeIndexService |
| `rerank` | 2 | rerank 打分（独立池，避免长耗时占用 retrieval） | `build_rag_context` |
| `vision` | 4 | 文档内嵌图片的 VLM 描述并发（OCR 仍串行） | DataSourceManager → 各文档数据源 |
| `bm25` | 1 | BM25 全量重建（串行，按提交顺序替换索引；BM25 查询走 retrieval 池） | KnowledgeIndexService |

全局线程预算由 `app/config/thread` 控制，命名池 worker 数之和不得超过 rag 预算；取消由 `asyncio.CancelledError` 穿透 await 层，`cancel_event` 协作通知线程任务提前退出。

## 分词器（Tokenizer）

app-server 内实际存在**两套相互独立**的 tokenizer，分工边界清晰、互不复用：

| 模块 | 路径 | 角色 | 产物 |
|------|------|------|------|
| RAG 分词器 | `ai/rag/tokenizer/` | 检索与入库 | `RagTokenizers`（按角色懒加载） |
| 摘要分词器 | `ai/summary/tokenizer.py` | 摘要压缩预算 | `SummaryTokenizer`（仅 `count_tokens`） |

### RAG 分词器（`rag/tokenizer/`）

纯技术底座模块：参数由 `AppInitializer` 注入，本模块只负责装配，不感知业务。
通过 `register_engine` 注册表 + pydantic 配置，把引擎按「角色」懒加载成实例。

**两种接口粒度**：

- `BaseTokenizer`（token ID 级：`encode` / `decode` / `count_tokens`）→ 服务 LLM 上下文窗口管理
- `BaseWordTokenizer`（词语级：`tokenize → list[str]`）→ 服务 BM25 等关键词检索

**引擎实现**（`@register_engine` 自动注册）：

| 引擎 | 基类 | 用途 |
|------|------|------|
| `tiktoken` | `BaseTokenizer` | OpenAI/GPT 系列 token 计数 |
| `huggingface` | `BaseTokenizer` | 加载本地 HF 模型目录 tokenizer |
| `jieba` | `BaseWordTokenizer` | 中文词语切分，支持自定义词典（见下） |
| `EmbeddingTokenizer` | `BaseTokenizer` | **包装 embedding 模型自带 tokenizer**，不走注册表 |

**配置角色**（`tokenizer.yaml` → `roles` 段，`RagTokenizers._get()` 首次使用时实例化并缓存）：

| 角色 | 引擎 | 当前状态 |
|------|------|---------|
| `llm_counter` | tiktoken | 保留备用，**暂无生产调用方** |
| `bm25_searcher` | jieba | BM25 中文检索实际使用 |

装配入口 `rag_tool.py`：`create_tokenizers(config, embedding_tokenizer=embedder.get_tokenizer())`。

**下游消费**：

- `bm25_tokenizer.tokenize` → `BM25Index`（稀疏检索建索引/查询）
- `embedding_tokenizer` → `create_splitters` → `StructuredDocumentSplitter._count_tokens`（入库分块 token 计数）
- `llm_counter`（`get_llm_tokenizer()`）→ 预留，暂无调用

### 摘要分词器（`ai/summary/tokenizer.py`）

独立实现，**不走** `register_engine` 注册表，也**不经过** `RagTokenizers` 装配。
入口 `create_summary_tokenizer(config, model_name=...)`：按摘要推理角色的模型名，
加载 `models_dir / model_name` 目录下的本地 HF tokenizer。

- 只实现 `count_tokens`（`SummaryTokenizer` Protocol）
- 服务于 `SummaryService` / `summary_segmenter` 的 token 预算计算
  （`compress_context` 超限压缩、`run_summary` 文件摘要）
- 必须和摘要模型窗口严格对齐，因此独立于 RAG 分词器

### 全景图

```mermaid
flowchart TD
    subgraph RAG_MOD["rag/tokenizer 模块"]
        A["BaseTokenizer（token ID 级）"]
        B["BaseWordTokenizer（词语级）"]
        C["tiktoken / huggingface 引擎"]
        D["jieba 引擎"]
        E["EmbeddingTokenizer（包装 embedding 模型）"]
        F["RagTokenizers 装配器<br/>tokenizer.yaml roles 懒加载"]
    end

    subgraph SUM_MOD["ai/summary/tokenizer.py（独立）"]
        G["SummaryTokenizer<br/>仅 count_tokens"]
        H["HuggingFaceSummaryTokenizer<br/>create_summary_tokenizer(model_name)"]
    end

    subgraph USE["下游用途"]
        I["BM25Index 中文检索"]
        J["入库分块 token 计数"]
        K["LLM 上下文计数（预留）"]
        L["SummaryService / Segmenter<br/>摘要 token 预算"]
        N["rerank 输入序列构造<br/>query/doc 拼接与截断"]
    end

    subgraph JIEBA_DICT["jieba 自定义词典"]
        M["elderly_care_terms.txt<br/>养老照护领域术语"]
    end

    subgraph RERANK_MOD["rerank 内部 tokenizer（各自独立）"]
        O["qwen3_reranker.py<br/>self.tokenizer"]
        P["cross_encoder_reranker.py<br/>self.model.tokenizer"]
    end

    A --> C
    B --> D
    F --> C
    F --> D
    F --> E

    E --> J
    D --> I
    C -.-> K

    H --> G
    G --> L

    M --> D

    O --> N
    P --> N
```

**分工边界**：`rag/tokenizer` 管「检索与入库」，`summary/tokenizer` 管「摘要压缩预算」，
rerank 内部的两套 tokenizer 管「重排模型输入构造」，各自按自己对齐的模型窗口计数，互不复用。

## 配置

模块参数在 `app/config/ai/rag/modules/*.yaml`，由 `rag-runtime.yaml` 的 `modules.include` 引用：

| 文件 | 模块 |
|------|------|
| `constructor.yaml` | 章节重构的参考资料标签模板 |
| `embedding.yaml` | embedding 服务参数 |
| `rerank.yaml` | 重排模型与 top_k |
| `retriever.yaml` | dense/sparse top_k、RRF 融合参数 |
| `source.yaml` | 数据源解析参数 |
| `splitter.yaml` | chunk 粒度、section 归并上限与语义分块开关 |
| `thread_pools.yaml` | RAG 组内命名池 worker 数 |
| `tokenizer.yaml` | 各角色分词器 |
