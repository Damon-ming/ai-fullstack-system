# app-server/src/com/damon/ming/router/history/history_store.py
"""
对话历史 存储层。

职责：
  - 会话（history_conversations）与轮次（history_turns）的 CRUD
  - 按 user_id 隔离，不同用户互不干扰
  - 分页列表查询（不含轮次正文，按 updated_at 倒序）
  - 详情查询（会话 + 轮次列表，按 query_at 升序）
  - 写入（append_turn：轮次纯 INSERT，无读改写竞态）

详情读取与删除均在事务内提交：会话头与轮次同生共死，不出现撕裂视图。
存储：通过共享连接池持久化。
"""

import hashlib
import time
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import (
    InterfaceError,
    OperationalError,
)
from sqlalchemy.exc import (
    TimeoutError as SqlTimeoutError,
)
from src.com.damon.ming.app.tables.account_tables import users
from src.com.damon.ming.app.tables.history_tables import (
    HistoryConversationRow,
    HistoryDetailRow,
    HistoryTurnRow,
    history_conversations,
    history_turns,
)
from src.com.damon.ming.db import get_default_db
from src.com.damon.ming.log import pin
from src.com.damon.ming.router.history.cursor_codec import (
    CursorCodecError,
    decode_cursor_payload,
    encode_cursor_payload,
)
from src.com.damon.ming.utils.time import now

logger = pin("history.store")
MAX_PINNED_CONVERSATIONS = 30


class InvalidHistoryCursor(ValueError):
    """历史记录分页游标格式错误。"""


class PinHistoryResult(str, Enum):
    """置顶会话操作结果。"""

    PINNED = "pinned"
    ALREADY_PINNED = "already_pinned"
    LIMIT_REACHED = "limit_reached"
    NOT_FOUND = "not_found"


class UnpinHistoryResult(str, Enum):
    """取消置顶会话操作结果。"""

    UNPINNED = "unpinned"
    ALREADY_UNPINNED = "already_unpinned"
    NOT_FOUND = "not_found"


class DeleteHistoryResult(str, Enum):
    """删除会话操作结果。"""

    DELETED = "deleted"
    NOT_FOUND = "not_found"
    IN_PROGRESS = "in_progress"


def _encode_cursor(query_at: datetime, turn_id: str) -> str:
    return encode_cursor_payload({"queryAt": query_at.isoformat(), "turnId": turn_id})


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        value = decode_cursor_payload(cursor)
        query_at = datetime.fromisoformat(value["queryAt"])
        turn_id = value["turnId"]
        if not isinstance(turn_id, str) or not turn_id:
            raise ValueError
        return query_at, turn_id
    except (CursorCodecError, ValueError, KeyError, TypeError) as exc:
        raise InvalidHistoryCursor("分页游标无效") from exc


def _encode_list_cursor(updated_at: datetime, conversation_id: str) -> str:
    return encode_cursor_payload(
        {"updatedAt": updated_at.isoformat(), "conversationId": conversation_id}
    )


def _decode_list_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        value = decode_cursor_payload(cursor)
        updated_at = datetime.fromisoformat(value["updatedAt"])
        conversation_id = value["conversationId"]
        if not isinstance(conversation_id, str) or not conversation_id:
            raise ValueError
        return updated_at, conversation_id
    except (CursorCodecError, ValueError, KeyError, TypeError) as exc:
        raise InvalidHistoryCursor("分页游标无效") from exc


def _db():
    return get_default_db()


def _run_transaction(operation):
    """在单个事务内执行 operation(conn)；失败直接向调用方抛出。"""
    db = _db()
    with db.transaction() as conn:
        return operation(conn)


class _StreamTurnUnavailable(Exception):
    """流式轮次已被删除或结束，不应继续追加内容。"""


def _run_stream_transaction(operation, label: str):
    """按 DB 配置重试流式事务；调用方需保证操作有幂等键。"""
    db = _db()
    attempts = max(1, db.retry_count)
    for attempt in range(1, attempts + 1):
        try:
            with db.transaction() as conn:
                return operation(conn)
        except (OperationalError, InterfaceError, SqlTimeoutError):
            if attempt >= attempts:
                logger.error(
                    "流式数据库事务最终失败 | operation=%s | attempts=%s",
                    label,
                    attempts,
                )
                raise
            delay = db.backoff_seconds * attempt
            logger.warning(
                "流式数据库事务失败，将重试 | operation=%s | attempt=%s/%s | delay=%s",
                label,
                attempt,
                attempts,
                delay,
            )
            time.sleep(delay)


# ---------------------------------------------------------------------------
# 列表 & 分页
# ---------------------------------------------------------------------------


def list_history(
    user_id: int,
    limit: int,
    cursor: str | None,
) -> tuple[
    list[HistoryConversationRow], list[HistoryConversationRow], bool, str | None
]:
    """置顶会话全部返回；普通会话按 updated_at/id 倒序游标分页。"""
    cursor_values = _decode_list_cursor(cursor) if cursor else None
    base = select(history_conversations).where(
        history_conversations.c.user_id == user_id
    )
    query = base.where(history_conversations.c.is_pinned.is_(False))
    if cursor_values:
        cursor_at, cursor_id = cursor_values
        query = query.where(
            or_(
                history_conversations.c.updated_at < cursor_at,
                and_(
                    history_conversations.c.updated_at == cursor_at,
                    history_conversations.c.id < cursor_id,
                ),
            )
        )

    with _db().transaction() as conn:
        pinned_rows = (
            conn.execute(
                base.where(history_conversations.c.is_pinned.is_(True))
                .order_by(
                    history_conversations.c.updated_at.desc(),
                    history_conversations.c.id.desc(),
                )
                .limit(MAX_PINNED_CONVERSATIONS)
            )
            .mappings()
            .all()
        )
        rows = (
            conn.execute(
                query.order_by(
                    history_conversations.c.updated_at.desc(),
                    history_conversations.c.id.desc(),
                ).limit(limit + 1)
            )
            .mappings()
            .all()
        )

    has_more = len(rows) > limit
    rows = rows[:limit]

    def _to_rows(values) -> list[HistoryConversationRow]:
        return [HistoryConversationRow(**row) for row in values]

    pinned_items = _to_rows(pinned_rows)
    items = _to_rows(rows)
    next_cursor = (
        _encode_list_cursor(items[-1].updated_at, items[-1].id)
        if has_more and items
        else None
    )
    return pinned_items, items, has_more, next_cursor


def search_history(
    user_id: int, keyword: str, limit: int = 20
) -> list[HistoryConversationRow]:
    """Search a user's conversations by title, query, or answer text."""
    pattern = f"%{keyword}%"
    matched = (
        select(history_turns.c.conversation_id)
        .where(
            or_(
                history_turns.c.query.ilike(pattern),
                history_turns.c.content.ilike(pattern),
            )
        )
        .distinct()
    )
    query = (
        select(history_conversations)
        .where(
            history_conversations.c.user_id == user_id,
            or_(
                history_conversations.c.title.ilike(pattern),
                history_conversations.c.id.in_(matched),
            ),
        )
        .order_by(
            history_conversations.c.is_pinned.desc(),
            history_conversations.c.updated_at.desc(),
        )
        .limit(limit)
    )
    with _db().transaction() as conn:
        rows = conn.execute(query).mappings().all()
    return [HistoryConversationRow(**row) for row in rows]


# ---------------------------------------------------------------------------
# 详情
# ---------------------------------------------------------------------------


def get_history(
    conversation_id: str,
    user_id: int,
    limit: int,
    cursor: str | None,
) -> HistoryDetailRow | None:
    """查询单个会话详情的一页轮次，按提问时间升序。

    会话头与轮次在同一事务内读取：中途不会被并发删除 / 写入插队，
    避免出现「会话已删、轮次还在」或反之的撕裂视图。
    """

    cursor_values = _decode_cursor(cursor) if cursor else None

    def _read(conn) -> HistoryDetailRow | None:
        c = (
            conn.execute(
                select(history_conversations).where(
                    history_conversations.c.id == conversation_id,
                    history_conversations.c.user_id == user_id,
                )
            )
            .mappings()
            .first()
        )
        if c is None:
            return None
        conversation = HistoryConversationRow(**c)

        turn_query = select(history_turns).where(
            history_turns.c.conversation_id == conversation_id
        )
        if cursor_values:
            cursor_at, cursor_turn_id = cursor_values
            turn_query = turn_query.where(
                or_(
                    history_turns.c.query_at > cursor_at,
                    and_(
                        history_turns.c.query_at == cursor_at,
                        history_turns.c.turn_id > cursor_turn_id,
                    ),
                )
            )
        page_rows = (
            conn.execute(
                turn_query.order_by(
                    history_turns.c.query_at.asc(), history_turns.c.turn_id.asc()
                ).limit(limit + 1)
            )
            .mappings()
            .all()
        )
        has_more = len(page_rows) > limit
        turn_rows = page_rows[:limit]
        turns = [HistoryTurnRow(**row) for row in turn_rows]
        next_cursor = (
            _encode_cursor(turn_rows[-1]["query_at"], turn_rows[-1]["turn_id"])
            if has_more and turn_rows
            else None
        )
        return HistoryDetailRow(
            conversation=conversation,
            turns=turns,
            has_more=has_more,
            next_cursor=next_cursor,
        )

    return _run_transaction(_read)


# ---------------------------------------------------------------------------
# 写入：append_turn
# ---------------------------------------------------------------------------


def append_turn(
    user_id: int,
    turn_id: str,
    conversation_id: str,
    title: str,
    query: str,
    reasoning: str | None,
    content: str,
    status: str,
    query_at: datetime,
    first_token_at: datetime | None,
    reasoning_done_at: datetime | None,
    answered_at: datetime,
    error_msg: str | None,
    references: list[dict[str, Any]] | None = None,
    allow_create_conversation: bool = True,
) -> str:
    """写入一轮问答，返回会话 id（写入被拒绝时返回空串）。

    本模块是会话数据的唯一写入方：
      - 会话不存在 → 按 conversation_id 新建
      - 会话已存在 → 仅刷新 updated_at
    会话必须属于当前 user_id，否则整轮写入被拒绝。

    turn_id 由调用方生成，需全局唯一。
    status 由调用方明确传入，避免失败轮次被标成 completed。

    轮次为纯 INSERT，不像旧的「读出 messages → 拼接 → 写回」那样存在
    并发覆盖竞态。

    会话 upsert 与轮次插入在同一事务内提交：任一步失败则整体回滚，
    避免留下「有会话、无轮次」的空壳行。

    事务失败时直接向调用方抛出，不在本模块内重试。
    """
    db = _db()
    with db.transaction() as conn:
        if allow_create_conversation:
            statement = pg_insert(history_conversations).values(
                id=conversation_id,
                user_id=user_id,
                title=title,
                created_at=answered_at,
                updated_at=answered_at,
            )
            rows = conn.execute(
                statement.on_conflict_do_update(
                    index_elements=[history_conversations.c.id],
                    set_={
                        history_conversations.c.updated_at: statement.excluded.updated_at
                    },
                    where=history_conversations.c.user_id == statement.excluded.user_id,
                ).returning(history_conversations.c.id)
            ).fetchall()
        else:
            rows = conn.execute(
                history_conversations.update()
                .where(
                    history_conversations.c.id == conversation_id,
                    history_conversations.c.user_id == user_id,
                )
                .values(updated_at=answered_at)
                .returning(history_conversations.c.id)
            ).fetchall()
        if not rows:
            logger.warning(
                "会话不存在或不属于当前用户，已跳过轮次写入 | id=%s",
                conversation_id,
            )
            return ""

        conn.execute(
            pg_insert(history_turns)
            .values(
                turn_id=turn_id,
                conversation_id=conversation_id,
                query=query,
                reasoning=reasoning or None,
                content=content,
                references=references or [],
                status=status,
                last_chunk_seq=0,
                last_chunk_type=None,
                last_chunk_hash=None,
                error_msg=error_msg or None,
                query_at=query_at,
                first_token_at=first_token_at,
                reasoning_done_at=reasoning_done_at,
                answered_at=answered_at,
            )
            .on_conflict_do_nothing(index_elements=[history_turns.c.turn_id])
        )
    logger.info(
        "轮次已写入 | conversation_id=%s | turn_id=%s | reasoning=%s",
        conversation_id,
        turn_id,
        "yes" if reasoning else "no",
    )
    return conversation_id


def begin_streaming_turn(
    user_id: int,
    turn_id: str,
    conversation_id: str,
    title: str,
    query: str,
    query_at: datetime,
    allow_create_conversation: bool = True,
) -> bool:
    """创建空的流式轮次；只有提交成功后调用方才能发送 start 事件。"""

    def _begin(conn) -> bool:
        if allow_create_conversation:
            statement = pg_insert(history_conversations).values(
                id=conversation_id,
                user_id=user_id,
                title=title,
                created_at=query_at,
                updated_at=query_at,
            )
            rows = conn.execute(
                statement.on_conflict_do_update(
                    index_elements=[history_conversations.c.id],
                    set_={
                        history_conversations.c.updated_at: statement.excluded.updated_at
                    },
                    where=history_conversations.c.user_id == statement.excluded.user_id,
                ).returning(history_conversations.c.id)
            ).fetchall()
        else:
            rows = conn.execute(
                history_conversations.update()
                .where(
                    history_conversations.c.id == conversation_id,
                    history_conversations.c.user_id == user_id,
                )
                .values(updated_at=query_at)
                .returning(history_conversations.c.id)
            ).fetchall()
        if not rows:
            return False

        inserted = conn.execute(
            pg_insert(history_turns)
            .values(
                turn_id=turn_id,
                conversation_id=conversation_id,
                query=query,
                reasoning=None,
                content="",
                references=[],
                status="processing",
                last_chunk_seq=0,
                last_chunk_type=None,
                last_chunk_hash=None,
                error_msg=None,
                query_at=query_at,
                first_token_at=None,
                reasoning_done_at=None,
                answered_at=query_at,
            )
            .on_conflict_do_nothing(index_elements=[history_turns.c.turn_id])
            .returning(history_turns.c.turn_id)
        ).scalar_one_or_none()
        if inserted is None:
            existing = conn.execute(
                select(
                    history_turns.c.conversation_id,
                    history_turns.c.query,
                    history_turns.c.query_at,
                    history_turns.c.status,
                ).where(history_turns.c.turn_id == turn_id)
            ).first()
            return bool(
                existing is not None
                and existing.conversation_id == conversation_id
                and existing.query == query
                and existing.query_at == query_at
                and existing.status == "processing"
            )
        return True

    result = _run_stream_transaction(_begin, "begin_turn")
    if result:
        logger.info(
            "流式轮次已创建 | conversation_id=%s | turn_id=%s",
            conversation_id,
            turn_id,
        )
    return result


def update_streaming_turn(
    turn_id: str,
    chunk_seq: int,
    event_type: str,
    chunk_content: str,
    first_token_at: datetime | None,
    reasoning_done_at: datetime | None,
    updated_at: datetime,
) -> bool:
    """幂等追加一个 SSE 包；保存最后包元数据以识别事务重试。"""
    if event_type not in {"reasoning", "content"}:
        raise ValueError(f"Unsupported stream event type: {event_type}")
    chunk_hash = hashlib.sha256(chunk_content.encode("utf-8")).hexdigest()

    def _update(conn) -> bool:
        conversation_id = conn.execute(
            select(history_turns.c.conversation_id).where(
                history_turns.c.turn_id == turn_id
            )
        ).scalar_one_or_none()
        if conversation_id is None:
            return False
        conversation = conn.execute(
            select(history_conversations.c.id)
            .where(history_conversations.c.id == conversation_id)
            .with_for_update()
        ).first()
        if conversation is None:
            return False

        text_column = (
            history_turns.c.reasoning
            if event_type == "reasoning"
            else history_turns.c.content
        )
        appended = func.coalesce(text_column, "") + chunk_content
        result = conn.execute(
            history_turns.update()
            .where(
                history_turns.c.turn_id == turn_id,
                history_turns.c.status == "processing",
                history_turns.c.last_chunk_seq == chunk_seq - 1,
            )
            .values(
                {
                    text_column: appended,
                    history_turns.c.first_token_at: first_token_at,
                    history_turns.c.reasoning_done_at: reasoning_done_at,
                    history_turns.c.last_chunk_seq: chunk_seq,
                    history_turns.c.last_chunk_type: event_type,
                    history_turns.c.last_chunk_hash: chunk_hash,
                }
            )
        )

        if result.rowcount != 1:
            existing = conn.execute(
                select(
                    history_turns.c.last_chunk_seq,
                    history_turns.c.last_chunk_type,
                    history_turns.c.last_chunk_hash,
                    history_turns.c.status,
                ).where(
                    history_turns.c.turn_id == turn_id,
                )
            ).first()
            return bool(
                existing is not None
                and existing.last_chunk_seq == chunk_seq
                and existing.last_chunk_type == event_type
                and existing.last_chunk_hash == chunk_hash
                and existing.status == "processing"
            )

        conv_result = conn.execute(
            history_conversations.update()
            .where(history_conversations.c.id == conversation_id)
            .values(updated_at=updated_at)
        )
        if conv_result.rowcount != 1:
            raise _StreamTurnUnavailable
        return True

    try:
        return _run_stream_transaction(_update, "append_chunk")
    except _StreamTurnUnavailable:
        return False


def finish_streaming_turn(
    turn_id: str,
    status: str,
    answered_at: datetime,
    error_msg: str | None = None,
    references: list[dict[str, Any]] | None = None,
) -> bool:
    """结束流式轮次；终态相同的重试按已成功处理。"""
    if status not in {"completed", "failed"}:
        raise ValueError(f"Unsupported streaming turn status: {status}")

    def _finish(conn) -> bool:
        conversation_id = conn.execute(
            select(history_turns.c.conversation_id).where(
                history_turns.c.turn_id == turn_id
            )
        ).scalar_one_or_none()
        if conversation_id is None:
            return False
        conversation = conn.execute(
            select(history_conversations.c.id)
            .where(history_conversations.c.id == conversation_id)
            .with_for_update()
        ).first()
        if conversation is None:
            return False

        result = conn.execute(
            history_turns.update()
            .where(
                history_turns.c.turn_id == turn_id,
                history_turns.c.status == "processing",
            )
            .values(
                status=status,
                error_msg=error_msg or None,
                answered_at=answered_at,
                references=references or [],
            )
        )
        if result.rowcount != 1:
            existing = conn.execute(
                select(
                    history_turns.c.status,
                    history_turns.c.error_msg,
                    history_turns.c.answered_at,
                    history_turns.c["references"],
                ).where(history_turns.c.turn_id == turn_id)
            ).first()
            if not (
                existing is not None
                and existing.status == status
                and existing.error_msg == (error_msg or None)
                and existing.answered_at == answered_at
                and existing._mapping["references"] == (references or [])
            ):
                return False

        return True

    return _run_stream_transaction(_finish, "finish_turn")


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------


def delete_history(conversation_id: str, user_id: int) -> DeleteHistoryResult:
    """删除整个会话；近期仍在生成的会话暂不允许删除。

    存在性校验与两条 DELETE 在同一事务内提交：要么全删，要么全不删，
    不会出现「轮次已删、会话还在」的中间态。
    """

    def _delete(conn) -> DeleteHistoryResult:
        conversation = conn.execute(
            select(history_conversations.c.id)
            .where(
                history_conversations.c.id == conversation_id,
                history_conversations.c.user_id == user_id,
            )
            .with_for_update()
        ).first()
        if conversation is None:
            return DeleteHistoryResult.NOT_FOUND

        active_cutoff = now() - timedelta(minutes=1)
        recent_processing_turn = conn.execute(
            select(history_turns.c.turn_id)
            .where(
                history_turns.c.conversation_id == conversation_id,
                history_turns.c.status == "processing",
                history_turns.c.query_at > active_cutoff,
            )
            .limit(1)
        ).first()
        if recent_processing_turn is not None:
            return DeleteHistoryResult.IN_PROGRESS

        # turns 与 conversations 之间是逻辑外键，需显式级联
        conn.execute(
            history_turns.delete().where(
                history_turns.c.conversation_id == conversation_id
            )
        )
        conn.execute(
            history_conversations.delete().where(
                history_conversations.c.id == conversation_id,
                history_conversations.c.user_id == user_id,
            )
        )
        return DeleteHistoryResult.DELETED

    result = _run_transaction(_delete)
    if result == DeleteHistoryResult.DELETED:
        logger.info("历史会话已删除 | id=%s", conversation_id)
    return result


def pin_history(conversation_id: str, user_id: int) -> PinHistoryResult:
    """置顶一个会话并返回操作结果。"""

    def _pin(conn) -> PinHistoryResult:
        # 同一用户的置顶操作串行化，确保并发请求也不会突破上限。
        conn.execute(
            select(users.c.user_id).where(users.c.user_id == user_id).with_for_update()
        ).fetchone()
        row = conn.execute(
            select(history_conversations.c.is_pinned)
            .where(
                history_conversations.c.id == conversation_id,
                history_conversations.c.user_id == user_id,
            )
            .with_for_update()
        ).fetchone()
        if row is None:
            return PinHistoryResult.NOT_FOUND
        if row[0]:
            return PinHistoryResult.ALREADY_PINNED

        pinned_count = conn.execute(
            select(func.count())
            .select_from(history_conversations)
            .where(
                history_conversations.c.user_id == user_id,
                history_conversations.c.is_pinned.is_(True),
            )
        ).scalar_one()
        if pinned_count >= MAX_PINNED_CONVERSATIONS:
            return PinHistoryResult.LIMIT_REACHED

        conn.execute(
            history_conversations.update()
            .where(history_conversations.c.id == conversation_id)
            .values(is_pinned=True)
        )
        return PinHistoryResult.PINNED

    return _run_transaction(_pin)


def unpin_history(conversation_id: str, user_id: int) -> UnpinHistoryResult:
    """取消置顶一个会话。"""

    def _unpin(conn) -> UnpinHistoryResult:
        # 与置顶操作使用相同的用户锁，避免并发置顶时状态与数量检查交错。
        conn.execute(
            select(users.c.user_id).where(users.c.user_id == user_id).with_for_update()
        ).fetchone()
        row = conn.execute(
            select(history_conversations.c.is_pinned)
            .where(
                history_conversations.c.id == conversation_id,
                history_conversations.c.user_id == user_id,
            )
            .with_for_update()
        ).fetchone()
        if row is None:
            return UnpinHistoryResult.NOT_FOUND
        if not row[0]:
            return UnpinHistoryResult.ALREADY_UNPINNED

        conn.execute(
            history_conversations.update()
            .where(
                history_conversations.c.id == conversation_id,
                history_conversations.c.user_id == user_id,
            )
            .values(is_pinned=False)
        )
        return UnpinHistoryResult.UNPINNED

    return _run_transaction(_unpin)
