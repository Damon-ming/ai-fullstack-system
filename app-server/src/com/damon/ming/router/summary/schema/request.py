"""用户文件摘要请求。"""

from pydantic import BaseModel, Field


class SummaryRequest(BaseModel):
    prompt: str | None = Field(
        default=None,
        max_length=2000,
        description="可选的摘要要求；不传或留空时使用服务端默认提示词",
    )
