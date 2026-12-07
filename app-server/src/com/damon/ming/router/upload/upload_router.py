# app-server/src/com/damon/ming/upload/router/upload_router.py
import asyncio
from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile
from src.com.damon.ming.app.thread_pools import get_database_pool, run_in_pool
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.exception.server_error import get_safe_error_message
from src.com.damon.ming.i18n import t
from src.com.damon.ming.i18n.constants import I18nKey
from src.com.damon.ming.limiter.rate_limiter import limiter
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.account.service.account_service import AccountService
from src.com.damon.ming.router.upload.schema.response import (
    FileUploadResponse,
)
from src.com.damon.ming.router.upload.service.upload_service import UploadService
from src.com.damon.ming.schemas.response import (
    BaseBizSuccessData,
    BaseSuccessResponse,
    EmptyFailedResponse,
)

logger = pin("upload.router")

router = APIRouter(prefix="/api/corpus", tags=["文件管理"])


@router.post("/upload/v1", response_model=None)
@limiter.limit("5/minute")
async def save_files(
    request: Request,
    files: Annotated[list[UploadFile], File(description="多文件")],
):
    logger.info(
        "文件上传请求开始 | file_count=%s | filenames=%s",
        len(files),
        [file.filename for file in files],
    )

    try:
        user_id = request.state.client.user_id
        user_name = await run_in_pool(
            get_database_pool(), AccountService.get_name_by_user_id, user_id
        )
        if user_name is None:
            return EmptyFailedResponse.from_error(
                code=ErrorCode.AUTH.INVALID_SESSION,
                error_msg=t(I18nKey.ACCOUNT_USER_NOT_FOUND),
            )
        choreographer = request.app.state.ai.rag.choreographer
        # 逐文件原子提交：写盘 + 向量库入库，任一步失败则回滚该文件
        result = await UploadService.batch_save_files(
            file_list=files,
            upload_config=request.app.state.config.upload_config,
            knowledge_index=choreographer.knowledge_index_service,
            user_id=user_id,
            user_name=user_name,
            device_id=request.state.client.device_id,
        )
        logger.info(
            "文件上传请求完成 | success=%s | failed=%s",
            len(result["success_files"]),
            len(result["failed_files"]),
        )

        response_data = FileUploadResponse(
            success_files=result["success_files"],
            duplicate_files=result["duplicate_files"],
            failed_files=result["failed_files"],
        )
        return BaseSuccessResponse[FileUploadResponse](
            code=ErrorCode.OK,
            data=BaseBizSuccessData(result=response_data),
        )

    except asyncio.CancelledError:
        logger.warning("【统计】文件上传请求被客户端主动取消（断网/关闭页面/强制结束）")
        raise
    except Exception as e:
        logger.exception("文件上传请求失败")
        return EmptyFailedResponse.from_error(
            code=ErrorCode.UPLOAD.UPLOAD_FAILED,
            error_msg=get_safe_error_message(e),
        )
