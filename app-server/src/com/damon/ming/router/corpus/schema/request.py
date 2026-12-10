"""知识库批量删除请求 Schema。"""

# app-server/src/com/damon/ming/router/corpus/schema/request.py
from pydantic import Field
from src.com.damon.ming.schemas.request import BaseBizRequest


class CorpusFilesDeleteRequest(BaseBizRequest):
    """当前用户批量删除自己上传的文件。"""

    file_ids: list[str] = Field(..., min_length=1, max_length=500)
