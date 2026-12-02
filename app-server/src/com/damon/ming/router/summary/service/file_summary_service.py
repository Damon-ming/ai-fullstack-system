"""汇总当前用户已上传文件并生成一段总体摘要。"""

from pathlib import Path

from src.com.damon.ming.app.thread_pools import run_in_pool
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.upload.store.upload_store import UserSummaryUploadRecord

logger = pin("summary.service")


class FileSummaryService:
    """文件解析与总体摘要编排。"""

    @staticmethod
    async def summarize_files(
        records: list[UserSummaryUploadRecord],
        corpus_dir: Path,
        rag_runtime,
        max_tokens: int,
    ) -> tuple[str | None, int]:
        """解析用户文件并合并成一段总览，返回（摘要、不同内容文件数）。"""
        file_paths = _get_accessible_files(records, corpus_dir)
        if not file_paths:
            return None, 0
        choreographer = rag_runtime.choreographer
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
            return "", 0

        async with rag_runtime.rag_sem:
            summary = await choreographer.summary.run_summary(
                "\n\n".join(source_texts), max_tokens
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
