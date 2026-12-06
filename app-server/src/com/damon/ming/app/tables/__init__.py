# app-server/src/com/damon/ming/app/tables/__init__.py
"""
表定义聚合入口 —— 各业务模块的表定义汇总。

结构：
  base.py           共享 MetaData 实例 + _NOW
  account_tables.py    账号体系表（users / devices / sessions）
  encryption_tables.py 加密体系表（encryption_sessions）
  history_tables.py    对话历史表（history_conversations / history_turns）
  upload_tables.py     上传记录表（upload_records）
  __init__.py       在单个事务中执行建表和各模块索引 DDL

使用方式：
  from src.com.damon.ming.app.tables import create_all_tables, metadata
  create_all_tables(db_conn)
"""

from src.com.damon.ming.app.tables.account_tables import create_account_indexes
from src.com.damon.ming.app.tables.base import metadata
from src.com.damon.ming.app.tables.encryption_tables import create_encryption_indexes
from src.com.damon.ming.app.tables.history_tables import create_history_indexes
from src.com.damon.ming.app.tables.upload_tables import create_upload_indexes


def create_all_tables(db_conn) -> None:
    """在同一事务内创建全部表和索引；失败时整体回滚。"""
    with db_conn.engine.begin() as conn:
        metadata.create_all(conn)
        create_account_indexes(conn)
        create_encryption_indexes(conn)
        create_history_indexes(conn)
        create_upload_indexes(conn)
