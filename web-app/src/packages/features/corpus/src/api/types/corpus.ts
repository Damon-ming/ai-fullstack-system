/**
 * 知识库目录树 —— 类型定义。
 * 对应后端 CorpusNode schema 和 GET /api/corpus/tree/v1 响应。
 */

/** 知识库目录树节点 */
export interface CorpusNode {
  /** 展示名称（文件名附加 SHA 前缀；目录名保持原样） */
  display_name: string;
  /** 节点类型：directory | file */
  type: "directory" | "file";
  /** 相对 corpus_dir 的 POSIX 路径 */
  path: string;
  /** 文件大小（bytes），目录为 0 */
  size: number;
  /** 文件创建时间（ISO8601），目录为空 */
  created_at: string;
  file_id: string | null;
  owner_id: number | null;
  /** 子节点（仅 directory 类型） */
  children: CorpusNode[];
}

/** 知识库目录树接口响应数据 */
export interface CorpusTreeData {
  /** 根节点；知识库为空时为 null */
  root: CorpusNode | null;
}

/** 批量删除接口结果。 */
export interface CorpusFilesDeleteData {
  deleted_count: number;
  failed_file_ids: string[];
}
