"""问答接口（docs/06 §5.8/§5.9）：非流式 /qa/ask + SSE 流式 /qa/ask/stream。

SSE 事件序列：meta（检索完成立即下发）→ token* → ping(15s) → done / error。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.constants import Role
from app.core.deps import get_current_user, get_db, limit_qa, require_role
from app.core.response import success
from app.db.session import get_session_factory
from app.models.user import User
from app.schemas.qa import (
    QaAskRequest,
    SessionBatchDeleteRequest,
    SessionRenameRequest,
)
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
    days: Optional[int] = Query(None, ge=1, le=365, description="快捷时间范围（天数，如 1=今天 / 7=近7天 / 30=近30天）"),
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
            days=days,
            user_id=user_id,
        )
    )


@router.post("/qa/sessions/batch-delete")
def batch_delete_sessions(
    payload: SessionBatchDeleteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.batch_delete_sessions(db, user, payload.session_nos))


@router.get("/qa/sessions/{session_no}")
def session_detail(
    session_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.session_detail(db, user, session_no))


@router.patch("/qa/sessions/{session_no}")
def rename_session(
    session_no: str,
    payload: SessionRenameRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.rename_session(db, user, session_no, payload.title))


@router.delete("/qa/sessions/{session_no}")
def delete_session(
    session_no: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.delete_session(db, user, session_no))


@router.get("/qa/examples")
def qa_examples(
    count: int = Query(3, ge=1, le=8, description="返回示例问题条数"),
    kb_ids: Optional[str] = Query(None, description="逗号分隔的知识库 ID"),
    exclude: Optional[List[str]] = Query(None, description="需要避开的上一批示例问题"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """欢迎页随机示例问题（优先从已发布知识点跨分类均衡随机抽样）。"""
    parsed_kb_ids: List[int] = []
    if kb_ids:
        for part in kb_ids.split(","):
            part = part.strip()
            if part.isdigit():
                parsed_kb_ids.append(int(part))
    items = qa_service.random_examples(
        db,
        kb_ids=parsed_kb_ids or None,
        count=count,
        exclude=exclude,
    )
    return success({"items": items})


@router.post("/qa/messages/{message_id}/suggestions")
async def message_suggestions(
    message_id: int,
    count: int = Query(3, ge=1, le=5, description="返回追问条数"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """基于本轮问答上下文与会话历史去重，异步生成「猜你想问」。"""
    data = await qa_service.generate_followup_suggestions(db, user, message_id, limit=count)
    return success(data)


@router.get("/qa/cache/stats")
def qa_cache_stats(
    top_n: int = Query(10, ge=1, le=50, description="返回 Top 高频问题条数"),
    user: User = Depends(require_role(Role.admin)),
):
    """查看热点频次准入 + L1 精确 + L2 语义缓存统计（仅管理员）。"""
    return success(qa_service.cache_stats(top_n=top_n))


@router.delete("/qa/cache")
def qa_cache_clear(
    question: Optional[str] = Query(None, max_length=500, description="指定失效某条问题；不传则清空全部缓存"),
    include_frequency: bool = Query(False, description="全量清空时是否同步重置提问频次计数"),
    user: User = Depends(require_role(Role.admin)),
):
    """按问题失效或全量清空问答热点缓存（仅管理员）。"""
    return success(
        qa_service.invalidate_cache(question=question, include_frequency=include_frequency)
    )


@router.get("/qa/messages/{message_id}")
def message_detail(
    message_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(qa_service.message_detail(db, user, message_id))
