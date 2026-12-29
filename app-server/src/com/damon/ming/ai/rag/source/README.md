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

