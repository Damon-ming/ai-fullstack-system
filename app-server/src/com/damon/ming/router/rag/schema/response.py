# app-server/src/com/damon/ming/router/rag/schemas/response.py

from typing import TypeVar

from pydantic import BaseModel, Field
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.schemas.response import (
    BaseBizFailedData,
    BaseFailedResponse,
    BaseSuccessResponse,
)

# 定义泛型，用于包裹具体的业务数据
T = TypeVar("T")
F = TypeVar("F")


# ================= 1. 响应外壳 =================
# 注意：code 使用统一分段码（详见 exception/error_codes.py）
# 成功: 100000000, 业务错误: 200000000+
class BaseLLMSuccessResponse(BaseSuccessResponse[T]):
    """RAG 成功响应，沿用全局统一成功结构。"""


class BaseLLMFailedResponse(BaseFailedResponse[F]):
    """RAG 失败响应，沿用全局统一失败结构。"""

    code: int = Field(
        ErrorCode.CHAT.UNKNOWN, description="业务状态码（默认 CHAT.UNKNOWN）"
    )


class ChatFailureResult(BaseModel):
    """聊天失败时可选返回的业务信息。"""

    conversationId: str | None = Field(
        None, description="会话 id（失败轮次已落库时下发）"
    )


class BaseLLMFailedData(BaseBizFailedData[ChatFailureResult]):
    """聊天失败响应数据，error_msg 为公共字段。"""


StreamDataT = TypeVar("StreamDataT")


class StreamMessage(BaseLLMSuccessResponse[StreamDataT]):
    """SSE单条消息基础封装 —— 事件类型由 SSE 协议外层 event: 字段决定，不嵌入 JSON"""


# 增量分片数据模型 —— 统一用 content 承载文本，事件类型区分语义
#   event: delta   → data: {"content":"你"}      回答内容
#   event: reasoning → data: {"content":"让我想想..."}  思考过程
class ChatDeltaData(BaseModel):
    content: str = ""


class ChatReferenceUploaderData(BaseModel):
    userId: int = Field(..., description="上传者用户 ID")
    name: str = Field(..., description="上传者注册姓名")


class ChatReferenceLocationData(BaseModel):
    """文件内定位信息；type 值由 RAG 定义，响应层不维护类型清单。"""

    type: str = Field(..., description="定位类型，由 RAG 来源定位模型定义")
    start: int | None = Field(
        None,
        description="数字位置；type 为 slide 时保持 0-based slide_index",
    )
    path: str | None = Field(None, description="标题路径等层级位置")
    sheetName: str | None = Field(None, description="XLSX 工作表名")


class ChatReferenceData(BaseModel):
    """本轮 RAG 命中的文件来源定位信息。"""

    fileId: str | None = Field(None, description="来源文件 ID，用于下载原文件")
    fileName: str = Field(..., description="原始文件名")
    location: ChatReferenceLocationData | None = Field(
        None,
        description="文件内定位信息；独立图片等来源可能没有位置",
    )
    snippet: str = Field(..., description="命中 chunk 正文前 40 个字符")
    uploader: ChatReferenceUploaderData | None = Field(None, description="上传者信息")


class ChatAnswerData(BaseModel):
    """同步问答的业务结果。"""

    content: str = Field(..., description="回答正文")
    reasoning: str = Field("", description="推理过程；未开启推理时为空串")
    conversationId: str = Field(..., description="会话 id")
    queryAt: int = Field(..., description="提问时间戳 (Unix 秒)")
    answeredAt: int = Field(..., description="回答完成时间戳 (Unix 秒)")
    references: list[ChatReferenceData] = Field(
        default_factory=list, description="本轮检索到的文件来源"
    )


# 空结束数据
class ChatDoneData(BaseModel):
    answeredAt: int = Field(..., description="回答完成时间戳 (Unix 秒)")
    references: list[ChatReferenceData] = Field(
        default_factory=list, description="本轮检索到的文件来源"
    )

    # `extra="ignore"`：允许传入模型定义之外的字段，静默忽略。
    # 未来 done 事件可能携带 summary / usage 等扩展信息，避免兼容性问题。
    class Config:
        extra = "ignore"


# SSE start 事件携带的元信息
class ChatStartData(BaseModel):
    # 字段命名与历史记录（history_turns）保持同一套词汇：
    #   turnId        本轮唯一标识，与落库后的 turn_id 一致
    #   queryAt       提问时刻（Unix 秒），与落库后的 query_at 同一时刻
    turnId: str = Field(..., description="本轮对话唯一标识（与历史记录 turn_id 一致）")
    conversationId: str = Field(..., description="会话 id")
    queryAt: int = Field(..., description="提问时间戳 (Unix 秒)")
