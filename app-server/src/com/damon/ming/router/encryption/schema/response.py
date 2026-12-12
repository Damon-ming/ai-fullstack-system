# app-server/src/com/damon/ming/router/encryption/schema/response.py
from pydantic import BaseModel, Field


class PublicKeyResponseData(BaseModel):
    """服务端公钥响应数据。"""

    publicKey: str = Field(..., description="RSA 公钥 PEM")
    algorithm: str = Field(..., description="公钥算法")


class EncryptionSessionResponseData(BaseModel):
    """加密会话注册响应数据。"""

    keyId: str = Field(..., description="加密会话密钥 ID")
    expiresIn: int = Field(..., description="会话剩余有效时间（秒）")
