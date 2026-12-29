# app-server/src/com/damon/ming/router/upload/service/upload_recovery_service.py
"""启动时恢复未完成的上传操作。

本模块以 SHA 为唯一锚点，对 processing 上传记录做一轮对账：
根据 vectordb 状态、磁盘文件状态和 bootstrap 对账结果，决定每条记录的终态，
并同步清理磁盘文件和 vectordb 向量。

知识库扫描及 vector DB 启动补录由 ``bootstrap_knowledge_index`` 负责；
本模块消费其对账结果，处理 upload 通道遗留的 processing 记录。
"""

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.com.damon.ming.ai.rag.rag_tool import RagChoreographer

from src.com.damon.ming.log import pin
from src.com.damon.ming.router.upload.service.upload_file_storage import (
    UploadFileStorage,
)
from src.com.damon.ming.router.upload.store.upload_enums import (
    DiscardResult,
    UploadErrorStage,
    UploadStatus,
)
from src.com.damon.ming.router.upload.store.upload_store import (
    ProcessingUploadRecord,
    get_processing_upload_records,
    update_upload_record,
)

logger = pin("upload.recovery")


class UploadRecoveryService:
    """以 SHA 为锚点的一轮对账，收尾进程中断遗留的 processing 上传。"""

    @staticmethod
    def recover_startup(rag: "RagChoreographer") -> None:
        """SHA 驱动一轮对账：逐条处理 processing 记录，同步磁盘/vectordb/审计。"""
        pending_records = get_processing_upload_records()
        if pending_records is None:
            raise RuntimeError("无法读取未完成上传审计记录，启动恢复中止")

        current_shas = rag.index.get_indexed_file_shas()
        if current_shas is None:
            raise RuntimeError("无法确认 vector_db 状态，保留未完成上传")

        removed_paths: set[str] = set()

        # 逐条处理 processing 记录
        for record in pending_records:
            UploadRecoveryService._reconcile_record(
                rag, record, current_shas, removed_paths
            )

        # 处理 bootstrap 标记的解析失败和缺 SHA 文件
        UploadRecoveryService._cleanup_bootstrap_failures(
            rag, pending_records, current_shas, removed_paths
        )

        # 处理 bootstrap index_failures（分块失败 + 补录失败）
        UploadRecoveryService._reconcile_index_failures(
            rag, pending_records, current_shas, removed_paths
        )

        if removed_paths:
            rag.index.remove_source_paths(removed_paths)

    # ------------------------------------------------------------------
    # 逐条 processing 记录对账
    # ------------------------------------------------------------------

    @staticmethod
    def _reconcile_record(
        rag: "RagChoreographer",
        record: ProcessingUploadRecord,
        current_shas: set[str],
        removed_paths: set[str],
    ) -> None:
        """对单条 processing 记录做 SHA 驱动对账。"""
        file_sha = record.file_sha256
        raw_path = record.file_path

        # file_path 为空：上传时未写入路径（极端情况，如审计写入后崩溃）
        if not raw_path:
            update_upload_record(
                record.file_id,
                status=UploadStatus.FAILED,
                error_stage=UploadErrorStage.BOOTSTRAP_PARSE_FAIL,
                error_msg="启动恢复：上传记录缺少文件路径",
                finished=True,
            )
            return

        file_path = Path(raw_path)
        resolved_path = str(file_path.resolve())
        file_exists = file_path.is_file()

        if not file_exists:
            # 磁盘文件不存在
            UploadRecoveryService._handle_missing_disk_file(
                rag, record, file_sha, current_shas
            )
            return

        if not file_sha:
            # 有路径但无 SHA：审计记录不完整，删磁盘文件
            discard_result = _discard_file(file_path)
            if discard_result != DiscardResult.FAILED:
                removed_paths.add(resolved_path)
            if discard_result == DiscardResult.FAILED:
                error_stage = UploadErrorStage.BOOTSTRAP_MISSING_SHA_DISK_FAIL
            elif discard_result == DiscardResult.DELETED:
                error_stage = UploadErrorStage.BOOTSTRAP_MISSING_SHA
            else:  # tmp
                error_stage = UploadErrorStage.BOOTSTRAP_MISSING_SHA_TMP
            update_upload_record(
                record.file_id,
                status=UploadStatus.FAILED,
                error_stage=error_stage,
                error_msg=f"启动恢复：上传记录缺少 file_sha256，磁盘清理结果={discard_result}",
                finished=True,
            )
            return

        if file_sha not in current_shas:
            # SHA 不在 vectordb：入库失败，删磁盘文件
            discard_result = _discard_file(file_path)
            if discard_result != DiscardResult.FAILED:
                removed_paths.add(resolved_path)
            # 区分磁盘删除结果：deleted/tmp 归入业务失败，failed 归入删除失败
            if discard_result == DiscardResult.FAILED:
                error_stage = UploadErrorStage.BOOTSTRAP_INDEX_FAIL_DISK_FAIL
            elif discard_result == DiscardResult.DELETED:
                error_stage = UploadErrorStage.BOOTSTRAP_INDEX_FAIL
            else:  # tmp
                error_stage = UploadErrorStage.BOOTSTRAP_INDEX_FAIL_TMP
            update_upload_record(
                record.file_id,
                status=UploadStatus.FAILED,
                file_sha256=file_sha,
                file_path=resolved_path,
                error_stage=error_stage,
                error_msg=f"启动恢复：文件未入向量库，磁盘清理结果={discard_result}",
                finished=True,
            )
            logger.error(
                "启动恢复：文件未入向量库，磁盘清理={} | id=%s | path=%s",
                discard_result,
                record.file_id[:16],
                file_path,
            )
            return

        # SHA 在 vectordb：检查路径一致性
        UploadRecoveryService._handle_indexed_record(
            rag, record, file_sha, file_path, resolved_path, removed_paths
        )

    @staticmethod
    def _handle_missing_disk_file(
        rag: "RagChoreographer",
        record: ProcessingUploadRecord,
        file_sha: str | None,
        current_shas: set[str],
    ) -> None:
        """磁盘文件不存在时的处理：vectordb 有向量则删，无向量则直接标失败。"""
        if file_sha and file_sha in current_shas:
            # vectordb 有向量但磁盘文件被删了：删 vectordb 向量
            try:
                rag.index.delete_by_sha(file_sha)
            except Exception:
                logger.exception("启动恢复：删除孤立向量失败 | sha=%s", file_sha[:16])
                update_upload_record(
                    record.file_id,
                    status=UploadStatus.FAILED,
                    file_sha256=file_sha,
                    error_stage=UploadErrorStage.BOOTSTRAP_DELETE_VECTOR_FAIL,
                    error_msg="启动恢复：磁盘文件缺失且向量删除失败",
                    finished=True,
                )
                return
            update_upload_record(
                record.file_id,
                status=UploadStatus.FAILED,
                file_sha256=file_sha,
                error_stage=UploadErrorStage.BOOTSTRAP_DISK_MISSING_VECTOR,
                error_msg="启动恢复：磁盘文件缺失，已删除向量索引",
                finished=True,
            )
        else:
            update_upload_record(
                record.file_id,
                status=UploadStatus.FAILED,
                file_sha256=file_sha,
                error_stage=UploadErrorStage.BOOTSTRAP_DISK_MISSING,
                error_msg="启动恢复：磁盘文件缺失",
                finished=True,
            )

    @staticmethod
    def _handle_indexed_record(
        rag: "RagChoreographer",
        record: ProcessingUploadRecord,
        file_sha: str,
        file_path: Path,
        resolved_path: str,
        removed_paths: set[str],
    ) -> None:
        """SHA 在 vectordb 时的处理：路径一致则 indexed，不一致则修复或去重。"""
        stored_paths = rag.index.get_indexed_file_paths_by_sha(file_sha)
        stored_resolved = {str(Path(p).resolve()) for p in stored_paths if p}

        # vectordb 记录的路径与当前文件路径一致
        if resolved_path in stored_resolved:
            update_upload_record(
                record.file_id,
                status=UploadStatus.INDEXED,
                file_sha256=file_sha,
                file_path=resolved_path,
                finished=True,
            )
            return

        # vectordb 路径不一致：检查磁盘上是否有其他同 SHA 文件
        existing_path = next(
            (p for p in stored_paths if p and Path(p).is_file()),
            None,
        )

        if existing_path and str(Path(existing_path).resolve()) != resolved_path:
            # vectordb 指向另一个仍存在的磁盘文件 → 当前文件是重复，删当前
            discard_result = _discard_file(file_path)
            if discard_result != DiscardResult.FAILED:
                removed_paths.add(resolved_path)
            update_upload_record(
                record.file_id,
                status=UploadStatus.DUPLICATE,
                file_sha256=file_sha,
                file_path=str(Path(existing_path).resolve()),
                error_stage=(
                    None
                    if discard_result != DiscardResult.FAILED
                    else UploadErrorStage.BOOTSTRAP_DELETE_DISK_FAIL
                ),
                error_msg=(
                    None
                    if discard_result != DiscardResult.FAILED
                    else f"启动恢复：重复文件磁盘清理失败，结果={discard_result}"
                ),
                finished=True,
            )
        else:
            # vectordb 路径失效或指向已删文件 → 修复路径指向当前文件
            try:
                rag.index.update_file_path_by_sha(file_sha, resolved_path)
            except Exception:
                logger.exception("启动恢复：修复向量路径失败 | sha=%s", file_sha[:16])
                update_upload_record(
                    record.file_id,
                    status=UploadStatus.FAILED,
                    file_sha256=file_sha,
                    file_path=resolved_path,
                    error_stage=UploadErrorStage.BOOTSTRAP_UPDATE_PATH_FAIL,
                    error_msg="启动恢复：向量路径修复失败",
                    finished=True,
                )
                return
            update_upload_record(
                record.file_id,
                status=UploadStatus.INDEXED,
                file_sha256=file_sha,
                file_path=resolved_path,
                finished=True,
            )

    # ------------------------------------------------------------------
    # bootstrap 标记的失败文件清理
    # ------------------------------------------------------------------

    @staticmethod
    def _cleanup_bootstrap_failures(
        rag: "RagChoreographer",
        pending_records: list[ProcessingUploadRecord],
        current_shas: set[str],
        removed_paths: set[str],
    ) -> None:
        """处理 bootstrap 标记的解析失败和缺 SHA 文件：删磁盘 + 更新审计。"""
        # 合并解析失败和缺 SHA 的路径
        failed_paths = (
            rag.index.startup_parse_failed_paths | rag.index.startup_missing_sha_paths
        )
        if not failed_paths:
            return

        # 构建路径 → record 的映射
        path_to_record: dict[str, ProcessingUploadRecord] = {}
        for record in pending_records:
            if record.file_path:
                path_to_record[str(Path(record.file_path).resolve())] = record

        parse_failed_paths = rag.index.startup_parse_failed_paths

        for failed_path in failed_paths:
            resolved = str(Path(failed_path).resolve())
            file_path = Path(resolved)

            # 删磁盘文件，区分成功/失败
            discard_result = DiscardResult.NOT_FOUND
            if file_path.is_file():
                discard_result = _discard_file(file_path)
                if discard_result != DiscardResult.FAILED:
                    removed_paths.add(resolved)

            # 更新审计
            record = path_to_record.get(resolved)
            if record:
                is_parse_fail = resolved in parse_failed_paths
                base_stage = (
                    UploadErrorStage.BOOTSTRAP_PARSE_FAIL
                    if is_parse_fail
                    else UploadErrorStage.BOOTSTRAP_MISSING_SHA
                )
                if discard_result == DiscardResult.FAILED:
                    error_stage = UploadErrorStage(f"{base_stage.value}_disk_fail")
                elif discard_result == DiscardResult.DELETED:
                    error_stage = base_stage
                else:  # tmp 或 not_found
                    error_stage = (
                        UploadErrorStage(f"{base_stage.value}_tmp")
                        if discard_result == DiscardResult.TMP
                        else base_stage
                    )
                update_upload_record(
                    record.file_id,
                    status=UploadStatus.FAILED,
                    file_sha256=record.file_sha256,
                    file_path=resolved,
                    error_stage=error_stage,
                    error_msg=f"启动恢复：文件解析失败或缺少 SHA，磁盘清理结果={discard_result}",
                    finished=True,
                )
            else:
                logger.warning(
                    "启动恢复：bootstrap 失败文件无对应审计记录 | path=%s | 清理结果=%s",
                    resolved,
                    discard_result,
                )

    # ------------------------------------------------------------------
    # bootstrap index_failures 对账
    # ------------------------------------------------------------------

    @staticmethod
    def _reconcile_index_failures(
        rag: "RagChoreographer",
        pending_records: list[ProcessingUploadRecord],
        current_shas: set[str],
        removed_paths: set[str],
    ) -> None:
        """处理 bootstrap index_failures：SHA 在 vectordb 则补审计，不在则删磁盘。"""
        failures = rag.index.startup_index_failures
        if not failures:
            return

        # 构建 SHA → records 的映射
        sha_to_records: dict[str, list[ProcessingUploadRecord]] = {}
        for record in pending_records:
            if record.file_sha256:
                sha_to_records.setdefault(record.file_sha256, []).append(record)

        for failure in failures:
            file_sha = failure.file_sha256
            failure_paths = {str(Path(p).resolve()) for p in failure.file_paths}

            if file_sha in current_shas:
                # vectordb 有向量：实际已入库，补全审计
                matching = [
                    r
                    for r in sha_to_records.get(file_sha, [])
                    if r.file_path and str(Path(r.file_path).resolve()) in failure_paths
                ]
                for record in matching:
                    update_upload_record(
                        record.file_id,
                        status=UploadStatus.INDEXED,
                        file_sha256=file_sha,
                        file_path=record.file_path,
                        finished=True,
                    )
                if not matching:
                    logger.warning(
                        "启动恢复：index_failure SHA 在 vectordb 但无匹配审计记录 | sha=%s",
                        file_sha[:16],
                    )
                continue

            # vectordb 没有：确实没入库
            matching = [
                r
                for r in sha_to_records.get(file_sha, [])
                if r.file_path and str(Path(r.file_path).resolve()) in failure_paths
            ]
            if not matching:
                # 非 upload 文件，保留磁盘
                logger.warning(
                    "启动恢复：index_failure 无匹配审计记录，保留磁盘 | sha=%s",
                    file_sha[:16],
                )
                continue

            # 有匹配的 upload 记录：删磁盘 + 标失败
            for record in matching:
                file_path = Path(record.file_path) if record.file_path else None
                discard_result = DiscardResult.NOT_FOUND
                if file_path and file_path.is_file():
                    discard_result = _discard_file(file_path)
                    if discard_result != DiscardResult.FAILED:
                        removed_paths.add(str(file_path.resolve()))
                if discard_result == DiscardResult.FAILED:
                    error_stage = UploadErrorStage.BOOTSTRAP_SPLIT_FAIL_DISK_FAIL
                elif discard_result == DiscardResult.DELETED:
                    error_stage = UploadErrorStage.BOOTSTRAP_SPLIT_FAIL
                else:  # tmp
                    error_stage = UploadErrorStage.BOOTSTRAP_SPLIT_FAIL_TMP
                update_upload_record(
                    record.file_id,
                    status=UploadStatus.FAILED,
                    file_sha256=file_sha,
                    file_path=record.file_path,
                    error_stage=error_stage,
                    error_msg=f"启动恢复：分块/入库失败，磁盘清理结果={discard_result}: {failure.error}",
                    finished=True,
                )
                logger.error(
                    "启动恢复：index_failure 清理完成 | id=%s | sha=%s | 清理={}",
                    record.file_id[:16],
                    file_sha[:16],
                    discard_result,
                )


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------


def _discard_file(file_path: Path) -> DiscardResult:
    """删除磁盘文件。

    返回 DiscardResult 枚举值。
    """
    if not file_path.exists():
        return DiscardResult.NOT_FOUND
    if UploadFileStorage.remove_file(file_path):
        return DiscardResult.DELETED
    if UploadFileStorage.move_to_temporary(file_path):
        return DiscardResult.TMP
    return DiscardResult.FAILED
