# app-server/src/com/damon/ming/router/account/service/account_service.py
"""
账号体系 业务逻辑层 —— 跨模块调用入口。

集中账号业务操作，不把 users / devices / sessions 的表结构交给路由或调用方：
  - authenticate_token(token, device_id) 校验并续期设备会话
  - get_phone_by_user_id(user_id) 内部用户 ID → 手机号
"""

from src.com.damon.ming.log import pin
from src.com.damon.ming.router.account.store import account_store

logger = pin("account.service")


class AccountService:
    """账号业务服务；路由和跨模块调用统一通过此层访问存储。"""

    @staticmethod
    def login_or_register(
        phone: str, password: str, name: str | None, nickname: str
    ) -> tuple[int, bool]:
        return account_store.login_or_register(phone, password, name, nickname)

    @staticmethod
    def register_device(device_id: str, ua_hash: str, raw_ua: str = "") -> None:
        account_store.register_device(device_id, ua_hash, raw_ua)

    @staticmethod
    def create_session(user_id: int, device_id: str) -> str:
        return account_store.create_session(user_id, device_id)

    @staticmethod
    def revoke_session(session_id: str) -> None:
        account_store.revoke_session(session_id)

    @staticmethod
    def get_user_profile(user_id: int):
        return account_store.get_user_profile(user_id)

    @staticmethod
    def update_user_nickname(user_id: int, nickname: str) -> bool:
        return account_store.update_user_nickname(user_id, nickname)

    @staticmethod
    def authenticate_token(token: str, device_id: str) -> tuple[int, str] | None:
        return account_store.authenticate_token(token, device_id)

    @staticmethod
    def get_phone_by_user_id(user_id: int) -> str | None:
        """user_id → 手机号。"""
        return account_store.get_phone_by_user_id(user_id)

    @staticmethod
    def get_name_by_user_id(user_id: int) -> str | None:
        """user_id → 注册姓名。"""
        return account_store.get_name_by_user_id(user_id)
