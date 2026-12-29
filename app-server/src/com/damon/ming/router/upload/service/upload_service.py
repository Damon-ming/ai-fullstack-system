# app-server/src/com/damon/ming/router/upload/service/upload_service.py

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import UploadFile

if TYPE_CHECKING:
    from src.com.damon.ming.ai.rag.rag_tool import RagChoreographer
from src.com.damon.ming.app.thread_pools import get_database_pool, run_in_pool
from src.com.damon.ming.i18n import t
from src.com.damon.ming.i18n.constants import I18nKey
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.upload.service.file_validator import (
    validate_upload_content,
)
from src.com.damon.ming.router.upload.service.upload_file_storage import (
    UploadFileStorage,
)
from src.com.damon.ming.router.upload.store.upload_enums import (
    UploadErrorStage,
    UploadStatus,
)
from src.com.damon.ming.router.upload.store.upload_store import (
    FileOwnership,
    IndexedUploadDownloadRecord,
    IndexedUploadRecord,
    UploaderInfo,
    UserSummaryUploadRecord,
    create_upload_records,
    update_upload_record,
)
from src.com.damon.ming.router.upload.store.upload_store import (
    get_indexed_file_ownership_map as query_indexed_file_ownership_map,
)
from src.com.damon.ming.router.upload.store.upload_store import (
    get_indexed_file_uploaders as query_indexed_file_uploaders,
)
from src.com.damon.ming.router.upload.store.upload_store import (
    get_indexed_upload_download_record as query_indexed_upload_download_record,
)
from src.com.damon.ming.router.upload.store.upload_store import (
    get_indexed_upload_record as query_indexed_upload_record,
)
from src.com.damon.ming.router.upload.store.upload_store import (
    get_user_summary_upload_records as query_user_summary_upload_records,
)
from src.com.damon.ming.security.digest import sha256_hex
from src.com.damon.ming.utils.time import now_iso
from src.com.damon.ming.utils.uuid import generate_uuid_hex

logger = pin("upload.service")
MIB = 1024 * 1024


class UploadService:
    """编排批量上传、向量入库、审计记录和失败回滚。"""

    @staticmethod
    async def get_indexed_file_uploaders(
        file_ids: list[str],
    ) -> dict[str, UploaderInfo]:
        """批量查询已入库文件的上传者信息，供外部业务组装文件引用。"""
        if not file_ids:
            return {}
        return await run_in_pool(
            get_database_pool(), query_indexed_file_uploaders, file_ids
        )

    @staticmethod
    async def get_indexed_file_ownership_map() -> dict[str, FileOwnership]:
        """读取已入库文件所有权映射，供知识库目录树展示。"""
        return await run_in_pool(get_database_pool(), query_indexed_file_ownership_map)

    @staticmethod
    async def get_user_files(user_id: int) -> list[UserSummaryUploadRecord]:
        """读取当前用户的已上传文件记录。"""
        return await run_in_pool(
            get_database_pool(), query_user_summary_upload_records, user_id
        )

    @staticmethod
    async def get_indexed_upload_record(file_id: str) -> IndexedUploadRecord | None:
        """读取已入库文件的所有权和磁盘位置。"""
        return await run_in_pool(
            get_database_pool(), query_indexed_upload_record, file_id
        )

    @staticmethod
    async def get_indexed_upload_download_record(
        file_id: str,
    ) -> IndexedUploadDownloadRecord | None:
        """读取已入库文件的下载信息。"""
        return await run_in_pool(
            get_database_pool(), query_indexed_upload_download_record, file_id
        )

    @staticmethod
    async def update_upload_record(file_id: str, **kwargs) -> None:
        """更新上传审计记录。"""
        await run_in_pool(get_database_pool(), update_upload_record, file_id, **kwargs)

    @staticmethod
    async def batch_save_files(
        file_list: list[UploadFile],
        upload_config,
        rag: RagChoreographer,
        user_id: int,
        user_name: str,
        device_id: str = "",
    ) -> dict:
        contexts = await _prepare_batch_contexts(file_list, user_id, device_id)
        await _validate_batch(contexts, upload_config)

        success_files: list[dict] = []
        duplicate_files: list[dict] = []
        failed_files: list[dict] = []
        allowed_exts = sorted(upload_config.allowed_types.keys())

        for ctx in contexts:
            status, record = await _process_single_file(
                ctx, upload_config, rag, user_id, user_name, device_id, allowed_exts
            )
            if status == "success":
                success_files.append(record)
            elif status == "duplicate":
                duplicate_files.append(record)
            else:
                failed_files.append(record)

        logger.info(
            "批量上传完成 | 总计=%d | 成功=%d | 重复=%d | 失败=%d",
            len(file_list),
            len(success_files),
            len(duplicate_files),
            len(failed_files),
        )
        return {
            "success_files": success_files,
            "duplicate_files": duplicate_files,
            "failed_files": failed_files,
        }


class AuditUpdateFailure(RuntimeError):
    """审计状态写入失败，上传数据需要补偿回滚。"""


# ---------------------------------------------------------------------------
# 批次编排辅助
# ---------------------------------------------------------------------------


async def _prepare_batch_contexts(
    file_list: list[UploadFile],
    user_id: int,
    device_id: str,
) -> list[dict]:
    """为每个文件分配 file_id，写入 processing 审计行，返回 contexts 列表。

    审计表不可用时直接抛异常，不开始任何磁盘或向量写入。
    """
    contexts = []
    audit_rows = []
    for file in file_list:
        file_name = Path(file.filename or "unnamed").name
        file_id = generate_uuid_hex()
        file_size = getattr(file, "size", None)
        contexts.append(
            {
                "file": file,
                "filename": file_name,
                "file_id": file_id,
                "file_size": file_size,
                "suffix": Path(file_name).suffix.lower(),
            }
        )
        audit_rows.append(
            {
                "file_id": file_id,
                "file_name": file_name,
                "file_size": str(file_size or 0),
                "user_id": user_id,
                "device_id": device_id[:64] if device_id else "",
                "status": UploadStatus.PROCESSING.value,
            }
        )
    await run_in_pool(get_database_pool(), create_upload_records, audit_rows)
    return contexts


async def _validate_batch(contexts: list[dict], upload_config) -> None:
    """校验批次级约束（文件数、总大小），失败时将所有文件标为 rejected 后 raise。"""
    if len(contexts) > upload_config.max_files_per_request:
        message = t(
            I18nKey.UPLOAD_TOO_MANY_FILES,
            max_files=str(upload_config.max_files_per_request),
            actual=str(len(contexts)),
        )
        await _finish_many(
            contexts,
            UploadStatus.REJECTED,
            UploadErrorStage.REQUEST_VALIDATION,
            message,
        )
        raise ValueError(message)

    file_sizes = [ctx["file_size"] for ctx in contexts]
    if any(size is None for size in file_sizes):
        message = "无法确认上传文件总大小"
        await _finish_many(
            contexts,
            UploadStatus.REJECTED,
            UploadErrorStage.REQUEST_VALIDATION,
            message,
        )
        raise ValueError(message)

    total_size = sum(file_sizes)
    if total_size > upload_config.max_total_upload_size:
        message = t(
            I18nKey.UPLOAD_TOTAL_SIZE_EXCEEDED,
            max_mb=str(upload_config.max_total_upload_size // MIB),
        )
        await _finish_many(
            contexts,
            UploadStatus.REJECTED,
            UploadErrorStage.REQUEST_VALIDATION,
            message,
        )
        raise ValueError(message)


async def _process_single_file(
    ctx: dict,
    upload_config,
    rag: RagChoreographer,
    user_id: int,
    user_name: str,
    device_id: str,
    allowed_exts: list[str],
) -> tuple[str, dict]:
    """处理单个文件的完整上传流程（校验 → 写盘 → 向量入库 → 审计）。

    返回 ("success" | "duplicate" | "failed", record_dict)。
    CancelledError 在补偿后透传，不会被吞。
    """
    file = ctx["file"]
    file_name = ctx["filename"]
    file_id = ctx["file_id"]
    file_size = ctx["file_size"]
    suffix = ctx["suffix"]
    file_sha256 = ""
    file_path: Path | None = None
    ingest_started = False
    vector_written = False
    repair = _DuplicatePathRepair()

    try:
        if not upload_config.is_type_allowed(suffix):
            message = t(
                I18nKey.UPLOAD_TYPE_REJECTED,
                suffix=suffix or t(I18nKey.UPLOAD_NO_EXTENSION),
                allowed=", ".join(allowed_exts),
            )
            await _finish_audit(
                file_id,
                UploadStatus.REJECTED,
                UploadErrorStage.TYPE_VALIDATION,
                message,
            )
            return "failed", {
                "filename": file_name,
                "file_size": file_size or 0,
                "file_sha256": "",
                "error": message,
            }

        max_size = upload_config.get_max_size_for_ext(suffix)
        if file_size > max_size:
            message = t(
                I18nKey.UPLOAD_SIZE_EXCEEDED,
                max_mb=str(max_size // MIB),
            )
            await _finish_audit(
                file_id,
                UploadStatus.REJECTED,
                UploadErrorStage.SIZE_VALIDATION,
                message,
            )
            return "failed", {
                "filename": file_name,
                "file_size": file_size,
                "file_sha256": "",
                "error": message,
            }

        chunks: list[bytes] = []
        while True:
            chunk = await file.read(MIB)
            if not chunk:
                break
            chunks.append(chunk)
        content = b"".join(chunks)

        try:
            validate_upload_content(suffix, content)
        except ValueError:
            message = t(I18nKey.UPLOAD_CONTENT_INVALID)
            await _finish_audit(
                file_id,
                UploadStatus.REJECTED,
                UploadErrorStage.CONTENT_VALIDATION,
                message,
            )
            return "failed", {
                "filename": file_name,
                "file_size": file_size,
                "file_sha256": "",
                "error": message,
            }

        file_sha256 = sha256_hex(content)
        file_path = UploadFileStorage.build_file_path(
            user_id,
            user_name,
            file_id,
            file_name,
            suffix,
        )
        resolved_path = str(file_path.resolve())
        await _update_audit(
            file_id,
            file_sha256=file_sha256,
            file_path=resolved_path,
        )

        logger.info(
            "收到用户上传文件 | user_id=%s | device=%s | filename=%s | size=%s | type=%s",
            user_id,
            device_id[:8] if device_id else "-",
            repr(file_name),
            len(content),
            suffix,
        )

        await UploadFileStorage.store_content(file_path, content)

        ingest_started = True
        index_result = await rag.index.ingest_files(
            [resolved_path],
            file_id=file_id,
            disk_file_at=now_iso(),
            file_name=file_name,
        )
        indexed_shas = {item["file_sha256"] for item in index_result["indexed"]}
        skipped_items = [
            item
            for item in index_result["skipped"]
            if item.get("file_sha256") == file_sha256
            or (
                item.get("file_sha256") is None
                and item.get("file_path") == resolved_path
            )
        ]

        if file_sha256 in indexed_shas:
            vector_written = True
            await _finish_audit(
                file_id,
                UploadStatus.INDEXED,
                file_sha256=file_sha256,
                file_path=resolved_path,
            )
            return "success", {"filename": file_name, "file_id": file_id}

        if skipped_items:
            skipped = skipped_items[0]
            reason = skipped.get("reason")
            if reason in {"empty", "parse_failed"}:
                message = t(I18nKey.UPLOAD_PARSE_FAILED, filename=file_name)
                if _rollback_file(file_path, file_id, None, delete_vectors=False):
                    try:
                        await _finish_audit(
                            file_id,
                            UploadStatus.FAILED,
                            UploadErrorStage.PARSE,
                            message,
                            file_sha256=file_sha256,
                            file_path=resolved_path,
                        )
                    except Exception:
                        logger.exception(
                            "解析失败后更新审计状态失败，保留 processing 状态 | id=%s",
                            file_id[:16],
                        )
                else:
                    logger.error(
                        "解析失败后清理磁盘文件未完成 | id=%s | filename=%s",
                        file_id[:16],
                        file_name,
                    )
                return "failed", {
                    "filename": file_name,
                    "file_size": file_size or 0,
                    "file_sha256": file_sha256,
                    "error": message,
                }

            audit_path = await _resolve_duplicate_upload(
                rag,
                file_sha256=file_sha256,
                resolved_path=resolved_path,
                file_path=file_path,
                skipped=skipped,
                repair=repair,
            )
            await _finish_audit(
                file_id,
                UploadStatus.DUPLICATE,
                file_sha256=file_sha256,
                file_path=audit_path,
            )
            return "duplicate", {
                "filename": file_name,
                "uploader_folder": Path(audit_path).parent.parent.name,
            }

        # 返回结果里既没有 indexed 项，也没有可识别的 skipped 项，让外层执行失败处理和磁盘回滚
        raise RuntimeError(t(I18nKey.UPLOAD_VECTOR_DB_ERROR))

    except asyncio.CancelledError:
        if repair.attempted:
            rollback_ok = await _restore_duplicate_path(
                rag, file_sha256, repair.old_path, file_path
            )
        else:
            rollback_ok = _rollback_file(
                file_path,
                file_id,
                rag if ingest_started else None,
                delete_vectors=ingest_started,
            )
        if rollback_ok:
            await _finish_audit_after_cancel(
                file_id, "cancelled", UploadErrorStage.REQUEST_CANCELLED
            )
        else:
            logger.error(
                "取消上传补偿未完成，保留 processing 审计状态 | id=%s",
                file_id[:16],
            )
        raise

    except Exception as exc:
        audit_write_failed = isinstance(exc, AuditUpdateFailure)
        if repair.attempted:
            rollback_ok = await _restore_duplicate_path(
                rag, file_sha256, repair.old_path, file_path
            )
        else:
            should_delete_vectors = vector_written
            rollback_ok = _rollback_file(
                file_path,
                file_id,
                rag if should_delete_vectors else None,
                delete_vectors=should_delete_vectors,
            )
            if not rollback_ok:
                logger.error(
                    "上传补偿未完全完成 | file_id=%s | filename=%s",
                    file_id[:16],
                    file_name,
                )

        logger.warning(
            "文件上传失败并执行补偿 | filename=%s | sha=%s | error=%s",
            file_name,
            file_sha256[:16],
            exc,
        )
        if rollback_ok and not audit_write_failed:
            try:
                await _finish_audit(
                    file_id, UploadStatus.FAILED, UploadErrorStage.UPLOAD, str(exc)
                )
            except Exception:
                # 保留 processing，表示终态审计未能落库，便于结合日志排查。
                logger.exception(
                    "上传回滚完成但终态审计写入失败，保留 processing 状态 | id=%s",
                    file_id[:16],
                )
        elif not rollback_ok:
            logger.error(
                "回滚未完成，保留 processing 审计状态 | id=%s",
                file_id[:16],
            )
        return "failed", {
            "filename": file_name,
            "file_size": file_size or 0,
            "file_sha256": file_sha256,
            # Detailed exception text stays in server logs/audit data;
            # the response contains only a localized safe message.
            "error": t(I18nKey.UPLOAD_PROCESS_FAILED),
        }


@dataclass
class _DuplicatePathRepair:
    """重复文件向量路径修复状态。

    ``_resolve_duplicate_upload`` 在发起修复前回写，``_process_single_file``
    的取消/异常补偿据此决定是否需要恢复原路径；helper 内部抛异常时状态仍可读。
    """

    attempted: bool = False
    old_path: str | None = None


async def _resolve_duplicate_upload(
    rag: RagChoreographer,
    *,
    file_sha256: str,
    resolved_path: str,
    file_path: Path | None,
    skipped: dict,
    repair: _DuplicatePathRepair,
) -> str:
    """处理 already_indexed 跳过项，返回审计应记录的 file_path。

    磁盘上仍有同 SHA 原文件时删除本次重复文件；原文件路径已失效时复用现有
    向量，并把来源路径修复为本次上传路径。路径修复一旦发起即写入 ``repair``。
    """
    existing_path = skipped.get("existing_file_path")
    stored_path = skipped.get("stored_file_path")
    if existing_path and Path(existing_path).is_file():
        if not UploadFileStorage.remove_file(
            file_path
        ) and not UploadFileStorage.move_to_temporary(file_path):
            raise OSError("无法清理重复上传的磁盘文件")
        return existing_path

    # 同 SHA 的向量仍在，但原文件路径已失效；复用现有向量并修复来源路径。
    repair.attempted = True
    repair.old_path = stored_path
    repaired = await run_in_pool(
        get_database_pool(),
        rag.index.update_file_path_by_sha,
        file_sha256,
        resolved_path,
    )
    if repaired == 0:
        raise RuntimeError("未找到可修复路径的向量记录")
    return resolved_path


# ---------------------------------------------------------------------------
# 审计写入辅助
# ---------------------------------------------------------------------------


async def _update_audit(file_id: str, **kwargs) -> None:
    try:
        await run_in_pool(get_database_pool(), update_upload_record, file_id, **kwargs)
    except Exception as exc:
        raise AuditUpdateFailure("写入上传审计状态失败") from exc


async def _finish_audit(
    file_id: str,
    status: UploadStatus,
    error_stage: UploadErrorStage | str | None = None,
    error_msg: str | None = None,
    *,
    file_sha256: str | None = None,
    file_path: str | None = None,
) -> None:
    try:
        await run_in_pool(
            get_database_pool(),
            update_upload_record,
            file_id,
            status=status,
            file_sha256=file_sha256,
            file_path=file_path,
            error_stage=error_stage,
            error_msg=error_msg,
            finished=True,
        )
    except Exception as exc:
        raise AuditUpdateFailure("写入上传审计终态失败") from exc


async def _finish_many(
    contexts: list[dict],
    status: UploadStatus,
    error_stage: UploadErrorStage,
    error_msg: str,
) -> None:
    for ctx in contexts:
        await _finish_audit(ctx["file_id"], status, error_stage, error_msg)


async def _finish_audit_after_cancel(
    file_id: str, error_msg: str, error_stage: UploadErrorStage
) -> None:
    try:
        await asyncio.shield(
            _finish_audit(file_id, UploadStatus.FAILED, error_stage, error_msg)
        )
    except Exception:
        logger.exception("取消上传后更新审计状态失败 | file_id=%s", file_id[:16])


# ---------------------------------------------------------------------------
# 磁盘 / 向量回滚辅助
# ---------------------------------------------------------------------------


async def _restore_duplicate_path(
    rag: RagChoreographer,
    file_sha256: str,
    old_path: str | None,
    new_file_path: Path | None,
) -> bool:
    try:
        updated = await run_in_pool(
            get_database_pool(),
            rag.index.update_file_path_by_sha,
            file_sha256,
            old_path,
        )
        if updated == 0:
            raise RuntimeError("恢复重复文件原路径时未匹配到向量记录")
    except Exception:
        logger.exception("恢复重复文件原路径失败 | sha=%s", file_sha256[:16])
        return False
    if new_file_path is None or UploadFileStorage.remove_file(new_file_path):
        return True
    return UploadFileStorage.move_to_temporary(new_file_path)


def _rollback_file(
    file_path: Path | None,
    file_id: str,
    rag: RagChoreographer | None,
    *,
    delete_vectors: bool,
) -> bool:
    """回滚本次上传；仅在结果可能已提交时删除向量记录。"""
    if delete_vectors and rag:
        try:
            deleted = rag.index.delete_by_id(file_id)
            logger.info("补偿删除向量记录 | id=%s | deleted=%d", file_id[:16], deleted)
        except Exception:
            logger.exception("补偿删除向量记录失败，保留源文件 | id=%s", file_id[:16])
            return False

    if file_path is None or UploadFileStorage.remove_file(file_path):
        return True
    return UploadFileStorage.move_to_temporary(file_path)
