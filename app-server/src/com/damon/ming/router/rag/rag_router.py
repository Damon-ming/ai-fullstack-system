# app-server/src/com/damon/ming/router/rag/rag_router.py
"""
chat 链路两个端点 —— 每个端点自包含完整编排。

一轮问答的执行顺序（同步 /rag/answer/v1 与流式 /rag/stream/v1 一致）：
    构造本轮上下文 → Phase 0 输入校验 → Phase 1 护栏 → Phase 2 RAG+推理
    → 同步链路整轮落库 / 流式链路每包先落库再发送
任一环节失败：set_error → 返回失败响应 / 发 error 事件
流式链路在发送 start 前创建 processing 轮次，并在结束时更新终态

只把「跨端点复用的业务能力」抽到外部，编排本身留在本文件：
  - preflight.py:   Phase 0/1 的检查能力（各 2 个调用点）
  - rag_core.py:    Phase 2 的 RAG+推理流程（2 个调用点，原先两份重复实现）
  - failure.py:     失败响应 / SSE error 事件构造（preflight 也要用）
  - service/rag_turn.py: 本轮内容的累积与落库（字段对应 history_turns 表）
"""

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from src.com.damon.ming.ai.errors.gateway_error import GatewayRequestError
from src.com.damon.ming.ai.inference.base_inference import STREAM_TYPE_REASONING
from src.com.damon.ming.app.thread_pools import get_database_pool
from src.com.damon.ming.exception.error_codes import ErrorCode
from src.com.damon.ming.exception.server_error import get_safe_error_message
from src.com.damon.ming.i18n import t
from src.com.damon.ming.i18n.constants import I18nKey
from src.com.damon.ming.limiter.rate_limiter import limit_with_breach_handler
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.rag.failure import chat_error_event, chat_failure
from src.com.damon.ming.router.rag.preflight import (
    check_guardrail,
    check_input,
)
from src.com.damon.ming.router.rag.schema.request import ChatRequest
from src.com.damon.ming.router.rag.schema.response import (
    BaseLLMSuccessResponse,
    ChatAnswerData,
    ChatDeltaData,
    ChatReferenceData,
)
from src.com.damon.ming.router.rag.service.rag_core import generate_answer
from src.com.damon.ming.router.rag.service.rag_turn import RagTurnRecorder
from src.com.damon.ming.router.rag.sse import (
    SseEmitter,
    SseEventType,
    SseMessageFactory,
)
from src.com.damon.ming.schemas.response import BaseBizSuccessData
from src.com.damon.ming.utils.time import now, to_unix_timestamp
from src.com.damon.ming.utils.uuid import generate_uuid_hex
from sse_starlette.sse import EventSourceResponse

logger = pin("chat.router")

router = APIRouter(prefix="/api/llm", tags=["聊天模块"])


def _request_user_id(http_request: Request) -> int:
    """从请求上下文获取当前用户 ID。"""
    return http_request.state.client.user_id


def _create_recorder(http_request: Request, body) -> RagTurnRecorder:
    """创建本轮对话的落库记录器（turn_id 自动生成，调用方无需传参）。

    conversation_id 由前端指定或新建：拦截轮次也要落库，需要会话归属。
    提问时刻在请求到达即采集，作为全部时延指标的起点。
    """
    return RagTurnRecorder(
        user_id=_request_user_id(http_request),
        turn_id=f"turn_{generate_uuid_hex()[:12]}",
        conversation_id=body.conversationId or f"conv_{generate_uuid_hex()[:8]}",
        query=body.query,
        query_at=now(),
        db_executor=get_database_pool(),
        allow_create_conversation=not bool(body.conversationId),
    )


def _blocked_message(blocked, fallback: str) -> str:
    """取拦截文案：优先响应体里的，缺失时用调用方给的本地化兜底。"""
    return blocked.data.error_msg if blocked.data else fallback


async def _persist_rate_limited_chat(http_request: Request, body: ChatRequest):
    """保存被限流的 query，并返回带 conversationId 的 429 响应。"""
    message = t(I18nKey.RATE_LIMITED)
    recorder = _create_recorder(http_request, body)
    recorder.set_error(message)

    persisted = await recorder.persist()
    if not persisted:
        persisted = await recorder.ensure_persisted()
    if not persisted:
        logger.error(
            "限流失败轮次未能落库 | conversation_id=%s | turn_id=%s",
            recorder.conversation_id,
            recorder.turn_id,
        )

    response = chat_failure(
        ErrorCode.SYSTEM.RATE_LIMITED,
        message,
        recorder.conversation_id if persisted else None,
    )
    return JSONResponse(status_code=429, content=response.model_dump(mode="json"))


@router.post("/rag/answer/v1")
@limit_with_breach_handler("10/minute", _persist_rate_limited_chat)
async def answer(request: Request, body: ChatRequest):
    """同步问答 —— 走流式通道缓冲拼接，一次性返回完整回答。"""
    logger.info(
        "同步聊天请求开始 | query_length=%s | reason=%s",
        len(body.query),
        body.reason,
    )

    # ── 本轮对话的上下文 ─────────────────────────────────────────────
    # 落库记录器：turn_id 由工厂自动生成，conversation_id 供响应回传
    recorder = _create_recorder(request, body)

    try:
        # ── Phase 0: 前置输入校验（纯本地规则，零 IO，拦截无效/攻击输入） ──
        input_blocked = check_input(body.query, request.app.state.ai.rag.config.query_max_chars)
        if input_blocked is not None:
            # 拦截文案是用户实际看到的一轮回答，入库为正文（不是 error_msg）
            message = _blocked_message(input_blocked, "")
            recorder.add_content(message)
            await recorder.persist()
            # 回传会话 id：拦截轮次已落库，客户端后续轮次应追加到同一会话
            return chat_failure(input_blocked.code, message, recorder.conversation_id)

        # ── Phase 1: 护栏检测（独立超时，超时返回错误） ──
        blocked = await check_guardrail(request.app.state, body.query)
        if blocked is not None:
            if blocked.code == ErrorCode.CHAT.TIMEOUT:
                timeout_msg = _blocked_message(blocked, t(I18nKey.CHAT_TIMEOUT))
                recorder.set_error(timeout_msg)
                return chat_failure(blocked.code, timeout_msg, recorder.conversation_id)

            message = _blocked_message(blocked, "")
            recorder.add_content(message)
            await recorder.persist()
            return chat_failure(
                blocked.code,
                message,
                recorder.conversation_id,
            )

        # ── Phase 2: RAG + 推理（超时预算覆盖整段，见 generate_answer） ──
        references: list[ChatReferenceData] = []
        async for token in generate_answer(
            request.app.state,
            body.query,
            body.reason,
            references_out=references,
        ):
            recorder.record_token(token.type, token.content, now())

        references_payload = [
            reference.model_dump(mode="json") for reference in references
        ]
        recorder.set_references(references_payload)

        # ── 成功收尾：标记回答完成并落库（服务端写入，不依赖客户端回传） ──
        recorder.mark_answered(now())
        persist_ok = await recorder.persist()
        # 报「保存失败」之前先兜底重试一次，避免瞬时故障误报
        if not persist_ok:
            persist_ok = await recorder.ensure_persisted()

        if not persist_ok:
            return chat_failure(
                ErrorCode.CHAT.PERSIST_FAILED,
                t(I18nKey.CHAT_PERSIST_FAILED),
                recorder.conversation_id,
            )

        logger.info("同步聊天请求完成")

        # 外层统一返回：conversationId 必须回传，客户端才能把后续轮次追加到同一会话。
        # reasoning 与流式链路同口径：模型未进思考模式时为空串。
        return BaseLLMSuccessResponse[ChatAnswerData](
            code=ErrorCode.OK,
            data=BaseBizSuccessData(
                result=ChatAnswerData(
                    content=recorder.content,
                    reasoning=recorder.reasoning,
                    conversationId=recorder.conversation_id,
                    queryAt=to_unix_timestamp(recorder.query_at),
                    answeredAt=to_unix_timestamp(recorder.answered_at),
                    references=references_payload,
                )
            ),
        )
    except GatewayRequestError as e:
        error_code = (
            ErrorCode.CHAT.TIMEOUT
            if e.code == "Gateway.TIMEOUT"
            else ErrorCode.SYSTEM.AI_FAILURE
        )
        err_msg = (
            t(I18nKey.CHAT_TIMEOUT)
            if e.code == "Gateway.TIMEOUT"
            else t(I18nKey.SYS_AI_FAILURE)
        )
        recorder.set_error(err_msg)
        logger.exception("同步聊天请求收到 gateway 错误 | gateway_code=%s", e.code)
        return chat_failure(error_code, err_msg, recorder.conversation_id)
    except TimeoutError:
        timeout_msg = t(I18nKey.CHAT_TIMEOUT)
        recorder.set_error(timeout_msg)
        logger.warning("同步聊天请求超时")
        return chat_failure(
            ErrorCode.CHAT.TIMEOUT, timeout_msg, recorder.conversation_id
        )
    except asyncio.CancelledError:
        # 同步接口不会提前发送生成内容；请求取消时跳过整轮保存，避免历史出现前端未收到的回答。
        logger.warning("【统计】同步聊天请求被客户端主动取消")
        recorder.skip_persistence()
        raise
    except Exception as e:
        err_msg = get_safe_error_message(e)
        recorder.set_error(err_msg)
        logger.exception("同步聊天请求未知异常")
        return chat_failure(ErrorCode.CHAT.UNKNOWN, err_msg, recorder.conversation_id)
    finally:
        # 非取消路径兜底落库；主动取消时 recorder 会跳过持久化。
        await recorder.ensure_persisted()


@router.post("/rag/stream/v1")
@limit_with_breach_handler("10/minute", _persist_rate_limited_chat)
async def stream(request: Request, body: ChatRequest):
    """流式问答接口，SSE流式输出（W3C EventSource 标准格式）"""
    logger.info("流式聊天请求开始 | query_length=%s", len(body.query))

    # 本轮对话的落库记录器（turn_id 由工厂自动生成）
    recorder = _create_recorder(request, body)

    return EventSourceResponse(
        stream_chat_generator(request, body, recorder),
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 禁用 Nginx 缓冲
        },
    )


async def stream_chat_generator(
    http_request: Request,
    body: ChatRequest,
    recorder: RagTurnRecorder,
):
    """流式问答 SSE 生成器 —— 编排与同步端点一致，只是交付方式不同。

    recorder 由外部工厂创建（turn_id 自动生成），本函数只负责编排与交付。
    """
    emitter = SseEmitter(retry_ms=http_request.app.state.ai.rag.config.retry_ms)
    turn_id = recorder.turn_id
    conversation_id = recorder.conversation_id

    try:
        # 先持久化空轮次，再发送 start，确保客户端一旦确认 turnId，服务端已有对应记录。
        if not await recorder.begin_streaming():
            yield emitter.emit(
                SseEventType.ERROR.value,
                chat_error_event(
                    ErrorCode.CHAT.PERSIST_FAILED, t(I18nKey.CHAT_PERSIST_FAILED)
                ),
            )
            return

        # ── start 事件：已确认空轮次成功落库 ──
        yield emitter.emit(
            SseEventType.START.value,
            SseMessageFactory.start(
                turn_id=turn_id,
                conversation_id=conversation_id,
                query_at=recorder.query_at,
            ),
            retry=True,
        )

        # ── Phase 0: 前置输入校验（纯本地规则，零 IO，拦截无效/攻击输入） ──
        input_blocked = check_input(body.query, http_request.app.state.ai.rag.config.query_max_chars)
        if input_blocked is not None:
            # 拦截文案走正常 delta/done 通道，保证刷新后聊天室与历史一致
            message = _blocked_message(input_blocked, t(I18nKey.VALIDATOR_EMPTY_INPUT))
            recorder.add_content(message)
            at = now()
            if not await recorder.persist_streaming_chunk(
                at, event_type="content", content=message
            ):
                await recorder.finish_streaming(
                    "failed", now(), t(I18nKey.CHAT_PERSIST_FAILED)
                )
                yield emitter.emit(
                    SseEventType.ERROR.value,
                    chat_error_event(
                        ErrorCode.CHAT.PERSIST_FAILED, t(I18nKey.CHAT_PERSIST_FAILED)
                    ),
                )
                return
            recorder.mark_answered(at)
            if not await recorder.finish_streaming("completed", at):
                yield emitter.emit(
                    SseEventType.ERROR.value,
                    chat_error_event(
                        ErrorCode.CHAT.PERSIST_FAILED, t(I18nKey.CHAT_PERSIST_FAILED)
                    ),
                )
                return
            yield emitter.emit(
                SseEventType.DELTA.value,
                SseMessageFactory.delta(ChatDeltaData(content=message)),
            )
            yield emitter.emit(
                SseEventType.DONE.value, SseMessageFactory.done(recorder.answered_at)
            )
            return

        # ── Phase 1: 护栏检测（独立超时，超时返回错误） ──
        blocked_resp = await check_guardrail(http_request.app.state, body.query)
        if blocked_resp is not None:
            if blocked_resp.code == ErrorCode.CHAT.TIMEOUT:
                timeout_msg = _blocked_message(blocked_resp, t(I18nKey.CHAT_TIMEOUT))
                recorder.set_error(timeout_msg)
                await recorder.finish_streaming("failed", now(), timeout_msg)
                yield emitter.emit(
                    SseEventType.ERROR.value,
                    chat_error_event(blocked_resp.code, timeout_msg),
                )
                return
            message = _blocked_message(blocked_resp, t(I18nKey.GUARDRAIL_BLOCKED))
            recorder.add_content(message)
            at = now()
            if not await recorder.persist_streaming_chunk(
                at, event_type="content", content=message
            ):
                await recorder.finish_streaming(
                    "failed", now(), t(I18nKey.CHAT_PERSIST_FAILED)
                )
                yield emitter.emit(
                    SseEventType.ERROR.value,
                    chat_error_event(
                        ErrorCode.CHAT.PERSIST_FAILED, t(I18nKey.CHAT_PERSIST_FAILED)
                    ),
                )
                return
            recorder.mark_answered(at)
            if not await recorder.finish_streaming("completed", at):
                yield emitter.emit(
                    SseEventType.ERROR.value,
                    chat_error_event(
                        ErrorCode.CHAT.PERSIST_FAILED, t(I18nKey.CHAT_PERSIST_FAILED)
                    ),
                )
                return
            yield emitter.emit(
                SseEventType.DELTA.value,
                SseMessageFactory.delta(ChatDeltaData(content=message)),
            )
            yield emitter.emit(
                SseEventType.DONE.value, SseMessageFactory.done(recorder.answered_at)
            )
            return

        # ── Phase 2: RAG + 推理（超时预算覆盖整段，见 generate_answer） ──
        references: list[ChatReferenceData] = []
        async for token in generate_answer(
            http_request.app.state,
            body.query,
            body.reason,
            references_out=references,
        ):
            # 根据 token 类型发射不同事件：
            #   reasoning → event: "reasoning"（推理过程）
            #   content   → event: "delta"（正文回答）
            at = now()
            recorder.record_token(token.type, token.content, at)
            is_reasoning = token.type == STREAM_TYPE_REASONING
            if not await recorder.persist_streaming_chunk(
                at,
                event_type="reasoning" if is_reasoning else "content",
                content=token.content,
            ):
                error_msg = t(I18nKey.CHAT_PERSIST_FAILED)
                recorder.set_error(error_msg)
                await recorder.finish_streaming("failed", now(), error_msg)
                yield emitter.emit(
                    SseEventType.ERROR.value,
                    chat_error_event(ErrorCode.CHAT.PERSIST_FAILED, error_msg),
                )
                return
            event_name = (
                SseEventType.REASONING.value
                if is_reasoning
                else SseEventType.DELTA.value
            )
            yield emitter.emit(
                event_name,
                SseMessageFactory.delta(ChatDeltaData(content=token.content)),
            )

        # 所有内容包均已逐包提交；完成状态成功提交后才允许发送 done。
        answered_at = now()
        recorder.mark_answered(answered_at)
        references_payload = [
            reference.model_dump(mode="json") for reference in references
        ]
        if not await recorder.finish_streaming(
            "completed", answered_at, references=references_payload
        ):
            yield emitter.emit(
                SseEventType.ERROR.value,
                chat_error_event(
                    ErrorCode.CHAT.PERSIST_FAILED, t(I18nKey.CHAT_PERSIST_FAILED)
                ),
            )
            return

        # ── done 事件（结束包） ──
        yield emitter.emit(
            SseEventType.DONE.value,
            SseMessageFactory.done(recorder.answered_at, references=references),
        )
        logger.info("流式聊天请求完成 | lastEventId=%s", emitter.last_event_id)

    except GatewayRequestError as e:
        error_code = (
            ErrorCode.CHAT.TIMEOUT
            if e.code == "Gateway.TIMEOUT"
            else ErrorCode.SYSTEM.AI_FAILURE
        )
        err_msg = (
            t(I18nKey.CHAT_TIMEOUT)
            if e.code == "Gateway.TIMEOUT"
            else t(I18nKey.SYS_AI_FAILURE)
        )
        recorder.set_error(err_msg)
        await recorder.finish_streaming("failed", now(), err_msg)
        logger.exception("流式聊天请求收到 gateway 错误 | gateway_code=%s", e.code)
        yield emitter.emit(
            SseEventType.ERROR.value, chat_error_event(error_code, err_msg)
        )
    except TimeoutError:
        # 超时：此前已经交付的内容均已落库；将轮次标记为失败再通知客户端。
        timeout_msg = t(I18nKey.CHAT_TIMEOUT)
        recorder.set_error(timeout_msg)
        await recorder.finish_streaming("failed", now(), timeout_msg)
        logger.warning("流式聊天请求超时")
        yield emitter.emit(
            SseEventType.ERROR.value,
            chat_error_event(ErrorCode.CHAT.TIMEOUT, timeout_msg),
        )
    except asyncio.CancelledError:
        # 客户端已断开，无需 re-raise（避免 ASGI 层记录 500），
        # 内容包已逐包落库；将轮次标记为失败，不展示客户端文案。
        logger.warning("【统计】流式SSE请求被客户端主动取消")
        await recorder.finish_streaming("failed", now())
        return
    except Exception as e:
        err_msg = get_safe_error_message(e)
        recorder.set_error(err_msg)
        await recorder.finish_streaming("failed", now(), err_msg)
        logger.exception("流式聊天请求失败")
        yield emitter.emit(
            SseEventType.ERROR.value, chat_error_event(ErrorCode.CHAT.UNKNOWN, err_msg)
        )
    finally:
        # 覆盖生成器被直接关闭等未经过普通异常分支的退出路径。
        if recorder.streaming_started and not recorder.streaming_finish_attempted:
            await recorder.finish_streaming("failed", now(), recorder.error_msg)
