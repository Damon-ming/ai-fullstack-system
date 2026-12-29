# markdown_table.py —— Markdown 表格归一化工具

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

文件：`csv_data_source.py`，引擎名 `"csv"`，扩展名 `.csv`

```
CSV 文件
  │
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

文件：`xlsx_data_source.py`，引擎名 `"xlsx"`，扩展名 `.xlsx`

```
XLSX 文件
  │
  ▼
LocalXlsxDataSource.load_files(file_paths)         ← base.py 模板方法（与 CSV 相同）
  │  过滤 .xlsx → 逐文件 _process_single_file（try/except 隔离）
  ▼
_process_single_file(file_path)
  │
  ├─ _get_file_sha256 → file_sha256                ← 内容指纹
  │
  ├─ load_workbook(read_only=True, data_only=True)
  │     ├─ read_only=True  → 流式读取，不整本载入内存
  │     └─ data_only=True  → 公式读缓存值（=SUM(...) → 结果数字），不是公式字符串; 文件从未被电子表格软件打开 → None
  │
  ├─ for sheet_name in workbook.sheetnames          ← 第一层循环：逐 sheet
  │     │
  │     ├─ rows_iter = worksheet.iter_rows(values_only=True) false = 返回 Cell 对象; true = 直接返回值
  │     │
  │     ├─ header_row = next(rows_iter)             ← 第 1 行当表头
  │     │     ├─ None → continue（空 sheet 跳过）
  │     │     ├─ headers = _trim_trailing_empty()
  │     │     │     └─ _trim_trailing_empty：去尾部空单元格
  │     │     └─ headers 空 → continue（表头全空跳过）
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
  │     │     ├─ last_valid_row = physical_row_num ← 记录最后一个有数据的物理行号
  │     │     ├─ data_row_count += 1
  │     │     ├─ has_data = True
  │     │     │
  │     │     └─ if len(batch_rows) >= batch_rows: ← 攒够一批
  │     │           flush_batch(row_start, row_end)
  │     │
  │     ├─ flush_batch(余量)                        ← sheet 结束，处理最后一批
  │     │
  │     ├─ if has_data: total_sheets += 1
  │     └─ total_rows_all += data_row_count
  │
  ├─ workbook.close()（finally 保证）
  ├─ docs 为空 → warning "空文件/无有效 sheet" → return []
  ├─ total_pages = global_page_index → 回填 TOTAL_PAGES
  ├─ _stats["total_rows"] += total_rows_all
  ├─ _stats["total_sheets"] += total_sheets
  └─ info 日志 → return docs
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
  ├─ Document(text=table_text, metadata={
  │     FILE_NAME / FILE_PATH / FILE_SHA256 / SOURCE_REF_ID,
  │     PAGE:           global_page_index + 1,   ← 跨 sheet 连续递增
  │     ROW_START:      row_start,               ← 物理行号（含空行间隔）
  │     ROW_END:        row_end,
  │     SHEET_NAME:     sheet_name,              ← XLSX 特有：来源 sheet
  │     SOURCE_CONTEXT: "工作表 {sheet_name}",    ← 给前端/LLM 的上下文提示
  │     SECTION_GROUP:  "batch:{global_page_index}",
  │   })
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

### 与 CSV 的核心差异

| 维度 | CSV | XLSX |
| --- | --- | --- |
| 读取方式 | `pd.read_csv(chunksize=N)` 生成器 | `openpyxl read_only` + `iter_rows` 手动循环 |
| 分页单位 | 每 `batch_rows` 行 = 1 Document | **sheet × batch** = 1 Document |
| PAGE 语义 | `page_index` 按文件内递增 | `global_page_index` **跨 sheet 连续递增** |
| 行号 | `total_rows` 逻辑行号 | `physical_row_num` **物理行号**（空行也占号） |
| 表头 | pandas 第一行自动识别 | 手动 `next(rows_iter)` 取第 1 行 |
| 空值处理 | `keep_default_na=False` 保留原始字符串 | `_cell_to_text(None)=""` + `_trim_trailing_empty` 去尾部空 |
| 特有 metadata | 无 | `SHEET_NAME` + `SOURCE_CONTEXT="工作表 xxx"` |
| 统计 | `total_rows` | `total_rows` + `total_sheets` |


# TXT 数据源完整流程

文件：`text_data_source.py`，引擎名 `"text"`，扩展名由 `text_source.extensions` 配置（Markdown 走独立的 `markdown_data_source.py`）。纯同步实现，线程编排由上层 `RagChoreographer` 负责。

```
TXT 文件
  │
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

文件：`markdown_data_source.py`，引擎名 `"md"`，扩展名固定 `.md`（`_extensions` 类属性）。纯同步实现，标题层级切章节、`header_path` 生成和 token 切分统一由下游 splitter 负责。

```
Markdown 文件（.md）
  │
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
| 引擎 / 扩展名 | `"md"`，固定 `.md`（`_extensions` 类属性） | `"text"`，扩展名由 `text_source.extensions` 配置注入构造函数 |
| 行号定位 | 无 `LINE_START`——章节定位靠 splitter 的 `header_path` | 有 `LINE_START`（前导空行换算），定位原文件行号 |
| 其余流程 | 完全一致（解码、strip、空文件、单 Document、metadata） | 同左 |
