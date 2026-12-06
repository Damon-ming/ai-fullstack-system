"""账号接口请求模型。"""

import re

from pydantic import Field, field_validator
from src.com.damon.ming.schemas.request import BaseBizRequest

_PASSWORD_PATTERN = re.compile(r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[._]).{8,64}$")


def _validate_password(value: str) -> str:
    """校验密码强度：≥8 位，含大小写字母、数字、. 或 _ 至少一个。"""
    if not _PASSWORD_PATTERN.match(value):
        raise ValueError(
            "密码至少 8 位，需同时包含大写字母、小写字母、数字，以及 . 或 _ 中至少一个"
        )
    return value


class LoginRequest(BaseBizRequest):
    """登录请求体。"""

    phone: str = Field(
        ...,
        pattern=r"^\+?[0-9]{6,20}$",
        description="手机号（含区号），6-20 位数字，可选 + 前缀。如 +8613800138000",
        examples=["+8613800138000"],
    )
    password: str = Field(
        ...,
        description="登录密码：≥8 位，含大小写字母、数字、. 或 _ 至少一个",
        examples=["Abc123_456"],
    )
    name: str | None = Field(
        None,
        max_length=64,
        description="首次注册必填的姓名；已有账号登录可省略",
    )

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return _validate_password(value)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("姓名不能为空")
        return value


class UpdateProfileRequest(BaseBizRequest):
    """昵称更新请求；用户编号不接受客户端修改。"""

    nickname: str = Field(..., min_length=1, max_length=64, description="新昵称")

    @field_validator("nickname")
    @classmethod
    def _check_nickname(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("昵称不能为空")
        return value
