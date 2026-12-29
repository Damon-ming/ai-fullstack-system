# app-server/src/com/damon/ming/ai/rag/corpus/bootstrap.py
"""从知识库磁盘数据构建内存检索节点并同步通用向量索引。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from src.com.damon.ming.ai.metadata_keys import FILE_PATH, FILE_SHA256
from src.com.damon.ming.ai.rag.index.index_text import node_text_for_search
from src.com.damon.ming.ai.rag.source.manager import DataSourceManager
from src.com.damon.ming.log import pin
from src.com.damon.ming.security.digest import sha256_file

if TYPE_CHECKING:
    from llama_index.core.schema import Document, TextNode
    from src.com.damon.ming.ai.rag.embedding.BaseEmbeddingService import (
        BaseEmbeddingService,
    )
    from src.com.damon.ming.ai.rag.retriever.bm25_index import BM25Index
    from src.com.damon.ming.ai.rag.spliter.spliter import BaseDocumentSplitter
    from src.com.damon.ming.ai.vector_db.base_vector_db import BaseVectorStore


logger = pin("ai.knowledge.bootstrap")


@dataclass(frozen=True, kw_only=True)
class IndexSyncFailure:
    """同一内容（SHA）的磁盘副本在分块或向量补录时失败。"""

    file_sha256: str
    # 同 SHA 的并发/中断上传副本可能分布在不同路径；恢复逻辑需要逐个核对。
    file_paths: tuple[str, ...]
    error: str


@dataclass(frozen=True, kw_only=True)
class KnowledgeBootstrapResult:
    """AI 启动所需节点及向量同步结果，不包含上传审计策略。"""

    nodes: list[TextNode]
    discovered_file_paths: set[str]
    index_failures: list[IndexSyncFailure]
    # 解析失败的文件路径：文件在磁盘上但无法解析，交给 recover_startup 删磁盘 + 更新审计。
    parse_failed_paths: set[str]
    # 缺 SHA 的文件路径：文档解析成功但 metadata 缺 file_sha256，交给 recover_startup 处理。
    missing_sha_paths: set[str]


def bootstrap_knowledge_index(
    *,
    source_manager: DataSourceManager,
    splitter: BaseDocumentSplitter,
    bm25_index: BM25Index,
    embedder: BaseEmbeddingService,
    vector_store: BaseVectorStore,
) -> KnowledgeBootstrapResult:
    """扫描数据源，重建 BM25 并对账 vector_db。"""
    load_result = source_manager.load_directory()
    documents: list[Document] = load_result.documents
    if load_result.errors:
        logger.warning(
            "启动扫描存在解析失败文件 | count=%d | files=%s",
            len(load_result.errors),
            [error.file_path for error in load_result.errors],
        )
    # 解析失败的文件仍存在于磁盘：保留其 SHA，避免对账清理误删已有向量。
    # 同时记录路径，交给 recover_startup 删磁盘 + 更新审计。
    parse_failed_shas: set[str] = set()
    parse_failed_paths: set[str] = set()
    for error in load_result.errors:
        failed_path = Path(error.file_path)
        parse_failed_paths.add(str(failed_path.resolve()))
        if not failed_path.is_file():
            continue
        try:
            parse_failed_shas.add(sha256_file(str(failed_path)))
        except OSError:
            logger.warning(
                "启动扫描：解析失败文件计算 SHA 失败，无法保护其已有向量 | path=%s",
                failed_path,
            )

    discovered_file_paths = {
        str(Path(doc.metadata[FILE_PATH]).resolve())
        for doc in documents
        if doc.metadata.get(FILE_PATH)
    }
    documents_by_sha: dict[str, list[Document]] = defaultdict(list)
    # 缺 SHA 的文档无法参与对账：跳过分组，但计算其文件 SHA 保护已有向量不被误删。
    # 同时记录路径，交给 recover_startup 处理。
    missing_sha_protection: set[str] = set()
    missing_sha_paths: set[str] = set()
    for doc in documents:
        file_sha = doc.metadata.get(FILE_SHA256)
        if not file_sha:
            file_path = doc.metadata.get(FILE_PATH, "")
            logger.warning(
                "启动扫描：文档缺少 file_sha256，跳过对账 | path=%s",
                file_path,
            )
            if file_path:
                missing_sha_paths.add(str(Path(file_path).resolve()))
                if Path(file_path).is_file():
                    try:
                        missing_sha_protection.add(sha256_file(file_path))
                    except OSError:
                        logger.warning(
                            "启动扫描：缺 SHA 文件计算 SHA 失败，无法保护其已有向量 | path=%s",
                            file_path,
                        )
            continue
        documents_by_sha[file_sha].append(doc)

    nodes: list[TextNode] = []
    failures: list[IndexSyncFailure] = []
    for file_sha, file_documents in documents_by_sha.items():
        try:
            file_nodes = splitter.split(file_documents)
            if not file_nodes:
                raise ValueError("文档分块结果为空")
            nodes.extend(file_nodes)
        except Exception as exc:
            failures.append(
                IndexSyncFailure(
                    file_sha256=file_sha,
                    file_paths=tuple(
                        sorted(
                            {
                                str(Path(doc.metadata[FILE_PATH]).resolve())
                                for doc in file_documents
                                if doc.metadata.get(FILE_PATH)
                            }
                        )
                    ),
                    error=f"split_failed: {exc}",
                )
            )
            logger.exception("启动文档分块失败，保留已有向量 | sha=%s", file_sha[:16])

    failures.extend(
        _sync_vector_index(
            nodes,
            set(documents_by_sha) | parse_failed_shas | missing_sha_protection,
            embedder,
            vector_store,
        )
    )
    if nodes:
        bm25_index.build(nodes)

    return KnowledgeBootstrapResult(
        nodes=nodes,
        discovered_file_paths=discovered_file_paths,
        index_failures=failures,
        parse_failed_paths=parse_failed_paths,
        missing_sha_paths=missing_sha_paths,
    )


def _sync_vector_index(
    nodes: list[TextNode],
    disk_shas: set[str],
    embedder: BaseEmbeddingService,
    vector_store: BaseVectorStore,
) -> list[IndexSyncFailure]:
    # 磁盘数据是知识库原始来源；该层只维护通用的磁盘与向量索引对账。
    db_shas = vector_store.get_distinct_metadata_values(FILE_SHA256)
    if db_shas is None:
        logger.warning("向量库 file_sha256 查询失败，跳过启动对账")
        return []
    if not db_shas and vector_store.count() > 0:
        logger.warning("向量库无 file_sha256 元数据，跳过启动对账")
        return []

    for file_sha256 in db_shas - disk_shas:
        deleted = vector_store.delete_by_metadata({FILE_SHA256: file_sha256})
        logger.info(
            "启动对账：清理磁盘无源文件的向量索引 | sha=%s | chunks=%d",
            file_sha256[:16],
            deleted,
        )

    indexed_shas = {
        node.metadata[FILE_SHA256] for node in nodes if node.metadata.get(FILE_SHA256)
    }
    missing_shas = indexed_shas - db_shas
    if not missing_shas:
        return []

    nodes_by_sha: dict[str, list[TextNode]] = defaultdict(list)
    for node in nodes:
        file_sha = node.metadata.get(FILE_SHA256)
        if file_sha in missing_shas:
            nodes_by_sha[file_sha].append(node)

    failures: list[IndexSyncFailure] = []
    logger.warning("启动对账：%d 个磁盘文件未入向量库，自动补录", len(missing_shas))
    for file_sha in missing_shas:
        file_nodes = nodes_by_sha.get(file_sha, [])
        try:
            _write_vectors(file_nodes, embedder, vector_store)
        except Exception as exc:
            # commit 返回异常时先确认结果，避免把已提交记录误判成孤立磁盘文件。
            current_shas = vector_store.get_distinct_metadata_values(FILE_SHA256)
            if current_shas is not None and file_sha in current_shas:
                logger.warning(
                    "启动补录抛错但 SHA 已存在于 vector_db，按已提交处理 | sha=%s",
                    file_sha[:16],
                )
                continue

            failures.append(
                IndexSyncFailure(
                    file_sha256=file_sha,
                    file_paths=tuple(
                        sorted(
                            {
                                str(Path(node.metadata[FILE_PATH]).resolve())
                                for node in file_nodes
                                if node.metadata.get(FILE_PATH)
                            }
                        )
                    ),
                    error=str(exc),
                )
            )
            logger.exception(
                "启动向量补录失败 | sha=%s",
                file_sha[:16],
            )
    return failures


def _write_vectors(
    nodes: list[TextNode],
    embedder: BaseEmbeddingService,
    vector_store: BaseVectorStore,
) -> None:
    if not nodes:
        return
    embeddings = embedder.embed_documents(
        [node_text_for_search(node) for node in nodes]
    )
    for node, embedding in zip(nodes, embeddings):
        node.embedding = embedding
    vector_store.add_documents(nodes)
