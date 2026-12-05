# app-server/src/com/damon/ming/middleware/encryption/nonce.py
"""nonce 重放防护缓存。

由加密处理中间件创建一次并由处理链持有，整个应用生命周期内共享。

缓存键 = "session_key_id:nonce"，值 = 首次接收时间戳（秒）。
TTL 由 encryption-config.yaml 配置，过期即移除。
"""

import asyncio
import time
from collections import OrderedDict


class NonceCache:
    """nonce 新鲜度缓存：同一会话 + 同一 nonce 在 TTL 内只接受一次。"""

    def __init__(
        self,
        ttl_seconds: int,
        max_size: int,
        evict_ratio: float,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_size = max_size
        self._evict_ratio = evict_ratio
        self._cache: OrderedDict[str, float] = OrderedDict()
        self._lock: asyncio.Lock | None = None

    def _ensure_lock(self) -> asyncio.Lock:
        """惰性创建锁（首次请求时绑定到当前事件循环）。"""
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    async def check_and_store(self, session_key_id: str, nonce: str) -> bool:
        """检查 nonce 是否已使用过，未使用则记录。

        Returns:
            True  = nonce 新鲜，可以继续
            False = nonce 已存在（重放），拒绝请求
        """
        cache_key = f"{session_key_id}:{nonce}"
        now = time.time()

        async with self._ensure_lock():
            if cache_key in self._cache:
                first_seen = self._cache[cache_key]
                if now - first_seen < self._ttl_seconds:
                    return False  # 重放命中
                # 已过期，移除后重新记录
                del self._cache[cache_key]

            self._cache[cache_key] = now
            self._cache.move_to_end(cache_key)

            if len(self._cache) > self._max_size:
                evict_count = max(1, int(self._max_size * self._evict_ratio))
                for _ in range(evict_count):
                    self._cache.popitem(last=False)

        return True
