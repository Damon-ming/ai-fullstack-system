# app-server/src/com/damon/ming/router/rag/schema/request.py
from pydantic import Field
from src.com.damon.ming.schemas.request import BaseBizRequest


class ChatRequest(BaseBizRequest):
    query: str
    reason: bool
    conversationId: str | None = Field(
        default=None,
        max_length=64,
        description="会话 id；为空则新建会话，非空则追加到该会话",
    )
