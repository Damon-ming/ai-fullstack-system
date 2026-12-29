# app-server/src/com/damon/ming/ai/rag/rag_tool.py
"""
RAG 容器 —— 检索线程编排层。

职责：
  - 编排 AI 模块的执行顺序（检索 → 重构 → rerank → 拼接 → 全局摘要）
  - 使用外层授予的 RAG 线程池能力，不接触其他资源组
  - 对外统一提供索引入口，vector DB 写入、删除和索引对账委托给内部 KnowledgeIndexService
  - 取消由 asyncio.CancelledError 穿透所有 await 层，无需手动检查
  - AI 模块本身不感知线程/取消

检索取消策略：
  - asyncio task 取消通过 await 链传播；cancel_event 通知线程任务协作停止
  - 任意 await 点立即抛出 CancelledError，外层 catch 后 re-raise
  - 中断时直接抛弃内存中的中间数据（clones、压缩结果等），不做任何保存/恢复
  - 不碰 vector_db 中的原始数据

线程模型：
  - 全局线程预算由 app/config/thread 控制，RAG 内部池分配由 rag-runtime.yaml 控制
  - 所属组件通过 RAG 线程池接口获取本组件需要的池
  - 异步 AI 函数（SummaryService.compress_context）直接调用
"""

import asyncio
import threading
from pathlib import Path
from typing import Any

from src.com.damon.ming.ai.rag.config import RagModuleConfig
from src.com.damon.ming.ai.rag.constructor.constructor import SectionReconstructor
from src.com.damon.ming.ai.rag.corpus.bootstrap import (
    IndexSyncFailure,
    bootstrap_knowledge_index,
)
from src.com.damon.ming.ai.rag.corpus.index_service import KnowledgeIndexService
from src.com.damon.ming.ai.rag.embedding import (
    EmbeddingRouter,
)
from src.com.damon.ming.ai.rag.reference import RagContext, ReferenceBuilder
from src.com.damon.ming.ai.rag.rerank import create_rerankers
from src.com.damon.ming.ai.rag.rerank.base_reranker import BaseReranker
from src.com.damon.ming.ai.rag.retriever import create_retrievers
from src.com.damon.ming.ai.rag.retriever.bm25_index import BM25Index
from src.com.damon.ming.ai.rag.source.base import SourceLoadResult
from src.com.damon.ming.ai.rag.source.manager import DataSourceManager
from src.com.damon.ming.ai.rag.spliter import create_splitters
from src.com.damon.ming.ai.rag.thread_pools import RagThreadPools
from src.com.damon.ming.ai.rag.tokenizer import create_tokenizers
from src.com.damon.ming.ai.summary import SummaryService
from src.com.damon.ming.ai.vector_db import BaseVectorStore, create_vector_stores
from src.com.damon.ming.ai.vision import VisionService
from src.com.damon.ming.app.thread_pools import run_in_pool
from src.com.damon.ming.log import pin
from src.com.damon.ming.thread import ThreadPoolGroup

logger = pin("ai.rag")

_rag_choreographer_instance = None
_rag_choreographer_lock = threading.Lock()


def get_rag_choreographer(
    pools: ThreadPoolGroup,
    corpus_dir: str,
    vision_service: VisionService,
    embedding_router: EmbeddingRouter,
    summary_service: SummaryService,
    vector_db_url: str,
    config: dict[str, Any],
):
    """进程级单例，上传和聊天共用同一个向量库/BM25实例。

    Args:
        pools: 仅限 RAG 资源组的线程池能力，由 AppInitializer 注入。
        corpus_dir: 知识库语料目录绝对路径（由 app.config 注入，必填）。
        vision_service: 视觉模型能力（图片描述），由 AppInitializer 注入（必填）。
        embedding_router: 启动时装配的统一 embedding 入口（必填）。
        summary_service: 应用初始化的共享摘要服务。
        vector_db_url: AppInitializer 从 DbConfig 注入的数据库连接串（必填）。
        config: AppInitializer 透传的 RAG YAML modules 配置段。
    """
    global _rag_choreographer_instance
    if _rag_choreographer_instance is None:
        with _rag_choreographer_lock:
            if _rag_choreographer_instance is None:
                _rag_choreographer_instance = RagChoreographer(
                    pools=pools,
                    corpus_dir=corpus_dir,
                    vision_service=vision_service,
                    embedding_router=embedding_router,
                    summary_service=summary_service,
                    vector_db_url=vector_db_url,
                    config=config,
                )
    return _rag_choreographer_instance


# 1. 全局单例容器
class RagChoreographer:
    def __init__(
        self,
        pools: ThreadPoolGroup,
        vector_db_url: str,
        corpus_dir: str = "",
        vision_service: VisionService | None = None,
        embedding_router: EmbeddingRouter | None = None,
        summary_service: SummaryService | None = None,
        config: dict[str, Any] | None = None,
    ):
        logger.info("RAG 容器初始化开始")

        # 知识库目录：由 app.config 注入，不再硬编码，不合法直接抛异常
        if not corpus_dir:
            raise ValueError("RagChoreographer 初始化失败：corpus_dir 不能为空")
        corpus_path = Path(corpus_dir)

        if vision_service is None:
            raise ValueError("RagChoreographer 初始化失败：vision_service 不能为空")

        if embedding_router is None:
            raise ValueError("RagChoreographer 初始化失败：embedding_router 不能为空")

        if summary_service is None:
            raise ValueError("RagChoreographer 初始化失败：摘要服务不能为空")

        self.config = RagModuleConfig(config)

        self.thread_pools = RagThreadPools()
        self.thread_pools.initialize(pools, self.config.get_thread_pool_config())

        self.source_manager = DataSourceManager()
        self.source_manager.initialize(
            corpus_path,
            self.config.get_source_config(),
            vision_service=vision_service,
            vision_pool=self.thread_pools.get_vision_pool(),
        )

        # 步骤1：使用 AppInitializer 装配并注入的 embedding router。
        self.embedding_router = embedding_router
        self.embedder = self.embedding_router.get_bge_m3()
        embedding_max_document_tokens = self.embedder.max_document_tokens
        embedding_dimension = self.embedder.dimension

        # 步骤2：RAG 自行装配分词器，摘要服务由应用注入。
        self.tokenizer_manager = create_tokenizers(
            config=self.config.get_tokenizer_config(),
            embedding_tokenizer=self.embedder.get_tokenizer(),
        )

        self.summary = summary_service

        # BM25 词语分词器（中文关键词检索）
        self.bm25_tokenizer = self.tokenizer_manager.get_bm25_tokenizer()
        embedding_tokenizer = self.tokenizer_manager.get_embedding_tokenizer()

        # 步骤3：初始化向量库
        self.vector_store_manager = create_vector_stores(
            embedding_dimension=embedding_dimension,
            vector_db_url=vector_db_url,
        )
        self._vector_store: BaseVectorStore = self.vector_store_manager.get_pgvector()

        # 步骤4：初始化章节重构
        self.section_recon = SectionReconstructor(
            self.thread_pools.get_retrieval_pool(), self.config.get_constructor_config()
        )

        # 步骤5：启动时加载当前选中的重排模型，避免首次请求时产生加载延迟
        self.reranker_manager = create_rerankers(self.config.get_reranker_config())
        reranker_role = self.config.get_reranker_role()
        self.reranker: BaseReranker = self.reranker_manager.get(reranker_role)
        logger.info("RAG reranker role: %s", reranker_role)

        # 步骤6：BM25 索引由知识库和稀疏检索器共享。
        self.bm25_index = BM25Index(tokenizer=self.bm25_tokenizer.tokenize)
        self.retriever_manager = create_retrievers(
            vector_store=self._vector_store,
            embedder=self.embedder,
            bm25_index=self.bm25_index,
            retrieval_pool=self.thread_pools.get_retrieval_pool(),
            config=self.config.get_retriever_config(),
        )
        self.hybrid_retriever = self.retriever_manager.get_hybrid()

        # 步骤7：初始化分割器

        self.splitter_manager = create_splitters(
            tokenizer=embedding_tokenizer,
            max_document_tokens=embedding_max_document_tokens,
            config=self.config.get_splitter_config(),
        )
        self.splitter = self.splitter_manager.get_structured()

        self.reference_builder = ReferenceBuilder()
        self.reference_builder.initialize(
            self.source_manager.get_extension_engine_map()
        )

        bootstrap_result = bootstrap_knowledge_index(
            source_manager=self.source_manager,
            splitter=self.splitter,
            bm25_index=self.bm25_index,
            embedder=self.embedder,
            vector_store=self._vector_store,
        )

        self._knowledge_index_service = KnowledgeIndexService(
            corpus_dir=corpus_path,
            document_pool=self.thread_pools.get_document_pool(),
            bm25_pool=self.thread_pools.get_bm25_pool(),
            splitter=self.splitter,
            embedder=self.embedder,
            vector_store=self._vector_store,
            sha_advisory_lock=(
                self.vector_store_manager.get_pgvector().sha_advisory_lock
            ),
            bm25_index=self.bm25_index,
            source_manager=self.source_manager,
            bootstrap_result=bootstrap_result,
        )
        logger.info("RAG 容器初始化完成")

    # 索引接口仅透传，不改变底层同步/异步语义；同步操作仍由调用方安排执行线程。
    async def ingest_files(
        self,
        file_paths: list[str],
        file_id: str = "",
        disk_file_at: str = "",
        file_name: str = "",
    ) -> dict:
        """增量索引文件，返回入库及跳过结果；异常和取消原样向上传播。"""
        return await self._knowledge_index_service.ingest_files(
            file_paths,
            file_id=file_id,
            disk_file_at=disk_file_at,
            file_name=file_name,
        )

    def delete_by_id(self, file_id: str) -> int:
        """按上传文件 ID 删除向量节点，并同步 BM25 语料。"""
        return self._knowledge_index_service.delete_by_id(file_id)

    def delete_by_sha(self, file_sha256: str) -> int:
        """按 SHA 删除向量节点并同步 BM25 语料。"""
        return self._knowledge_index_service.delete_by_sha(file_sha256)

    def update_file_path_by_sha(self, file_sha256: str, file_path: str | None) -> int:
        """修复或移除同 SHA 文件的索引来源路径。"""
        return self._knowledge_index_service.update_file_path_by_sha(
            file_sha256, file_path
        )

    def get_indexed_file_shas(self) -> set[str] | None:
        """查询已入库文件 SHA；查询失败时保留底层的 None 结果。"""
        return self._knowledge_index_service.get_indexed_file_shas()

    def get_indexed_file_paths_by_sha(self, file_sha256: str) -> list[str]:
        """查询同 SHA 文件的索引来源路径。"""
        return self._knowledge_index_service.get_indexed_file_paths_by_sha(file_sha256)

    def get_startup_index_failures(self) -> list[IndexSyncFailure]:
        """读取启动索引失败记录，供上传恢复流程对账。"""
        return self._knowledge_index_service.startup_index_failures

    def get_startup_discovered_file_paths(self) -> set[str]:
        """读取启动扫描发现的文件路径。"""
        return self._knowledge_index_service.startup_discovered_file_paths

    def get_startup_parse_failed_paths(self) -> set[str]:
        """读取启动扫描中解析失败的文件路径。"""
        return self._knowledge_index_service.startup_parse_failed_paths

    def get_startup_missing_sha_paths(self) -> set[str]:
        """读取启动扫描中缺少 SHA 的文件路径。"""
        return self._knowledge_index_service.startup_missing_sha_paths

    def remove_source_paths(self, file_paths: set[str]) -> int:
        """从内存节点和 BM25 语料中移除指定来源路径。"""
        return self._knowledge_index_service.remove_source_paths(file_paths)

    async def load_source_files(self, file_paths: list[str]) -> SourceLoadResult:
        """在 RAG 文档线程池中按数据源配置解析指定文件。"""
        return await run_in_pool(
            self.thread_pools.get_document_pool(),
            self.source_manager.load_files,
            file_paths,
        )

    async def build_rag_context(
        self,
        query: str,
        top_k: int | None = None,
        context_max_tokens: int | None = None,
        *,
        context_summary_prompt: str,
    ) -> RagContext:
        """RAG 检索主流程。

        线程编排层：
          1. 混合检索（HybridRetriever 使用 retrieval 池）
          2. 章节重构（SectionReconstructor 使用 retrieval 池）
          3. rerank 重排（长节点由 reranker 内部滑动窗口处理）
          4. 拼接
          5. 全局超限摘要（compress_context 或 truncate_by_token）
          6. 取消由 asyncio.CancelledError 统一处理——任何 await 点立即中断

        线程池由统一管理器统计和回收；组件通过 RAG 专属接口获取需要的池。
          - 取消时 CancelledError 穿透所有 await 层，无需手动检查

        检索与重排参数在初始化时分别注入对应组件。
        top_k 可覆盖本轮重排后保留的 section 数；不传时使用 rerank YAML 默认值。
        超过检索候选上限时按 retrieve_top_k 执行。
        context_max_tokens 由调用方提供本轮参考资料的 token 预算。
        context_summary_prompt 由调用方注入 RAG 专用超限摘要提示词。

        Returns:
            检索上下文及 PDF 来源。取消时抛出 asyncio.CancelledError。

        Raises:
            asyncio.CancelledError: 客户端断开或超时时向上传播。
        """
        # 空向量库时跳过 embedding、混合检索、章节重构、rerank 和摘要；
        # 上层仍会按普通 LLM 请求继续生成回答。
        if not self._vector_store.has_documents():
            logger.info("向量库暂无文档，跳过 RAG 检索")
            return RagContext(text="", references=())

        retrieve_top_k = self.hybrid_retriever.params.retrieve_top_k
        effective_top_k = None if top_k is None else min(top_k, retrieve_top_k)

        logger.info(
            "RAG 检索开始 | query_length=%s",
            len(query),
        )

        # 协作取消信号：超时或客户端断开时通知线程池中的 rerank 提前退出
        cancel_event = threading.Event()

        try:
            # ── 阶段 1: 混合检索 ──
            # 传入 cancel_event，使稠密/稀疏检索之间可感知取消信号
            raw_nodes = await self.hybrid_retriever.retrieve(
                query=query,
                metadata_filter=None,
                cancel_event=cancel_event,
            )
            if not raw_nodes:
                logger.info("RAG 检索无结果")
                return RagContext(text="", references=())

            # ── 阶段 2: 章节重构 ──
            reconstructed_nodes = (
                await self.section_recon.reconstruct_sections_to_nodes(
                    vector_store=self._vector_store,
                    hit_nodes=raw_nodes,
                )
            )

            # ── 阶段 3: rerank 重排（CPU/GPU 密集，提交到独立 rerank 池） ──
            # 长节点由 reranker 内部滑动窗口处理（逐窗口打分取 max），无需预压缩。
            # 使用独立池避免 rerank 长耗时占用 retrieval 线程（与 Stage 1/2 隔离）
            # 传入 cancel_event，使 rerank 内部可在取消信号下提前退出
            ranked_nodes = await run_in_pool(
                self.thread_pools.get_rerank_pool(),
                self.reranker.rerank,
                query,
                reconstructed_nodes,
                cancel_event,
                top_k=effective_top_k,
            )
            if not ranked_nodes:
                logger.info("RAG 重排后无有效结果")
                return RagContext(text="", references=())

            # ── 阶段 4: 拼接 ──
            references = self.reference_builder.build(raw_nodes, ranked_nodes)
            full_text = self.section_recon.merge_nodes_to_text(ranked_nodes)

            # ── 阶段 5: 全局超限摘要 ──
            total_tokens = self.summary.tokenizer.count_tokens(full_text)
            if total_tokens > context_max_tokens:
                full_text = await self.summary.compress_context(
                    full_text,
                    context_max_tokens,
                    final_prompt_template=context_summary_prompt,
                )
                # 摘要后仍超限则截断兜底
                if self.summary.tokenizer.count_tokens(full_text) > context_max_tokens:
                    logger.warning(
                        "全局摘要后仍超限 | 摘要tokens=%d | max=%d | 截断兜底",
                        self.summary.tokenizer.count_tokens(full_text),
                        context_max_tokens,
                    )
                    full_text = self.summary.truncate_by_token(
                        full_text, context_max_tokens
                    )

            logger.info("RAG 检索完成 | context_length=%s", len(full_text))
            return RagContext(text=full_text, references=references)

        except asyncio.CancelledError:
            # 通知线程池中的 rerank 提前退出，避免无效计算
            cancel_event.set()
            logger.warning("RAG 检索被取消（客户端断开）")
            raise
        except TimeoutError:
            # asyncio.timeout 触发时 CancelledError 会被转换为 TimeoutError，
            # 需在此单独设置 cancel_event，否则后台线程无法感知取消
            cancel_event.set()
            logger.warning("RAG 检索超时，通知后台线程停止")
            raise

    def close(self) -> None:
        """关闭 RAG 持有的存储资源。"""
        self._vector_store.close()
        logger.info("RAG 向量存储已关闭")
