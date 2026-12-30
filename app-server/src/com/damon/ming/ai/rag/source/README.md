# markdown_table.py —— Markdown 表格归一化工具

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


# Source 数据源模块

## CSV 数据源完整流程

文件：`csv/csv_data_source.py`，引擎名 `"csv"`，扩展名 `.csv`

```
CSV 文件
  │
  ▼
DataSourceManager.load_files(file_paths)
  │  按扩展名分组：.csv → csv 引擎（无旧版格式，无需转换）
  ▼
LocalCsvDataSource.load_files(file_paths)         
  │  
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 
  │     └─ file_sha256：内容指纹 → SOURCE_REF_ID / chunk_id 基底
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
  │            FILE_NAME:      文件名,
  │            FILE_PATH:      完整路径,
  │            FILE_SHA256:    内容指纹,
  │            SOURCE_REF_ID:  = file_sha256,
  │            PAGE:           page_index + 1,   ← CSV"批"对齐 PDF/MD"页"
  │            ROW_START:      total_rows + 1,   ← 原始行号回溯
  │            ROW_END:        total_rows + len(batch_df),
  │            SECTION_GROUP:  "batch:{page_index}",
  │          })
  │          → 每批一个 Document，共 K 个
  │
  ├─ 空保护：docs 为空 → warning "空文件"，return []
  └─ 回填 TOTAL_PAGES = len(docs)
  │
  ▼
SourceLoadResult { documents: K 个 Document, errors: [...] }
```

## XLSX 数据源完整流程

文件：`office/xlsx/xlsx_data_source.py`，引擎名 `"xlsx"`，扩展名 `.xlsx`

```
XLSX 文件
  │
  ▼
DataSourceManager.load_files(file_paths)
  │  按扩展名分组：.xlsx 直接进入 xlsx 引擎；.xls 先 convert_legacy_office() 转 .xlsx
  ▼
LocalXlsxDataSource.load_files(file_paths)        
  │  
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256                ← 内容指纹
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
  │     │     │     图片/批注走 _emit_orphan_content_document 聚合 Document（无表头段）
  │     │     ├─ headers = _trim_trailing_empty()
  │     │     │     └─ _trim_trailing_empty：去尾部空单元格
  │     │     └─ headers 空 → 无数据 sheet：表头全空，没有表格数据；
  │     │           图片/批注同走聚合 Document（headers 为空不渲染表格段）
  │     │
  │     ├─ 初始化：batch_rows=[]
  │     │
  │     ├─ for physical_row_num, row_values in enumerate(rows_iter, start=2)
  │     │     │                        ← 第二层循环：逐数据行（start=2 因为表头占第1行）
  │     │     │
  │     │     ├─ row_cells = _trim_trailing_empty()
  │     │     ├─ if not row_cells: continue       ← 空行跳过，physical_row_num 继续递增
  │     │     │
  │     │     ├─ batch_rows.append(row_cells)
  │     │     │
  │     │     └─ if len(batch_rows) >= batch_rows: ← 攒够一批
  │     │           flush_batch(row_start, row_end) ← 每攒够一批行，就把“锚点行落在本批区间内”的图片挑走
  │     │
  │     ├─ flush_batch(余量)                        ← sheet 结束，处理最后一批
  │     │
  │     ├─ 剩余批注兜底（未被任何批次认领的批注行：表头行 / 末尾数据行之后）
  │     │     └─ sheet_batches 非空 → 行号 < 首批起始行（含表头）归首批；行号 > 末批末行归末批
  │     │        （批注内容本身有价值，不因位置错而丢弃；锚点原样进 comment_anchors）
  │     │
  │     ├─ 剩余图片兜底（pending_images 中锚点落在表头/数据区间外的项）
  │     │     ├─ sheet_batches 非空 → 找一个批次挂上去：有锚点的挂到离锚点行最近的批次；无锚点的挂到第 1 个批次
  │     │     └─ sheet_batches 为空（有表头但无数据行）→ 表头 + 批注 + 图片 OCR 合并为一条聚合 Document，占一个 PAGE 号
  │     │
  │     ├─ if has_data: total_sheets += 1
  │     └─ total_rows_all += data_row_count
  │
  ├─ workbook.close()（finally 保证）
  ├─ docs 为空 → warning "空文件/无有效 sheet" → return []
  ├─ total_pages = global_page_index → 回填 TOTAL_PAGES
  │
  ▼
SourceLoadResult { documents: sheet × batch 个 Document, errors: [...] }
```

### flush_batch（闭包，每批触发一次）

```
flush_batch(row_start, row_end)
  │
  ├─ if not batch_rows: return
  ├─ table_text = format_markdown_table(headers, batch_rows)  
  ├─ 批注行（按物理行号归入本批次）
  │
  ├─ 图片行（按锚定行归入本批次）
  │     ├─ matched   = anchor_row 在 row_start..row_end 内的项 → 从 pending_images 移除
  │     ├─ remaining = 其余项（含 anchor_row=None）→ 留给后续批次 / 末尾兜底
  │     └─ 每条有 OCR 文本的 matched 追加 "\n\n{image_text}"
  │
  ├─ text = table_text + 批注行 + 图片行      ← 顺序固定：表格 → 批注 → 图片
  ├─ Document(text=text, metadata={
  │     FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,
  │     PAGE:           global_page_index + 1,   ← 跨 sheet 连续递增
  │     ROW_START:      row_start,               ← 物理行号（含空行间隔）
  │     ROW_END:        row_end,
  │     SHEET_NAME:     sheet_name,              ← XLSX 特有：来源 sheet
  │     SOURCE_CONTEXT: "工作表 {sheet_name}",    ← 给前端/LLM 的上下文提示
  │     SECTION_GROUP:  "batch:{global_page_index}",
  │     COMMENT_ANCHORS: comment_anchors,        ← 本批次各批注的锚点，与批注行顺序一致
  │     "images":       image_paths,             ← 本批次匹配到的图片落盘路径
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

```
load_sheet_comments()
  ← 每文件一次，返回 {sheet_name: {row_num: [OfficeComment]}}
  │
  ├─ include_comments=False → return {}                ← 不解 zip，不读任何 part
  │
  ├─ xl/workbook.xml → sheet name → rId（{rels}id 属性）
  ├─ xl/_rels/workbook.xml.rels → rId → worksheets/sheetN.xml
  │     （Target 兼容绝对 "/xl/.." 和相对 "../.." 两种写法）
  ├─ xl/worksheets/_rels/sheetN.xml.rels
  │     ├─ Type 以 "/threadedComments" 结尾 → xl/threadedComments/*.xml
  │     └─ Type 以 "/comments" 结尾 → xl/comments*.xml
  │
  ├─ 分支规则（每 sheet 独立判定）：
  │     ├─ 有 threaded part → 只取 threaded
  │     │     （comments.xml 此时必然只是兼容镜像：Excel UI 层两种批注互斥，
  │     │       一个工作簿只会用其中一种；但保存线程评论时会额外写一份扁平副本
  │     │       到 comments.xml 供旧版读取，两份都取会重复）
  │     ├─ 否则有 comments part → 取 legacy
  │     │     （老文件只有 Note，这是它唯一的批注形式）
  │     └─ 否则该 sheet 无输出
  │
  ├─ threaded 路径（Excel 365 线程评论）：
  │     ├─ xl/persons/person.xml → {personId: displayName}
  │     ├─ 全包扫描 xl/threadedComments/*.xml →
  │     │     threadedComment 元素 {id, parentId, ref, personId, dT, text}
  │     ├─ sheet rels 指向的 part 中无 parentId 的元素 = 根评论
  │     ├─ 回复经 parentId 全局索引挂到根下，锚点继承根的 ref；
  │     │     reply_to 取直接父级作者名（嵌套回复时是上一层回复者），
  │     │     BFS 按 dT/id 排序后作为 CommentReply 元组挂在根评论的
  │     │     replies 字段——同一线程合并为一条 OfficeComment，
  │     │     format_comment_line 渲染为多行缩进块
  │     └─ OfficeComment.tag = comment_context_prefix
  │
  └─ legacy 路径（传统批注/Note）：
        ├─ comments part（xl/comments/commentN.xml 或 xl/commentsN.xml）
        │     ├─ <authors>/<author> 内联作者列表（authorId 为 0 基索引）
        │     └─ <comment ref="B2" authorId="0"><text>…</text></comment>
        │           ├─ ref 尾部数字 → 物理行号（与 iter_rows 的 physical_row_num 对齐）
        │           └─ <text> 下 <t> 拼接，排除 rPh 音标子树
        ├─ 产出 OfficeComment(anchor=CommentAnchor("{sheet}!{ref}", kind="cell"),
        │                     tag=comment_context_prefix)
        └─ flush_batch：format_comment_line() 出正文行；anchor.label 进 metadata["comment_anchors"]
```

**示例**：Sheet `S` 有 3 行数据，A3 / B4 各有一条批注，C3 嵌一张图，`batch_rows=50`（全部进一批）：

```
源文件 Sheet S（图片锚在第 3 行）              → Document.text
┌─────┬─────┬──────┐
│ name│ age │      │  第1行（表头）             | name | age |
├─────┼─────┼──────┤                          | --- | --- |
│ n0  │ 0   │      │  第2行                    | n0  | 0   |
│ n1  │ 1   │ [图] │  第3行 ← A3 线程评论+2回复  | n1  | 1   |
│ n2  │ 2   │      │  第4行 ← B4 单条批注        | n2  | 2   |
└─────┴─────┴──────┘
                                               [评论] Alice: 这个数字对吗？
                                                 ↳ Bob（回复Alice）: 对，已核对 Q3 报表
                                                 ↳ Carol（回复Alice）: 补充：口径是含税

                                               [评论] Dave: 年龄核对过了

                                               华东区
                                               12%
                                               2024 Q1

metadata["comment_anchors"] = ["S!A3", "S!B4"]   ← 与批注块顺序一致；整条线程只占一个锚点
metadata["images"]         = ["images/png/…/sheet1_img1.png"]
```

**线程回复的形态**：A3 上 Alice 发起、Bob 和 Carol 回复，产出 **1 条合并记录**而非多条独立行——回复挂在根评论的 `replies` 字段，渲染为 `  ↳ 作者（回复父级）: 内容` 缩进块，`reply_to` 取直接父级作者名（嵌套回复时是上一层回复者，父级缺失时退化为 `（回复）`）。"回复"这个标记词来自 `office.comment_reply_prefix` 配置（必填，英文模型可改 `"reply to "`；null 或空串则输出 `作者（被回复者）`），与 `office.comment_context_prefix` 一样随模型语言调整，改后需重建索引。整条线程共享根的单元格锚点（`comment_anchors` 里 `S!A3` 只出现一次）。这样同一单元格的多轮讨论在 embedding 时保持问题—答复的上下文，不会被拆成语义残缺的独立行。B4 是单条批注，1 条记录。Note（老文件）没有回复链，每条 Note 恒为 1 条记录。根评论无文本的罕见情况下降级为每条回复一条独立记录（作者带 `（回复父级）` 后缀）。

**图片 OCR 为什么是分行碎片**：PaddleOCR 按图上的文本块逐行识别（`"
".join(lines)`），"华东区"、"12%"、"2024 Q1" 在图上是三个独立文本块，所以是三行而不是一句话。gpu 模式下 VLM 描述是一段话，但后面拼接的未覆盖 OCR 行仍按行分隔。

拼接顺序固定：**表格 → 批注（每条一段，`[tag] 作者: 内容`；线程评论为多行缩进块）→ 图片 OCR（每张一段，裸文本无标记）**。

**锚点不进 text，只进 metadata**：`S!A3` 这类字符串对向量语义是噪声，还会占 chunk 预算；放 `metadata["comment_anchors"]` 既保持索引文本干净，又比解析字符串更便于前端定位。无锚点的批注不占位，列表只含有锚点的项。图片路径同理不进 text，在 `metadata["images"]`；OCR 文本就是图里识别出的字（cpu）或 VLM 描述 + 未覆盖的 OCR 行（gpu）。

批注和图片都**追加在末尾**，不插入表格中间：Markdown 表格中间插一行会让列数错位，下游按行解析会把它当成数据行。

**区间外批注的兜底**：表头行（第 1 行）和最后一个数据行之后的批注不属于任何批次区间，但**不丢弃**——内容本身有价值，用户手误放错位置也不该丢信息。规则：

| 批注行号 | 去向 | 理由 |
| --- | --- | --- |
| 在某批次 `row_start..row_end` 内 | 该批次 | 正常归属 |
| < 首批起始行（含表头第 1 行） | **首批** | 表头批注往往针对整列/整表（如"此列口径为含税"），挂在开头最合理 |
| > 末批末行 | **末批** | 就近归尾 |

兜底批注追加在宿主批次的正常批注之后、图片之前，`comment_anchors` 里保留原始锚点（如 `S!A1`），检索侧可据此看出它原本指向表头。sheet 没有任何数据批次时，批注随"表头外内容"聚合 Document 输出（见下）。

与图片的差异：图片区间外按"离锚点行最近的批次"挂，批注则只分首批/末批两端——因为批注要么在表头说整表，要么在末尾补充说明，中间不存在"区间外"的行。

**无数据批次的聚合 Document**：sheet 没有任何数据行时（纯图表页、扫描件贴图、只有说明性批注的表，或表头为空），不存在可挂靠的批次。`_emit_orphan_content_document` 把 **表头（若有，渲染为只有表头的 Markdown 表格）→ 批注 → 图片 OCR 文本** 合并为一条 Document，占一个 PAGE 号——图片 OCR 碎片需要表头/表名提供上下文，拆成独立 doc 反而语义残缺；同时让无处可去的批注也有了宿主（此前此类批注是直接丢弃的）。无任何可输出内容时不产出 Document；`metadata["images"]` 记录全部图片路径（含无 OCR 文本的），不再设置 `CONTENT_TYPE=image_text`（内容已混合）。

XLSX 批注/图片的完整去向表（PPTX/DOCX 无此问题：页 Document 恒存在，批注/图片永远有宿主）：

| 情况 | 去向 |
| --- | --- |
| 批注行号在某批次 `row_start..row_end` 内 | 该批次 |
| 批注行号 < 首批起始行（含表头行） | 首批 |
| 批注行号 > 末批末行 | 末批 |
| 图片锚点行在批次区间内 | 该批次 |
| 图片锚点行在区间外 / 无锚点 | 离锚点行最近的批次；无锚点归首批 |
| sheet 无任何数据批次（含无表头/表头全空） | 聚合 Document：表头（若有）+ 全部批注 + 全部图片 OCR，1 个 PAGE |

### 图片提取（include_images）

开关来自 office 公共节点（`office.include_images`）。实现抽到 `office/xlsx/xlsx_images.py::extract_sheet_images`；与批注同理，openpyxl `read_only` 模式不加载图片，直接读 zip 内 drawing part：

```
_extract_sheet_images(file_path, file_sha256)            ← 数据源侧入口
  │
  ├─ include_images=False → return {}                     ← 短路：不解 drawing part、不跑 OCR
  │
  ├─ extract_sheet_images()
  │     ← 每文件一次，返回 {sheet_name: [(anchor_row, image_path)]}
  │     │
  │     ├─ sheet rels 中 Type 以 "/drawing" 结尾 → xl/drawings/drawingN.xml
  │     ├─ drawing 锚点元素：twoCellAnchor / oneCellAnchor / absoluteAnchor
  │     │     ├─ <xdr:from><xdr:row> 为 0 基行号，+1 对齐 physical_row_num
  │     │     └─ absoluteAnchor 无 from 标记 → anchor_row=None
  │     ├─ <a:blip r:embed> → drawing rels → xl/media/*
  │     │     ├─ 扩展名白名单（bmp/gif/jpeg/jpg/png/tif/tiff/webp），EMF/WMF/SVG 跳过
  │     │     └─ 同一 media part 多锚点引用只保留首个（去重防重复 OCR）
  │     └─ 图片落盘：images/{ext}/{name}_{sha8}/sheet{N}_img{M}.{ext}
  │           （复用 get_embedded_image_path，position_name="sheet"）
  │
  ├─ all_paths 为空 → return {}                       ← 文件无内嵌图片，不跑 OCR
  │
  └─ extract_image_texts()                   ← 全文件图片一次性 OCR
        → {sheet_name: [(anchor_row, image_path, image_text)]}
```

### 与 CSV 的核心差异

| 维度 | CSV | XLSX |
| --- | --- | --- |
| 读取方式 | `pd.read_csv(chunksize=N)` 生成器 | `openpyxl read_only` + `iter_rows` 手动循环 |
| 分页单位 | 每 `batch_rows` 行 = 1 Document | **sheet × batch** = 1 Document |
| PAGE 语义 | `page_index` 按文件内递增 | `global_page_index` **跨 sheet 连续递增** |
| 行号 | `total_rows` 逻辑行号 | `physical_row_num` **物理行号**（空行也占号） |
| 表头 | pandas 第一行自动识别 | 手动 `next(rows_iter)` 取第 1 行 |
| 空值处理 | `keep_default_na=False` 保留原始字符串 | `_cell_to_text(None)=""` + `_trim_trailing_empty` 去尾部空 |
| 特有 metadata | 无 | `SHEET_NAME` + `SOURCE_CONTEXT="工作表 xxx"` + `images`（本批图片路径） |
| 批注 / 图片 | 不支持 | 批注按物理行号归批（区间外兜底到首批/末批）；图片按锚定行归批（区间外兜底到最近批次；无数据批次的 sheet 聚合为一条表头+批注+图片 Document） |
| 统计 | `total_rows` | `total_rows` + `total_sheets` + `total_comments` + `total_images` |


# TXT 数据源完整流程

文件：`text/text_data_source.py`，引擎名 `"text"`，扩展名由 `text.extensions` 配置（Markdown 走独立的 `text/markdown_data_source.py`）。纯同步实现，线程编排由上层 `RagChoreographer` 负责。

```
TXT 文件
  │
  ▼
DataSourceManager.load_files(file_paths)
  │  按扩展名分组：扩展名命中 text.extensions → text 引擎
  ▼
LocalTextDataSource.load_files(file_paths)         
  │  
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256(file_path)
  │     └─ file_sha256：内容指纹 → SOURCE_REF_ID / chunk_id 基底
  │
  ├─ _read_text(file_path)
  │     └─ open(file_path, "rb").read()
  │           → decode_text(data)                  
  │                UTF-8 → GB18030 顺序尝试
  │                全部失败 → ValueError（冒泡到 load_files → parse_failed）
  │
  ├─ text_stripped = text.strip()
  │     └─ 为空 → warning "空文件"，return []      ← base 记 reason="empty"
  │
  ├─ line_start 计算
  │     └─ text[: len(text) - len(text.lstrip())].count("\n") + 1
  │           即：文件开头空白（含空行）占的行数 + 1
  │           用途：Document.text 是 strip 后的，LINE_START 仍指向原文件行号
  │
  └─ Document(text=text_stripped, metadata={
         FILE_NAME:      file_name,
         FILE_PATH:      file_path,
         FILE_SHA256:    file_sha256,
         SOURCE_REF_ID:  = file_sha256,
         PAGE:           1,        ← 固定：TXT 不分页
         TOTAL_PAGES:    1,        ← 固定，无需像 CSV/XLSX 那样回填
         LINE_START:     line_start,
       })
  │
  └─ return [Document]   ← 每个文件恒为 1 个 Document）
  │
  ▼
SourceLoadResult { documents: N 个 Document, errors: [...] }
```


# Markdown 数据源完整流程

文件：`text/markdown_data_source.py`，引擎名 `"md"`，扩展名固定 `.md`（`_extensions` 类属性）。纯同步实现，标题层级切章节、`header_path` 生成和 token 切分统一由下游 splitter 负责。

```
Markdown 文件（.md）
  │
  ▼
DataSourceManager.load_files(file_paths)
  │  按扩展名分组：.md → md 引擎（无旧版格式，无需转换）
  ▼
LocalMarkdownDataSource.load_files(file_paths)     
  │  
  ▼
_process_single_file(file_path)
  │
  ├─ file_name = os.path.basename(file_path)
  │
  ├─ _get_file_sha256(file_path)
  │     └─ file_sha256：内容指纹 → SOURCE_REF_ID / chunk_id 基底
  │
  ├─ _read_text(file_path)
  │     └─ open(file_path, "rb").read()
  │           → decode_text(data)                  
  │                UTF-8 → GB18030 顺序尝试
  │                全部失败 → ValueError（冒泡到 load_files → parse_failed）
  │
  ├─ text_stripped = text.strip()
  │     └─ 为空 → warning "空文件"，return []      ← base 记 reason="empty"
  │
  └─ Document(text=text_stripped, metadata={
         FILE_NAME:      file_name,
         FILE_PATH:      file_path,
         FILE_SHA256:    file_sha256,
         SOURCE_REF_ID:  = file_sha256,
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
SourceLoadResult { documents: N 个 Document, errors: [...] }
```

### 与 TXT 的核心差异

| 维度 | MD | TXT |
| --- | --- | --- |
| 引擎 / 扩展名 | `"md"`，固定 `.md`（`_extensions` 类属性） | `"text"`，扩展名由 `text.extensions` 配置注入构造函数 |
| 行号定位 | 无 `LINE_START`——章节定位靠 splitter 的 `header_path` | 有 `LINE_START`（前导空行换算），定位原文件行号 |
| 其余流程 | 完全一致（解码、strip、空文件、单 Document、metadata） | 同左 |


# DOCX 数据源完整流程

文件：`office/docx/doc_data_source.py`，引擎名 `"doc"`，扩展名 `.docx`；旧版 `.doc` 由 `DataSourceManager` 先通过 LibreOffice 转成临时 `.docx`，再复用本流程。纯同步实现，线程编排由上层 `RagChoreographer` 负责。

```
DOCX 文件（.docx）
  │
  ▼
DataSourceManager.load_files(file_paths)
  │  按扩展名分组：.docx 直接进入 docx 引擎；.doc 先 convert_legacy_office() 转 .docx
  ▼
LocalDocDataSource.load_files(file_paths)         
  │  
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256(file_path)
  │     └─ file_sha256：内容指纹 → SOURCE_REF_ID / chunk_id 基底
  │
  ├─ suffix == ".doc" → warning + return []       ← 直接调用时不解析旧版 .doc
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
  ├─ _extract_paragraphs(doc)
  │     └─ [(text.strip(), heading_level)]
  │           style.name 匹配 Heading 1~9 → 1~9；普通段落 → None
  │
  ├─ 空文档判断
  │     ├─ body 没有任何 w:p → warning + return []
  │     └─ 无非空段落 + 未启用表格/图片 → warning + return []
  │
  ├─ 按 page_break_indices 分组 paragraphs
  │     └─ 遇到分页符段落 → 当前页结束；无分页符 → 整篇作为 1 页
  │
  ├─ _extract_tables(doc)                          ← include_tables=True
  │     ├─ 遍历 body 顶层元素，识别 w:tbl
  │     ├─ 按 doc.tables 顺序取表格
  │     ├─ 第一行为表头，format_markdown_table(header_row, data_rows)
  │     └─ 返回 (table_text, paragraph_index)，用于页码映射
  │
  ├─ extract_images_from_docx(...)                 ← include_images=True
  │     ├─ 遍历段落 a:blip，通过 relationship 找 image_part
  │     └─ 图片写入 images/<ext>/<source-dir>/
  │
  ├─ extract_image_texts(...)
  │     ├─ PaddleOCR 串行提取图片文字
  │     ├─ vision_service.describe_image() 生成 VLM 描述（可选并发）
  │     └─ VLM 失败 → 回退 OCR；OCR 失败 → 返回 ""
  │
  ├─ 批注（include_comments）                        ← page_comment_lines: page_no → [line]
  │     └─ office/common/office_comment/docx_comments.py::build_page_comments(doc, body, page_by_paragraph, comment_context_prefix, reply_prefix)
  │           ├─ collect_comment_anchors：w:commentRangeStart/End 配对，
  │           │     区间内 w:t/w:tab/w:br 累积 → {cid: 锚点文字} + {cid: 顶层段落索引}
  │           ├─ load_comments_part + parse_comments_xml(blob, tag=comment_context_prefix)：
  │           │     word/comments.xml（python-docx 未建模，走 rels/partname 取 blob）
  │           │     → ({cid: OfficeComment(author, text, tag=...)}, {cid: paraId})，content 按 w:p 分段
  │           ├─ load_threading_parents(doc)：commentsExtended*.xml → {paraId: paraIdParent}
  │           │     有父链的 w:comment 归并为根评论的 replies（回复无 commentRange，
  │           │     锚点/页码继承根）；父链断裂降级为独立批注行；无该 part 全扁平
  │           └─ 锚点 label=format_anchor_label（≤50字+引号）经 page_by_paragraph
  │                 映射到页 → 正文行 format_comment_line，锚点进 metadata["comment_anchors"]
  │
  ├─ 每个物理页生成正文 Document（含空白页）
  │     ├─ 标题转 Markdown：# 到 ######（Heading 7~9 截断为 6）
  │     ├─ 页尾追加本页批注行（每条一个 \n\n 块）
  │     ├─ 仅含批注的页面不算空白（is_empty_page 需同时无段落文本无批注）
  │     ├─ PAGE = 物理页号，TOTAL_PAGES = len(pages)
  │     └─ 空白页 text=""（is_empty_page 仅用于本地统计，不写入 metadata）
  │
  ├─ 每个表格生成独立 Document
  │     ├─ PAGE = 表格前最近段落映射页（近似定位）
  │     └─ CONTENT_TYPE = "table"
  │
  └─ 每张有 OCR/VLM 文本的图片生成独立 Document
        ├─ SECTION_GROUP = "docx_image:{page}:{index}"
        ├─ CONTENT_TYPE = "image_text"
        └─ images = [图片路径]
  │
  ▼
SourceLoadResult { documents: 正文页 + 表格 + 图片文档, errors: [...] }
```

### 正文页 Document metadata

| metadata key | 说明 |
| --- | --- |
| `FILE_NAME` / `FILE_PATH` / `FILE_SHA256` / `SOURCE_REF_ID` | 文件身份与内容指纹 |
| `PAGE` | 物理页号，从 1 开始 |
| `TOTAL_PAGES` | 物理页总数（含空白页） |

### 输出 Document 总览

```
docs
├─ 正文页 Document × N
│    CONTENT_TYPE: 无，普通正文
│
├─ 表格 Document × M
│    CONTENT_TYPE: "table"
│
└─ 图片 OCR/VLM Document × K
     CONTENT_TYPE: "image_text"
```

输出顺序固定：先所有物理页，再所有表格，最后所有图片 Document——不保持原文档中的混合顺序。

### 整体调用链

```
DataSourceManager.load_files
  ├─ .docx → LocalDocDataSource.load_files
  └─ .doc  → LibreOffice 转 .docx → LocalDocDataSource.load_files

LocalDocDataSource._process_single_file
  ├─ SHA256
  ├─ python-docx 打开文档
  ├─ 提取段落 + Heading 1~9
  ├─ 按 w:type="page" 分页
  ├─ 建立页码映射（page_by_paragraph / body_index_to_top / page_break_indices）
  ├─ 可选提取表格 → Markdown
  ├─ 可选提取图片 → OCR/VLM
  ├─ 可选提取批注 → 锚点文字区间 + comments.xml → 页尾追加
  ├─ 每个物理页生成正文 Document
  ├─ 每个表格生成独立 Document
  └─ 每张图片生成独立 Document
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

两套索引必须分开：`doc.paragraphs` / `_extract_paragraphs` 只含顶层段落，而图片提取返回的是 body 递归顺序索引（含表格内段落），混用会导致页码错位。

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
- 表格页码是“表格前最近顶层段落”的页码，复杂嵌套结构下可能不精确。
- `.doc` 不由本类直接解析，必须经 `DataSourceManager` 的 LibreOffice 转换链路。
- 只识别 `Heading N` 样式名，不识别手动加粗/放大字号的"伪标题"段落（`Normal` 样式 + 视觉格式）。
- `is_empty_page` 仅用于本地统计空白页，不写入 Document metadata；`heading_level` 已移除（下游 splitter 通过文本 `#` 前缀判断层级）。
- 批注锚点是 `commentRangeStart~End` 间的文字区间，跨表格/文本框内的锚点按"最近顶层段落"近似定位页码；锚点文本截断到 50 字。
- 批注正文按 `w:p` 分段拼接，修订标记（w:ins/w:del）内的文字按 XML 实际内容收集，不做修订状态过滤。


# PPTX 数据源完整流程

文件：`office/pptx/pptx_data_source.py`，引擎名 `"pptx"`，扩展名 `.pptx`；旧版 `.ppt` 由 `DataSourceManager` 先通过 LibreOffice 转成临时 `.pptx`，再复用本流程。纯同步实现，线程编排由上层 `RagChoreographer` 负责。

```
PPTX 文件（.pptx）
  │
  ▼
DataSourceManager.load_files(file_paths)
  │  按扩展名分组：.pptx 直接进入 pptx 引擎；.ppt 先 convert_legacy_office() 转 .pptx
  ▼
LocalPptxDataSource.load_files(file_paths)       
  │  
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256(file_path)
  │     └─ file_sha256：内容指纹 → SOURCE_REF_ID / chunk_id 基底 / 图片路径基底
  │
  ├─ suffix == ".ppt" → warning + return []       ← 直接调用时不解析旧版 .ppt
  │
  ├─ Presentation(file_path)                      ← python-pptx 打开演示文稿
  │     └─ not prs.slides → warning "空演示文稿" + return []
  │
  │
  ├─ for slide_idx, slide in enumerate(prs.slides)  ← 唯一一层循环：逐幻灯片
  │     │
  │     ├─ _extract_text_from_shapes(slide.shapes)
  │     │     ├─ shape.has_text_frame → para.text.strip() 非空才收
  │     │     └─ shape_type == GROUP → 递归 shape.shapes（组合形状）
  │     │     → slide_text = "\n".join(texts)
  │     │
  │     ├─ 备注（include_notes 且 slide.has_notes_slide）
  │     │     └─ _extract_text_from_shapes(notes_slide.shapes)
  │     │           → notes_text 非空 → total_notes_count += 1
  │     │
  │     ├─ 表格（include_tables）
  │     │     └─ _extract_tables_from_shapes(slide.shapes)
  │     │           ├─ shape.has_table → table.rows
  │     │           │     └─ format_markdown_table(rows[0], rows[1:])  ← 复用 markdown_table
  │     │           └─ GROUP → 递归
  │     │           → total_tables_count += len(table_texts)
  │     │
  │     ├─ 图片 + OCR（include_images）
  │     │     └─ _extract_images_from_slide(...)   ← 见下方子流程
  │     │           → (image_texts, all_image_paths)
  │     │
  │     ├─ 批注（include_comments）
  │     │     └─ office/common/office_comment/pptx_comments.py
  │     │           ├─ load_comment_authors(prs, logger)  ← 每文件一次，惰性
  │     │           │     └─ commentAuthors.xml → {authorId: name}
  │     │           ├─ load_persons(prs, logger)         ← 每文件一次，惰性
  │     │           │     └─ persons/person.xml → {personId: displayName}（线程评论作者）
  │     │           └─ collect_slide_comments(slide, authors, logger, comment_context_prefix, reply_prefix, persons)
  │     │                 ├─ _extract_threaded_comments：slide rels 中 /threadedComment 关系
  │     │                 │     → threadedComments/*.xml 的 threadedComment 元素（有则走线程路径）
  │     │                 ├─ _build_threaded_comments：parentId 链合并为 replies
  │     │                 │     （threadedComment 无 pos → 无锚点；threaded 与 legacy 互斥）
  │     │                 ├─ _extract_comments_from_slide（legacy 兜底）：
  │     │                 │     slide.part.rels 中 reltype=.../comments 的 part
  │     │                 │     → defusedxml 解析 cmLst/cm → (idx,x,y,author,text)
  │     │                 ├─ _shape_bounds(slide)        ← 顶层形状包围盒 (EMU)
  │     │                 └─ pos 命中形状 bounds → CommentAnchor(形状名, "shape")
  │     │                       → 正文行 format_comment_line，锚点进 metadata["comment_anchors"]
  │     │     → comment_lines，total_comments_count += len
  │     │
  │     ├─ 合并 full_text（顺序固定）：
  │     │     slide_text
  │     │     + "\n\n[备注]\n" + notes_text        ← 仅 notes_text 非空
  │     │     + 每个 table_text 直接追加 "\n\n" + tbl
  │     │     + 每个 image_text 直接追加 "\n\n" + img_txt
  │     │     + 每个 comment_line 直接追加 "\n\n" + line
  │     │     → strip 后仍为空 → continue（该页不产出 Document）
  │     │
  │     └─ Document(text=full_text, metadata={
  │            FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,
  │            PAGE:           slide_idx + 1,      ← 与幻灯片序号一致（1 起）
  │            SLIDE_INDEX:    slide_idx,          ← 0 起原始序号
  │            SOURCE_CONTEXT: "幻灯片 {slide_idx+1}",
  │            SECTION_GROUP:  "slide:{slide_idx}",
  │            "images":       all_image_paths,    ← 提取成功的图片落盘路径
  │          })
  │          → 每张非空幻灯片 1 个 Document
  │          → global_page_index += 1（只统计产出页，跳页不占号）
  │
  ├─ total_pages = global_page_index
  ├─ for doc in docs: doc.metadata[TOTAL_PAGES] = total_pages   ← 回填
  └─ return docs
  │
  ▼
SourceLoadResult { documents: 有效幻灯片数 个 Document, errors: [...] }
```

### _extract_images_from_slide 子流程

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
  └─ extract_image_texts()

```

### 批注提取子流程（include_comments）

实现已抽到 `office/common/office_comment/pptx_comments.py`（`load_comment_authors` / `collect_slide_comments`）。批注不在 slide XML 里，而在独立的 comments part；python-pptx 未建模，走 OPC relationship + defusedxml 解析：

```
slide.part.rels.values()
  │
  ├─ rel.reltype == RT.COMMENT_AUTHORS（presentation 级）
  │     └─ target_part.blob → lxml → cmAuthor@id/@name → {authorId: name}
  │           兜底：iter_parts() 按 partname 结尾 /commentAuthors.xml 扫描
  │
  └─ rel.reltype 以 "/comments" 结尾（slide 级，每页可有一个）
        └─ target_part.blob → lxml 解析 <p:cmLst>/<p:cm>
              ├─ @authorId → 查作者表（缺失 → "#id"）
              ├─ @idx → 排序键
              ├─ <p:pos x y> → EMU 坐标（缺失 → x=y=None → 未锚定）
              └─ <p:text> 内 a:t 拼接、a:br → \n → 批注正文
```

形状锚定（`_shape_bounds`）：收集**顶层形状**包围盒 `(name, left, top, right, bottom)`（EMU）；`pos` 落在 `left<=x<right and top<=y<bottom` 内即归属，多命中取后出现者（上层）；GROUP 只取整体 bounds 不递归子形状。产出 `OfficeComment(anchor=CommentAnchor(形状名, "shape"))`，无锚点命中时 anchor=None。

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


# office_comment —— Office 批注（comments）统一模块

目录：`office/common/office_comment/`，三个格式（pptx/xlsx/docx）的批注提取实现 + 共享锚点/输出约定。

```
office/common/office_comment/
├── anchor.py            ← CommentAnchor / OfficeComment / format_comment_line
├── pptx_comments.py     ← load_comment_authors / collect_slide_comments
│                           锚定：p:pos 坐标 → 顶层形状包围盒（近似）
├── xlsx_comments.py     ← load_sheet_comments()
│                           锚定：comment@ref / threadedComment@ref 单元格
│                           → 物理行号（精确）；threaded 含 parentId 回复链
└── docx_comments.py     ← build_page_comments()
                            锚定：commentRangeStart~End 文字区间（最精确）
```

**抽象边界**：提取层不统一（锚定模型完全不同），统一的是输出约定——

- `OfficeComment(author, text, anchor: CommentAnchor|None, sort_key, tag)`：三格式的公共产物；
  `tag` 无内置默认值，必由数据源从配置注入（见下方"标记词来源"）
- `CommentAnchor.label`：面向阅读的完整锚点描述，格式细节由产出方决定；
  **不进索引文本**，由各数据源收集到 `metadata[COMMENT_ANCHORS]`（列表顺序 = 批注行顺序，无锚点的批注不占位）
  - pptx → 形状名（`kind="shape"`）
  - xlsx → `"{sheet}!{cell_ref}"`（`kind="cell"`）
  - docx → `"“被批注原文…”`（`kind="text"`，≤50 字加引号）
- `format_comment_line()`：统一输出 `[{tag}] 作者: 内容`；`tag` 为空串时输出 `[] 作者: 内容`。
  **锚点不拼进行内**——由数据源写入 `metadata[COMMENT_ANCHORS]`，与本页/本批的批注行顺序一致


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
| **锚点 label** | 形状名（`kind="shape"`） | `"{sheet}!{cell_ref}"`（`kind="cell"`） | `"“被批注原文…”`（`kind="text"`，≤50 字加引号） |
