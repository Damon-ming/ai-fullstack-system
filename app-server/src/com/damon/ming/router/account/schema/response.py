"""账号接口响应模型。"""

from pydantic import BaseModel, Field


class TokenResponseData(BaseModel):
    """Token 响应数据。"""

    token: str = Field(..., description="该设备的登录凭据，连续 7 天未使用则失效")
    is_new: bool = Field(
        False, description="本次是否为新注册用户（false = 已有用户登录）"
    )


class ProfileResponseData(BaseModel):
    """用户资料响应数据。"""

    user_id: int = Field(..., ge=100000, le=999999, description="六位用户编号")
    user_name: str = Field(..., description="首次注册时填写的姓名")
    nickname: str = Field(..., description="可修改的昵称")


class UpdateProfileResponseData(BaseModel):
    """昵称更新响应。"""

    nickname: str = Field(..., description="更新后的昵称")
