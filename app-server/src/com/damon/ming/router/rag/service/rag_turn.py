# app-server/src/com/damon/ming/router/rag/service/rag_turn.py
"""
一轮对话的落库记录器 —— chat 链路专用。

rag_router 把本轮交付内容喂进来：
  - 标题口径：用户问题前 40 字符（与历史列表展示一致）
  - 落库通过统一线程池入口执行，同步 DB I/O 不阻塞事件循环
  - 流式链路按 SSE 包逐次提交；同步链路在回答结束后一次性写入
  - 写入异常转换为 bool，由流式调用方在发包前中断

落库字段直接对应 history_turns 表，写入能力由 history 服务提供。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from src.com.damon.ming.ai.inference.base_inference import STREAM_TYPE_REASONING
from src.com.damon.ming.app.thread_pools import run_in_pool
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.history.service.history_service import HistoryService
from src.com.damon.ming.utils.time import now

logger = pin("chat.turn")

# 会话标题取用户问题前 N 字符（与历史列表展示口径一致）
TITLE_MAX_LEN = 40


class RagTurnRecorder:
    """记录一轮对话的交付内容，支持流式增量写入和同步整轮写入。

    用法：
        recorder = _create_recorder(request, body)    # turn_id 自动生成
        recorder.record_token(token_type, text, at)   # 流式逐 token
        await recorder.begin_streaming()              # 流式：先建轮次
        await recorder.persist_streaming_chunk(...)  # 流式：逐包提交后发送
        recorder.add_content(text)                    # 拦截文案 / 同步正文
        recorder.set_error(msg)                       # 失败轮次
        ok = await recorder.persist()                 # 同步：整轮写入
    """

    def __init__(
        self,
        user_id: int,
        turn_id: str,
        conversation_id: str,
        query: str,
        query_at: datetime,
        db_executor: ThreadPoolExecutor,
        allow_create_conversation: bool = True,
    ) -> None:
        self._user_id = user_id
        self._turn_id = turn_id
        self._conversation_id = conversation_id
        self._query = query
        self._query_at = query_at
        self._db_executor = db_executor
        self._allow_create_conversation = allow_create_conversation

        self._content_parts: list[str] = []
        self._reasoning_parts: list[str] = []
        self._references: list[dict[str, Any]] = []
        self._first_token_at: datetime | None = None
        self._reasoning_done_at: datetime | None = None
        self._answered_at: datetime | None = None
        self._error_msg: str | None = None
        self._status = "completed"
        self._persistence_skipped = False
        self._streaming_started = False
        self._streaming_finished = False
        self._streaming_finish_attempted = False
        self._stream_chunk_seq = 0

        self.attempted = False
        self.succeeded = False
        self._retried = False

    # ---- 内容累积 -------------------------------------------------------

    def add_content(self, text: str) -> None:
        """累积正文（拦截文案 / 同步回答）。"""
        if text:
            self._content_parts.append(text)

    def add_reasoning(self, text: str) -> None:
        """累积推理文本。"""
        if text:
            self._reasoning_parts.append(text)

    def record_token(self, token_type: str, text: str, at: datetime) -> None:
        """流式 token 入口：一次调用完成时刻标记 + 内容累积。"""
        if self._first_token_at is None:
            self._first_token_at = at
        if token_type == STREAM_TYPE_REASONING:
            self.add_reasoning(text)
            self._reasoning_done_at = at
        else:
            self.add_content(text)

    def mark_answered(self, at: datetime) -> None:
        """标记回答完成时刻。"""
        self._answered_at = at

    def set_error(self, msg: str | None) -> None:
        """设置用户可见的异常提示（成功 / 主动取消为 None）。"""
        self._error_msg = msg
        if msg:
            self._status = "failed"

    def set_references(self, references: list[dict[str, Any]]) -> None:
        """记录本轮回答使用的来源快照，随轮次一起持久化。"""
        self._references = list(references)

    def skip_persistence(self) -> None:
        """跳过未交付给客户端的同步回答持久化。"""
        self._persistence_skipped = True

    # ---- 内容读取 -------------------------------------------------------

    @property
    def content(self) -> str:
        """已累积的正文（同步链路缓冲拼接后回传客户端）。"""
        return "".join(self._content_parts)

    @property
    def reasoning(self) -> str:
        """已累积的推理文本（与流式链路同口径）。"""
        return "".join(self._reasoning_parts)

    # ---- 标识读取 -------------------------------------------------------

    @property
    def turn_id(self) -> str:
        """本轮 id（工厂自动生成，与 SSE start 事件下发的是同一个）。"""
        return self._turn_id

    @property
    def streaming_started(self) -> bool:
        return self._streaming_started

    @property
    def streaming_finished(self) -> bool:
        return self._streaming_finished

    @property
    def streaming_finish_attempted(self) -> bool:
        return self._streaming_finish_attempted

    @property
    def error_msg(self) -> str | None:
        return self._error_msg

    @property
    def conversation_id(self) -> str:
        """所属会话 id（拦截轮次也要落库，需要会话归属）。"""
        return self._conversation_id

    @property
    def query_at(self) -> datetime:
        """提问时刻（请求到达即采集），与落库字段、start 事件下发的是同一时刻。"""
        return self._query_at

    @property
    def answered_at(self) -> datetime:
        """回答完成时刻；persist 前初始化，并与落库字段保持一致。"""
        assert self._answered_at is not None
        return self._answered_at

    # ---- 落库 -----------------------------------------------------------

    async def begin_streaming(self) -> bool:
        """先创建 processing 轮次；成功后 SSE 才能发送 start。"""
        try:
            ok = bool(await run_in_pool(self._db_executor, self._begin_streaming_sync))
        except Exception:
            logger.exception(
                "创建流式轮次失败 | conversation_id=%s", self._conversation_id
            )
            return False
        self._streaming_started = ok
        return ok

    def _begin_streaming_sync(self) -> bool:
        return HistoryService.begin_streaming_turn(
            user_id=self._user_id,
            turn_id=self._turn_id,
            conversation_id=self._conversation_id,
            title=self._query[:TITLE_MAX_LEN],
            query=self._query,
            query_at=self._query_at,
            allow_create_conversation=self._allow_create_conversation,
        )

    async def persist_streaming_chunk(
        self, at: datetime, *, event_type: str, content: str
    ) -> bool:
        """追加正文/推理；调用方只能在成功后发送对应 SSE 事件。"""
        if not self._streaming_started:
            return False
        try:
            ok = bool(
                await run_in_pool(
                    self._db_executor,
                    self._persist_streaming_chunk_sync,
                    at,
                    self._stream_chunk_seq + 1,
                    event_type,
                    content,
                )
            )
        except Exception:
            logger.exception(
                "流式片段落库异常 | conversation_id=%s", self._conversation_id
            )
            return False
        if ok:
            self._stream_chunk_seq += 1
        return ok

    def _persist_streaming_chunk_sync(
        self,
        at: datetime,
        chunk_seq: int,
        event_type: str,
        chunk_content: str,
    ) -> bool:
        return HistoryService.update_streaming_turn(
            turn_id=self._turn_id,
            chunk_seq=chunk_seq,
            event_type=event_type,
            chunk_content=chunk_content,
            first_token_at=self._first_token_at,
            reasoning_done_at=self._reasoning_done_at,
            updated_at=at,
        )

    async def finish_streaming(
        self,
        status: str,
        at: datetime,
        error_msg: str | None = None,
        references: list[dict[str, Any]] | None = None,
    ) -> bool:
        """将流式轮次从 processing 置为 completed/failed。"""
        if not self._streaming_started:
            return False
        self._streaming_finish_attempted = True
        try:
            ok = bool(
                await run_in_pool(
                    self._db_executor,
                    HistoryService.finish_streaming_turn,
                    self._turn_id,
                    status,
                    at,
                    error_msg,
                    references,
                )
            )
        except Exception:
            logger.exception(
                "结束流式轮次失败 | conversation_id=%s", self._conversation_id
            )
            return False
        if ok and status == "completed":
            self._answered_at = at
        if ok:
            self._streaming_finished = True
        return ok

    async def persist(self) -> bool:
        """把本轮已交付内容落库，返回是否写入成功。

        只尝试一次：重复调用直接返回上一次结果，由调用方用 succeeded
        判断是否需要 finally 兜底重试。

        DB 存的就是服务端实际交付给客户端的内容：正文 + 推理 + 异常提示，
        不含堆栈 / 错误码 / 日志。
        turn_id 由工厂自动生成，与 SSE start 事件下发的 turnId 一致，
        保证「客户端看到的」与「DB 里的」是同一轮。
        """
        if self._persistence_skipped:
            return False
        if self.attempted:
            return self.succeeded
        self.attempted = True
        self._answered_at = self._answered_at or now()
        try:
            ok = bool(await run_in_pool(self._db_executor, self._persist_sync))
        except Exception:
            logger.exception("轮次落库异常 | conversation_id=%s", self._conversation_id)
            return False
        self.succeeded = ok
        return ok

    async def ensure_persisted(self) -> bool:
        """确保本轮已落库：未成功时重试一次（兜底）。

        成功路径已落库 → 直接返回 True；未尝试或上次失败 → 重试一次。
        瞬时 DB 故障不应让一轮已交付的回答丢失（append_turn 内部已有
        重试，这里是第二道兜底）。重试只发生一次，避免失败路径无限重试。
        """
        if self._persistence_skipped:
            return False
        if self.succeeded:
            return True
        if self._retried:
            return False
        self._retried = True
        self.attempted = False
        return await self.persist()

    def _persist_sync(self) -> bool:
        """同步落库（在线程池中执行）。"""
        return bool(
            HistoryService.save_turn(
                user_id=self._user_id,
                turn_id=self._turn_id,
                conversation_id=self._conversation_id,
                title=self._query[:TITLE_MAX_LEN],
                query=self._query,
                reasoning="".join(self._reasoning_parts),
                content="".join(self._content_parts),
                status=self._status,
                query_at=self._query_at,
                first_token_at=self._first_token_at,
                reasoning_done_at=self._reasoning_done_at,
                answered_at=self.answered_at,
                error_msg=self._error_msg,
                references=self._references,
                allow_create_conversation=self._allow_create_conversation,
            )
        )
