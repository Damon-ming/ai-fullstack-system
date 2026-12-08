# app-server/src/com/damon/ming/router/encryption/encryption_router.py
"""
密钥交换路由

端点：
  GET  /api/encryption/key/v1        → 获取 RSA 公钥（PEM 格式）
  POST /api/encryption/session/v1    → 注册 AES 会话（客户端传来 RSA 加密的 AES 密钥）

安全加固：
  - session 注册要求有效 token；内部 session_id 由 AuthMiddleware 查出
  - 注册时把 session_id 绑定到加密会话
  - 注册前撤销该 session_id 的旧加密会话（防止僵尸密钥）
"""

from typing import Annotated

from fastapi import APIRouter, Body, Request
from src.com.damon.ming.encryption.errors import EncryptionPrimitiveError
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.i18n import t
from src.com.damon.ming.i18n.constants import I18nKey
from src.com.damon.ming.limiter.rate_limiter import limiter
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.encryption.schema.response import (
    EncryptionSessionResponseData,
    PublicKeyResponseData,
)
from src.com.damon.ming.schemas.response import (
    BaseBizSuccessData,
    BaseSuccessResponse,
    EmptyFailedResponse,
)
from src.com.damon.ming.utils import decode_base64

logger = pin("encryption.router")

router = APIRouter(prefix="/api/encryption", tags=["加密体系"])


@router.get("/key/v1")
@limiter.limit("30/minute")
async def get_public_key(request: Request):
    """
    获取服务端 RSA 公钥。

    客户端拿到公钥后，用它加密自己生成的 AES-256 密钥，
    再通过 POST /session/v1 注册会话。
    """
    sm = request.app.state.encryption.session_service
    pem = sm.get_public_key_pem()
    return BaseSuccessResponse[PublicKeyResponseData](
        code=ErrorCode.OK,
        data=BaseBizSuccessData(
            result=PublicKeyResponseData(
                # RSA 公钥本身可公开；客户端必须通过 HTTPS 获取，避免中间人替换公钥。
                publicKey=pem.decode("utf-8"),
                algorithm="RSA-OAEP-256",
            )
        ),
    )


@router.post("/session/v1")
@limiter.limit("10/minute")
async def register_session(
    request: Request,
    encrypted_aes_key: Annotated[
        str,
        Body(
            embed=True,
            alias="encryptedAesKey",
            description="RSA-OAEP 加密的 AES 密钥 (base64)",
        ),
    ],
):
    """
    注册 AES 会话。

    客户端生成 AES-256 密钥 → 用 RSA 公钥加密 → 发送到这里。
    服务端用 RSA 私钥解密，存储会话，返回 keyId。

    安全要求（token 由 AuthMiddleware 校验）：
      - 请求需携带有效 token
      - 内部 session_id 从已认证 token 对应的设备会话取得
      - 会话将绑定到该 session_id，注册前撤销该 session 的旧密钥
    """
    client = request.state.client
    sm = request.app.state.encryption.session_service

    # 注册加密会话（原子替换：清旧录 + 插新录在同一事务）
    try:
        encrypted_aes_key_bytes = decode_base64(encrypted_aes_key)
        enc_session = sm.register_and_replace(
            encrypted_aes_key_bytes, client.session_id
        )
    except ValueError as e:
        logger.warning("会话注册失败（密钥格式错误）: %s", e)
        return EmptyFailedResponse.from_error(
            code=ErrorCode.ENCRYPT.INVALID_KEY_FORMAT,
            error_msg=t(I18nKey.ENCRYPT_INVALID_KEY_FORMAT),
        )
    except EncryptionPrimitiveError:
        logger.warning("会话注册失败（密钥格式错误）")
        return EmptyFailedResponse.from_error(
            code=ErrorCode.ENCRYPT.INVALID_KEY_FORMAT,
            error_msg=t(I18nKey.ENCRYPT_INVALID_KEY_FORMAT),
        )
    except Exception:
        logger.exception("会话注册失败")
        return EmptyFailedResponse.from_error(
            code=ErrorCode.ENCRYPT.SESSION_REG_FAILED,
            error_msg=t(I18nKey.ENCRYPT_SESSION_REG_FAILED),
        )

    logger.info(
        "加密会话注册 | key_id=%s session_id=%s",
        enc_session.key_id[:12] + "...",
        client.session_id[:8] + "...",
    )
    return BaseSuccessResponse[EncryptionSessionResponseData](
        code=ErrorCode.OK,
        data=BaseBizSuccessData(
            result=EncryptionSessionResponseData(
                keyId=enc_session.key_id,
                expiresIn=enc_session.ttl_seconds,
            )
        ),
    )
