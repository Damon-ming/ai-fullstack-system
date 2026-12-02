"""当前用户上传文件的综合摘要接口。"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from src.com.damon.ming.app.thread_pools import run_in_pool
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.exception.server_error import get_safe_error_message
from src.com.damon.ming.limiter.rate_limiter import limiter
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.upload.service.upload_service import UploadService
from src.com.damon.ming.schemas.response import (
    BaseBizSuccessData,
    BaseSuccessResponse,
    EmptyFailedResponse,
)

logger = pin("summary.router")

router = APIRouter(prefix="/api/llm", tags=["文件摘要"])


class SummaryRequest(BaseModel):
    """当前用户文件摘要请求。"""

    max_tokens: int = Field(512, gt=0, le=4096, description="摘要最大输出 token 数")


class SummaryResult(BaseModel):
    """当前用户文件综合摘要。"""

    summary: str
    fileCount: int


def _get_accessible_files(records: list[dict], corpus_dir: Path) -> list[Path]:
    """按审计记录去重，并确保文件真实路径仍位于知识库目录内。"""
    root = corpus_dir.resolve()
    paths: list[Path] = []
    seen_content: set[str] = set()

    for record in records:
        raw_path = record.get("file_path")
        if not raw_path:
            continue
        try:
            file_path = Path(raw_path).resolve()
            if not file_path.is_relative_to(root) or not file_path.is_file():
                continue
        except (OSError, RuntimeError, ValueError):
            continue

        file_sha256 = record.get("file_sha256")
        identity = f"sha256:{file_sha256}" if file_sha256 else f"path:{file_path}"
        if identity in seen_content:
            continue
        seen_content.add(identity)
        paths.append(file_path)

    return paths


@router.post("/summary/v1", response_model=None)
@limiter.limit("2/minute")
async def summarize_user_files(request: Request, body: SummaryRequest):
    """解析并摘要当前登录用户上传的全部可用文件。"""
    app_state = request.app.state
    rag_runtime = app_state.ai.rag
    choreographer = rag_runtime.choreographer
    user_id = request.state.client.user_id

    try:
        async with asyncio.timeout(rag_runtime.config.execution_timeout_seconds):
            try:
                records = await UploadService.get_user_files(user_id)
            except Exception as exc:
                logger.exception("查询用户摘要文件失败 | user_id=%s", user_id)
                return EmptyFailedResponse.from_error(
                    code=ErrorCode.SYSTEM.DATABASE_FAILURE,
                    error_msg=get_safe_error_message(exc),
                )

            if not records:
                return EmptyFailedResponse.from_error(
                    code=ErrorCode.UPLOAD.UPLOAD_FAILED,
                    error_msg="当前用户没有可用于摘要的已上传文件",
                )

            file_paths = _get_accessible_files(
                records, Path(app_state.config.system_config.corpus_dir)
            )
            if not file_paths:
                return EmptyFailedResponse.from_error(
                    code=ErrorCode.UPLOAD.UPLOAD_FAILED,
                    error_msg="没有找到可读取的已上传文件",
                )

            source_texts: list[str] = []
            for file_path in file_paths:
                try:
                    documents = await run_in_pool(
                        choreographer.thread_pools.get_document_pool(),
                        choreographer.source_manager.load_files,
                        [str(file_path)],
                    )
                except Exception:
                    logger.exception("摘要文件解析失败 | file_name=%s", file_path.name)
                    continue

                document_text = "\n".join(
                    document.text.strip()
                    for document in documents
                    if document.text and document.text.strip()
                )
                if document_text:
                    source_texts.append(f"### {file_path.name}\n{document_text}")

            if not source_texts:
                return EmptyFailedResponse.from_error(
                    code=ErrorCode.UPLOAD.UPLOAD_FAILED,
                    error_msg="文件内容为空或无法解析，暂时无法生成摘要",
                )

            async with rag_runtime.rag_sem:
                summary = await choreographer.summary.run_summary(
                    "\n\n".join(source_texts), body.max_tokens
                )

            return BaseSuccessResponse[SummaryResult](
                code=ErrorCode.OK,
                data=BaseBizSuccessData(
                    result=SummaryResult(summary=summary, fileCount=len(source_texts))
                ),
            )
    except TimeoutError:
        return EmptyFailedResponse.from_error(
            code=ErrorCode.CHAT.TIMEOUT,
            error_msg="文件摘要处理超时，请稍后重试",
        )
    except Exception as exc:
        logger.exception("用户文件摘要失败 | user_id=%s", user_id)
        return EmptyFailedResponse.from_error(
            code=ErrorCode.SYSTEM.AI_FAILURE,
            error_msg=get_safe_error_message(exc),
        )
