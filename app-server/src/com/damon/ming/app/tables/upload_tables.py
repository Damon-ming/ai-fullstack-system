# app-server/src/com/damon/ming/app/tables/upload_tables.py
"""
上传文件审计表 —— upload_records。

每条记录对应一次文件上传事件（file_id 维度），
用于审计追溯（谁、何时、哪台设备上传了什么）。
向量库按 file_sha256 去重，审计表按 file_id 记录每次上传。
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Table, Text
from sqlalchemy.engine import Connection
from src.com.damon.ming.app.tables.base import _NOW, metadata

# ---------------------------------------------------------------------------
# upload_records 表
# ---------------------------------------------------------------------------

upload_records = Table(
    "upload_records",
    metadata,
    Column("file_id", String(64), primary_key=True),
    Column("file_sha256", String(64), nullable=True),
    Column("file_path", String(512), nullable=True),
    Column("file_name", String(512), nullable=False),
    Column("file_size", String(20), nullable=False, default="0"),
    Column(
        "user_id",
        Integer,
        ForeignKey("users.user_id", onupdate="CASCADE"),
        nullable=False,
    ),
    Column("device_id", String(64), nullable=False, server_default=""),
    Column("status", String(24), nullable=False, server_default="processing"),
    Column("error_stage", String(64), nullable=True),
    Column("error_msg", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=_NOW),
    Column("completed_at", DateTime(timezone=True), nullable=True),
)

_UPLOAD_INDEX_DDL = [
    "CREATE INDEX IF NOT EXISTS idx_upload_sha ON upload_records (file_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_upload_user ON upload_records (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_upload_status ON upload_records (status)",
]

def create_upload_indexes(conn: Connection) -> None:
    """在统一建表事务内创建上传审计索引（幂等）。"""
    for ddl in _UPLOAD_INDEX_DDL:
        conn.exec_driver_sql(ddl)
