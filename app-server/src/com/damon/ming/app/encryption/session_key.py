"""解密后的客户端会话密钥数据模型。"""

from dataclasses import dataclass, field

from src.com.damon.ming.utils.time import now


def _now_timestamp() -> float:
    """获取当前 UTC Unix 时间戳。"""
    return now().timestamp()


@dataclass(kw_only=True)
class DecryptedSessionKey:
    """已解密的 AES 会话密钥及其有效期、使用时间。"""

    key_id: str
    aes_key: bytes
    ttl_seconds: int
    created_at: float = field(default_factory=_now_timestamp)
    last_used_at: float = field(default_factory=_now_timestamp)

    @property
    def is_expired(self) -> bool:
        return (_now_timestamp() - self.created_at) > self.ttl_seconds

    def touch(self) -> None:
        self.last_used_at = _now_timestamp()
