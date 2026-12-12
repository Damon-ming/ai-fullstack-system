# app-server/src/com/damon/ming/router/summary/schema/response.py
"""文件摘要接口响应模型。"""

from pydantic import BaseModel


class SummaryResult(BaseModel):
    """当前用户文件综合摘要。"""

    summary: str
    fileCount: int
