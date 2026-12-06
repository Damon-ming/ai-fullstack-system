# app-server/src/com/damon/ming/schemas/request.py
from pydantic import BaseModel, ConfigDict


class BaseBizRequest(BaseModel):
    """业务请求模型的公共配置。"""

    model_config = ConfigDict(extra="forbid")
