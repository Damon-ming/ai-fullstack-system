# app-server/src/com/damon/ming/db/db_connection.py
"""
数据库连接管理 —— SQLAlchemy 引擎 + 连接池 + 自动重连 + SQL 执行工具。

设计：
  - 使用 SQLAlchemy create_engine（自动管理连接池 QueuePool）
  - 支持 PostgreSQL / MySQL / SQLite 等多后端（通过 URL 自动识别驱动）
  - 原生 SQL 通过 text() 执行，可灵活使用各数据库特有语法（如 pgvector 的 <=>、::vector）
  - 对 %s 占位符（psycopg2/MySQL 风格）自动转为 SQLAlchemy :name 风格，业务层 SQL 零改动
  - 无业务语义，只负责"拿连接 → 执行 → 释放"
  - 连接失败自动重试（可配置重试次数和间隔）
"""

import time
from collections.abc import Callable
from typing import Any, Literal, TypeVar

from sqlalchemy import text
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as SqlTimeoutError
from sqlalchemy.sql import Executable
from src.com.damon.ming.db.db_config import DbConfig
from src.com.damon.ming.db.errors import DatabaseError
from src.com.damon.ming.log import pin

logger = pin("db.connection")
_T = TypeVar("_T")


class DbConnection:
    """线程安全的通用数据库连接管理器（基于 SQLAlchemy）。

    支持通过同一套 API 操作 PostgreSQL / MySQL / SQLite 等，
    上层业务 SQL 无需改动（pgvector 等特殊语法通过 text() 原生执行）。

    用法：
      db = DbConnection(db_config)  # db_config 由上层配置加载器构造
      db.initialize()

      rows = db.fetch_all("SELECT * FROM users WHERE id = %s", (user_id,))
      db.execute("INSERT INTO users (name) VALUES (%s)", (name,))
    """

    def __init__(self, config: DbConfig):
        self._config = config
        self._engine = None

    def initialize(self) -> None:
        """初始化 SQLAlchemy 引擎（连接池）。应用启动时调用一次。"""
        try:
            from sqlalchemy import create_engine, text

            url = self._config.get_sqlalchemy_url()
            kwargs = self._config.get_engine_kwargs()
            self._engine = create_engine(url, **kwargs)

            # 测试连接
            with self._engine.connect() as conn:
                conn.execute(text("SELECT 1"))
                conn.commit()

            logger.info(
                "数据库引擎初始化完成 | dialect=%s | url=%s | pool=%d+%d",
                self._config.dialect,
                _mask_url(url),
                self._config.pool_size,
                self._config.max_overflow,
            )
        except ImportError:
            raise DatabaseError("SQLAlchemy 未安装：pip install sqlalchemy")
        except Exception as e:
            logger.error("数据库引擎初始化失败: %s", e)
            raise

    def close(self) -> None:
        """关闭引擎，释放所有连接。应用退出时调用。"""
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
            logger.info("数据库引擎已关闭")

    def execute(
        self,
        sql: str | Executable,
        params: tuple | dict | None = None,
        *,
        commit: bool = True,
        fetch: bool = False,
        retry: int | None = None,
    ) -> list[tuple] | int | None:
        """执行 SQL 字符串或 SQLAlchemy Core 语句，保留统一重试和连接释放。

        支持原生 SQL 任意语法（如 pgvector 的 ::vector、<=> 操作符），
        SQLAlchemy 的 text() 会将其原样下发到数据库。
        对 %s 占位符自动转换，业务层无需修改 SQL。

        参数：
          sql:    SQL 字符串（%s 或 :param 占位）或 SQLAlchemy Core 可执行语句
          params: 原生 SQL 支持元组/列表/字典，Core 语句使用字典或内部绑定值
          commit: 是否自动 commit（SELECT 用 False，INSERT/UPDATE 用 True）
          fetch:  是否返回查询结果（SELECT 用 True）
          retry:  连接失败时的重试次数（省略则用 DbConfig.retry_count）

        返回：
          fetch=True 时返回 tuple 行列表，否则返回驱动提供的影响行数
        """
        if self._engine is None:
            raise DatabaseError("DbConnection 未初始化。请先调用 initialize()。")

        retry = retry if retry is not None else self._config.retry_count
        backoff = self._config.backoff_seconds

        # 转换 %s 占位符为 SQLAlchemy 命名参数
        statement, converted_params = _prepare_statement(sql, params)

        last_error = None
        for attempt in range(retry):
            try:
                with self._engine.connect() as conn:
                    result = conn.execute(statement, converted_params or {})
                    if commit:
                        conn.commit()
                    if fetch:
                        return [tuple(row) for row in result.fetchall()]
                    return result.rowcount
            except Exception as e:
                last_error = e
                logger.warning(
                    "SQL 执行失败 (尝试 %d/%d): %s",
                    attempt + 1,
                    retry,
                    e,
                )
                time.sleep(backoff * (attempt + 1))

        logger.error("SQL 执行最终失败 (已重试 %d 次): %s", retry, last_error)
        raise last_error

    def fetch_all(
        self,
        sql: str | Executable,
        params: tuple | dict | None = None,
        *,
        retry: int | None = None,
    ) -> list[RowMapping]:
        """执行查询并返回字段名可访问的全部结果行。"""
        return self._fetch(sql, params, mode="all", retry=retry)

    def fetch_one(
        self,
        sql: str | Executable,
        params: tuple | dict | None = None,
        *,
        retry: int | None = None,
    ) -> RowMapping | None:
        """执行查询并返回第一行；没有结果时返回 None。"""
        return self._fetch(sql, params, mode="one", retry=retry)

    def scalar(
        self,
        sql: str | Executable,
        params: tuple | dict | None = None,
        *,
        retry: int | None = None,
    ) -> Any:
        """执行查询并返回唯一标量；没有结果时返回 None。"""
        return self._fetch(sql, params, mode="scalar", retry=retry)

    def _fetch(
        self,
        sql: str | Executable,
        params: tuple | dict | None,
        *,
        mode: Literal["all", "one", "scalar"],
        retry: int | None,
    ) -> Any:
        if self._engine is None:
            raise DatabaseError("DbConnection 未初始化。请先调用 initialize()。")

        retry = retry if retry is not None else self._config.retry_count
        statement, converted_params = _prepare_statement(sql, params)
        last_error = None
        for attempt in range(retry):
            try:
                with self._engine.connect() as conn:
                    result = conn.execute(statement, converted_params or {})
                    if mode == "all":
                        return list(result.mappings().all())
                    if mode == "one":
                        return result.mappings().first()
                    return result.scalar_one_or_none()
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "SQL 查询失败 (尝试 %d/%d): %s",
                    attempt + 1,
                    retry,
                    exc,
                )
                time.sleep(self._config.backoff_seconds * (attempt + 1))

        logger.error("SQL 查询最终失败 (已重试 %d 次): %s", retry, last_error)
        raise last_error

    def execute_many(
        self,
        sql: str | Executable,
        params_list: list[tuple | dict],
        *,
        commit: bool = True,
        retry: int | None = None,
    ) -> None:
        """批量执行同一条 SQL（不同参数）。"""
        if self._engine is None:
            raise DatabaseError("DbConnection 未初始化。请先调用 initialize()。")

        retry = retry if retry is not None else self._config.retry_count
        backoff = self._config.backoff_seconds

        last_error = None
        for attempt in range(retry):
            try:
                with self._engine.connect() as conn:
                    for params in params_list:
                        statement, converted_params = _prepare_statement(sql, params)
                        conn.execute(statement, converted_params or {})
                    if commit:
                        conn.commit()
                    return
            except Exception as e:
                last_error = e
                logger.warning(
                    "SQL 批量执行失败 (尝试 %d/%d): %s",
                    attempt + 1,
                    retry,
                    e,
                )
                time.sleep(backoff * (attempt + 1))

        raise last_error

    def run_transaction(
        self,
        operation: Callable[[Connection], _T],
        *,
        retry_on_error: bool,
        label: str,
    ) -> _T:
        """执行完整事务，由 retry_on_error 显式决定是否开启重试。

        开启时仅重试 OperationalError、InterfaceError 和 SQLAlchemy TimeoutError。
        其他异常直接抛出；关闭时所有异常都直接抛出。
        每次尝试独立获取和释放连接，由 transaction() 管理提交及回滚。
        尝试次数和线性退避时间使用 DbConfig；最后一次失败直接抛出原异常。
        启用重试时，调用方必须保证整个 operation 可重复执行，尤其是提交结果不确定时。
        """
        attempts = max(1, self.retry_count) if retry_on_error else 1
        attempt = 1
        while True:
            try:
                with self.transaction() as conn:
                    return operation(conn)
            except (OperationalError, InterfaceError, SqlTimeoutError):
                if not retry_on_error:
                    raise
                if attempt >= attempts:
                    logger.error(
                        "数据库事务最终失败 | operation=%s | attempts=%s",
                        label,
                        attempts,
                    )
                    raise
                delay = self.backoff_seconds * attempt
                logger.warning(
                    "数据库事务失败，将重试 | operation=%s | attempt=%s/%s | delay=%s",
                    label,
                    attempt,
                    attempts,
                    delay,
                )
                time.sleep(delay)
                attempt += 1

    def transaction(self):
        """获取一个事务上下文管理器。

        用法：
          from sqlalchemy import text
          with db.transaction() as conn:
              conn.execute(text("INSERT INTO ... VALUES (:p0)"), {"p0": value})
              conn.execute(text("UPDATE ... SET ... WHERE ..."), {"p0": v1, "p1": v2})
          # 退出时自动 commit，异常时自动 rollback

        也可对 %s 占位符使用 execute 转换：
          with db.transaction() as conn:
              sql, params = _convert_placeholders("UPDATE ... SET x = %s WHERE y = %s", (x, y))
              conn.execute(text(sql), params)
        """
        return _TransactionContext(self)

    @property
    def engine(self):
        """暴露 SQLAlchemy 原生引擎，供需要直接操作的场景（如 pgvector_store）。"""
        return self._engine

    @property
    def retry_count(self) -> int:
        """连接失败重试次数（来自 DbConfig，与 execute() 口径一致）。"""
        return self._config.retry_count

    @property
    def backoff_seconds(self) -> float:
        """重试退避基础秒数（来自 DbConfig，与 execute() 口径一致）。"""
        return self._config.backoff_seconds


class _TransactionContext:
    """事务上下文管理器。"""

    def __init__(self, db: DbConnection):
        self._db = db
        self.conn = None

    def __enter__(self):
        if self._db._engine is None:
            raise DatabaseError("DbConnection 未初始化")
        self.conn = self._db._engine.connect()
        try:
            self._txn = self.conn.begin()
        except Exception:
            # __enter__ 抛出时 Python 不会调用 __exit__；必须主动归还连接。
            self.conn.close()
            self.conn = None
            raise
        return self.conn

    def __exit__(self, exc_type, _, __):
        try:
            if exc_type is None:
                self._txn.commit()
            else:
                self._txn.rollback()
        finally:
            self.conn.close()
        return False


# ---------------------------------------------------------------------------
# 模块级便捷函数（使用全局默认实例）
# ---------------------------------------------------------------------------

_default_db: DbConnection | None = None


def get_default_db() -> DbConnection:
    """获取全局默认数据库连接。

    set_default_db 在 lifespan 启动阶段调用一次（早于任何请求），
    多 worker 场景下各进程独立初始化，无跨进程竞争。
    """
    if _default_db is None:
        raise DatabaseError("默认数据库未初始化。请先调用 set_default_db()。")
    return _default_db


def set_default_db(db: DbConnection) -> None:
    """设置全局默认数据库连接（在 lifespan 中调用一次）。"""
    global _default_db
    _default_db = db


def query(sql: str | Executable, params: tuple | dict | None = None) -> list[tuple]:
    """用默认连接执行查询，返回结果列表。"""
    return get_default_db().execute(sql, params, commit=False, fetch=True)


def fetch_all(
    sql: str | Executable, params: tuple | dict | None = None
) -> list[RowMapping]:
    """用默认连接查询全部结果，行可通过列名访问。"""
    return get_default_db().fetch_all(sql, params)


def fetch_one(
    sql: str | Executable, params: tuple | dict | None = None
) -> RowMapping | None:
    """用默认连接查询第一行，行可通过列名访问。"""
    return get_default_db().fetch_one(sql, params)


def scalar(sql: str | Executable, params: tuple | dict | None = None) -> Any:
    """用默认连接查询唯一标量。"""
    return get_default_db().scalar(sql, params)


def execute(sql: str | Executable, params: tuple | dict | None = None) -> None:
    """用默认连接执行写操作。"""
    get_default_db().execute(sql, params, commit=True, fetch=False)


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _prepare_statement(
    sql: str | Executable, params: tuple | dict | None
) -> tuple[Executable, dict | None]:
    """原生 SQL 保留占位符转换；Core 语句直接执行，外部参数必须为字典。"""
    if isinstance(sql, str):
        converted_sql, converted_params = _convert_placeholders(sql, params)
        return text(converted_sql), converted_params
    if not isinstance(sql, Executable):
        raise TypeError("sql 必须是 SQL 字符串或 SQLAlchemy 可执行语句")
    if params is not None and not isinstance(params, dict):
        raise TypeError("SQLAlchemy Core 语句参数必须是字典")
    return sql, params


def _convert_placeholders(
    sql: str, params: tuple | dict | None
) -> tuple[str, dict | None]:
    """将 SQL 中的 %s 占位符转换为 SQLAlchemy 命名参数。

    转换规则：
      - 无 params 或 params 为 dict → 原样返回（假定已用 :name 风格）
      - params 为 tuple/list → 将第 N 个 %s 替换为 :pN
    """
    if params is None:
        return sql, None

    if isinstance(params, dict):
        # 已经是 dict，假定 SQL 用 :name 占位符
        return sql, params

    # tuple / list → 转换 %s → :p0, :p1, ...
    if not isinstance(params, (tuple, list)):
        params = (params,)

    # 编程错误（占位符与参数数量不匹配）直接抛异常，不进入 retry 循环
    placeholder_count = sql.count("%s")
    if placeholder_count != len(params):
        raise ValueError(
            "SQL 占位符数量与参数数量不匹配: "
            f"%s_count={placeholder_count}, params_len={len(params)}"
        )

    converted_params = {}
    parts = []
    param_index = 0
    i = 0
    sql_len = len(sql)
    while i < sql_len:
        if sql[i] == "%" and i + 1 < sql_len and sql[i + 1] == "s":
            parts.append(f":p{param_index}")
            converted_params[f"p{param_index}"] = params[param_index]  # type: ignore
            param_index += 1
            i += 2
        else:
            parts.append(sql[i])
            i += 1

    return "".join(parts), converted_params


def _mask_url(url: str) -> str:
    """脱敏 URL 中的密码部分（用于日志）。

    脱敏失败时返回占位符而非原始 URL，避免密码明文泄漏到日志。
    """
    try:
        from urllib.parse import urlparse, urlunparse

        parsed = urlparse(url)
        if parsed.password:
            masked = parsed._replace(
                netloc=f"{parsed.username}:***@{parsed.hostname}:{parsed.port}"
            )
            return urlunparse(masked)
        return url
    except Exception as e:
        logger.debug("URL 脱敏失败，已隐藏原始 URL | error=%s", e)
        return "<unprintable-url>"
