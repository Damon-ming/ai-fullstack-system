import { ClientErrorCode, isServerCode, ErrorCode } from "../error-code";
import type { BizApiErrorResponse, BizApiFailedData } from "../shared/types";

function _extractErrorData<F>(
  rawRes?: Record<string, any>,
): BizApiFailedData<F> | undefined {
  if (!rawRes?.data || typeof rawRes.data !== "object") return undefined;

  const rawData = rawRes.data as Record<string, unknown>;
  return {
    ...(typeof rawData.error_msg === "string"
      ? { error_msg: rawData.error_msg }
      : {}),
    result: (rawData.result as F | null | undefined) ?? null,
  };
}

/** Convert an HTTP failure into a server business error or a transport status. */
export function buildHttpCodeError<F = any>(
  httpCode: number,
  rawRes?: Record<string, any>,
): BizApiErrorResponse<F> {
  if (rawRes && typeof rawRes.code === "number" && isServerCode(rawRes.code)) {
    return {
      source: "server",
      code: rawRes.code,
      data: _extractErrorData<F>(rawRes),
    };
  }

  // Ignore proxy/server response bodies here. They are not the API's safe,
  // localized error envelope and may contain internal or implementation text.
  return { source: "http", code: httpCode };
}

/** Map an axios exception to a status only; user-facing text belongs to the UI layer. */
export function formatAxiosException<F = any>(
  err: any,
): BizApiErrorResponse<F> {
  if (
    err.message?.includes("canceled") ||
    err.message?.includes("cancelled") ||
    err.code === "ERR_CANCELED"
  ) {
    return { source: "client", code: ClientErrorCode.CONFIG_CANCEL };
  }

  if (err.response) {
    return buildHttpCodeError<F>(err.response.status, err.response.data);
  }

  if (
    err.code === "ECONNREFUSED" ||
    err.code === "ENOTFOUND" ||
    err.code === "ECONNRESET" ||
    err.code === "EHOSTUNREACH"
  ) {
    return { source: "client", code: ClientErrorCode.NET_UNREACHABLE };
  }

  if (
    err.code === "ECONNABORTED" ||
    err.code === "ETIMEDOUT" ||
    /timeout/i.test(err.message || "")
  ) {
    return { source: "client", code: ClientErrorCode.NET_TIMEOUT };
  }

  return { source: "client", code: ClientErrorCode.CONFIG_ERR };
}

/** Map an SSE exception to a client status only. */
export function formatSseException(err: any): BizApiErrorResponse {
  if (
    err.name === "AbortError" ||
    err.message?.includes("canceled") ||
    err.message?.includes("cancelled")
  ) {
    return { source: "client", code: ClientErrorCode.CONFIG_CANCEL };
  }

  if (
    err.message?.includes("timeout") ||
    err.message?.includes("NetworkError") ||
    err.message?.includes("Failed to fetch")
  ) {
    return { source: "client", code: ClientErrorCode.NET_TIMEOUT };
  }

  return { source: "client", code: ClientErrorCode.CONFIG_ERR };
}

/** Preserve server-owned text and status from a server-sent SSE error event. */
export function buildSseErrorPayload(payload: {
  code?: number;
  data?: unknown;
}): BizApiErrorResponse {
  const code = payload.code ?? ErrorCode.SYSTEM.UNKNOWN;
  const rawData =
    payload.data && typeof payload.data === "object"
      ? (payload.data as Record<string, unknown>)
      : undefined;

  return {
    source: "server",
    code,
    data: rawData
      ? {
          ...(typeof rawData.error_msg === "string"
            ? { error_msg: rawData.error_msg }
            : {}),
          result: (rawData.result as unknown) ?? null,
        }
      : undefined,
  };
}
