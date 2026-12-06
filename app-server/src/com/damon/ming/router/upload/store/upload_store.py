# app-server/src/com/damon/ming/router/upload/store/upload_store.py
"""上传操作审计记录持久化。"""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from src.com.damon.ming.app.tables.account_tables import users
from src.com.damon.ming.app.tables.upload_tables import upload_records
from src.com.damon.ming.db import get_default_db
from src.com.damon.ming.log import pin

logger = pin("upload.store")


@dataclass(frozen=True, kw_only=True)
class ProcessingUploadRecord:
    """上传恢复流程使用的上传记录。"""

    file_id: str
    file_sha256: str | None
    file_path: str | None


@dataclass(frozen=True, kw_only=True)
class UserSummaryUploadRecord:
    """文件总体摘要使用的来源文件信息。"""

    file_path: str
    file_sha256: str | None


@dataclass(frozen=True, kw_only=True)
class IndexedUploadRecord:
    """已入库文件的所有权和磁盘位置。"""

    file_id: str
    user_id: int
    file_path: str


@dataclass(frozen=True, kw_only=True)
class IndexedUploadDownloadRecord(IndexedUploadRecord):
    """已入库文件下载所需信息。"""

    user_name: str


@dataclass(frozen=True, kw_only=True)
class UploaderInfo:
    """文件来源上传者信息。"""

    user_id: int
    user_name: str


@dataclass(frozen=True, kw_only=True)
class FileOwnership:
    """文件所有权映射值，用于知识库目录展示。"""

    owner_id: int
    file_id: str
    file_sha256: str | None


def get_indexed_file_uploaders(file_ids: list[str]) -> dict[str, UploaderInfo]:
    """批量读取已索引文件的上传者 user_id 和注册姓名。"""
    unique_file_ids = list(dict.fromkeys(file_id for file_id in file_ids if file_id))
    if not unique_file_ids:
        return {}

    try:
        with get_default_db().engine.connect() as conn:
            rows = (
                conn.execute(
                    select(
                        upload_records.c.file_id,
                        upload_records.c.user_id,
                        users.c.user_name,
                    )
                    .select_from(
                        upload_records.join(
                            users, upload_records.c.user_id == users.c.user_id
                        )
                    )
                    .where(
                        upload_records.c.file_id.in_(unique_file_ids),
                        upload_records.c.status == "indexed",
                    )
                )
                .mappings()
                .all()
            )
        return {
            row["file_id"]: UploaderInfo(
                user_id=row["user_id"],
                user_name=row["user_name"],
            )
            for row in rows
        }
    except Exception as exc:
        logger.warning(
            "批量查询来源上传者失败 | file_count=%d | error=%s",
            len(unique_file_ids),
            exc,
        )
        return {}


def get_indexed_file_ownership_map() -> dict[str, FileOwnership]:
    """查询已入库文件的所有权信息，按文件路径索引。"""
    try:
        with get_default_db().engine.connect() as conn:
            rows = (
                conn.execute(
                    select(
                        upload_records.c.file_path,
                        upload_records.c.user_id,
                        upload_records.c.file_id,
                        upload_records.c.file_sha256,
                    ).where(upload_records.c.status == "indexed")
                )
                .mappings()
                .all()
            )
        return {
            row["file_path"]: FileOwnership(
                owner_id=row["user_id"],
                file_id=row["file_id"],
                file_sha256=row["file_sha256"],
            )
            for row in rows
            if row["file_path"]
        }
    except Exception:
        return {}


def get_user_summary_upload_records(user_id: int) -> list[UserSummaryUploadRecord]:
    """读取当前用户可用于摘要的已入库文件记录。"""
    with get_default_db().engine.connect() as conn:
        rows = (
            conn.execute(
                select(
                    upload_records.c.file_path,
                    upload_records.c.file_sha256,
                )
                .where(
                    upload_records.c.user_id == user_id,
                    upload_records.c.status.in_(["indexed", "duplicate"]),
                    upload_records.c.file_path.is_not(None),
                )
                .order_by(upload_records.c.created_at.asc())
            )
            .mappings()
            .all()
        )
    return [UserSummaryUploadRecord(**row) for row in rows]


def get_indexed_upload_record(file_id: str) -> IndexedUploadRecord | None:
    """读取已入库文件记录，用于所有权校验后删除。"""
    with get_default_db().engine.connect() as conn:
        row = (
            conn.execute(
                select(
                    upload_records.c.file_id,
                    upload_records.c.user_id,
                    upload_records.c.file_path,
                ).where(
                    upload_records.c.file_id == file_id,
                    upload_records.c.status == "indexed",
                )
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    return IndexedUploadRecord(**row)


def get_indexed_upload_download_record(
    file_id: str,
) -> IndexedUploadDownloadRecord | None:
    """读取已入库文件下载信息和上传者姓名。"""
    with get_default_db().engine.connect() as conn:
        row = (
            conn.execute(
                select(
                    upload_records.c.file_id,
                    upload_records.c.user_id,
                    upload_records.c.file_path,
                    users.c.user_name,
                )
                .select_from(
                    upload_records.join(
                        users, upload_records.c.user_id == users.c.user_id
                    )
                )
                .where(
                    upload_records.c.file_id == file_id,
                    upload_records.c.status == "indexed",
                )
            )
            .mappings()
            .first()
        )
    if row is None:
        return None
    return IndexedUploadDownloadRecord(**row)


def create_upload_records(records: list[dict]) -> None:
    """批量创建 processing 审计记录；整批失败时不应开始文件写入。"""
    if not records:
        return
    try:
        get_default_db().execute(
            pg_insert(upload_records)
            .values(records)
            .on_conflict_do_nothing(index_elements=[upload_records.c.file_id]),
            commit=True,
        )
    except Exception as exc:
        logger.error("创建上传审计记录失败 | count=%d | error=%s", len(records), exc)
        raise


def update_upload_record(
    file_id: str,
    *,
    status: str | None = None,
    file_sha256: str | None = None,
    file_path: str | None = None,
    error_stage: str | None = None,
    error_msg: str | None = None,
    finished: bool = False,
) -> None:
    """更新上传审计状态；finished=True 表示本次操作已到终态。"""
    values: dict = {}
    if status is not None:
        values["status"] = status
    if file_sha256 is not None:
        values["file_sha256"] = file_sha256
    if file_path is not None:
        values["file_path"] = file_path
    if error_stage is not None:
        values["error_stage"] = error_stage
    if error_msg is not None:
        values["error_msg"] = error_msg[:4000]
    if finished:
        values["completed_at"] = datetime.now(tz=UTC)
    if not values:
        return

    try:
        result = get_default_db().execute(
            update(upload_records)
            .where(upload_records.c.file_id == file_id)
            .values(**values),
            commit=True,
        )
        if result == 0:
            raise RuntimeError(f"上传审计记录不存在 | file_id={file_id}")
    except Exception as exc:
        logger.error(
            "更新上传审计记录失败 | file_id=%s | status=%s | error=%s",
            file_id[:16],
            status,
            exc,
        )
        raise


def get_processing_upload_records() -> list[ProcessingUploadRecord] | None:
    """读取未到终态的上传记录；查询失败返回 None，禁止据此清理磁盘文件。"""
    try:
        with get_default_db().engine.connect() as conn:
            rows = (
                conn.execute(
                    select(
                        upload_records.c.file_id,
                        upload_records.c.file_sha256,
                        upload_records.c.file_path,
                    ).where(upload_records.c.status == "processing")
                )
                .mappings()
                .all()
            )
        return [
            ProcessingUploadRecord(
                file_id=row["file_id"],
                file_sha256=row["file_sha256"],
                file_path=row["file_path"],
            )
            for row in rows
        ]
    except Exception as exc:
        logger.error("查询未完成上传审计记录失败 | error=%s", exc)
        return None
