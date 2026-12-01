// web-app/src/packages/features/history/src/api/history.api.ts
/**
 * 历史记录 API 层 —— 仅负责：网络请求、打印日志、透传原始 DataApiResponse。
 *
 * 包含：
 *   - 纯 fetcher（HTTP + 日志）
 *   - query/mutation hook 工厂（使用 queryFactory，仅配置缓存策略，不含业务逻辑）
 *
 * 不包含：
 *   - 数据解包 / 字段映射（由 hook 层 HistoryHook 负责）
 *   - 业务编排（由 hook 层负责）
 */

import { dataApi } from "@ming/data-layer";
import type { DataApiResponse } from "@ming/data-layer";
import { createLogger } from "@ming/core-log";
import type {
  HistoryDeleteData,
  HistoryDetailData,
  HistoryListData,
  HistoryPinData,
} from "./types";

const log = createLogger("history/api");

// ---------------------------------------------------------------------------
// 纯 fetcher —— 只发请求 + 日志，返回完整 DataApiResponse 透传给 hook 层
// ---------------------------------------------------------------------------

export async function fetchList(
  cursor: string | undefined,
  limit: number,
): Promise<DataApiResponse<HistoryListData>> {
  log.debug("fetch history list", { cursor, limit });
  return dataApi.get<HistoryListData>("/api/history/list/v1", {
    params: { limit, ...(cursor ? { cursor } : {}) },
  });
}

export async function fetchTurns(
  id: string,
  cursor: string | undefined,
  limit: number,
): Promise<DataApiResponse<HistoryDetailData>> {
  log.debug("fetch history turns", { id, cursor, limit });
  return dataApi.get<HistoryDetailData>(
    `/api/history/v1/${encodeURIComponent(id)}`,
    { params: { limit, ...(cursor ? { cursor } : {}) } },
  );
}

export async function removeFromServer(
  id: string,
): Promise<DataApiResponse<HistoryDeleteData>> {
  log.debug("remove history", { id });
  return dataApi.delete<HistoryDeleteData>(
    `/api/history/v1/${encodeURIComponent(id)}`,
  );
}

export async function pinOnServer(
  id: string,
): Promise<DataApiResponse<HistoryPinData>> {
  return dataApi.post<HistoryPinData>(`/api/history/v1/${encodeURIComponent(id)}/pin`);
}

export async function unpinOnServer(
  id: string,
): Promise<DataApiResponse<HistoryPinData>> {
  return dataApi.delete<HistoryPinData>(`/api/history/v1/${encodeURIComponent(id)}/pin`);
}

// ---------------------------------------------------------------------------
// 同步调用对象（非 React 上下文使用，不走缓存）—— 纯透传 fetcher
// ---------------------------------------------------------------------------

export const historyStore = {
  list: fetchList,
  turns: fetchTurns,
  remove: removeFromServer,
  pin: pinOnServer,
  unpin: unpinOnServer,
};
