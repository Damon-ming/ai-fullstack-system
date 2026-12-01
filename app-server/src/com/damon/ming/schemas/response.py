from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")
F = TypeVar("F")


class BaseBizSuccessData(BaseModel, Generic[T]):
    """成功响应 data 部分：统一包装公共字段与具体业务 result。"""

    result: T | None = None


class BaseBizFailedData(BaseModel, Generic[F]):
    """失败响应 data 部分：统一包装公共错误信息与可选业务 result。"""

    error_msg: str = Field(..., description="全局错误描述")
    result: F | None = None


class BaseSuccessResponse(BaseModel, Generic[T]):
    """全局统一成功响应结构 (code: 100000000)"""

    code: int = Field(100000000, description="业务状态码")
    data: BaseBizSuccessData[T] | None = Field(None, description="成功业务数据")


class EmptySuccessResponse(BaseSuccessResponse[None]):
    """没有业务结果的成功响应，data.result 固定为 null。"""

    data: BaseBizSuccessData[None] = Field(
        default_factory=lambda: BaseBizSuccessData[None]()
    )


class BaseFailedResponse(BaseModel, Generic[F]):
    """全局统一失败响应结构 (code: 200000000+)"""

    code: int = Field(200000000, description="业务状态码")
    data: BaseBizFailedData[F] | None = Field(None, description="失败业务数据")


class EmptyFailedResponse(BaseFailedResponse[None]):
    """没有额外业务结果的失败响应。"""

    data: BaseBizFailedData[None]

    @classmethod
    def from_error(cls, code: int, error_msg: str) -> "EmptyFailedResponse":
        """用错误码和公共错误文案构造无业务结果的失败响应。"""
        return cls(
            code=code,
            data=BaseBizFailedData[None](error_msg=error_msg),
        )
