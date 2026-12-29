# app-server/src/com/damon/ming/router/corpus/corpus_router.py
"""
知识库目录树 —— 查看已上传资料的整体结构。

接口：
  GET /api/corpus/tree/v1  获取知识库目录树 + 文件属性（size / created_at）

磁盘目录: corpus/{user_id}-{name}/{扩展名}/{UUID}_{原始文件名}.ext。
展示时自动剥除文件名中的 UUID 前缀。
多用户共享知识库，所有登录用户看到同一份目录，不按用户过滤。
"""

from pathlib import Path

from fastapi import APIRouter, Request
from src.com.damon.ming.app.thread_pools import (
    get_database_pool,
    get_download_pool,
    run_in_pool,
)
from src.com.damon.ming.background import BackgroundTaskContext, background_task
from src.com.damon.ming.corpus.file_naming import strip_upload_prefix
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.exception.server_error import get_safe_error_message
from src.com.damon.ming.i18n import t
from src.com.damon.ming.i18n.constants import I18nKey
from src.com.damon.ming.limiter.rate_limiter import limiter
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.corpus.schema.request import (
    CorpusFilesDeleteRequest,
)
from src.com.damon.ming.router.corpus.schema.response import (
    CorpusFileDownloadData,
    CorpusFilesDeleteData,
    CorpusNode,
    CorpusTreeData,
)
from src.com.damon.ming.router.corpus.service.corpus_cleanup_service import (
    CorpusOrphanCleaner,
)
from src.com.damon.ming.router.upload.service.upload_file_storage import (
    UploadFileStorage,
)
from src.com.damon.ming.router.upload.service.upload_service import UploadService
from src.com.damon.ming.router.upload.store.upload_enums import UploadStatus
from src.com.damon.ming.router.upload.store.upload_store import FileOwnership
from src.com.damon.ming.schemas.response import (
    BaseBizSuccessData,
    BaseSuccessResponse,
    EmptyFailedResponse,
    EmptySuccessResponse,
)
from src.com.damon.ming.utils.base64 import encode_base64
from src.com.damon.ming.utils.file_name import sanitize_filename_component
from src.com.damon.ming.utils.file_stat import file_creation_time, file_size

logger = pin("corpus.router")

router = APIRouter(prefix="/api/corpus", tags=["知识库"])


@background_task("corpus-orphan-cleanup")
def _create_corpus_cleanup_task(context: BackgroundTaskContext):
    """构造知识库定期清理回调；注册由应用初始化统一完成。"""
    return CorpusOrphanCleaner(
        context.config.corpus_dir,
        context.config.background_task_review_path,
    ).run


def _build_tree(
    node_path: Path,
    rel_base: Path,
    ownership_map: dict[str, FileOwnership] | None = None,
) -> CorpusNode | None:
    """递归构建目录树节点。

    Args:
        node_path: 当前节点的绝对路径。
        rel_base: 计算相对路径的基准目录（KNOWLEDGE_DIR）。
        ownership_map: 文件路径 → 文件所有权信息映射。

    Returns:
        带完整属性的 CorpusNode。空目录返回 None；文件展示名已剥除 UUID 前缀。
    """
    rel_path = (
        str(node_path.relative_to(rel_base).as_posix()) if node_path != rel_base else ""
    )

    if node_path.is_dir():
        children: list[CorpusNode] = []
        try:
            sorted_entries = sorted(node_path.iterdir())
        except PermissionError:
            logger.warning("目录无权限访问，跳过 | path=%s", node_path)
            sorted_entries = []

        for entry in sorted_entries:
            # 跳过残留临时文件
            if entry.is_file() and entry.suffix.endswith(".tmp"):
                continue
            child = _build_tree(entry, rel_base, ownership_map)
            if child is not None:
                children.append(child)

        if not children:
            return None

        return CorpusNode(
            display_name=node_path.name or "corpus",
            type="directory",
            path=rel_path,
            children=children,
        )

    # 文件节点：补充 size / created_at
    try:
        size = file_size(node_path)
        created_iso = file_creation_time(node_path).isoformat()
    except OSError as e:
        logger.warning(
            "文件 stat 失败，使用默认值 | path=%s | error=%s", node_path.name, e
        )
        size = 0
        created_iso = ""

    # 剥除 UUID_ 前缀，恢复原始文件名用于展示
    display_name = strip_upload_prefix(node_path.name, ignore_case=False)
    file_metadata = (ownership_map or {}).get(str(node_path))
    file_sha256 = file_metadata.file_sha256 if file_metadata else None
    if file_sha256:
        file_path = Path(display_name)
        display_name = f"{file_path.stem}_{file_sha256[:8].lower()}{file_path.suffix}"

    return CorpusNode(
        display_name=display_name,
        type="file",
        path=rel_path,
        size=size,
        created_at=created_iso,
        file_id=file_metadata.file_id if file_metadata else None,
        owner_id=file_metadata.owner_id if file_metadata else None,
    )


@router.get("/tree/v1", response_model=None)
@limiter.limit("30/minute")
async def get_corpus_tree(request: Request):
    """获取知识库目录树。

    返回完整目录结构，每个文件节点携带 size / created_at 属性。
    文件展示名已自动剥除 UUID_ 前缀，前端直接渲染即可。
    """
    try:
        ownership_map = await UploadService.get_indexed_file_ownership_map()

        corpus_dir = Path(request.app.state.config.system_config.corpus_dir)
        root = None
        if corpus_dir.exists():
            root = await run_in_pool(
                get_download_pool(),
                _build_tree,
                corpus_dir,
                corpus_dir,
                ownership_map,
            )

        return BaseSuccessResponse[CorpusTreeData](
            code=ErrorCode.OK,
            data=BaseBizSuccessData(result=CorpusTreeData(root=root)),
        )
    except Exception as e:
        logger.exception("知识库目录查询失败")
        return EmptyFailedResponse.from_error(
            code=ErrorCode.SYSTEM.FILESYSTEM_FAILURE,
            error_msg=get_safe_error_message(e),
        )


async def _delete_owned_corpus_file(
    file_id: str,
    user_id: int,
    http_request: Request,
) -> tuple[bool, str, int]:
    """删除一个当前用户上传且已入库的文件。"""
    record = await UploadService.get_indexed_upload_record(file_id)
    if record is None or record.user_id != user_id:
        return (
            False,
            t(I18nKey.CORPUS_FILE_NOT_FOUND_OR_FORBIDDEN),
            ErrorCode.AUTH.INVALID_SESSION,
        )

    file_path = Path(record.file_path).resolve()
    corpus_dir = Path(http_request.app.state.config.system_config.corpus_dir).resolve()
    if not file_path.is_relative_to(corpus_dir):
        return (
            False,
            t(I18nKey.CORPUS_FILE_PATH_INVALID),
            ErrorCode.UPLOAD.UPLOAD_FAILED,
        )

    choreographer = http_request.app.state.ai.rag.choreographer
    deleted_vectors = await run_in_pool(
        get_database_pool(), choreographer.index.delete_by_id, file_id
    )
    if deleted_vectors <= 0:
        return (
            False,
            t(I18nKey.CORPUS_VECTOR_DELETE_FAILED),
            ErrorCode.UPLOAD.UPLOAD_FAILED,
        )
    if not UploadFileStorage.remove_file(file_path):
        return (
            False,
            t(I18nKey.CORPUS_FILE_DELETE_FAILED),
            ErrorCode.UPLOAD.UPLOAD_FAILED,
        )
    await UploadService.update_upload_record(
        file_id,
        status=UploadStatus.DELETED,
        finished=True,
    )
    return True, "", ErrorCode.OK


@router.delete("/file/v1/{file_id}", response_model=None)
@limiter.limit("20/minute")
async def delete_corpus_file(file_id: str, request: Request):
    """删除当前用户自己上传且已入库的文件。"""
    deleted, error_msg, code = await _delete_owned_corpus_file(
        file_id,
        request.state.client.user_id,
        request,
    )
    if not deleted:
        return EmptyFailedResponse.from_error(code=code, error_msg=error_msg)
    return EmptySuccessResponse(code=ErrorCode.OK)


@router.post("/files/delete/v1", response_model=None)
@limiter.limit("5/minute")
async def delete_corpus_files(payload: CorpusFilesDeleteRequest, request: Request):
    """批量删除当前用户自己上传的文件；逐项处理并返回可重试失败项。"""
    user_id = request.state.client.user_id
    file_ids = list(dict.fromkeys(payload.file_ids))
    failed_file_ids: list[str] = []
    deleted_count = 0

    for file_id in file_ids:
        try:
            deleted, _, _ = await _delete_owned_corpus_file(file_id, user_id, request)
        except Exception:
            logger.exception("批量删除知识库文件异常 | file_id=%s", file_id)
            deleted = False
        if deleted:
            deleted_count += 1
        else:
            failed_file_ids.append(file_id)

    return BaseSuccessResponse[CorpusFilesDeleteData](
        code=ErrorCode.OK,
        data=BaseBizSuccessData(
            result=CorpusFilesDeleteData(
                deleted_count=deleted_count,
                failed_file_ids=failed_file_ids,
            )
        ),
    )


@router.get("/file/v1/{file_id}/download", response_model=None)
@limiter.limit("30/minute")
async def download_corpus_file(file_id: str, request: Request):
    """下载已入库的知识库文件；knowledge base is shared among authenticated users."""
    record = await UploadService.get_indexed_upload_download_record(file_id)
    if record is None:
        return EmptyFailedResponse.from_error(
            code=ErrorCode.AUTH.INVALID_SESSION,
            error_msg=t(I18nKey.CORPUS_FILE_NOT_DOWNLOADABLE),
        )

    file_path = Path(record.file_path).resolve()
    corpus_dir = Path(request.app.state.config.system_config.corpus_dir).resolve()
    if not file_path.is_relative_to(corpus_dir) or not file_path.is_file():
        return EmptyFailedResponse.from_error(
            code=ErrorCode.UPLOAD.UPLOAD_FAILED,
            error_msg=t(I18nKey.CORPUS_FILE_PATH_INVALID),
        )

    disk_name = strip_upload_prefix(file_path.name, ignore_case=False)
    safe_user_name = sanitize_filename_component(record.user_name)
    download_name = f"{record.user_id}-{safe_user_name or 'unknown'}_{disk_name}"
    content = await run_in_pool(get_download_pool(), file_path.read_bytes)
    return BaseSuccessResponse[CorpusFileDownloadData](
        code=ErrorCode.OK,
        data=BaseBizSuccessData(
            result=CorpusFileDownloadData(
                fileName=download_name,
                contentBase64=encode_base64(content),
            )
        ),
    )
