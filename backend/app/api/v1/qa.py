"""问答接口（docs/06 §5.8/§5.9）：非流式 /qa/ask + SSE 流式 /qa/ask/stream。

SSE 事件序列：meta（检索完成立即下发）→ token* → ping(15s) → done / error。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, limit_qa
from app.core.response import success
from app.db.session import get_session_factory
from app.models.user import User
from app.schemas.qa import QaAskRequest
from app.services.qa import qa_service

router = APIRouter(tags=["07 QA / 08 Sessions"])

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",  # 关键：关闭 Nginx 缓冲，否则 SSE 被攒批
}


def _sse_format(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/qa/ask")
async def ask(
    payload: QaAskRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    _limit: None = Depends(limit_qa),
):
    data = await qa_service.ask(db, user, payload.model_dump())
    return success(data)


@router.post("/qa/ask/stream")
async def ask_stream(
    payload: QaAskRequest,
    user: User = Depends(get_current_user),
    _limit: None = Depends(limit_qa),
):
    """SSE 流式问答（前端默认）。客户端断开时服务端仍把已生成内容落库（docs/06 §5.8 规则 4）。"""

    async def event_generator():
        # FastAPI 0.115 会在响应开始下发之前就执行 Depends(get_db) 的收尾（关闭 Session），
        # 而问答的落库与 _finalize 都发生在流内，继续复用该 Session 会重新 checkout
        # 一条连接且再无人归还 —— 每条流式问答泄漏 1 条 MySQL 连接，约 30 次后连接池
        # 耗尽（QueuePool limit of size 10 overflow 20 reached / 500）。故此处自持 Session。
        db: Session = get_session_factory()()
        queue: asyncio.Queue = asyncio.Queue()
        producer = qa_service.ask_stream(db, user, payload.model_dump())

        async def produce() -> None:
            try:
                async for event in producer:
                    await queue.put(event)
            except Exception as exc:  # noqa: BLE001
                await queue.put(("error", {"code": 50030, "message": f"生成失败：{exc}"}))
            finally:
                await queue.put(None)  # 结束哨兵

        task = asyncio.create_task(produce())
        import time

        last_emit = time.monotonic()
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield _sse_format("ping", {"ts": int(time.time())})  # 防代理层断连
                    continue
                if event is None:
                    break
                name, data = event
                yield _sse_format(name, data)
                last_emit = time.monotonic()
        finally:
            # 客户端断开：先取消生产者并等它真正收尾（_finalize 仍在写库），再释放自持 Session；
            # 顺序反过来（先 close）会让 _finalize 的 commit 把 Session 重新打开，又漏一条连接。
            if not task.done():
                task.cancel()
            with contextlib.suppress(BaseException):
                await task
            db.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers=SSE_HEADERS,
    )


# --------------------------------------------------------------------------- #
#  会话与历史（docs/06 §5.9）
# --------------------------------------------------------------------------- #
@router.get("/qa/sessions")
def list_sessions(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    keyword: Optional[str] = Query(None, max_length=100, description="匹配会话标题或问答正文"),
    date: Optional[str] = Query(None, max_length=20, description="最后活跃日期，格式 YYYY-MM-DD"),
    user_id: Optional[int] = Query(None, ge=1, description="仅管理员可用：按用户编号筛选"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(
        qa_service.list_sessions(
            db,
            user,
            page,
            size,
            keyword=keyword.strip() if keyword else None,
            date_str=date.strip() if date else None,
            user_id=user_id,
        )
    )


@router.get("/qa/sessions/{session_no}")
def session_detail(
    session_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.session_detail(db, user, session_no))


@router.delete("/qa/sessions/{session_no}")
def delete_session(
    session_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.delete_session(db, user, session_no))


@router.get("/qa/messages/{message_id}")
def message_detail(
    message_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.message_detail(db, user, message_id))
