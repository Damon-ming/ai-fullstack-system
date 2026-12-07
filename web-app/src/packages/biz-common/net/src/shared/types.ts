// src/packages/biz-common/net/src/shared/types.ts
// 公共类型 —— restful 和 sse 模块共用

import type { HttpClientConfig } from "@ming/core-network";
import type {
  SseResponseHeadersInterceptor,
  SseGlobalMessageInterceptor,
} from "../sse/types";

/**
 * 全局启动/初始化网络配置 (BizHttpClientConfig)
 * 继承 core 的 HttpClientConfig，并定义业务启动层需要的字段
 */
export interface BizHttpClientConfig extends HttpClientConfig {
  /** 默认请求超时时间，默认 10000ms */
  timeout?: number;
  /** SSE 全局响应头拦截器（支持单个或数组） */
  sseResponseHeadersInterceptors?:
    | SseResponseHeadersInterceptor
    | SseResponseHeadersInterceptor[];
  /** SSE 全局消息拦截器（支持单个或数组） */
  sseMessageInterceptors?:
    | SseGlobalMessageInterceptor
    | SseGlobalMessageInterceptor[];
  /** 是否启用全局请求/响应加密（默认 false） */
  enableEncryption?: boolean;
  /** 是否启用全局日志拦截器（打印请求/响应详情，仅 debug 环境使用） */
  enableLogging?: boolean;
}

export interface BaseRequest {
  /** 请求时间戳（毫秒），由拦截器自动注入 */
  timestamp?: number;
  /** 请求随机数（由 generateNonce() 生成的字符串），由拦截器自动注入 */
  nonce?: string;
  /** HMAC-SHA256 签名，由拦截器自动注入 */
  signature?: string;
}

/** 成功响应 data：公共包装字段 + 具体业务 result。 */
export interface BizApiSuccessData<T = any> {
  result: T | null;
}

/** 失败响应 data：公共错误字段 + 可选的具体错误 result。 */
export interface BizApiFailedData<T = any> {
  /** API 文案由服务端提供；纯客户端/HTTP 状态不在网络层合成文案。 */
  error_msg?: string;
  result: T | null;
}

/** 业务层包装后的完整响应 = 底层 http 壳 + 后端业务体 */
export interface BizApiSuccessResponse<T = any> {
  code: number;
  data?: BizApiSuccessData<T> | null;
}

/**
 * 前端统一错误状态。source 区分服务端业务文案、HTTP 状态和纯客户端状态。
 * 网络层不生成用户可见的错误词条；服务端错误保留 data.error_msg。
 */
export interface BizApiErrorResponse<ErrData = any> {
  source: "server" | "http" | "client";
  code: number;
  data?: BizApiFailedData<ErrData> | null;
}
