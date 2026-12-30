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

文件：`xlsx_data_source.py`，引擎名 `"xlsx"`，扩展名 `.xlsx`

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
DataSourceManager.load_files(file_paths)
  │  按扩展名分组：扩展名命中 text_source.extensions → text 引擎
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
| 引擎 / 扩展名 | `"md"`，固定 `.md`（`_extensions` 类属性） | `"text"`，扩展名由 `text_source.extensions` 配置注入构造函数 |
| 行号定位 | 无 `LINE_START`——章节定位靠 splitter 的 `header_path` | 有 `LINE_START`（前导空行换算），定位原文件行号 |
| 其余流程 | 完全一致（解码、strip、空文件、单 Document、metadata） | 同左 |


# DOCX 数据源完整流程

文件：`doc_data_source.py`，引擎名 `"doc"`，扩展名 `.docx`；旧版 `.doc` 由 `DataSourceManager` 先通过 LibreOffice 转成临时 `.docx`，再复用本流程。纯同步实现，线程编排由上层 `RagChoreographer` 负责。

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
  ├─ 每个物理页生成正文 Document（含空白页）
  │     ├─ 标题转 Markdown：# 到 ######（Heading 7~9 截断为 6）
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


# PPTX 数据源完整流程

文件：`pptx_data_source.py`，引擎名 `"pptx"`，扩展名 `.pptx`；旧版 `.ppt` 由 `DataSourceManager` 先通过 LibreOffice 转成临时 `.pptx`，再复用本流程。纯同步实现，线程编排由上层 `RagChoreographer` 负责。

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
  │     ├─ 合并 full_text（顺序固定）：
  │     │     slide_text
  │     │     + "\n\n[备注]\n" + notes_text        ← 仅 notes_text 非空
  │     │     + 每个 table_text 直接追加 "\n\n" + tbl
  │     │     + 每个 image_text 直接追加 "\n\n" + img_txt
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
  ├─ _stats["total_pages"/"total_tables"/"total_notes"] += ...
  ├─ info 日志（slides / pages / tables / notes / sha256 前缀）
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
  └─ extract_image_texts(image_paths, vision_service, vision_pool)
        ├─ PaddleOCR 串行提取图片文字
        ├─ vision_service.describe_image() VLM 描述（vision_pool 并发）
        └─ 过滤空文本 → image_texts
        整个函数外层再套 try/except：任何异常只记 exception 日志，
        返回 ([], []) 不影响正文/表格/备注输出
```

### PAGE / SLIDE_INDEX 语义

| metadata | 取值 | 说明 |
| --- | --- | --- |
| `PAGE` | `slide_idx + 1` | 1 起，与幻灯片播放顺序一致 |
| `SLIDE_INDEX` | `slide_idx` | 0 起原始序号，供需要零基索引的下游使用 |
| `TOTAL_PAGES` | `global_page_index` | **有效页数**，空页被 `continue` 跳过后不占号——与"幻灯片总数"可能不等 |
| `SECTION_GROUP` | `"slide:{slide_idx}"` | 以原始 slide_idx 分组，跳页不影响分组稳定性 |

注意 `PAGE` 与 `SECTION_GROUP` 的基数不同：PAGE 是产出序号（1 起、跳页后连续），SECTION_GROUP 用原始 slide_idx——同一文件内两者都唯一，但 PAGE≠slide_idx+1 当存在空页时。

### 已知边界

- 空幻灯片（正文+备注+表格+图片 OCR 合并后为空）不产出 Document，`TOTAL_PAGES` 是有效页数而非幻灯片总数。
- 表格只取第一行为表头（`rows[0]`），多级表头会被压平；单元格内换行由 `format_markdown_table` 转 `<br>`。
- 组合形状（GROUP）递归提取文本/表格，但**图片提取不递归**——`a:blip` 的 `slide._element.iter()` 是全 XML 遍历，理论上能命中组合形状内图片，依赖 OOXML 实际嵌套。
- `.ppt` 旧版不直接解析，必须经 `DataSourceManager` 的 LibreOffice 转换链路。
- 图片 OCR/VLM 失败静默降级：单图失败跳过、整页图片提取异常只记日志，页面文本不受影响。
- 非白名单 content_type（音视频、OLE 对象、EMF/WMF 矢量图等）直接跳过，不落盘。
