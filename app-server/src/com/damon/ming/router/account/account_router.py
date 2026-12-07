# app-server/src/com/damon/ming/router/account/account_router.py
"""
Account 路由 —— 用户登录 / Token 签发 / 资料管理

职责：
  - 为每台设备签发一个会话 token
  - 服务端根据 UA 计算并保存设备指纹
  - 内部 session_id 用于关联加密会话，不下发客户端
  - 内部用户 ID 稳定，客户端凭据按设备独立
  - 用户资料读取与修改（昵称）

用法：
  POST /api/account/login/v1     首次注册 body: { "phone": "+8613800138000", "password": "Abc123_45", "name": "张三" }
    → { "token": "...", "is_new": false }
  GET  /api/account/profile/get/v1
    → { "user_id": 100000, "name": "张三", "nickname": "用户_1A2B" }
  POST /api/account/profile/update/v1   body: { "nickname": "NewName" }
    → { "nickname": "NewName" }

profile 拆成两个路径的原因：加密白名单按路径前缀匹配，
GET 无 body 可加密需放行，POST 有 body 必须加密，同一前缀无法区分。
"""

import secrets

from fastapi import APIRouter, Request
from src.com.damon.ming.app.thread_pools import (
    get_database_pool,
    run_in_pool,
)
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.i18n import t
from src.com.damon.ming.i18n.constants import I18nKey
from src.com.damon.ming.limiter.rate_limiter import limiter
from src.com.damon.ming.log import pin
from src.com.damon.ming.middleware.ua_fingerprint import (
    compute_device_id,
    compute_ua_hash,
)
from src.com.damon.ming.router.account.schema.request import (
    LoginRequest,
    UpdateProfileRequest,
)
from src.com.damon.ming.router.account.schema.response import (
    ProfileResponseData,
    TokenResponseData,
    UpdateProfileResponseData,
)
from src.com.damon.ming.router.account.service.account_service import AccountService
from src.com.damon.ming.schemas.response import (
    BaseBizSuccessData,
    BaseSuccessResponse,
    EmptyFailedResponse,
    EmptySuccessResponse,
)

logger = pin("account.router")

router = APIRouter(prefix="/api/account", tags=["账号体系"])


@router.post(
    "/login/v1",
    response_model=(BaseSuccessResponse[TokenResponseData] | EmptyFailedResponse),
)
@limiter.limit("5/minute")
async def login(body: LoginRequest, request: Request):
    """
    登录 / 自动注册 —— 手机号 + 密码；首次注册还需姓名。

    流程：
      1. phone 已注册 → 验 password → 对则登录，错则返回 200004002
      2. phone 未注册 → 自动注册 + 登录
      3. 解析 X-Client-UA → 计算 device_id → 注册设备
      4. 创建 session → 返回 token + is_new
    """
    # 登录必须具有可复算的设备指纹，否则后续请求无法完成设备校验。
    ua_profile = request.state.ctx.ua_profile
    if (
        ua_profile is None
        or not ua_profile.raw_ua
        or not ua_profile.platform
        or not ua_profile.screen
    ):
        return EmptyFailedResponse.from_error(
            code=ErrorCode.VALIDATION.PARAM_FORMAT,
            error_msg=t(I18nKey.ACCOUNT_DEVICE_INFO_INVALID),
        )

    # 1. 登录或自动注册
    try:
        user_id, is_new = await run_in_pool(
            get_database_pool(),
            AccountService.login_or_register,
            body.phone,
            body.password,
            body.name,
            _generate_default_nickname(),
        )
    except ValueError as e:
        if str(e) == "PHONE_PASSWORD_MISMATCH":
            return EmptyFailedResponse.from_error(
                code=ErrorCode.ACCOUNT.PHONE_PASSWORD_MISMATCH,
                error_msg=t(I18nKey.ACCOUNT_PHONE_PASSWORD_MISMATCH),
            )
        if str(e) == "NAME_REQUIRED":
            return EmptyFailedResponse.from_error(
                code=ErrorCode.VALIDATION.PARAM_FORMAT,
                error_msg=t(I18nKey.ACCOUNT_NAME_REQUIRED),
            )
        raise

    # 2. 从 ctx 获取 UA → 计算设备指纹
    device_id = compute_device_id(ua_profile)
    ua_hash = compute_ua_hash(ua_profile)

    # 3. 注册设备（设备身份独立，不绑定 phone）
    AccountService.register_device(
        device_id=device_id,
        ua_hash=ua_hash,
        raw_ua=ua_profile.raw_ua,
    )

    # 4. 创建会话（原子操作：过期该设备旧会话 + 插入新会话）
    token = AccountService.create_session(user_id, device_id)

    action = "注册+登录" if is_new else "登录"
    logger.info(
        "%s完成 | phone=%s device_id=%s",
        action,
        _mask_phone(body.phone),
        device_id[:12] + "..." if device_id else "",
    )

    return BaseSuccessResponse[TokenResponseData](
        code=ErrorCode.OK,
        data=BaseBizSuccessData(
            result=TokenResponseData(
                token=token,
                is_new=is_new,
            )
        ),
    )


@router.post("/logout/v1", response_model=EmptySuccessResponse)
@limiter.limit("20/minute")
async def logout(request: Request):
    """退出当前设备，立即撤销其会话 token。"""
    await run_in_pool(
        get_database_pool(),
        AccountService.revoke_session,
        request.state.client.session_id,
    )
    return EmptySuccessResponse(code=ErrorCode.OK)


@router.get(
    "/profile/get/v1",
    response_model=(BaseSuccessResponse[ProfileResponseData] | EmptyFailedResponse),
)
@limiter.limit("20/minute")
async def get_profile(request: Request):
    """
    获取当前用户资料（需认证，token 由 AuthMiddleware 校验）。

    从请求上下文提取 token → 查询用户资料。
    路径独立于 update：GET 无 body，命中加密白名单明文放行。
    """
    client = request.state.client
    user = AccountService.get_user_profile(client.user_id)
    if user is None:
        return EmptyFailedResponse.from_error(
            code=ErrorCode.AUTH.INVALID_SESSION,
            error_msg=t(I18nKey.ACCOUNT_USER_NOT_FOUND),
        )

    return BaseSuccessResponse[ProfileResponseData](
        code=ErrorCode.OK,
        data=BaseBizSuccessData(
            result=ProfileResponseData(
                user_name=user.user_name,
                nickname=user.nickname,
                user_id=user.user_id,
            )
        ),
    )


@router.post(
    "/profile/update/v1",
    response_model=(
        BaseSuccessResponse[UpdateProfileResponseData] | EmptyFailedResponse
    ),
)
@limiter.limit("20/minute")
async def update_profile(body: UpdateProfileRequest, request: Request):
    """
    更新当前用户昵称（需认证，token 由 AuthMiddleware 校验）。

    从请求上下文提取 token → 更新 users 表 nickname 字段。
    路径独立于 get：POST 携带 body，必须走加密通道。
    """
    client = request.state.client
    nickname = body.nickname
    updated = AccountService.update_user_nickname(client.user_id, nickname)
    if not updated:
        return EmptyFailedResponse.from_error(
            code=ErrorCode.AUTH.INVALID_SESSION,
            error_msg=t(I18nKey.ACCOUNT_USER_NOT_FOUND),
        )

    logger.info("用户资料已更新 | user_id=%s nickname=%s", client.user_id, nickname)

    return BaseSuccessResponse[UpdateProfileResponseData](
        code=ErrorCode.OK,
        data=BaseBizSuccessData(result=UpdateProfileResponseData(nickname=nickname)),
    )


def _mask_phone(phone: str) -> str:
    """手机号脱敏：+8613800138000 → +86***38000"""
    if len(phone) > 4:
        return phone[:3] + "***" + phone[-4:]
    return "***"


def _generate_default_nickname() -> str:
    """生成首次注册用户的默认昵称。"""
    return f"用户_{secrets.token_hex(2).upper()}"
