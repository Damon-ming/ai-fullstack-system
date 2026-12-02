"""文件摘要接口请求模型。"""

from pydantic import BaseModel, Field


class SummaryRequest(BaseModel):
    """当前用户文件摘要请求。"""

    max_tokens: int = Field(512, gt=0, le=4096, description="摘要最大输出 token 数")
