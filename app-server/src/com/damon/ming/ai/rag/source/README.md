# Source 数据源模块

## 公共流程（所有格式共享）

所有 data source 共享同一套加载骨架、metadata 约定和错误处理模式。格式特有逻辑只在 `_process_single_file` 内部展开。各节流程图中标注 `← 公共流程 §N` 的步骤已在此说明，不再赘述。

### 1. 引擎分发与加载流程

```
文件（.xxx）
  │
  ▼
DataSourceManager.load_files(file_paths)
  │  按扩展名分组 → 查引擎表（@register_engine("engine_name") 注册）
  │  旧版格式（.doc/.ppt/.xls）先经 convert_legacy_office() 转新格式
  ▼
LocalXxxDataSource.load_files(file_paths)     ← 继承 LocalDirectoryDataSource
  │  逐文件调 _process_single_file（同步）
  ▼
_process_single_file(file_path) → list[Document]
  │
  ▼
SourceLoadResult { documents: list[Document], errors: [...] }
```

- **同步实现**：所有 data source 均为纯同步实现，线程编排由上层 `RagChoreographer` 负责（`asyncio.to_thread` / ThreadPoolExecutor），本类不感知线程环境。
- **引擎注册**：`@register_engine("engine_name")` 装饰器，`DataSourceManager` 按扩展名查表分发。

### 2. SHA256 内容指纹

每个文件处理前先计算 `_get_file_sha256(file_path)`：

- `file_sha256`：文件内容指纹 → 作为 `SOURCE_REF_ID` / `chunk_id` 基底
- PPTX 额外用作图片落盘路径基底（`get_embedded_image_path` 的 `source_sha256` 参数）
- 同一文件内容无论路径/名称如何，SHA256 相同 → 去重/幂等

### 3. 基础 metadata 字段

每个 Document 至少携带以下字段，各格式在此基础上追加特有字段：

| 字段 | 含义 |
| --- | --- |
| `FILE_NAME` | 文件名（`os.path.basename`） |
| `FILE_PATH` | 文件完整路径 |
| `FILE_SHA256` | 文件内容指纹（= `_get_file_sha256` 结果） |
| `SOURCE_REF_ID` | = `file_sha256`，下游 chunk_id / 去重基底 |
| `PAGE` | 页/批/幻灯片序号（1 起，各格式语义不同，见各节） |
| `TOTAL_PAGES` | 总页/批/幻灯片数（各格式回填时机不同） |

格式特有字段（`SHEET_NAME` / `SLIDE_INDEX` / `ROW_START` / `ROW_END` / `SECTION_GROUP` / `SOURCE_CONTEXT` / `ELEMENT_ANCHORS` / `image_paths` / `LINE_START` 等）见各格式节。

`ELEMENT_ANCHORS` 是图片/表格/文本框/批注的统一定位元数据：`[{"type","label"}]` 列表，按在页/批次文本中的出现顺序排列；`label` 为宿主位置摘要——docx 是宿主段落前 20 字符、xlsx 是 `Sheet!B2` 单元格引用、pptx 是形状名；锚点缺失时 label 为空串或兜底文案。它在 `SOURCE_METADATA_KEYS` 白名单内，会透传到 chunk 和重建章节。`image_paths`（IMAGE_PATHS）是图片文件路径列表，仅加载期供目录迁移重写路径使用，不透传到 chunk。

### 4. 空文件处理约定

各格式对"无有效内容"的判断标准不同，但处理模式一致：记 warning 日志 + `return []`，由 base 类记 `reason="empty"`：

| 格式 | 空文件判定 |
| --- | --- |
| CSV | `docs` 为空（无数据行） |
| XLSX | `docs` 为空（无有效 sheet / 全空） |
| TXT/MD | `text.strip()` 为空 |
| HTML | `html_content.strip()` 为空，或正文容器提取后 `main_text` 为空 |
| DOCX | body 无 `w:p` 节点，或无非空段落+无文本框+未启用表格/图片 |
| PPTX | `prs.slides` 为空，或单页合并后 `full_text.strip()` 为空（`continue` 跳过该页） |

### 5. Vision OCR/VLM 门面

涉及图片的格式（XLSX / DOCX / PPTX / PDF / 独立图片）统一通过 `self._office.vision.extract_texts()` 调用 `VisionImageExtractor` 门面：

- PaddleOCR 串行提取图片文字
- `VisionService.describe_image()` 生成 VLM 描述：OCR 文字经 `ocr_context_template` 模板拼入提示词，连同图片本体一起交给 VLM；描述与 OCR 未被覆盖的行去重合并（详见「image_text_extractor.py」节）
- VLM 失败 → 回退纯 OCR 文本（不去重）；OCR 失败 → 返回 `""`
- 并发封装在 vision 门面内，数据源不感知

### 6. 批注统一模块

三格式（PPTX/XLSX/DOCX）的批注提取已抽到 `common/comment/`，PDF 的 `/Text` 便签批注复用其输出模型（`OfficeComment` / `format_comment_line`），详见文末「comment」节。各格式只负责调用对应函数并把结果插入 Document。


## markdown_table.py —— Markdown 表格归一化工具

> 文件位置：`common/markdown_table.py`

把 `(headers, rows)` 渲染成合法 GFM 表格文本，供所有需要表格化的 data source 复用（当前 CSV 在用，PDF/DOCX/PPTX 内嵌表格也可走这里）。

**两个函数：**

- `escape_markdown_cell(value)`：单元格转义
  - `None` → `""`；非字符串统一 `str()`
  - `\` → `\\`（**先转义**，避免已有的 `\|` 被二次插入反斜杠）
  - `|` → `\|`（防止被当成列分隔符破坏表格结构）
  - `\r\n` / `\n` / `\r` → `<br>`（保证一行数据永远是一行文本，不被下游按 `\n` 切碎）
- `format_markdown_table(headers, rows)`：拼接成表格
  - `headers` 为空 → 返回 `""`
  - `col_count = max(表头列数, 各行最大列数)`，不足补空串——兜底 pandas 读到短行/坏行时的列数不齐
  - 输出三段式：`| 表头 |` → `| --- |` 分隔行 → `| 数据 |` 各行，`\n` 连接

**有意省略的规范**：不生成对齐语法（`:---` / `:---:` / `---:`），统一用 `---` 默认左对齐——embedding 不关心对齐，展示端默认渲染可接受。

**已知边界**：单元格内 `<` / `>` 不做 HTML 转义。对纯检索/embedding 无影响；若表格文本直接给前端 Markdown 渲染，单元格里的 `<xxx>` 可能被当标签吞掉，必要时需在展示层补一层 HTML 转义。


## image_text_extractor.py —— 图片文本提取器（OCR + VLM）

> 文件位置：`common/image_text_extractor.py`

所有涉及图片的格式（XLSX / DOCX / PPTX / PDF / 独立图片数据源）共享的"图片 → 可检索文本"模块，即公共流程 §5 的 Vision 门面实现。只负责 OCR/VLM 与图片落盘路径，**格式特定的图片解析（从 docx/pptx/xlsx/pdf 对象里取出图片字节）留在各格式自己的模块**（如 DOCX 图片提取在 `office/docx/doc_extract.py`）。

**内容：**

- PaddleOCR 单例管理（`_get_ocr` / `configure_ocr`）：懒加载 + 双锁（`_ocr_lock` 保护实例创建，`_ocr_infer_lock` 串行化推理——predictor 非线程安全）；构造时校验 paddleocr 2.x（3.x 提前报明确错误，防升级后以参数错误静默失效）；`ocr.device` 配置 cpu/gpu，运行中不可切换
- `extract_image_text(s)` / `extract_image_texts(s)`：混合策略——PaddleOCR 先提取图片文字；提供 `vision_service` 时，OCR 文字经 `ocr_context_template` 模板（vision-config.yaml）拼入 VLM 提示词，连同图片本体（base64）一起交给 VLM 生成描述，输出 = VLM 描述 + OCR 中未被描述覆盖的行（`_merge_vlm_ocr` 按 2-gram 覆盖率判重，避免图文重复）；**VLM 失败 → 回退纯 OCR 文本（不去重合并）**；OCR 失败返回 `""`
- `VisionImageExtractor` 门面：把 `VisionService` + VLM 并发线程池收敛为单一注入单元，由 `RagChoreographer` 装配后经 `DataSourceManager` 分发给各数据源；`vision_service=None` → 仅 OCR，`vision_pool=None` → VLM 串行；无参构造即 OCR-only 降级实例

**去重算法参数**（`_is_covered` / `_merge_vlm_ocr`）：

| 参数 | 来源 | 说明 |
| --- | --- | --- |
| 覆盖率阈值 `min_ratio` | **配置唯一来源**：source.yaml `ocr.merge_min_ratio`（0~1，经 `OcrParams` 校验），由 `DataSourceManager.initialize` 注入门面；代码内不设兜底默认值，未注入即报错 | OCR 行的 2-gram 命中率 ≥ 该值即视为已被描述覆盖（丢弃）。调低 → 输出更干净但可能丢信息；调高 → 更保守保留更多 OCR 行 |
| n-gram 大小 | 模块常量 `_MERGE_NGRAM_SIZE` = 2 | 算法结构参数：1 太细（单字误判）、3 太粗（描述稍改写就全不命中），不开放配置 |
| 短行门槛 | 模块常量 `_SHORT_LINE_MAX_LEN` = 3 | 归一化后长度 ≤3 的行不做 n-gram，退回精确子串匹配（短行 gram 样本太少，覆盖率噪声大）；与 n-gram 大小耦合，不开放配置 |
- `get_embedded_image_path(...)`：内嵌图片落盘路径规则 `images/{ext}/{source-dir}/...`，路径基底含来源文档 SHA256 + 宿主位置名/序号 + 图片序号，幂等可复用；docx/pptx/xlsx/text_pdf 四方共用

**调用关系**：数据源不直接调本模块的提取函数，统一走 `self._office.vision.extract_texts()`（门面注入）；`configure_ocr` 与 `set_merge_min_ratio` 均由 `DataSourceManager.initialize` 在构造时注入（与 `ocr.device` 同构，装配方无需感知）。


## CSV 数据源

文件：`csv/csv_data_source.py`，引擎名 `"csv"`，扩展名 `.csv`

```
CSV 文件
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：.csv → csv 引擎（无旧版格式，无需转换）
  ▼
LocalCsvDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256            ← 公共流程 §2
  │
  ├─ _iter_csv_chunks(file_path)                    ← 生成器
  │     │
  │     ├─ open(file_path, "rb")
  │     │     └─ f.read(65536)                      ← 前 64KB 样本
  │     │
  │     ├─ detect_text_encoding(sample)
  │     │     └─ 判断 utf-8 / gbk / utf-16 …（先探测后读取，避免乱码）
  │     │
  │     └─ pd.read_csv(
  │            dtype=str,                 ← 单元格保留原始字符串
  │            keep_default_na=False,     ← NA/NULL 不转 NaN
  │            encoding=encoding,
  │            chunksize=batch_rows)      ← 每批 batch_rows 行
  │           │  yield batch_df × K
  │           ▼
  ├─ for batch_df in _iter_csv_chunks(...)          ← 每批循环
  │     │
  │     ├─ _format_as_table(batch_df)               ← 数据提取层
  │     │     ├─ headers = [str(h) for h in df.columns]
  │     │     ├─ rows = [[str(v) ...] for v in df.itertuples(index=False)]
  │     │     └─ format_markdown_table(headers, rows)
  │     │           └─ 输出：
  │     │                 | name | age |
  │     │                 | --- | --- |
  │     │                 | 张三 | 30  |
  │     │
  │     └─ Document(text=表格文本, metadata={
  │            FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
  │            PAGE:           page_index + 1,   ← CSV"批"对齐 PDF/MD"页"
  │            ROW_START:      total_rows + 1,   ← 原始行号回溯
  │            ROW_END:        total_rows + len(batch_df),
  │            SECTION_GROUP:  "batch:{page_index}",
  │          })
  │          → 每批一个 Document，共 K 个
  │
  ├─ 空保护：docs 为空 → warning "空文件"，return []   ← 公共流程 §4
  └─ 回填 TOTAL_PAGES = len(docs)
  │
  ▼
SourceLoadResult { documents: K 个 Document, errors: [...] }   ← 公共流程 §1
```


## XLSX 数据源

文件：`office/xlsx/xlsx_data_source.py`（编排）+ `office/xlsx/xlsx_extract.py`（纯函数提取）+ `office/xlsx/xlsx_images.py`（图片提取），引擎名 `"xlsx"`，扩展名 `.xlsx`

```
XLSX 文件
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：.xlsx 直接进入 xlsx 引擎；.xls 先 convert_legacy_office() 转 .xlsx
  ▼
LocalXlsxDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256                ← 公共流程 §2
  │
  ├─ load_workbook(read_only=True, data_only=True)
  │     ├─ read_only=True  → 流式读取，不整本载入内存
  │     └─ data_only=True  → 公式读缓存值（=SUM(...) → 结果数字），不是公式字符串; 文件从未被电子表格软件打开 → None
  │
  ├─ sheet_comments = load_sheet_comments()
  │     │   Excel 有两套独立的批注功能，走两条解析路径，由 sheet rels 分流：
  │     │
  │     ├─ Note 路径（传统黄色便签，无回复）
  │     │     ├─ 来源：xl/comments*.xml（sheet rels Type 以 "/comments" 结尾）
  │     │     ├─ 作者：<authors> 内联列表，authorId 0 基索引
  │     │     └─ 锚点：<comment ref="B2"> → 物理行号
  │     │
  │     ├─ Comment 路径（Excel 365 线程评论，含回复）  ← 新文件的批注形式
  │     │     ├─ 来源：xl/threadedComments/*.xml（Type 以 "/threadedComments" 结尾）
  │     │     ├─ 作者：personId → xl/persons/person.xml 的 displayName
  │     │     └─ 回复：parentId 链收集为 CommentReply 挂到根评论下，
  │     │           渲染为 "  ↳ 作者（回复父级）: 内容" 缩进块；
  │     │           同一线程合并为一条 OfficeComment（多轮对话不拆行）
  │     │
  │     └─ 分流规则- 一个工作簿只能用其中一种（每 sheet 独立判定）：
  │           有 threaded part → 只取 Comment
  │           否则有 comments part → 取 Note
  │           否则该 sheet 无批注
  │     → {sheet_name: {row_num: [OfficeComment, ...]}}，两条路径产出同一结构、
  │       同一标记词，下游不区分；
  │
  ├─ sheet_images = _extract_sheet_images(file_path, file_sha256)
  │
  ├─ for sheet_name in workbook.sheetnames          ← 第一层循环：逐 sheet
  │     │
  ├─ rows_iter = worksheet.iter_rows(values_only=True) false = 返回 Cell 对象; true = 直接返回值
  │     │
  │     ├─ pending_images = list(sheet_images[sheet_name])   ← 本 sheet 待归属图片，flush_batch 逐批消费
  │     │
  │     ├─ header_row = next(rows_iter)             ← 第 1 行当表头
  │     │     ├─ None → 无数据 sheet：没有任何行，没有批次可挂；
  │     │     │     图片/批注走 聚合 Document（无表头段）
  │     │     ├─ headers = trim_trailing_empty()
  │     │     │     └─ trim_trailing_empty：去尾部空单元格
  │     │     └─ headers 空 → 无数据 sheet：表头全空，没有表格数据；
  │     │           图片/批注同走聚合 Document（headers 为空不渲染表格段）
  │     │
  │     ├─ 初始化：batch_rows=[]
  │     │
  │     ├─ for physical_row_num, row_values in enumerate(rows_iter, start=2)
  │     │     │                        ← 第二层循环：逐数据行（start=2 因为表头占第1行）
  │     │     │
  │     │     ├─ row_cells = trim_trailing_empty()
  │     │     ├─ if not row_cells: continue       ← 空行跳过，physical_row_num 继续递增
  │     │     │
  │     │     ├─ batch_rows.append(row_cells)
  │     │     │
  │     │     └─ if len(batch_rows) >= batch_rows: ← 攒够一批
  │     │           flush_batch(row_start, row_end) ← 每攒够一批行，就把"锚点行落在本批区间内"的图片挑走
  │     │
  │     ├─ flush_batch(余量)                        ← sheet 结束，处理最后一批
  │     │
  │     ├─ 剩余批注兜底（未被任何批次认领的批注行：表头行 / 末尾数据行之后）
  │     │     └─ sheet_batches 非空 → 行号 < 首批起始行（含表头）归首批；行号 > 末批末行归末批
  │     │
  │     ├─ 剩余图片兜底（pending_images 中锚点落在表头/数据区间外的项）
  │     │     ├─ sheet_batches 非空 → 找一个批次挂上去：有锚点的挂到离锚点行最近的批次；无锚点的挂到第 1 个批次
  │     │     └─ sheet_batches 为空（有表头但无数据行）→ 表头 + 图片 OCR + 批注 合并为一条聚合 Document，占一个 PAGE 号
  │     └─
  │
  ├─ workbook.close()（finally 保证）
  ├─ docs 为空 → warning "空文件/无有效 sheet" → return []   ← 公共流程 §4
  │
  ▼
SourceLoadResult { documents: sheet × batch 个 Document, errors: [...] }   ← 公共流程 §1
```

### flush_batch（闭包，每批触发一次）

```
flush_batch(row_start, row_end)
  │
  ├─ if not batch_rows: return
  ├─ table_text = format_markdown_table()
  ├─ 批注行（按物理行号归入本批次）
  │
  ├─ 图片行（按锚定行归入本批次）
  │     ├─ matched   = anchor_row 在 row_start..row_end 内的项 → 从 pending_images 移除
  │     ├─ remaining = 其余项（含 anchor_row=None）→ 留给后续批次 / 末尾兜底
  │     └─ 每条有 OCR 文本的 matched 追加 "\n\n{image_text}"
  │
  ├─ text = table_text + 图片行 + 批注行      ← 顺序固定：表格 → 图片 → 批注（批注永远最后）
  ├─ Document(text=text, metadata={
  │     FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
  │     PAGE:           global_page_index + 1,   ← 跨 sheet 连续递增
  │     ROW_START:      row_start,               ← 物理行号（含空行间隔）
  │     ROW_END:        row_end,
  │     SHEET_NAME:     sheet_name,              ← XLSX 特有：来源 sheet
  │     SOURCE_CONTEXT: "工作表 {sheet_name}",    ← 给前端/LLM 的上下文提示
  │     SECTION_GROUP:  "batch:{global_page_index}",
  │     ELEMENT_ANCHORS: [{"type":"image"|"comment","label":"Sheet!B2"}, ...],  ← 元素锚点（单元格引用）
  │     IMAGE_PATHS:    image_paths,             ← 本批次匹配到的图片落盘路径
  │   })
  ├─ sheet_batches.append((doc, row_start, row_end))  ← 供末尾剩余图片按行距归批 (这个 sheet 产出了哪些批次、每个批次覆盖哪些行”，供后面兜底时查表用。)
  ├─ global_page_index += 1
  └─ batch_rows = []                             ← 清空，准备下一批
```

### 两层遍历结构（sheet → 行）

外层 `for sheet_name in workbook.sheetnames` 逐 sheet，内层 `iter_rows` 逐行——**流式生成器，不一次性载入内存**：

```
workbook.sheetnames = ["Sheet1", "Sheet2", "Sheet3"]
        │
        ▼
┌──────────────────────────────────────────────┐
│ Sheet1                                       │
│   ├─ next() → header_row（第1行 = 表头）       │
│   └─ iter_rows → row2, row3, row4, ...       │
│        └─ 每满 batch_rows 行 → flush_batch    │
├──────────────────────────────────────────────┤
│ Sheet2                                       │
│   ├─ next() → header_row（可与 Sheet1 不同）   │
│   └─ iter_rows → row2, row3, ...             │
│        └─ 每满 batch_rows 行 → flush_batch    │
├──────────────────────────────────────────────┤
│ Sheet3                                       │
│   └─ ...                                     │
└──────────────────────────────────────────────┘
```

### 批注提取（include_comments）

一句话：**有 Comment（线程批注）优先取 Comment，没有再看 Note（传统批注）**——每 sheet 独立判定，两者真实内容互斥；新文件的 `comments.xml` 只是线程评论的兼容镜像，所以有 threaded part 时跳过它防重复。老文件没有 threaded part，自然落到 Note 分支。

```
load_sheet_comments()                        ← 每文件一次
  ← include_comments=False → return {}       ← 不解 zip，不读任何 part
  │
  ├─ workbook.xml + workbook rels → 每 sheet 的 worksheet part
  ├─ sheet rels 分拣两类批注 part：
  │     ├─ "/threadedComments" → Excel 365 线程评论（新文件的批注形式）
  │     └─ "/comments"         → 传统 Note（老文件唯一的批注形式）
  │
  ├─ 分支规则（每 sheet 独立判定）：
  │     ├─ 有 threaded part → 取 Comment
  │     ├─ 否则有 comments part → 取 Note
  │     └─ 否则该 sheet 无输出
  │
  └─ 两条路径产出同一 {sheet_name: {row_num: [OfficeComment]}} 结构、
        同一标记词，下游不区分
```

路径细节（需要时再查）：threaded 走 `threadedComments/*.xml` + `persons/person.xml`（personId→displayName）；legacy 走 `comments*.xml` 内联 `<authors>`（authorId 0 基索引），`ref` 尾部数字 → 物理行号。批注锚点统一为 `"{sheet}!{cell_ref}"`，行号与 `iter_rows` 的 `physical_row_num` 对齐（表头为第 1 行）；图片锚点同格式——drawing `<xdr:from>` 的行列号拼成 `"{sheet}!{cell_ref}"`（absoluteAnchor 无定位 → 兜底表头摘要）。回复标记词来自 `office.comment_reply_prefix`。

**示例**：Sheet `S` 有 3 行数据，A3 有一条线程评论+2回复，C3 嵌一张图，`batch_rows=50`（全部进一批）：

```
源文件 Sheet S（图片锚在第 3 行）              → Document.text
┌─────┬─────┬──────┐
│ name│ age │      │  第1行（表头）             | name | age |
├─────┼─────┼──────┤                          | --- | --- |
│ n0  │ 0   │      │  第2行                    | n0  | 0   |
│ n1  │ 1   │ [图] │  第3行 ← A3 线程评论+2回复  | n1  | 1   |
│ n2  │ 2   │      │  第4行                    | n2  | 2   |
└─────┴─────┴──────┘
                                               [图片]
                                               华东区
                                               12%
                                               2024 Q1

                                               [评论] Alice: 这个数字对吗？
                                                 ↳ Bob（回复Alice）: 对，已核对 Q3 报表
                                                 ↳ Carol（回复Alice）: 补充：口径是含税

metadata["element_anchors"] = [{"type":"comment","label":"S!A3"}, ...]  ← 与批注块顺序一致；整条线程只占一个锚点
metadata["image_paths"]      = ["images/png/…/sheet1_img1.png"]
```

**图片 OCR 为什么是分行碎片**：PaddleOCR 按图上的文本块逐行识别（`"
".join(lines)`），"华东区"、"12%"、"2024 Q1" 在图上是三个独立文本块，所以是三行而不是一句话。gpu 模式下 VLM 描述是一段话，但后面拼接的未覆盖 OCR 行仍按行分隔。


**无数据批次的聚合 Document**：sheet 没有任何数据行时（纯图表页、扫描件贴图、只有说明性批注的表，或表头为空），不存在可挂靠的批次。`_emit_orphan_content_document` 把 **表头（若有，渲染为只有表头的 Markdown 表格）→ 图片 OCR 文本 → 批注** 合并为一条 Document，占一个 PAGE 号。

| 情况 | 去向 |
| --- | --- |
| 批注行号在某批次 `row_start..row_end` 内 | 该批次 |
| 批注行号 < 首批起始行（含表头行） | 首批 |
| 批注行号 > 末批末行 | 末批 |
| 图片锚点行在批次区间内 | 该批次 |
| 图片锚点行在区间外 / 无锚点 | 离锚点行最近的批次；无锚点归首批 |
| sheet 无任何数据批次（含无表头/表头全空） | 聚合 Document：表头（若有）+ 全部图片 OCR + 全部批注，1 个 PAGE |

### 图片提取（include_images）

```
extract_sheet_images()  ← 每文件一次，zip 内按关系链解析（openpyxl read_only 不加载图片）
        │
        ├─ 1. 定位图片位置（找到 drawing part）
        │     workbook.xml（sheet名→rId）→ workbook.xml.rels（rId→sheet part）
        │     → sheet 的 .rels 中 Type 以 "/drawing" 结尾
        │     → xl/drawings/drawingN.xml（一个 sheet 可有多个）
        │
        ├─ 2. drawingN.xml 解析：锚点 + 引用
        │     ├─ 2.1 提取图片引用
        │     │     <a:blip r:embed="rIdX"> → rId
        │     │     （仅内嵌 r:embed，r:link 外链不支持）
        │     └─ 2.2 提取锚点位置
        │           twoCellAnchor / oneCellAnchor / absoluteAnchor
        │           → <xdr:from><xdr:row>（0基，+1对齐 physical_row_num）
        │           absoluteAnchor 无 from → anchor_row=None
        │
        ├─ 3. 获取图片二进制
        │     drawing 自己的 .rels 中 Type 以 "/image" → rId 映射到 xl/media/*
        │     → zf.read() 读字节落盘
        │       images/{ext}/{name}_{sha8}/sheet{N}_img{M}.{ext}
        │     （同一 media part 多锚点只保留首个，去重防重复 OCR）
        │
        └─ 4. 扩展名白名单过滤（写死在 xlsx_images.py，不走配置）
              通过：bmp/gif/jpeg/jpg/png/tif/tiff/webp → OCR
              跳过：EMF/WMF/SVG 等矢量图及其他格式
        │
  无图片 / 全部跳过 → return {}，不跑 OCR
  有图片 → self._office.vision.extract_texts()   ← 公共流程 §5
        → {sheet_name: [(anchor_row, image_path, image_text)]}，按锚定行归批
```

### 与 CSV 的核心差异

| 维度 | CSV | XLSX |
| --- | --- | --- |
| 读取方式 | `pd.read_csv(chunksize=N)` 生成器 | `openpyxl read_only` + `iter_rows` 手动循环 |
| 分页单位 | 每 `batch_rows` 行 = 1 Document | **sheet × batch** = 1 Document |
| PAGE 语义 | `page_index` 按文件内递增 | `global_page_index` **跨 sheet 连续递增** |
| 行号 | `total_rows` 逻辑行号 | `physical_row_num` **物理行号**（空行也占号） |
| 表头 | pandas 第一行自动识别 | 手动 `next(rows_iter)` 取第 1 行 |
| 空值处理 | `keep_default_na=False` 保留原始字符串 | `cell_to_text(None)=""` + `trim_trailing_empty` 去尾部空 |
| 特有 metadata | 无 | `SHEET_NAME` + `SOURCE_CONTEXT="工作表 xxx"` + `image_paths`（本批图片路径）+ `element_anchors`（图片/批注的单元格引用锚点） |
| 批注 / 图片 | 不支持 | 批注按物理行号归批（区间外兜底到首批/末批）；图片按锚定行归批（区间外兜底到最近批次；无数据批次的 sheet 聚合为一条表头+图片+批注 Document） |
| 统计 | `total_rows` | `total_rows` + `total_sheets` + `total_comments` + `total_images` |


## TXT 数据源

文件：`text/text_data_source.py`，引擎名 `"text"`，扩展名由 `text.extensions` 配置（Markdown 走独立的 `text/markdown_data_source.py`）。

```
TXT 文件
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：扩展名命中 text.extensions → text 引擎
  ▼
LocalTextDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256            ← 公共流程 §2
  │
  ├─ _read_text(file_path)
  │     └─ open(file_path, "rb").read()
  │           → decode_text(data)
  │                UTF-8 → GB18030 顺序尝试
  │                全部失败 → ValueError（冒泡到 load_files → parse_failed）
  │
  ├─ text_stripped = text.strip()
  │     └─ 为空 → warning "空文件"，return []      ← 公共流程 §4（base 记 reason="empty"）
  │
  ├─ line_start 计算
  │     └─ text[: len(text) - len(text.lstrip())].count("\n") + 1
  │           即：文件开头空白（含空行）占的行数 + 1
  │           用途：Document.text 是 strip 后的，LINE_START 仍指向原文件行号
  │
  └─ Document(text=text_stripped, metadata={
         FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
         PAGE:           1,        ← 固定：TXT 不分页
         TOTAL_PAGES:    1,        ← 固定，无需像 CSV/XLSX 那样回填
         LINE_START:     line_start,
       })
  │
  └─ return [Document]   ← 每个文件恒为 1 个 Document）
  │
  ▼
SourceLoadResult { documents: N 个 Document, errors: [...] }   ← 公共流程 §1
```


## Markdown 数据源

文件：`text/markdown_data_source.py`，引擎名 `"md"`，扩展名固定 `.md`（`_extensions` 类属性）。标题层级切章节、`header_path` 生成和 token 切分统一由下游 splitter 负责。

```
Markdown 文件（.md）
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：.md → md 引擎（无旧版格式，无需转换）
  ▼
LocalMarkdownDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ file_name = os.path.basename(file_path)
  │
  ├─ _get_file_sha256 → file_sha256            ← 公共流程 §2
  │
  ├─ _read_text(file_path)
  │     └─ open(file_path, "rb").read()
  │           → decode_text(data)
  │                UTF-8 → GB18030 顺序尝试
  │                全部失败 → ValueError（冒泡到 load_files → parse_failed）
  │
  ├─ text_stripped = text.strip()
  │     └─ 为空 → warning "空文件"，return []      ← 公共流程 §4（base 记 reason="empty"）
  │
  └─ Document(text=text_stripped, metadata={
         FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
         PAGE:           1,        ← 固定：MD 不分页
         TOTAL_PAGES:    1,        ← 固定，无需回填
       })
  │     ↑ 与 TXT 的唯一差异：没有 LINE_START
  │       MD 章节定位由下游 splitter 按标题层级生成 header_path，
  │       不需要源文件行号
  │
  └─ return [Document]   ← 每个文件恒为 1 个 Document，无预分块
  │
  ▼
SourceLoadResult { documents: N 个 Document, errors: [...] }   ← 公共流程 §1
```

### 与 TXT 的核心差异

| 维度 | MD | TXT |
| --- | --- | --- |
| 引擎 / 扩展名 | `"md"`，固定 `.md`（`_extensions` 类属性） | `"text"`，扩展名由 `text.extensions` 配置注入构造函数 |
| 行号定位 | 无 `LINE_START`——章节定位靠 splitter 的 `header_path` | 有 `LINE_START`（前导空行换算），定位原文件行号 |
| 其余流程 | 完全一致（解码、strip、空文件、单 Document、metadata） | 同左 |


## HTML 数据源

文件：`text/html_data_source.py`，引擎名 `"html"`，扩展名 `.html` / `.htm`（`_extensions` 类属性）。无旧版格式，无需转换。与 TXT/MD 同属 `text/` 目录，但解析路径完全不同——HTML 走 BeautifulSoup DOM 树递归提取，不是纯文本解码。

可配置项（`source.yaml` 的 `html` 节，由 `DataSourceManager._engine_config` 注入构造函数）：

| 配置 | 默认 | 作用 |
| --- | --- | --- |
| `html.include_links` | `true` | 超链接转为 `文本 (URL)` 格式；`#` / `javascript:void(0)` 的空链接不带 URL |
| `html.include_tables` | `true` | HTML `<table>` 提取为 Markdown 表格（`format_markdown_table` 归一化） |
| `html.image_prefix` | `"图片"` | 图片占位标记词，产出 `[{image_prefix}: {alt}]`；留空（`null`/`""`）则不输出图片占位 |
| `html.nested_table_owner_label` | `"归属"` | 嵌套表格"归属"列的列头文案；空串则归属列列头渲染为空单元格 |

```
HTML 文件（.html / .htm）
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：.html/.htm → html 引擎（无旧版格式）
  ▼
LocalHtmlDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256            ← 公共流程 §2
  │
  ├─ _read_html_file(file_path)
  │     └─ open(file_path, "rb").read()
  │           → decode_text(data)
  │                UTF-8 → GB18030 顺序尝试（与 TXT/MD 同一解码链路）
  │                全部失败 → ValueError（冒泡到 load_files → parse_failed）
  │
  ├─ html_content.strip() 为空 → warning "空文件"，return []   ← 公共流程 §4
  │
  ├─ BeautifulSoup(html_content, "lxml")        ← 懒加载 bs4
  │
  ├─ _remove_non_content_elements(soup)         ← 清洗阶段
  │     ├─ 移除 _NON_CONTENT_TAGS：script/style/noscript/iframe/
  │     │     svg/canvas/nav/footer/header/aside/menu
  │     │     └─ 例外：header 位于正文容器内（article/main/role=main/
  │     │           .content/#content/.article/#article/.post/#post）
  │     │           → 保留（常见于 article > header > h1，是正文标题）
  │     └─ 移除 HTML 注释节点
  │
  ├─ _extract_main_content(soup)                ← 正文容器定位
  │     ├─ 按 _CONTENT_SELECTORS 优先级依次 select_one：
  │     │     article → main → [role="main"] → .content → #content →
  │     │     .article → #article → .post → #post
  │     │     └─ 命中且 get_text(strip=True) 非空 → 采用
  │     ├─ 全部未命中 → 回退 soup.body
  │     └─ 无 body → 回退 soup 根节点
  │
  ├─ _element_to_text(content_elem)             ← DOM 递归渲染（见下方子流程）
  │     → (main_text, heading_level)
  │     heading_level = 全文最小标题层级（min of h1~h6），无标题 → None
  │
  ├─ main_text 为空 → warning "无正文内容"，return []   ← 公共流程 §4
  │
  ├─ _extract_tables_from_soup(content_elem)    ← 仅 include_tables=True
  │     └─ find_all("table") 只取顶层表格；嵌套表格由 _render_html_table 递归处理：
  │           ├─ 有父 table 的表 → continue（子表在父表递归渲染时单独输出）
  │           ├─ _render_html_table(table_elem, context="")：
  │           │     ├─ Pass 1 逐 tr 收集直接子 th/td（tr 的父 table 不是当前表 → 跳过）
  │           │     │     └─ 单元格文本 _cell_text：剔除嵌套表格内的文字（子表独立成块，
  │           │     │           避免重复）；无嵌套时走 get_text(strip=True) 快路径
  │           │     ├─ Pass 2 单元格直接子级 <table> → 递归渲染，计算归属上下文
  │           │     │     （context + 行头[同行第一列] + 列头[首行同列]，·连接，
  │           │     │       多层嵌套累积如 East·Q1·Jan·Revenue）
  │           │     │     └─ 子表 Markdown 追加在父表格后（extra_blocks），
  │           │     │           不塞进单元格（否则 | 与换行被转义成不可读文本）
  │           │     ├─ context 非空 → 给当前表格加"归属"列（列头 =
  │           │     │     html.nested_table_owner_label，空串则空单元格）
  │           │     └─ 无有效数据行 → 返回 ""（不产出该表）
  │           └─ 第一行为表头 → format_markdown_table(rows[0], rows[1:])
  │
  ├─ full_text = main_text + 每个表格 "\n\n" + tbl
  │     └─ strip 后仍为空 → return []            ← 公共流程 §4
  │
  └─ Document(text=full_text, metadata={
         FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
         PAGE:           1,        ← 固定：整个 HTML 文件为一页
         TOTAL_PAGES:    1,        ← 固定，无需回填
         heading_level:  最小标题层级（1~6 或 None），← 仅统计用，见已知边界
       })
  │     ↑ 与 TXT/MD 的差异：PAGE 固定 1 但正文经过 DOM 提取而非纯文本解码；
  │       额外携带 heading_level（当前无下游消费方）
  │
  ├─ _stats 累加：total_pages += 1，total_tables += len(table_texts)
  │
  └─ return [Document]   ← 每个文件恒为 1 个 Document，无预分块
  │
  ▼
SourceLoadResult { documents: N 个 Document, errors: [...] }   ← 公共流程 §1
```

### DOM 递归渲染子流程（_element_to_text）

`_render_block` 按 DOM 树深度优先递归，**每个节点只处理一次**——块级节点走块分支，内联内容统一交给 `_render_inline`，避免父子节点重复收集文本：

```
_render_block(elem)
  │
  ├─ Comment / 非 Tag → 跳过
  ├─ NavigableString → normalize 后非空才收为一行
  ├─ _RENDER_SKIP_TAGS（= _NON_CONTENT_TAGS - header）或 table/hr → 跳过
  │     （table 在块渲染阶段跳过，由 _extract_tables_from_soup 单独提取；
  │      header 不在此跳过——正文容器内的 header 已在前一阶段保留）
  ├─ img / a / br → _render_inline 渲染为内联文本，非空才收为一行
  ├─ h1~h6 → _inline_text + 记 heading_levels，输出 "#"*level + " " + 文本
  ├─ p → _inline_text，非空收为一行
  ├─ ul / ol → _render_list（支持嵌套，缩进 2 空格 × depth；
  │     ol → "1. " 序号（支持 ol@start / li@value），ul → "- " 前缀）
  ├─ pre → get_text().strip("\n")（保留代码块内换行，不做空白归一）
  ├─ dt / dd → _inline_text，非空收为一行
  │
  └─ 其余标签（div/section/blockquote/figure/form/...）：
        ├─ 有块级子节点（_BLOCK_TAGS 命中）→ 逐子节点递归 _render_block
        └─ 无块级子节点 → 整体 _inline_text 收为一行
```

`_render_inline` 的内联节点规则：

| 节点 | 输出 |
| --- | --- |
| `br` | `\n` |
| `img` | 有 alt → `[{image_prefix}: {alt}]`；无 alt → 空（**不做 OCR**，与其他格式不同） |
| `a` | include_links 且 href 有效 → `文本 (URL)`；否则只留文本 |
| 其他内联标签（strong/em/span/code...） | 递归子节点拼接，**样式不保留**（与 DOCX 口径一致） |
| 文本节点 | `\xa0` → 空格，连续空白归一为单空格 |

渲染后统一清理：`[ \t]+` → 单空格，` *\n *` → `\n`（行首尾空白不残留）。

### 已知边界

- **正文容器选择器是硬编码优先级**：`article → main → [role=main] → .content → #content → .article → #article → .post → #post`，命中即停；不命中回退 `body`。非标准命名的正文容器（如 `.main-content`、`#main-body`）不会被选中，整页正文都会被提取（含侧边栏等噪声）。
- **`header` 的保留判定依赖正文容器**：只有位于 `article/main/role=main/.content/#content/.article/#article/.post/#post` 内部的 `header` 才保留；页面级 `<header>`（站点头部）一律移除。判定在移除阶段一次性完成，渲染阶段的 `_RENDER_SKIP_TAGS` 不再跳过 header。
- **嵌套表格独立成块 + 归属列**：`<td>` 内嵌 `<table>` 时，子表不塞进单元格（否则 `|` 与换行会被 `escape_markdown_cell` 转义成不可读文本），而是递归渲染为独立 Markdown 表格块追加在父表格之后，并带"归属"列（`html.nested_table_owner_label`，默认"归属"）标明它在外层表格中的行列位置——归属值为 `外层归属·行头·列头`（如 `East·Q1`），多层嵌套时累积（如 `East·Q1·Jan·Revenue`）。单元格自身文字保留，子表文字从父单元格剔除（避免重复输出）。与 DOCX 的 `_render_table_recursive` 语义一致；已知近似：rowspan/colspan 合并单元格按各 `<td>` 独立处理，不做合并还原，归属的行/列头可能因合并而错位（与 DOCX 同口径的已知限制）。
- **`heading_level` metadata 当前无下游消费方**：splitter 按文本 `#` 前缀判断标题层级（与 DOCX 移除 `heading_level` 的决策一致），此字段仅保留作统计/调试用途。
- **图片不 OCR**：`img` 只取 `alt` 文本（`[{image_prefix}: {alt}]` 占位，标记词可配置），不接 Vision 门面——HTML 源通常没有内嵌图片文件，alt 文本是唯一的图片语义来源；无 alt 的图片直接丢弃。
- **`pre` 代码块保留原始换行**，其余文本统一做空白归一（`\xa0`→空格、连续空白→单空格）；`pre` 内的链接/图片标记不解析。
- **列表序号按标签渲染**：`ol` 输出 `1. ` / `2. ` 序号，`ul` 输出 `- ` 前缀（嵌套缩进 2 空格 × depth）。序号必须在提取时补回——HTML 的 `ol` 序号由浏览器按 `li` 位置自动渲染，DOM 文本里不存在，直接 `get_text` 会丢失顺序语义。支持 `ol@start` 起始号与 `li@value` 改号（分段续编、法律条文常见），非法属性值回退默认。
- **form 内交互控件不提取**：`form` 内的 `input`/`select`/`textarea`/`button`/`option`/`optgroup` 被过滤——控件的选项、预填内容、按钮文字是表单交互残留，不是正文（如登录页表单会提取出一堆"用户名 密码 登录"噪声）；`label`/`legend` 等说明文本保留（字段名有检索价值）。控件在 `form` 外单独出现时不受影响（正常内联文本处理）。`form`/`fieldset` 本身作为块级容器参与文本提取。
- **dl/dt/dd 平铺输出**：定义列表按 dt/dd 逐行输出，**dt↔dd 的配对关系不保留**——提取后"术语"和"解释"变成两行独立文本，检索到解释时不知道它对应哪个术语。


## DOCX 数据源

文件：`office/docx/doc_data_source.py`（编排）+ `office/docx/doc_extract.py`（段落/表格/文本框/内嵌图片纯提取），引擎名 `"doc"`，扩展名 `.docx`；旧版 `.doc` 由 `DataSourceManager` 先通过 LibreOffice 转成临时 `.docx`，再复用本流程。

```
DOCX 文件（.docx）
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：.docx 直接进入 docx 引擎；.doc 先 convert_legacy_office() 转 .docx
  ▼
LocalDocDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256            ← 公共流程 §2
  │
  ├─ DocxDocument(file_path)                      ← python-docx 打开文档
  │
  ├─ body_element.iter()
  │     ├─ 只处理 w:p 段落节点
  │     ├─ body 直接子 w:p → 顶层段落索引（doc.paragraphs 口径）
  │     ├─ 建立 page_by_paragraph：顶层段落索引 → 页号
  │     ├─ 建立 body_index_to_top：递归段落索引 → 顶层段落索引
  │     └─ w:type="page" → page_break_indices + current_page += 1
  │
  ├─ extract_paragraphs(doc)
  │     └─ [(text.strip(), heading_level)]
  │           style.name 匹配 Heading 1~9 → 1~9；普通段落 → None
  │
  ├─ extract_textboxes(body_element)               ← 浮动文本框（doc.paragraphs 不含）
  │     ├─ 遍历 body 直接子元素（w:p / w:tbl），找 w:txbxContent
  │     ├─ 文本框在段落 run 里 → 锚定该顶层段落；在表格单元格里 → 锚定表格前最近段落
  │     ├─ 锚点 -1（文档以表格开头）→ 回退第 1 页末尾（与批注/图片同规则）
  │     ├─ 按文档顺序收集有序内容块：
  │     │     ("text", "段落文本")       ← w:p 的 w:t 拼接，标题样式不解析
  │     │     ("table", "markdown表格")   ← w:tbl 转 Markdown
  │     │     ("image", r_id)            ← w:p 内 a:blip 的 r:embed 关系ID
  │     │     ("comment", cid)           ← w:p 内 commentRangeStart 的 w:id
  │     ├─ w:t 拼接 + w:tab/w:br/w:cr 转义；文本框内标题样式不解析，按普通文本
  │     └─ mc:AlternateContent 双写（wps:txbx + v:textbox 同文两份）→ 按块列表去重只留一份
  │           → (textbox_map, textbox_image_r_ids, textbox_comment_cids)
  │           textbox_map: {宿主段落索引: [[blocks, blocks, ...], ...]}
  │           textbox_image_r_ids: 文本框内图片的 r_id 集合（从段落级图片中移除避免重复）
  │           textbox_comment_cids: 文本框内批注的 cid 集合（从段落级批注中移除避免重复）
  │
  ├─ 空文档判断                            ← 公共流程 §4
  │     ├─ body 没有任何 w:p → warning + return []
  │     └─ 无非空段落 + 无文本框 + 未启用表格/图片 → warning + return []
  │
  ├─ 按 page_break_indices 分组 paragraphs
  │     └─ 遇到分页符段落 → 当前页结束；无分页符 → 整篇作为 1 页
  │
  ├─ extract_tables(doc)                          ← include_tables=True
  │     ├─ 遍历 body 顶层元素，识别 w:tbl（仅顶层，嵌套表格在单元格内）
  │     ├─ _render_table_recursive(tbl, context) 递归渲染：
  │     │     ├─ Pass 1 收集 table_grid：每个 w:tc 的文本 + 嵌套表格列表
  │     │     ├─ Pass 2 渲染行，遇嵌套表格计算归属上下文（context+行头+列头）并递归
  │     │     ├─ 嵌套表格不塞进单元格（避免被 escape_markdown_cell 转义），
  │     │     │   作为 extra_blocks 追加在父表格后
  │     │     ├─ context 非空时给当前表格加"归属"列（首行插"归属"，数据行插 context）
  │     │     └─ w:sdt / w:customXml 穿透递归（_iter_block_content）
  │     ├─ 第一行为表头，format_markdown_table(header_row, data_rows)
  │     └─ 返回 (table_text, 锚点段落索引)——锚点 = 表格前最后一个顶层 w:p；
  │           文档以表格开头时锚点 = -1 (文档以表格开头时它前面没有任何段落,产出时插到第 1 页开头)
  │
  ├─ extract_images_from_docx(...)                 ← include_images=True
  │     ├─ 遍历段落 a:blip，通过 relationship 找 image_part
  │     ├─ 返回 (img_path, paragraph_index, r_id) 三元组——r_id 供文本框映射 OCR
  │     └─ 图片写入 images/<ext>/<source-dir>/
  │
  ├─ self._office.vision.extract_texts(...)       ← 公共流程 §5
  │
  ├─ build_page_comments()（docx_comments.py）
  │     └─ 返回 ({段落索引: [OfficeComment]}, 批注总数)；键 -1 = 锚点段落未知
  │
  │     ├─ 1. collect_comment_anchors   ← 找批注挂点
  │     │     配对正文里的 w:commentRangeStart/End（被批注的文字区间）
  │     │     → {cid: 锚点原文} + {cid: 锚点所在段落索引}
  │     │     文本框内批注的锚点段落索引 = 宿主段落索引（body 递归遍历不区分嵌套）
  │     │
  │     ├─ 2. load_comments_part + parse_comments_xml   ← 拿批注内容
  │     │     word/comments.xml（python-docx 未建模，走 rels/partname 取 blob）
  │     │     → {cid: OfficeComment(作者, 文本)} + {cid: paraId}
  │     │
  │     ├─ 3. load_threading_parents   ← 拿回复链
  │     │     commentsExtended*.xml → {paraId: paraIdParent}；无该 part → 全扁平
  │     │
  │     ├─ 4. 归并回复到根评论
  │     │     paraId → cid 反查，沿父链上溯；链完整挂根评论 replies，
  │     │     断链/自指 → 降级为独立批注行（标注"回复"）
  │     │
  │     └─ 5. emit 按锚点段落分组
  │           锚点原文截 50 字加引号 → CommentAnchor
  │           → para_comments[段落索引]；页归属由段落所在页自然决定
  │
  ├─ 每个物理页生成正文 Document（含空白页）
  │     ├─ 标题转 Markdown：# 到 ######（Heading 7~9 截断为 6）
  │     ├─ 块级元素按文档顺序产出：段落 / 表格交替；
  │     │     每个段落的尾随块顺序固定为 段落 → 文本框 → 图片 → 表格 → 批注
  │     │     （文本框是正文内容排最前；批注永远最后——它是注释不是内容）
  │     ├─ 文本框内容块插到宿主段落正后方（\n\n 独立块，先于图片/表格/批注）；
  │     │     锚点 -1 → 第 1 页末尾
  │     │     文本框内有序块：文本（无 prefix）→ 表格（无 prefix）→
  │     │       图片（加 [图片] prefix）→ 批注（加 [评论] prefix），连续 text 块间 \n、不同类型块间 \n\n
  │     ├─ 图片 OCR/VLM 文本插到锚点段落正后方（\n\n 独立块）；
  │     │     页 metadata[image_paths] 记录本页图片落盘路径；
  │     │     metadata[element_anchors] 记录图片/表格/文本框/批注的宿主段落锚点
  │     ├─ 表格文本插到锚点段落之后；锚点 -1（文档首段之前）→ 第 1 页开头
  │     ├─ 批注块插到锚点段落正后方；锚点段落未知（-1）→ 第 1 页末尾
  │     ├─ 仅含批注/图片/表格/文本框的页面不算空白
  │     ├─ PAGE = 物理页号，TOTAL_PAGES = len(pages)
  │     └─ 空白页 text=""（is_empty_page 仅用于本地统计，不写入 metadata）
  │
  ▼
SourceLoadResult { documents: 正文页（含内嵌表格/图片/批注）, errors: [...] }   ← 公共流程 §1
```

### 批注插入位置与尾随块顺序（include_comments）

批注块不追加在页尾，而是**插到批注锚点所在的那个段落的正后方**（`\n\n` 分隔的独立块），保持批注与被批注原文的邻近性；锚点段落未知的批注回退到第 1 页末尾。

每个段落的尾随块顺序固定为**文本框 → 图片 → 表格 → 批注**：文本框是正文内容排最前，图片/表格是附件居中，批注永远最后（它是注释不是内容）。文本框内部按文档顺序收集有序块——文本（无 prefix）、表格（无 prefix，转 Markdown）、图片（`[图片]` prefix）、批注（`[评论]` prefix + 回复缩进 `↳`）；连续 text 块用 `\n` 连接（保持段落内文本流），不同类型块之间用 `\n\n` 分隔，整体作为一个块插到宿主段落正后方。

**完整示例**：文档同一页有 3 个段落，第 2 段同时锚定一个浮动文本框（内含文字/表格/图片/批注）、一张图片和一个 Word 表格，Alice 的批注也圈在第 2 段——一段同时挂全部四类尾随块：

```
源文档（3 个段落，第 2 段锚定全部尾随块）
─────────────────────────────────────────
① 第一章 概述
② 看下面这张流程图，注意事项见右侧文本框。
   ┌─ 浮动文本框 ─────────┐
   │ 请于 12 月 31 日前提交。│  ← text
   │ 逾期按合同第 8 条处理。│  ← text
   │ ┌──────┬────────┐    │
   │ │ 项目 │ 金额    │    │  ← table
   │ │ 服务费│ 50000  │    │
   │ └──────┴────────┘    │
   │ （图：流程图截图）     │  ← image
   │ Bob: 这个金额对吗？    │  ← comment
   └──────────────────────┘
   （图：销售→审核→发货流程图）  ← image
   ┌────────┬────────┐
   │ 区域   │ 收入    │  ← table
   │ 华东   │ 1.2M    │
   └────────┴────────┘
③ 第三章 计划
```

**实际 Document.text 输出**（空行分隔各块）：

```
第一章 概述

看下面这张流程图，
注意事项见右侧文本框。

请于 12 月 31 日前提交。
逾期按合同第 8 条处理。

| 项目 | 金额 |
| --- | --- |
| 服务费 | 50000 |
| 培训费 | 20000 |

[图片]
提交 → 审核 → 批准 → 发货

[评论] Bob: 这个金额对吗？
  ↳ Alice（回复Bob）: 已核对合同附件 B

[图片] 销售 → 审核 → 发货 → 仓库

| 区域 | 收入 |
| --- | --- |
| 华东 | 1.2M |

[评论] Alice: 流程图漏了退货分支

第三章 计划
```


文本框自身的规则：Word 的 `mc:AlternateContent` 会把同一文本框以 wps（Choice）+ VML（Fallback）双写，提取时按块列表去重只出一次；表格单元格里的文本框锚定到表格前最近段落，文档以表格开头时锚点 -1 回退第 1 页末尾；文本框内标题样式不解析（按普通文本输出）。

### 嵌套表格与文本框

表格单元格和文本框里都可以再嵌段落、表格、图片、批注。提取时的核心做法：**嵌套表格不塞进单元格，而是递归渲染成独立的 Markdown 表格块，追加在父表格之后，并带上"归属"列标明它在外层表格中的行列位置**——单独拿出来也知道它属于哪一行哪一列。

| 情景 | 处理方式 |
| --- | --- |
| 表格嵌套表格（单元格里再放表格，支持多层嵌套） | 递归处理到底：每层嵌套表格各自渲染成一张独立 Markdown 表，按顺序追加在父表格后；嵌套表多一列"归属"，值为 外层归属·行头·列头（如 `华东·Q1`），多层嵌套时归属链累积（如 `East·Q1·A·Detail`） |
| 单元格内段落与嵌套表格混合，或单元格只有嵌套表格 | 段落文字照常进单元格（多段用换行连接）；嵌套表格仍按上面的规则独立输出。单元格没有文字时该格留空，嵌套表格不受影响 |
| 表格嵌套文本框（文本框放在表格单元格里） | 文本框归到表格前最近的正文段落，并携带所在单元格的行头·列头上下文；文本框里的表格同样递归渲染、带归属列——"表格 → 单元格 → 文本框 → 表格"这种多层嵌套也能保留出处 |
| 表格/文本框里的图片和批注 | 图片走 OCR、批注取评论内容，都作为独立块插到宿主段落之后（批注永远最后）；图片路径写 `image_paths`、图片/批注锚点写 `element_anchors`，并从段落级列表中移除，避免同一内容输出两次 |
| 嵌套表格的锚点归属 | 不单独占锚点，跟随父表格（或文本框的宿主段落）的锚点一起插入正文页 |
| 为什么嵌套表格不塞进单元格 | Markdown 单元格里的 `|` 和换行会被转义，嵌套表格塞进去会变成一行不可读的转义文本；独立成块既保留表格结构，"归属"列又保留上下文 |

#### 归属列示例

外层表格：

| Region | Q1 | Q2 |
| --- | --- | --- |
| East | [嵌套表格] | 200 |
| South | 150 | 250 |

嵌套表格（在 East·Q1 单元格里）：

| Product | Sales |
| --- | --- |
| A | 50 |
| B | 60 |

提取结果：

```
| Region | Q1 | Q2 |
| --- | --- | --- |
| East |  | 200 |
| South | 150 | 250 |

| 归属 | Product | Sales |    ← 嵌套表格，多了"归属"列
| --- | --- | --- |
| East·Q1 | A | 50 |        ← 行头=East，列头=Q1
| East·Q1 | B | 60 |
```

三层嵌套时归属链累积：

```
| 归属 | Month | Revenue |
| --- | --- | --- |
| East·Q1·A·Detail | Jan | 100 |    ← 外层 East·Q1 + 中层 A·Detail
```

### 输出 Document 总览

```
docs
└─ 正文页 Document × N
     CONTENT_TYPE: 无，普通正文
     （表格 / 图片 OCR / 批注块均已按锚点段落插入 text，
       保持原文档顺序；metadata[element_anchors] / image_paths 记录定位信息）
```

输出即物理页序列——表格、图片、批注都内联在所属页的正文 Document 里，不再有独立 Document。

### 整体调用链

```
DataSourceManager.load_files
  ├─ .docx → LocalDocDataSource.load_files
  └─ .doc  → LibreOffice 转 .docx → LocalDocDataSource.load_files

LocalDocDataSource._process_single_file
  ├─ SHA256
  ├─ python-docx 打开文档
  ├─ 提取段落 + Heading 1~9
  ├─ 提取浮动文本框 w:txbxContent → 按宿主段落归集（有序块：文本/表格/图片/批注，AlternateContent 双写去重）
  ├─ 按 w:type="page" 分页
  ├─ 建立页码映射（page_by_paragraph / body_index_to_top / page_break_indices）
  ├─ 可选提取表格 → Markdown（锚点 = 表格前最后一个顶层段落）
  ├─ 可选提取图片 → OCR/VLM → 按锚点段落插入正文页
  ├─ 可选提取批注 → 锚点文字区间 + comments.xml → 插到锚点段落后
  └─ 每个物理页生成正文 Document（段落/表格按文档顺序，尾随块：文本框→图片→表格→批注）
```

### 页码映射建立

遍历 `doc.element.body.iter()` 中所有 `w:p`，同时维护三张表：

| 结构 | 键 → 值 | 用途 |
| --- | --- | --- |
| `page_by_paragraph` | 顶层段落索引 → 页号 | 正文页、表格、图片的 PAGE 定位 |
| `body_index_to_top` | body 递归段落索引 → 顶层段落索引 | 把表格内/嵌套段落映射回 `doc.paragraphs` 口径 |
| `page_break_indices` | 含分页符的顶层段落索引集合 | 把段落分组为物理页 |

判定规则：

- `element.getparent() is body_element` → 顶层段落，`top_level_index += 1` 并记录 `page_by_paragraph`
- 否则 → 嵌套段落（表格内等），只更新 `body_index_to_top`
- 段落 XML 含 `w:type="page"` → 该段落归入当前页末尾，`current_page += 1`

两套索引必须分开：`doc.paragraphs` / `extract_paragraphs` 只含顶层段落，而图片提取返回的是 body 递归顺序索引（含表格内段落），混用会导致页码错位。

**顶层段落 vs 嵌套段落**：把 DOCX 想象成一棵树——

```text
body（根）
├── w:p                          ← 顶层段落（树枝）
│   ├── w:r/w:t "第一章"          ← 普通文本
│   └── w:r/w:br w:type="page"   ← 分页符（段落内部属性，不是独立节点）表示：这里开始新的一页
├── w:tbl                        ← 表格（树枝）
│   └── w:tr
│       └── w:tc                 ← 单元格
│           ├── w:p "表头"        ← 嵌套段落（树叶）
│           │   └── w:r/w:t "数据"
│           └── w:p              ← 嵌套段落（树叶）
│               └── w:r/a:blip   ← 图片（DrawingML，r:embed 关联 image_part）
├── w:p                          ← 顶层段落（树枝）
│   └── w:r/w:t "第二章"
├── w:p                          ← 顶层段落（树枝）
│   └── w:r/w:drawing            ← 文本框/图片容器
│       └── w:txbxContent        ← 文本框内容
│           └── w:p "备注"        ← 嵌套段落（树叶）
│               └── w:r/w:t "文本框文字"
└── w:p                          ← 顶层段落（树枝）
    └── w:r/w:t "第三章"
```

- **顶层段落**：`w:p` 的父元素是 `w:body`，`doc.paragraphs` 只收这些；
- **嵌套段落**：`w:p` 的父元素是 `w:tc` / `w:txbxContent` 等，`doc.paragraphs` 不收，但 `body.iter()` 会收；
- **分页符**：`w:br w:type="page"` 是段落内部的 `w:r` 属性，不是独立节点，但代码通过 `'w:type="page"' in element.xml` 检测它；
- **图片**：`a:blip` 嵌在 `w:r/w:drawing` 里，可能出现在顶层段落或嵌套段落中；
- **表格**：`w:tbl` 是 body 的直接子元素，内部单元格 `w:tc` 含嵌套 `w:p`；
- **文本框**：`w:txbxContent` 内含嵌套 `w:p`，图片和文字都可能在里面。

判定方式：`element.getparent() is body_element` → 顶层，否则嵌套。遍历时只处理 `w:p` 节点，表格/文本框/图片作为其内部结构被间接覆盖。

为什么要区分：分页符作用于正文流，正文页 `text` 由 `doc.paragraphs` 拼接；若把表格/文本框内段落混进来，页码索引会错位、正文与表格内容重复。图片提取函数遍历所有 `w:p`（含嵌套），所以它返回的 `paragraph_index` 是递归索引，必须先经 `body_index_to_top` 映射回顶层索引才能查页码。

### 标题 → Markdown 转换

正文页拼接段落时，标题层级转成 `#` 前缀：

```
Heading 1 -> "# 标题"
Heading 3 -> "### 标题"
Heading 9 -> "###### 标题"   ← min(level, 6) 截断
```

### 图片页码定位

`extract_images_from_docx()` 返回 `(img_path, paragraph_index)`，其中 `paragraph_index` 是 body 递归索引。映射到页号分两步：

```
图片 paragraph_index（递归口径）
  │
  ▼
body_index_to_top[paragraph_index]  → 顶层段落索引
  │
  ▼
page_by_paragraph[top_index]        → 页号；查不到兜底 1
```

### 已知边界

- 分页只识别显式分页符，不识别 Word 自动分页/视觉分页。
- 表格/图片的页归属由锚点段落决定：表格实际渲染跨页或紧贴页底换页时，整块仍归锚点段落所在页（块不拆分，顺序不受影响）。
- `.doc` 不由本类直接解析，必须经 `DataSourceManager` 的 LibreOffice 转换链路。
- 只识别 `Heading N` 样式名，不识别手动加粗/放大字号的"伪标题"段落（`Normal` 样式 + 视觉格式）。
- `is_empty_page` 仅用于本地统计空白页，不写入 Document metadata；`heading_level` 已移除（下游 splitter 通过文本 `#` 前缀判断层级）。
- 批注锚点是 `commentRangeStart~End` 间的文字区间，跨表格/文本框内的锚点按"最近顶层段落"近似定位（批注块插到该段落后）；批注定位标签统一进 `metadata[element_anchors]`（type=comment），label 为宿主段落前 20 字符摘要（批注圈住的原文不再进 metadata；内部 `CommentAnchor.label` 仍保留 50 字截断引文但当前无消费方）。
- 批注正文按 `w:p` 分段拼接，修订标记（w:ins/w:del）内的文字按 XML 实际内容收集，不做修订状态过滤。
- 文本框（`w:txbxContent`）按宿主顶层段落归集：表格内文本框锚定到表格前最近段落，锚点 -1 回退第 1 页末尾；文本框内标题样式不解析（按普通文本输出）；文本框内嵌套表格经 `_render_table_recursive` 递归渲染为 Markdown 并纳入文本框块（多层嵌套均支持）；文本框内图片/批注由文本框块渲染（图片加 `[图片]` prefix，批注加 `[评论]` prefix），从段落级对应列表中移除避免重复；页眉页脚、脚注尾注、`w:sdt` 包裹内容不支持（与 `doc.paragraphs` 口径一致）。
- 嵌套表格（表格单元格内的 `w:tbl`）经 `_render_table_recursive` 递归渲染为独立 Markdown 块，追加在父表格后（不塞进单元格避免被 `escape_markdown_cell` 转义）；单元格内 `w:sdt` / `w:customXml` 穿透递归；合并单元格（`w:gridSpan` / `w:vMerge`）按各 `w:tc` 独立渲染，不做合并还原。


## PPTX 数据源

文件：`office/pptx/pptx_data_source.py`（编排）+ `office/pptx/pptx_extract.py`（形状/表格/图片纯提取），引擎名 `"pptx"`，扩展名 `.pptx`；旧版 `.ppt` 由 `DataSourceManager` 先通过 LibreOffice 转成临时 `.pptx`，再复用本流程。

```
PPTX 文件（.pptx）
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：.pptx 直接进入 pptx 引擎；.ppt 先 convert_legacy_office() 转 .pptx
  ▼
LocalPptxDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256            ← 公共流程 §2（含图片路径基底）
  │
  ├─ suffix == ".ppt" → warning + return []       ← 直接调用时不解析旧版 .ppt
  │
  ├─ Presentation(file_path)                      ← python-pptx 打开演示文稿
  │     └─ not prs.slides → warning "空演示文稿" + return []   ← 公共流程 §4
  │
  ├─ for slide_idx, slide in enumerate(prs.slides)  ← 唯一一层循环：逐幻灯片
  │     │
  │     ├─ extract_text_from_shapes(slide.shapes)
  │     │     ├─ shape.has_text_frame → para.text.strip() 非空才收
  │     │     └─ shape_type == GROUP → 递归 shape.shapes（组合形状）
  │     │     → slide_text = "\n".join(texts)
  │     │
  │     ├─ 备注（include_notes 且 slide.has_notes_slide）
  │     │     └─ extract_text_from_shapes(notes_slide.shapes)
  │     │           → notes_text 非空 → total_notes_count += 1
  │     │
  │     ├─ 表格（include_tables）
  │     │     └─ extract_tables_from_shapes(slide.shapes)
  │     │           ├─ shape.has_table → table.rows
  │     │           │     └─ format_markdown_table()
  │     │           └─ GROUP → 递归
  │     │           → total_tables_count += len(table_texts)
  │     │
  │     ├─ 图片 + OCR（include_images）
  │     │     └─ extract_images_from_slide(...)   ← 见下方子流程
  │     │           → (image_texts, all_image_paths)
  │     │
  │     ├─ 批注（include_comments）→ collect_slide_comments()
  │     │     └─ 详见下方「批注提取子流程」；产出 slide_comments（OfficeComment 列表），
  │     │           装配时 append_comment_blocks 一次性追加文本块 + 锚点，
  │     │           total_comments_count += len(slide_comments)
  │     │
  │     ├─ 合并 full_text（顺序固定）：
  │     │     slide_text
  │     │     + "\n\n[{notes_prefix}]\n" + notes_text  ← 仅 notes_text 非空；
  │     │       notes_prefix 来自 pptx.notes_prefix（source.yaml），空串则不加标记词
  │     │     + 每个 table_text 直接追加 "\n\n" + tbl
  │     │     + 每个 image_text 直接追加 "\n\n" + img_txt
  │     │     + 每个 comment_line 直接追加 "\n\n" + line
  │     │     → strip 后仍为空 → continue（该页不产出 Document）   ← 公共流程 §4
  │     │
  │     └─ Document(text=full_text, metadata={
  │            FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
  │            PAGE:           slide_idx + 1,      ← 与幻灯片序号一致（1 起）
  │            SLIDE_INDEX:    slide_idx,          ← 0 起原始序号
  │            SOURCE_CONTEXT: "幻灯片 {slide_idx+1}",
  │            SECTION_GROUP:  "slide:{slide_idx}",
  │            IMAGE_PATHS:    all_image_paths,    ← 提取成功的图片落盘路径
  │            ELEMENT_ANCHORS:[{type,label}...],  ← 表格/图片/批注的形状名锚点
  │          })
  │          → 每张非空幻灯片 1 个 Document
  │          → global_page_index += 1（只统计产出页，跳页不占号）
  │
  └─ return docs
  │
  ▼
SourceLoadResult { documents: 有效幻灯片数 个 Document, errors: [...] }   ← 公共流程 §1
```

### extract_images_from_slide 子流程

python-pptx 没有直接的图片 API，走 XML + package relationship：

```
slide._element.iter(qn("a:blip"))
  │
  ├─ elem.get(qn("r:embed")) → r_id，seen_r_ids 去重
  │     （只匹配 <a:blip r:embed>，天然排除音视频/OLE 等非图片嵌入）
  │
  ├─ for r_id in blip_embeds:
  │     ├─ slide.part.related_part(r_id) → image_part
  │     │     └─ KeyError → continue（悬空引用跳过）
  │     ├─ content_type.lower().split(";")[0] 归一化
  │     │     └─ _IMAGE_CONTENT_TYPE_EXTENSIONS 白名单查扩展名
  │     │           jpg/png/gif/bmp/tiff/webp → 放行；其余 → debug 跳过
  │     ├─ image_bytes = image_part.blob
  │     ├─ get_embedded_image_path(source_path, images_dir,
  │     │     source_sha256, position_name="slide",
  │     │     position_number=slide_idx+1, image_number, ext)
  │     │     └─ 路径按 源文件sha + 幻灯片号 + 图序 组织，幂等可复用
  │     └─ open(image_path,"wb").write(image_bytes)
  │           → image_paths.append；单图异常只 debug，不中断整页
  │
  └─ self._office.vision.extract_texts()          ← 公共流程 §5
```

### 批注提取子流程（include_comments）

实现已抽到 `office/pptx/pptx_comments.py`（`load_comment_authors` / `load_persons` / `collect_slide_comments`）。批注不在 slide XML 里，而在独立的 comments part；python-pptx 未建模，走 OPC relationship + defusedxml 解析：

```
每文件一次（惰性，include_comments=False 时完全不解析）
  │
  ├─ load_comment_authors(prs, logger)         ← legacy 批注作者表
  │     ├─ presentation 级 rels 找 COMMENT_AUTHORS → commentAuthors.xml
  │     │     └─ cmAuthor@id/@name → {authorId: name}
  │     └─ 兜底：iter_parts() 按 partname 结尾 /commentAuthors.xml 扫描
  │
  └─ load_persons(prs, logger)                 ← 线程评论人员表
        └─ iter_parts() 找 persons/person.xml
              → person@id/displayName → {personId: displayName}

每页一次 collect_slide_comments(slide, authors, persons, ...)
  │
  ├─ 1. 分流：slide.part.rels 扫两类关系
  │     │
  │     ├─ reltype 以 "/threadedComment" 结尾 → 线程评论路径（现代 PowerPoint）
  │     │     └─ threadedComments/*.xml 的 <threadedComment> 元素
  │     │           ├─ @id / @parentId / @personId / @dT / text(a:t 拼接, a:br→\n)
  │     │           └─ _build_threaded_comments：parentId 链合并为 replies
  │     │                 （BFS 按 dT/id 稳定排序；无 pos 坐标 → anchor=None，
  │     │                  批注块追加页尾；threaded 与 legacy 互斥，有 threaded 只取它）
  │     │
  │     └─ reltype 以 "/comments" 结尾 → legacy 扁平批注路径（老版本唯一形式）
  │           └─ comments part 的 <p:cmLst>/<p:cm> 元素
  │                 ├─ @authorId → 查 commentAuthors（缺失 → "#id"）
  │                 ├─ @idx → 排序键
  │                 ├─ <p:pos x y> → EMU 坐标（缺失 → 未锚定）
  │                 └─ <p:text> 内 a:t 拼接、a:br → \n → 批注正文
  │
  ├─ 2. 锚定（仅 legacy 路径产出锚点）
  │     ├─ _shape_bounds(slide)：收集顶层形状包围盒
  │     │     (name, left, top, right, bottom)，单位 EMU
  │     │     GROUP 只取整体 bounds，不递归子形状
  │     ├─ pos 落在 left<=x<right and top<=y<bottom → 归属该形状
  │     │     多命中取后出现者（幻灯片中后绘制的形状在上层）
  │     └─ 未命中 / 无 pos → anchor=None（批注块追加页尾）
  │
  └─ 3. 产出 OfficeComment(author, text, anchor, sort_key, tag)
        └─ 数据源侧：format_comment_line → 正文行；
              anchor.label（形状名）→ metadata[ELEMENT_ANCHORS]（type=comment）
```

### 拼装示例（full_text 顺序）

源幻灯片第 3 页同时有正文、备注、一个表格、一张图和一条线程批注：

```
源幻灯片（slide_idx=2）                        → Document.text
┌──────────────────────────────┐
│ 标题：Q3 销售复盘              │  slide_text         Q3 销售复盘
│ 正文：华东区收入同比 +12%       │                    华东区收入同比 +12%
│         （块间均以 \n\n 分隔，下方用空行表示）  │
│                              │
│ 备注（speaker notes）：        │  notes_text         [备注]
│   口径：含税，已核对            │                    口径：含税，已核对
│                              │
│ 表格：区域 | 收入              │  table_text         | 区域 | 收入 |
│       华东 | 1.2M             │                    | --- | --- |
│ 图片：[柱状图截图]             │                    | 华东 | 1.2M |
│                              │
│                              │  image_text         [图片]
│                              │                    华东区  1.2M  同比+12%（块内 \n 单换行）
│                              │
│                              │
│ 批注：Alice 评论"这个数字"      │  comment_lines      [评论] Alice: 这个数字对吗？
│   ↳ Bob 回复：对，已核对        │                      ↳ Bob（回复Alice）: 对，已核对 Q3 报表
└──────────────────────────────┘

```

即 `full_text` = slide_text（段落）+ `\n\n[{notes_prefix}]\n` + notes_text（备注）+ `\n\n` + 每个表格（Markdown）+ `\n\n` + 每张图 OCR（`[图片]` prefix）+ `\n\n` + 每条批注行（`[评论]` prefix + 回复缩进）；锚点形状名不进 text，只进 `metadata[element_anchors]`（type=table/image/comment，label=形状名）。

### 已知边界

- 空幻灯片（正文+备注+表格+图片 OCR 合并后为空）不产出 Document，`TOTAL_PAGES` 是有效页数而非幻灯片总数。
- 表格只取第一行为表头（`rows[0]`），多级表头会被压平；单元格内换行由 `format_markdown_table` 转 `<br>`。
- 组合形状（GROUP）递归提取文本/表格，但**图片提取不递归**——`a:blip` 的 `slide._element.iter()` 是全 XML 遍历，理论上能命中组合形状内图片，依赖 OOXML 实际嵌套。
- `.ppt` 旧版不直接解析，必须经 `DataSourceManager` 的 LibreOffice 转换链路。
- 图片 OCR/VLM 失败静默降级：单图失败跳过、整页图片提取异常只记日志，页面文本不受影响。
- 非白名单 content_type（音视频、OLE 对象、EMF/WMF 矢量图等）直接跳过，不落盘。
- 批注只处理现代 comments part（`ppt/comments/commentN.xml`），不覆盖 PowerPoint 2010 前的 VML 旧版批注。
- 批注锚定是包围盒命中：pos 落在形状边缘外或空白处 → 归入无锚点 `[{comment_context_prefix}]`；GROUP 形状内子形状不单独锚定。
- 批注 pos 是标记点坐标而非选区范围，锚定到形状是近似定位；批注正文为空白的条目跳过。
- 术语注意：PPTX 的"备注"（speaker notes，走 `include_notes`）与"批注"（comments，走 `include_comments`）是两套独立机制。PPTX 没有 xlsx 的 Note/Comment 双轨——老版批注即 legacy `comments part`，`.ppt` 经 LibreOffice 转 `.pptx` 后同样走此路径；xlsx 的 Note（黄色便签）是 Excel 特有形态，PPT 无对应物。


## 图片数据源

文件：`image/image_data_source.py`，引擎名 `"image"`，扩展名由 `image.extensions` 配置（source.yaml `image` 节，默认 `.bmp/.jpeg/.jpg/.png/.tif/.tiff`）。无旧版格式，无需转换。与其他数据源不同：输入就是图片文件本身，不做文档解析，直接走 OCR/VLM 门面提取文字。

```
图片文件（.png 等）
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：扩展名命中 image.extensions → image 引擎
  ▼
LocalImageDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ extracted_text = self._vision.extract_text(file_path)
  │     └─ VisionImageExtractor 门面（公共流程 §5）：
  │           PaddleOCR 提取文字 →（VLM 启用时）OCR 文字拼入提示词、
  │           连同图片本体交给 VLM 生成描述 → 描述与未被覆盖的 OCR 行去重合并；
  │           VLM 失败 → 回退纯 OCR 文本（不去重）
  │
  ├─ extracted_text.strip() 为空 → return []
  │     └─ 由 base 类记 reason="empty"              ← 公共流程 §4
  │        （无文字的图片不创建空文档）
  │
  ├─ _get_file_sha256 → file_sha256                ← 公共流程 §2
  │
  └─ Document(text=extracted_text, metadata={
         FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
         PAGE:           1,        ← 固定：单图不分页
         TOTAL_PAGES:    1,
         CONTENT_TYPE:   ContentType.IMAGE_TEXT,   ← 图片数据源特有
       })
  │
  └─ return [Document]   ← 每张有文字的图片恒为 1 个 Document
```

## PDF 数据源

文件：`pdf/pdf_data_source.py`（编排/路由入口）+ `pdf/__init__.py`（路由分发）+ `pdf/base_pdf.py`（抽象基类）+ `pdf/text_pdf.py` / `pdf/scanned_pdf.py`（两条解析策略），引擎名 `"pdf"`，扩展名 `.pdf`。无旧版格式，无需转换。

PDF 是唯一带**内容路由**的数据源：同一扩展名下按"是否有可选中文字层"分成两条完全不同的解析路径，下游拿到的 Document 结构一致。

```
PDF 文件（.pdf）
  │
  ▼
DataSourceManager.load_files(file_paths)     ← 公共流程 §1
  │  按扩展名分组：.pdf → pdf 引擎（无旧版格式）
  ▼
LocalPDFDataSource.load_files(file_paths)
  │
  ▼
_process_single_file(file_path)
  │
  ├─ route_pdf_parser()
  │     │
  │     ├─ probe_doc = pymupdf.open(file_path)   ← 探测句柄（with 管理，用完即关）
  │     │
  │     ├─ _has_selectable_text(probe_doc, min_avg_chars_per_page)
  │     │     ├─ sample_pages = min(_MAX_SAMPLE_PAGES=5, doc.page_count)
  │     │     │     └─ 页数为 0 → False（按扫描件处理）
  │     │     ├─ 统计口径 = 页面固有文字层，不含文本标注：
  │     │     │     无标注页 → len(page.get_text().strip())
  │     │     │     有标注页 → 按块几何剔除（块中心点落在 FreeText/
  │     │     │     文字图章 rect 内即剔除），防止扫描件上的长文本框
  │     │     │     把扫描件误判为文本 PDF（见"路由判定细节"）
  │     │     └─ avg > min_avg_chars_per_page → True（文本 PDF）
  │     │           检测异常 → False（按扫描件处理）
  │     │
  │     ├─ opened_doc = pymupdf.open(file_path)  ← 第二次打开，传给解析器复用
  │     │     （pymupdf.Document 非线程安全，仅在当前线程内使用；
  │     │       probe_doc 与 opened_doc 是两个独立句柄）
  │     │
  │     └─ has_text ? TextPdfParser(...) : ScannedPdfParser(...)
  │
  ├─ parser.parse(file_path)                  ← 按路由结果分派，见下方两条子流程
  │
  ├─ finally: parser.close()                  ← 统一关闭 opened_doc，避免泄漏
  │
  ├─ page_count = max(d.metadata[TOTAL_PAGES] for d in docs)
  │     └─ 累加进 self._stats["total_pages"]（统计用，非 metadata 回填）
  │
  └─ return docs
  │
  ▼
SourceLoadResult { documents: 有效页数 个 Document, errors: [...] }   ← 公共流程 §1
```

### 路由判定细节

`_has_selectable_text` 只回答一个问题：**前 5 页平均每页能抠出多少字符**。`min_avg_chars_per_page` 是配置阈值，采样页数是模块常量 `_MAX_SAMPLE_PAGES = 5`。

**统计口径是"页面固有文字层"，不含文本标注**：pymupdf 的 `page.get_text()` 会把 FreeText/文字图章的外观合并进页面文本，若直接统计，扫描件上用户添加的长文本框（超过阈值）会把扫描件误判为文本 PDF——pymupdf4llm 只转文字层，扫描图内容全部丢失。因此探测时按块几何剔除标注内容：无标注页等价于 `len(page.get_text().strip())`；有标注页遍历 `get_text("blocks")`，块中心点落在任一文本标注 rect 内即剔除（与批注去重同源的几何思路）。

- 判定为**文本 PDF** → `TextPdfParser`（pymupdf4llm 快速路径）
- 判定为**扫描件 PDF** → `ScannedPdfParser`（整页渲染 OCR + 内嵌图片回退路径）

### TextPdfParser 子流程

适用于有可选中文字层的数字 PDF。**不逐元素解析**，pymupdf4llm 版面分析后整页转 Markdown，图片以 `![](path)` 引用形式保留在正确的阅读位置：

```
TextPdfParser.parse(file_path)
  │
  ├─ file_sha256 = _get_file_sha256(file_path)        ← 公共流程 §2
  │
  ├─ image_dir = images/png/{source-dir}/            ← image_source_directory_name(file_path, sha256)
  │
  ├─ pymupdf4llm.to_markdown(file_path,
  │     page_chunks=True,      ← 按页切块，返回 [{"text","metadata","page_boxes"}...]
  │     write_images=include_images,  ← True 时版面分析识别 picture/formula 块，
  │     image_path=image_dir,          ← 渲染图片区域为 pixmap 保存到 images/png/{source-dir}/
  │     image_format="png",
  │     dpi=self.dpi)          ← yaml pdf.dpi 配置（默认 150）
  │     → markdown 中 ![](path) 按阅读顺序插在图片实际位置
  │
  └─ for fallback_idx, page_item in enumerate(md_pages):  ← 逐页循环
        │
        ├─ page_no = metadata.page_number（1-based）
        │     ├─ 有效（正整数）→ page_idx = page_no - 1
        │     └─ 缺失/非法 → 回退 + warning：
        │           prev_page_no > 0 → page_no = prev_page_no + (fallback_idx - prev_fallback_idx)
        │           prev_page_no = 0 → page_no = fallback_idx + 1
        │           （沿用上次有效页号 + fallback_idx 间隔，保证逻辑页号跟物理页同步）
        │
        ├─ page_text = page_item["text"]               ← 含 ![](path) 图片引用
        │
        ├─ _process_page_images()                ← 仅 include_images=True
        │     ├─ _IMG_REF_PATTERN.findall(page_text)   ← 提取所有 ![](path)
        │     ├─ _resolve_layout_image(ref)             ← 解析为实际文件路径
        │     ├─ self._vision.extract_texts(paths)      ← 批量 OCR/VLM  ← 公共流程 §5
        │     ├─ 逐个处理：
        │     │     ├─ shutil.move(old_path, new_path)  ← 重命名为 page{N}_img{M}.png
        │     │     │     └─ new_path = get_embedded_image_path(...)
        │     │     │           → images/png/{source-dir}/page{N}_img{M}.png
        │     │     └─ 替换：![](ref) → "\n\n[图片]\n{ocr_text}\n\n"
        │     │           （OCR 失败/为空 → 替换为 "\n\n"）
        │     └─ 未解析的引用 → 移除
        │     → (处理后文本, image_paths)
        │
        ├─ 批注提取（/Text 便签 + 文本标注）        ← include_comments / include_annots 任一为 True
        │     ├─ strip_text_annot_lines(page_text, text_annot_contents(pdf_page, doc, include_annots))
        │     │     └─ pymupdf4llm 文本已含文本标注内容（外观被合并进页面文本），
        │     │           标注内容按行拆开，剔除"行 == 标注某一行"的重复行；
        │     │           include_annots=False 时不去重（文本框内容保留在正文流）
        │     ├─ collect_pdf_text_annots(pdf_page, page_no, comment_context_prefix,
        │     │     doc, text_annot_prefix, include_comments, include_annots)
        │     │     └─ 遍历 page.annots()：/Text 便签 + /FreeText 文本框，两类独立开关
        │     │           → OfficeComment(author, text, anchor, sort_key, tag)
        │     │           → anchor.label = "({x},{y})"
        │     ├─ format_pdf_comment_blocks(comments)  ← PDF 专属格式化（标记词/作者与内容分行）
        │     ├─ 追加到 page_text 末尾（\n\n 分隔）
        │     └─ element_anchors 收集批注锚点
        │
        ├─ full_text = page_text.strip()
        │     └─ 为空 → debug + continue（空白页不产出 Document）  ← 公共流程 §4
        │
        ├─ metadata[ELEMENT_ANCHORS] = element_anchors  ← 仅有批注时写入
        │
        └─ Document(text=full_text, metadata={
               FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
               PAGE:           page_no,             ← 页号（1 起，逻辑页=物理页）
               TOTAL_PAGES:    total_page_count,    ← = len(md_pages)
               IMAGE_PATHS:    image_paths,         ← 本页图片文件路径（未启用则 []）
               ELEMENT_ANCHORS: element_anchors,    ← 本页批注锚点（无批注则不写入）
             })
             → 每个非空页 1 个 Document
```

**图片位置保持 + 路径规范统一**：`write_images=True` 让 pymupdf4llm 在版面分析中识别 `picture`/`formula` 块并按阅读顺序插入 `![](path)`，OCR 文本替换后保持图片与上下文段落的原始位置关系。图片保存到 `images/png/{source-dir}/`（`source-dir` = `image_source_directory_name(file_path, sha256)`，与其他格式一致），OCR 后通过 `shutil.move` 重命名为 `page{N}_img{M}.png`。图片是版面渲染截图（`page.get_pixmap(clip=bbox, dpi=self.dpi)`），非原始内嵌图——对 OCR 更友好（捕捉页面实际显示效果）。

### ScannedPdfParser 子流程

适用于纯图片扫描件（无文字层）。**整页渲染截图是首选 OCR 输入**——覆盖页面上所有内容（扫描图、页眉页脚、页码、非图片形式的元素），不依赖页内图片对象；整页路径失败或无文字时回退到逐张提取内嵌图片区域。不受 `include_images` 配置控制：

```
ScannedPdfParser.parse(file_path)
  │
  ├─ file_sha256 = _get_file_sha256(file_path)        ← 公共流程 §2
  │
  ├─ total_page_count = doc.page_count               ← 复用 opened_doc
  │
  └─ for page_idx in range(total_page_count):         ← 逐页循环
        │
        ├─ page = doc[page_idx]，page_no = page_idx + 1
        │
        ├─ 首选：整页渲染 → OCR
        │     ├─ pix = page.get_pixmap(dpi=self.dpi)   ← 整页截图，已自动应用
        │     │     页面变换（旋转/缩放），OCR 无需自行处理方向；
        │     │     渲染抛异常 → exception 日志，不中断，进入回退路径
        │     ├─ image_path = _write_temp_image(pix)    ← 写入系统临时目录
        │     │     scanned_pdf_{时间戳}_{序号}.temp      （内容仍是 PNG 字节，
        │     │     （截图仅作 OCR 输入，不落盘业务目录——PDF 原件  PaddleOCR 按内容解码）
        │     │       已在磁盘上，避免重复占用空间；.temp 后缀便于
        │     │       后台清理进程扫描残留）
        │     ├─ page_text_parts = self._vision.extract_texts([image_path])
        │     └─ finally: _remove_temp_image(image_path) ← OCR 完成即删除
        │
        ├─ 回退：整页路径失败 / OCR 无文字时（if not page_text_parts）
        │     └─ for img_info in page.get_images(full=True):
        │           ├─ bbox = page.get_image_bbox(img_info)    ← 图片在页面上的位置
        │           ├─ bbox 为空 → debug + 跳过
        │           ├─ pix = page.get_pixmap(clip=bbox, dpi=self.dpi)  ← 渲染图片区域
        │           │     └─ 渲染为空 → debug + 跳过
        │           └─ _write_temp_image(pix) → OCR → finally 删除（同样不落盘）
        │
        ├─ page_text = "\n".join(page_text_parts).strip()
        │     └─ extract_texts：公共流程 §5 PaddleOCR 串行 + VLM 并发（若启用）
        │
        ├─ 批注提取（/Text 便签 + 文本标注）        ← include_comments / include_annots 任一为 True
        │     ├─ strip_text_annot_lines(page_text, text_annot_contents(page, doc, include_annots))
        │     │     └─ 整页渲染截图会把文本标注一并 OCR 出来，
        │     │           标注内容按行拆开剔除重复行（OCR 差异大时剔不掉，见已知边界）；
        │     │           include_annots=False 时不去重（文本框内容保留在 OCR 正文流）
        │     ├─ collect_pdf_text_annots(page, page_no, comment_context_prefix,
        │     │     doc, text_annot_prefix, include_comments, include_annots)
        │     │     └─ 遍历 page.annots()：/Text 便签 + /FreeText 文本框，两类独立开关
        │     ├─ format_pdf_comment_blocks(comments)  ← PDF 专属格式化（标记词/作者与内容分行）
        │     ├─ 追加到 page_text 末尾（\n\n 分隔）
        │     └─ element_anchors 收集批注锚点
        │
        ├─ full_text = page_text.strip()
        │     └─ 为空 → debug + continue（OCR 无文字的页不产出）  ← 公共流程 §4
        │
        ├─ metadata[ELEMENT_ANCHORS] = element_anchors  ← 仅有批注时写入
        │
        └─ Document(text=full_text, metadata={
               FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,  ← 公共流程 §3
               PAGE:           page_no,
               TOTAL_PAGES:    total_page_count,    ← = doc.page_count
               ELEMENT_ANCHORS: element_anchors,    ← 本页批注锚点（无批注则不写入）
             })
             → 每个 OCR 出文字的页 1 个 Document（截图不落盘，无 IMAGE_PATHS）
```

### 页号一致性保证

两条路径的 `PAGE` 均与物理页对齐，`TOTAL_PAGES` 为物理总页数：

| 路径 | PAGE 来源 | TOTAL_PAGES 来源 | 页号可靠性 |
| --- | --- | --- | --- |
| TextPdfParser | `metadata.page_number`（缺失时按 `prev_page_no + fallback_idx 间隔` 回退） | `len(md_pages)` | 依赖 pymupdf4llm metadata，回退逻辑保证逻辑页=物理页 |
| ScannedPdfParser | `page_idx + 1`（pymupdf 物理页循环） | `doc.page_count` | 100% 可靠，直接物理页序号 |

### 已知边界

- **路由只看前 5 页**：PDF 前部有文字层、后部是扫描图片的混合文档会被整体判为文本 PDF，后部图片页的文字层若存在仍能被 pymupdf4llm 提取；若后部页完全无文字层，该部分内容会丢失（pymupdf4llm 只转文字层）。
- **路由统计不含文本标注**：`_has_selectable_text` 按块几何剔除 FreeText/文字图章内容后统计，扫描件上的长文本框不会把扫描件误判为文本 PDF（详见"路由判定细节"）。剔除按"块中心点落在标注 rect 内"判定，标注与正文文字重叠时（文本框盖在正文上）重叠块可能被一并剔除，导致阈值边缘的文档判定偏保守（倾向判为扫描件，走 OCR 不丢内容）。
- **`include_images` 只影响文本 PDF**：扫描件 PDF 的图片提取/整页渲染是 OCR 的前置步骤，不受该配置控制。
- **扫描件截图不落盘**：整页/图片区域截图仅作为 OCR 输入，写入系统临时目录、OCR 完成即删除（`_write_temp_image` / `_remove_temp_image`），文件名 `scanned_pdf_{时间戳}_{序号}.temp`——统一 `.temp` 后缀便于后台清理进程按扩展名扫描残留（删除失败/进程中断时兜底）；内容是 PNG 字节，PaddleOCR 2.x 按内容解码不依赖扩展名。metadata 不写 `IMAGE_PATHS`——PDF 原件已在磁盘上，重复保存截图只会占用空间。前端若需展示页面图，应基于原件 PDF 渲染，而非依赖解析期截图。
- **扫描件回退路径不去重 xref**：回退到内嵌图片提取时，`page.get_images(full=True)` 返回的 xref 未做去重，同一图片资源在页内多次引用会重复 OCR（截图临时文件，无落盘残留）。
- **页号回退**：`pymupdf4llm` 的 `metadata.page_number` 缺失时按 `prev_page_no + (fallback_idx - prev_fallback_idx)` 回退并记 warning，保证逻辑页号跟物理页同步（详见上方"页号一致性保证"）。
- **空白页不占 Document 但占 TOTAL_PAGES**：`PAGE`/`TOTAL_PAGES` 是物理页坐标，跳过的空白页不产生 Document，下游按 `PAGE` 还原页序。
- **表格/链接等结构化提取**：PDF 的表格、超链接、书签、表单均不单独处理，表格内容随文本流进入 Document。批注提取 `/Text` 便签 + 文本标注（见下方"PDF 批注"节）。
- **文本 PDF 图片是版面渲染截图**：`write_images=True` 时 pymupdf4llm 用 `page.get_pixmap(clip=bbox, dpi=self.dpi)` 渲染图片区域，不是原始内嵌图。对 OCR 更友好（捕捉页面实际显示效果），但分辨率受 `dpi` 限制，且 bbox 可能包含周围内容。图片先保存为 pymupdf4llm 命名（`{pdf_name}-{page:04d}-{box:02d}.png`），OCR 后重命名为 `page{N}_img{M}.png`，最终路径 `images/png/{source-dir}/page{N}_img{M}.png`——与其他格式规范一致。
- **PDF 批注提取 `/Text` 便签 + 文本标注**：提取 `/Text` 便签（黄色便签）、`/FreeText` 可拖拽文本框；不处理 `/Highlight`、`/Ink`、`/Stamp` 图章等其他类型。锚点用坐标点（`CommentAnchorKind.COORD`），label 为 `"({x},{y})"`。批注块追加到页尾，与 DOCX/PPTX 的页尾兜底规则一致。
- **文本标注去重靠内容精确匹配**：pymupdf 的 `page.get_text()` / 整页渲染会把文本标注内容一并输出（标注外观被合并进页面文本/渲染），批注提取会再独立输出一份——`strip_text_annot_lines()` 把标注内容按行拆开，剔除"行 strip 后与标注某一行完全一致"的行（多行文本框在 get_text 里逐行出现，整段匹配会失效，故按行拆）。文本 PDF 路径（pymupdf4llm 文本流）匹配可靠；**扫描件路径 OCR 识别结果与标注原文可能有细微差异（空格/换行/识别误差），差异大时剔不掉，该页文本框内容会重复出现一次**（正文流一次 + 批注块一次），属已知局限。
- **富文本 FreeText 走 `/RC` 降级读取**：加粗/斜体等富文本 FreeText 的 `/Contents` 为空，文字存在 `/RC`（xtml 格式）里，提取时剥掉 xtml 标签；`/RC` 也拿不到时跳过该标注（不渲染 AP 外观流，避免把渲染噪声当正文）。
- **`annot.info` 兼容 dict / 属性两种形态**：pymupdf 1.28.x 的 `Annot.info` 返回 dict（`info["content"]` / `info["title"]`），旧版为属性访问；`_annot_info()` 统一兜底。排序键用 `page.annots()` 遍历序号（`annot.number` 在 1.28 已移除）。

### PDF 批注（/Text 便签 + 文本标注）

复用 `common/comment/anchor.py` 的输出模型（`OfficeComment` / `CommentAnchor` / `format_comment_line`），提取逻辑独立在 `pdf/pdf_comments.py`。提取两类"用户添加的文字"：`/Text` 便签（黄色便签注释）、文本标注（阅读器"添加文本"工具拖出的可拖拽文本框 `/FreeText`）。文本标注视觉上可覆盖正文，但内部是独立标注对象，文字完整存储不受覆盖影响。

**两类内容独立开关 + 标记词分开配置**：便签批注走 `include_comments` + `comment_context_prefix`（如 `"注释"`），文本标注走 `include_annots` + `text_annot_prefix`（如 `"备注"`）——下游可从标记词区分"用户注释"与"用户补充的内容"，两类可分别开关。`include_annots=False` 时不去重：文本框内容随页面文本流保留在正文中（pymupdf4llm/整页渲染本来就会带出来），不再剔除也不单独输出批注块；`text_annot_prefix` 传 None 时退回与便签共用 `comment_context_prefix`（兼容旧行为）。

```
pdf/pdf_comments.py
├── collect_pdf_text_annots(page, page_no, tag, doc, text_annot_tag,
│                           include_comments, include_annots) → list[OfficeComment]
│     ├─ 遍历 page.annots()（序号做稳定排序键，annot.number 已移除）
│     ├─ /Text 便签 → annot.info["content"]，标记词 = tag，
│     │     include_comments=False 时跳过
│     ├─ /FreeText 文本框 → /Contents；为空则 /RC（xtml）剥标签，
│     │     标记词 = text_annot_tag（None → 与便签共用 tag），
│     │     include_annots=False 时跳过
│     ├─ 跳过内容为空的批注
│     ├─ 锚点：CommentAnchor(label="({x},{y})", kind=COORD)
│     ├─ 作者：annot.info["title"]（缺失 → "unknown"）
│     └─ 输出：format_pdf_comment_blocks()（PDF 专属，见下）
│
├── format_pdf_comment_blocks(comments) → list[str]   ← PDF 专属批注块格式化
│     ├─ 标记词 + 作者同一行（[标记词] 作者:），内容从下一行起
│     │     （保留内容自身换行）；标记词不编号
│     └─ 块间由调用方 \n\n 拼接（与 format_comment_lines 约定一致）
│
├── text_annot_contents(page, doc, include_annots) → list[str]  ← 去重内容源
│     └─ 收集页面上全部文本标注的文字（与 collect 同口径）；
│           include_annots=False 时返回空列表（不去重）
│
└── strip_text_annot_lines(page_text, annot_contents) → str
      └─ 标注内容按行拆开，剔除"行 strip 后与标注某一行完全一致"的行
          （多行文本框在 get_text 里逐行出现，整段匹配会失效）
```

**插入位置**：批注块追加到页面文本末尾（`\n\n` 分隔），与 DOCX/PPTX 的页尾兜底规则一致。锚点写入 `metadata[ELEMENT_ANCHORS]`（`type=comment`，`label="({x},{y})"`）。

**格式化与共享模块的差异**：PDF 不用共享 `format_comment_lines` 的单行式（`[备注] 作者: 内容`），改用 PDF 专属 `format_pdf_comment_blocks`——标记词/作者与内容分行。理由：PDF 批注块常带多行内容，分行后每块是"标记词+作者+完整内容"的完整语义单元。其他格式（DOCX/PPTX/XLSX）仍走共享单行式，不受影响。

**去重时机**：两条解析路径都在批注提取前调用 `strip_text_annot_lines()`——文本 PDF 在 pymupdf4llm 页面文本上剔除，扫描件在整页 OCR 文本上剔除，保证文本框内容只出现在批注块一次。

**示例**：一页合同正文 + 用户拖入的两个文本框（盖在正文上）+ 一条便签，`comment_context_prefix="注释"`、`text_annot_prefix="备注"`：

```
PDF 页面
├─ 正文：合同编号：HT-2024-001 / 甲方：某某科技有限公司
├─ 文本框1（FreeText，坐标 (72,100)）：补充：乙方已确认交付时间
├─ 文本框2（FreeText，坐标 (72,180)）：Hello
└─ 便签（/Text，坐标 (450,50)）：这条金额需要复核  作者 Alice

解析后该页 Document（PAGE=1）：
合同编号：HT-2024-001
甲方：某某科技有限公司

[备注] unknown:
补充：乙方已确认交付时间

[备注] unknown:
Hello

[注释] Alice:
这条金额需要复核

metadata[ELEMENT_ANCHORS] = [{type: comment, label: "(72,100)"},
                             {type: comment, label: "(72,180)"},
                             {type: comment, label: "(450,50)"}]
```

两个文本框各自独立成块（标记词不编号，靠 `metadata[ELEMENT_ANCHORS]` 的坐标锚点区分）；便签同理。文本框内容被 pymupdf4llm 合并进页面文本流，`strip_text_annot_lines` 先剔除，批注提取再作为 `[备注]` 块追加到页尾——最终只出现一次。正文两行不受影响。

## comment —— 批注（comments）输出模型与提取实现

共享输出模型在 `common/comment/anchor.py`（`OfficeComment` / `CommentAnchor` / `format_comment_line`），四种格式复用；各格式的批注提取实现各归其位。

```
common/comment/
└── anchor.py            ← CommentAnchor / OfficeComment / format_comment_line
                            + format_comment_lines / comment_anchor_labels / append_comment_blocks

各格式提取实现：
office/pptx/pptx_comments.py   ← load_comment_authors / collect_slide_comments
                                   锚定：p:pos 坐标 → 顶层形状包围盒（近似）
office/xlsx/xlsx_comments.py   ← load_sheet_comments()
                                   锚定：comment@ref / threadedComment@ref 单元格
                                   → 物理行号（精确）；threaded 含 parentId 回复链
office/docx/docx_comments.py   ← build_page_comments()
                                   锚定：commentRangeStart~End 文字区间（最精确）
pdf/pdf_comments.py            ← collect_pdf_text_annots() / text_annot_contents()
                                   / strip_text_annot_lines()
                                   锚定：/Text 便签 + /FreeText 文本框
                                   坐标点（rect.x0, rect.y0）
```

**抽象边界**：提取层不统一（锚定模型完全不同），统一的是输出约定——

- `OfficeComment(author, text, anchor: CommentAnchor|None, sort_key, tag)`：三格式的公共产物；
  `tag` 无内置默认值，必由数据源从配置注入（见下方"标记词来源"）
- `CommentAnchor.label`：面向阅读的完整锚点描述，格式细节由产出方决定；
  **不进索引文本**，由各数据源收集到 `metadata[ELEMENT_ANCHORS]`（type=comment，
  列表顺序 = 元素在页文本中的出现顺序）
  - pptx → 形状名（`kind="shape"`）
  - xlsx → `"{sheet}!{cell_ref}"`（`kind="cell"`）
  - docx → `"“被批注原文…”`（`kind="text"`，≤50 字加引号；注：docx 数据源
    输出时批注锚点统一用宿主段落前 20 字符摘要，此 label 当前无消费方）
  - pdf → `"({x},{y})"`（`kind="coord"`，/Text 便签坐标锚点）
- `format_comment_line()`：统一输出 `[{tag}] 作者: 内容`；`tag` 为空串时输出 `[] 作者: 内容`。
  **锚点不拼进行内**——由数据源写入 `metadata[ELEMENT_ANCHORS]`，与本页/本批的元素顺序一致


### 三格式批注模型对比

| 维度 | PPTX | XLSX | DOCX |
| --- | --- | --- | --- |
| **锚定模型** | `p:pos` 坐标点 → 顶层形状包围盒命中 | `comment@ref` / `threadedComment@ref` 单元格引用（`B2`） | `w:commentRangeStart~End` 标记的文字区间 |
| **锚定精度** | 近似（点落在哪个形状算谁的，边缘/空白处落兜底） | 精确（天然绑单元格） | 最精确（直接圈定被批注的原文） |
| **解析路径** | slide rels 分两路：`/comments` → `commentN.xml` 的 `cmLst/cm`（legacy，作者走 `commentAuthors.xml`）；`/threadedComment` → `threadedComments/*.xml` + `persons/person.xml`（现代线程评论） | zipfile 直读：`workbook.xml` → sheet rId → `worksheets/_rels` → `comments*.xml`（legacy）或 `threadedComments/*.xml` + `persons/person.xml`（threaded） | `doc.part.rels`/`iter_parts` 取 `word/comments.xml` blob → lxml；锚点在 `body.iter()` 里配对 `commentRangeStart/End`；线程关系在 `commentsExtended*.xml` 的 `paraIdParent` 链 |
| **作者模型** | legacy：`commentAuthors.xml` 独立表，`@authorId` 按 id 查（缺失 → `#id`）；threaded：`personId` 查 `persons/person.xml` 的 `displayName` | legacy：内联 `<authors>` 列表按 0 基索引；threaded：`personId` 查 `persons/person.xml` 的 `displayName` | `w:comment@w:author` 属性直接带名字（无独立作者表，回复同此） |
| **归属粒度** | 形状（GROUP 只取整体 bounds，不递归子形状）；threadedComment 无 pos 坐标 → 无锚点 | 单元格 → 物理行号 → 所属 batch（区间外批注兜底到首批/末批） | 文字区间 → 顶层段落索引 → 物理页（表格内锚点按最近顶层段落近似）；回复无 commentRange → 锚点/页码继承根评论 |
| **回复/线程** | slide rels 有 `/threadedComment` → 取 threadedComments（`parentId` 链合并为 `replies`，threaded 无坐标故无锚点）；否则取 legacy `cm`（老版本唯一形式） | threaded `parentId` 链合并为 `replies`；有 threaded part 时跳过 comments.xml 镜像，否则读 legacy Note | `commentsExtended*.xml` 存在时按 `paraId→paraIdParent` 归并回复进根评论 `replies`（锚点继承根）；无该 part 全部按扁平 Note |
| **标记词 tag** | `office.comment_context_prefix` | `office.comment_context_prefix`（threaded 与 legacy 同一个词） | `office.comment_context_prefix` |
| **回复标记词** | `office.comment_reply_prefix`（必填） | 同左 | 同左 |
| **锚点 label** | 形状名（`kind="shape"`） | `"{sheet}!{cell_ref}"`（`kind="cell"`） | `"“被批注原文…”`（`kind="text"`，≤50 字加引号；数据源输出时统一为宿主段落前 20 字符摘要） |

### 锚点兜底汇总（文本框 / 图片 / 表格 / 批注）

各格式的锚点模型不同，但"锚点定位失败时的兜底处理"遵循同一原则：**锚点未知的内容不丢弃，落到最近的可用位置**，且每次兜底都打印 debug 日志，便于排查定位问题。

| 兜底场景 | PPTX | XLSX | DOCX |
| --- | --- | --- | --- |
| 批注锚点定位失败 | pos 坐标缺失/未命中形状包围盒 → `anchor=None`，批注块追加**页尾**（整页最末尾，与正文不冲突） | 批注行号在批次区间外（表头行/末尾行之后）→ 行号 < 首批起始行归**首批**；行号 > 末批末行归**末批**（锚点 label 照常进 `ELEMENT_ANCHORS`，定位时仍可见其原指向） | 锚点段落未知（键 `-1`）→ 批注块回退**第 1 页末尾** |
| 图片锚点定位失败 | 无概念——图片按幻灯片页归属，全部 OCR 文本追加当页 | `anchor_row=None`（absoluteAnchor）→ 归**首批**；锚点行在数据区间外 → 归**离锚点行最近的批次** | 图片递归索引映射失败（`top_index` 不在页码表）→ 记 warning 日志，回退**第 1 页末尾** |
| 表格锚点定位失败 | 无独立表格锚点（表格按形状归页） | 无独立表格锚点（表格即数据批次本身） | 锚点 `-1`（文档以表格开头）→ 插到**第 1 页段落之前**（正文前） |
| 文本框锚点定位失败 | PPTX 无文本框独立结构（文本框是带文本的形状，随幻灯片归页） | 不适用（XLSX 无文本框） | 表格单元格内文本框 → 锚定**表格前最近段落**；文档以表格开头 → 锚点 `-1` → 回退**第 1 页末尾** |
| 无数据批次的整块兜底 | 空幻灯片（正文+备注+表格+图片 OCR 合并后为空）→ 不产出 Document | sheet 无任何数据行（纯图表页/扫描件/只有说明批注的表/表头全空）→ `_emit_orphan_content_document` 合并表头（若有）+ 全部图片 OCR + 全部批注 为**一条聚合 Document** | 文档只有文本框/图片/表格但无正文段落 → 仍产出对应页，不判空 |

**日志**：所有兜底路径在触发时打印 `debug` 级别日志（`[DataSource] xxx 锚点...兜底...`），记录触发场景、文件名、格式计数等；docx 图片映射失败额外记 `warning`。兜底触发是低频路径，debug 级别不会刷屏，排查定位问题时可按需开 debug。

### 挂点定位与兜底通用原则

三种格式的挂点定位都是**锚点近似**而非绝对位置——锚点精确到内容单元（docx 段落 / xlsx 行 / pptx 形状），兜底规则保证锚点定位失败时内容不丢失，只是落到最邻近的可用位置。锚点本身的描述（`CommentAnchor.label`）始终如实记录原指向，不因兜底而修改，检索侧（metadata / 前端定位）可以据此看到内容原本挂在哪里。
