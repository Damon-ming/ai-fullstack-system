# app-server/src/com/damon/ming/router/summary/summary_router.py
"""当前用户上传文件的综合摘要接口。"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Request
from src.com.damon.ming.ai.errors.gateway_error import GatewayRequestError
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.exception.server_error import get_safe_error_message
from src.com.damon.ming.i18n import t
from src.com.damon.ming.i18n.constants import I18nKey
from src.com.damon.ming.limiter.rate_limiter import limiter
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.summary.schema.response import SummaryResult
from src.com.damon.ming.router.summary.service.file_summary_service import (
    FileSummaryService,
)
from src.com.damon.ming.router.upload.service.upload_service import UploadService
from src.com.damon.ming.schemas.response import (
    BaseBizSuccessData,
    BaseSuccessResponse,
    EmptyFailedResponse,
)

logger = pin("summary.router")

router = APIRouter(prefix="/api/llm", tags=["文件摘要"])


@router.post("/summary/v1", response_model=None)
@limiter.limit("2/minute")
async def summarize_user_files(request: Request):
    """解析并摘要当前登录用户上传的全部可用文件。"""
    app_state = request.app.state
    summary_runtime = app_state.ai.summary
    rag = app_state.ai.rag.choreographer
    user_id = request.state.client.user_id

    logger.info("用户文件摘要请求开始 | user_id=%s", user_id)
    try:
        try:
            records = await UploadService.get_user_files(user_id)
        except Exception as exc:
            logger.exception("查询用户摘要文件失败 | user_id=%s", user_id)
            return EmptyFailedResponse.from_error(
                code=ErrorCode.SYSTEM.DATABASE_FAILURE,
                error_msg=get_safe_error_message(exc),
            )

        logger.info(
            "摘要上传记录查询完成 | user_id=%s | record_count=%d",
            user_id,
            len(records),
        )
        if not records:
            return EmptyFailedResponse.from_error(
                code=ErrorCode.UPLOAD.UPLOAD_FAILED,
                error_msg=t(I18nKey.SUMMARY_NO_FILES),
            )

        async with asyncio.timeout(summary_runtime.config.execution_timeout_seconds):
            summary, file_count = await FileSummaryService.summarize_files(
                records,
                Path(app_state.config.system_config.corpus_dir),
                rag.load_source_files,
                summary_runtime,
            )
        if summary is None:
            return EmptyFailedResponse.from_error(
                code=ErrorCode.UPLOAD.UPLOAD_FAILED,
                error_msg=t(I18nKey.SUMMARY_NO_READABLE_FILES),
            )
        if not summary:
            return EmptyFailedResponse.from_error(
                code=ErrorCode.UPLOAD.UPLOAD_FAILED,
                error_msg=t(I18nKey.SUMMARY_CONTENT_UNAVAILABLE),
            )

        logger.info(
            "用户文件摘要完成 | user_id=%s | file_count=%d | output_chars=%d",
            user_id,
            file_count,
            len(summary),
        )

        return BaseSuccessResponse[SummaryResult](
            code=ErrorCode.OK,
            data=BaseBizSuccessData(
                result=SummaryResult(summary=summary, fileCount=file_count)
            ),
        )
    except GatewayRequestError as exc:
        logger.exception(
            "文件摘要收到 gateway 错误 | user_id=%s | gateway_code=%s",
            user_id,
            exc.code,
        )
        if exc.code == "Gateway.TIMEOUT":
            return EmptyFailedResponse.from_error(
                code=ErrorCode.CHAT.TIMEOUT,
                error_msg=t(I18nKey.SUMMARY_TIMEOUT),
            )
        return EmptyFailedResponse.from_error(
            code=ErrorCode.SYSTEM.AI_FAILURE,
            error_msg=t(I18nKey.SYS_AI_FAILURE),
        )
    except TimeoutError:
        logger.warning(
            "文件摘要路由总超时 | user_id=%s | timeout_seconds=%.1f",
            user_id,
            summary_runtime.config.execution_timeout_seconds,
        )
        return EmptyFailedResponse.from_error(
            code=ErrorCode.CHAT.TIMEOUT,
            error_msg=t(I18nKey.SUMMARY_TIMEOUT),
        )
    except Exception as exc:
        logger.exception("用户文件摘要失败 | user_id=%s", user_id)
        return EmptyFailedResponse.from_error(
            code=ErrorCode.SYSTEM.AI_FAILURE,
            error_msg=get_safe_error_message(exc),
        )
