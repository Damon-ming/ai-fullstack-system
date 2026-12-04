// corpus/src/api/corpus.api.ts
import { dataApi } from "@ming/data-layer";
import type { DataApiResponse } from "@ming/data-layer";
import type { CorpusFilesDeleteData, CorpusTreeData } from "./types/corpus";

/**
 * 获取知识库目录树。
 * 返回原始 DataApiResponse 透传给 hook 层（遵循 monorepo fetcher 模式）。
 */
export async function fetchCorpusTree(): Promise<
  DataApiResponse<CorpusTreeData>
> {
  return dataApi.get<CorpusTreeData>("/api/corpus/tree/v1");
}

export async function deleteCorpusFile(fileId: string): Promise<void> {
  await dataApi.delete(`/api/corpus/file/v1/${encodeURIComponent(fileId)}`);
}

export async function deleteCorpusFiles(
  fileIds: string[],
): Promise<DataApiResponse<CorpusFilesDeleteData>> {
  return dataApi.post<CorpusFilesDeleteData>("/api/corpus/files/delete/v1", {
    file_ids: fileIds,
  });
}

export interface CorpusFileDownload {
  fileName: string;
  contentBase64: string;
}

export interface UserFilesSummary {
  summary: string;
  fileCount: number;
}

export async function summarizeUserFiles(prompt?: string): Promise<
  DataApiResponse<UserFilesSummary>
> {
  return dataApi.post<UserFilesSummary>("/api/llm/summary/v1", { prompt: prompt || null }, {
    timeout: 12_010_000,
  });
}

export async function downloadCorpusFile(
  fileId: string,
): Promise<CorpusFileDownload> {
  const response = await dataApi.get<CorpusFileDownload>(
    `/api/corpus/file/v1/${encodeURIComponent(fileId)}/download`,
  );
  if (!response.data?.result) throw new Error("下载响应缺少文件数据");
  return response.data.result;
}
