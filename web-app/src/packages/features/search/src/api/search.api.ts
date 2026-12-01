// web-app/src/packages/features/search/src/api/search.api.ts
import { dataApi } from "@ming/data-layer";
import type { DataApiResponse } from "@ming/data-layer";
import type { SearchHistoryData, SearchRequest } from "./types";

export function searchHistory(
  request: SearchRequest,
): Promise<DataApiResponse<SearchHistoryData>> {
  return dataApi.get<SearchHistoryData>("/api/history/search/v1", {
    params: { keyword: request.keyword, limit: request.limit ?? 20 },
  });
}
