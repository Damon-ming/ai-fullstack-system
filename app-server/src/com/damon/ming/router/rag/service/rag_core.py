# app-server/src/com/damon/ming/router/rag/service/rag_core.py
"""
推理核心 —— 同步 / 流式共用的 Phase 2 全流程。

从 rag_router 抽出：两个端点原本各自重复「RAG 检索 → 拼 messages →
进推理信号量 → 逐 token 拉取」整段，连同 system prompt 纯净性（防模板注入）
与超时预算口径的约束一起收敛到一处。
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing

from src.com.damon.ming.ai.inference.base_inference import (
    STREAM_TYPE_CONTENT,
    StreamToken,
)
from src.com.damon.ming.i18n import t
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.rag.schema.response import (
    ChatReferenceData,
    ChatReferenceLocationData,
    ChatReferenceUploaderData,
)
from src.com.damon.ming.router.upload.service.upload_service import (
    UploadService,
)

logger = pin("chat.core")


async def _build_prompt_messages(
    app_state, query: str
) -> tuple[list[dict[str, str]] | None, list[ChatReferenceData]]:
    """RAG 检索参考资料并构造标准 messages 数组。

    system prompt 保持纯净（只含指令），用户数据（参考资料 + 问题）全部放在
    user message 中，避免 ref_content 中的模板占位符或恶意内容污染 system prompt。
    消息标签从 YAML 配置读取，与 system prompt 同文件管理。

    query 改写在检索前执行：改写后的 query 送入 build_rag_context 做检索和 rerank；
    最终 user message 中仍用原始 query，保持用户真实意图。
    """

    # ── query 改写（检索前置 LLM 预处理）──
    # 改写失败时降级返回原始 query，不阻塞检索链路
    retrieval_query = query
    if app_state.ai.rag.config.rewrite.enabled:
        rewrite_service = app_state.ai.rewrite.service
        async with app_state.ai.rewrite.sem:
            retrieval_query = await rewrite_service.rewrite_query(query)
        if retrieval_query != query:
            logger.info(
                "query 改写完成 | original=%s | rewritten=%s",
                query[:80],
                retrieval_query[:80],
            )
        else:
            logger.debug("query 改写后无变化，使用原始 query")

    logger.debug("开始执行 RAG 检索")
    rag_context = await app_state.ai.rag.choreographer.build_rag_context(
        retrieval_query,
        context_max_tokens=app_state.ai.rag.config.context_max_tokens,
        context_summary_prompt=(app_state.ai.rag.config.prompt.context_summary_prompt),
    )

    if not rag_context.text.strip():
        logger.info("RAG 未检索到可用资料，跳过主推理，返回固定提示")
        return None, []

    file_ids = [
        reference.file_id for reference in rag_context.references if reference.file_id
    ]
    uploader_map = await UploadService.get_indexed_file_uploaders(file_ids)
    references: list[ChatReferenceData] = []
    for reference in rag_context.references:
        uploader = uploader_map.get(reference.file_id or "")
        location_data = (
            ChatReferenceLocationData(
                type=reference.location.type,
                start=reference.location.start,
                path=reference.location.path,
                sheetName=reference.location.sheet_name,
            )
            if reference.location
            else None
        )
        references.append(
            ChatReferenceData(
                fileId=reference.file_id,
                fileName=reference.file_name,
                location=location_data,
                snippet=reference.snippet,
                uploader=(
                    ChatReferenceUploaderData(
                        userId=uploader.user_id,
                        name=uploader.user_name,
                    )
                    if uploader
                    else None
                ),
            )
        )

    chat_cfg = app_state.ai.rag.config.prompt

    prompt_messages = [
        {"role": "system", "content": chat_cfg.system_prompt},
        {
            "role": "user",
            "content": (
                f"{chat_cfg.ref_label}\n{rag_context.text}\n\n"
                f"{chat_cfg.query_label}{query}"
            ),
        },
    ]
    logger.debug(
        "最终发送给 inference 的 RAG 参考资料 | chars=%d\n%s",
        len(rag_context.text),
        rag_context.text,
    )
    return prompt_messages, references


async def generate_answer(
    app_state,
    query: str,
    reason: bool,
    *,
    references_out: list[ChatReferenceData] | None = None,
) -> AsyncGenerator[StreamToken, None]:
    """Phase 2 全流程：RAG 检索 → prompt 组装 → 推理，逐 token 产出。

    超时预算覆盖检索、上下文构造、主推理及并发槽等待，不含前置护栏检测；
    整个 Phase 2 由 rag_sem 限流（rag.max_concurrency）。
    CancelledError 不加内层捕获，直接穿透到外层统一处理，
    确保 infer_service 内部 finally 能正确关闭推理流。
    """
    async with (
        asyncio.timeout(app_state.ai.rag.config.execution_timeout),
        app_state.ai.rag.rag_sem,
    ):
        prompt_messages, references = await _build_prompt_messages(app_state, query)
        if references_out is not None:
            references_out.extend(references)
        if prompt_messages is None:
            no_materials_response = t("rag.no_relevant_materials")
            logger.debug(
                "RAG inference 诊断 | references=0 | 使用无资料固定回复:\n%s",
                no_materials_response,
            )
            yield StreamToken(content=no_materials_response)
            return
        answer_parts: list[str] = []
        rag_config = app_state.ai.rag.config
        async with aclosing(
            app_state.ai.inference.router.get_inference().stream(
                messages=prompt_messages,
                reason=reason,
                options=rag_config.inference.options,
                request_timeout=rag_config.inference.request_timeout,
            )
        ) as stream:
            async for token in stream:
                if token.type == STREAM_TYPE_CONTENT:
                    answer_parts.append(token.content)
                yield token
        logger.debug(
            "RAG inference 诊断 | reference_count=%d | references=%s "
            "| final_answer:\n%s",
            len(references),
            [f"{reference.fileName} | {reference.snippet}" for reference in references],
            "".join(answer_parts),
        )
