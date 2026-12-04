# app-server/src/com/damon/ming/router/summary/service/file_summary_service.py
"""汇总当前用户已上传文件并生成一段总体摘要。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING

from llama_index.core import Document
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.upload.store.upload_store import UserSummaryUploadRecord

if TYPE_CHECKING:
    from src.com.damon.ming.app.app_state import SummaryRuntime

logger = pin("summary.service")


class FileSummaryService:
    """文件解析与总体摘要编排。"""

    @staticmethod
    async def summarize_files(
        records: list[UserSummaryUploadRecord],
        corpus_dir: Path,
        load_files: Callable[[list[str]], Awaitable[list[Document]]],
        summary_runtime: SummaryRuntime,
        *,
        prompt: str | None = None,
    ) -> tuple[str | None, int]:
        """解析用户文件并合并成一段总览，返回（摘要、不同内容文件数）。"""
        file_paths = _get_accessible_files(records, corpus_dir)
        if not file_paths:
            logger.info("文件摘要任务无可处理文件 | record_count=%d", len(records))
            return None, 0
        logger.info(
            "文件摘要任务开始 | accessible_file_count=%d",
            len(file_paths),
        )
        source_texts: list[str] = []
        for file_path in file_paths:
            try:
                documents = await load_files([str(file_path)])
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
                logger.info(
                    "文件摘要资料解析完成 | file_name=%s | document_count=%d | chars=%d",
                    file_path.name,
                    len(documents),
                    len(document_text),
                )

        if not source_texts:
            logger.warning(
                "文件摘要任务没有解析出可用文本 | accessible_file_count=%d",
                len(file_paths),
            )
            return "", 0

        summary_text = "\n\n".join(source_texts)
        logger.info(
            "文件摘要即将开始 | file_count=%d | total_chars=%d",
            len(source_texts),
            len(summary_text),
        )
        async with summary_runtime.sem:
            custom_prompt = prompt.strip() if prompt else ""
            final_prompt_template = (
                custom_prompt + "\n摘要控制在{max_tokens}token以内，直接输出摘要。"
                if custom_prompt
                else summary_runtime.config.file_summary_prompt_template
            )
            summary = await summary_runtime.service.run_summary(
                summary_text,
                summary_runtime.config.max_summary_token,
                final_prompt_template=final_prompt_template,
            )
        return summary, len(source_texts)


def _get_accessible_files(
    records: list[UserSummaryUploadRecord], corpus_dir: Path
) -> list[Path]:
    """按审计记录去重，并确保文件真实路径仍位于知识库目录内。"""
    root = corpus_dir.resolve()
    paths: list[Path] = []
    seen_content: set[str] = set()

    for record in records:
        raw_path = record.file_path
        if not raw_path:
            continue
        try:
            file_path = Path(raw_path).resolve()
            if not file_path.is_relative_to(root) or not file_path.is_file():
                continue
        except (OSError, RuntimeError, ValueError):
            continue

        file_sha256 = record.file_sha256
        identity = f"sha256:{file_sha256}" if file_sha256 else f"path:{file_path}"
        if identity in seen_content:
            continue
        seen_content.add(identity)
        paths.append(file_path)

    return paths
