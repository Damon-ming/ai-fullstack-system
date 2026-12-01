import type { DataApiResponse } from "@ming/data-layer";

/** RAG 命中的文件来源及文件内定位信息 */
export interface ChatReference {
  fileId?: string | null;
  fileName: string;
  location: {
    type: string;
    start?: number | null;
    path?: string | null;
    sheetName?: string | null;
  } | null;
  snippet: string;
  uploader?: {
    userId: number;
    name: string;
  } | null;
}

/** 后端 LLM 实际返回内容（正文为纯文本，推理文本随正文一并下发） */
export interface ChatRoomResult {
  /** 回答正文（纯文本） */
  content: string;
  /** 推理过程文本；模型未进思考模式时为空串 */
  reasoning?: string;
  /** 会话 id；新会话由服务端生成，客户端回填后用于后续轮次追加 */
  conversationId?: string;
  /** 提问时间戳（Unix 秒，与历史记录一致） */
  queryAt: number;
  /** 回答完成时间戳（Unix 秒，与历史记录一致） */
  answeredAt: number;
  /** 本轮 RAG 检索命中的来源 */
  references?: ChatReference[];
}
export type ChatRoomApiResponse = DataApiResponse<ChatRoomResult>;

/**
 * SSE 事件类型 —— 由 SSE 协议外层 event: 字段决定，
 * 不再嵌入 JSON payload（后端 StreamMessage 已去掉 event 字段）
 * - delta:    回答内容分片
 * - reasoning: 推理过程分片（reasoning=true 时）
 */
export type SseEvent = "start" | "delta" | "reasoning" | "done" | "error";

/** SSE start 事件携带的元信息（对应后端 ChatStartData） */
export interface ChatStartData {
  /** 本轮唯一标识，与历史记录 turnId 一致 */
  turnId: string;
  conversationId: string;
  /** 提问时刻（Unix 秒） */
  queryAt: number;
}

/** SSE done 事件携带与数据库一致的回答完成时间 */
export interface ChatDoneData {
  answeredAt: number;
  /** 本轮 RAG 检索命中的来源 */
  references?: ChatReference[];
}

/**
 * 增量分片数据 —— 统一用 content 承载文本
 * event: delta   → 回答内容
 * event: reasoning → 推理过程
 */
export interface ChatDeltaData {
  content: string;
}
/**
 * SSE 错误事件数据 —— 与后端 BaseFailedResponse.data 对齐
 * 后端格式: { error_msg: string, result?: T | null }
 */
export interface ChatSseErrorData {
  error_msg: string;
  result: { conversationId?: string | null } | null;
}

/** SSE 成功事件复用普通接口的 data.result 包装。 */
export interface ChatSseSuccessData<T> {
  result: T | null;
}
/**
 * SSE 消息体 —— JSON payload 解析结果。
 * 注意：不含 event 字段，事件类型由 SSE 协议 event: 字段决定（通过 meta.event 获取）。
 */
export interface ChatSseMessage {
  code: number;
  data:
    | ChatSseSuccessData<ChatStartData>
    | ChatSseSuccessData<ChatDoneData>
    | ChatSseSuccessData<ChatDeltaData>
    | ChatSseErrorData
    | Record<string, never>;
}
