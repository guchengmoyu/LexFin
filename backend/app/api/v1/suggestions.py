"""用户直接提交的意见与建议（区别于绑定问答消息的点赞/点踩）。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.constants import Role
from app.core.deps import get_current_user, get_db, require_role
from app.core.response import success
from app.models.user import User
from app.schemas.misc import SuggestionCreate, SuggestionUpdate
from app.services.suggestion import suggestion_service

router = APIRouter(prefix="/suggestions", tags=["12 User Suggestions"])


@router.post("")
def create_suggestion(
    payload: SuggestionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(suggestion_service.create(db, user, payload.model_dump()))


@router.get("/mine")
def my_suggestions(
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=50),
    status: Optional[str] = Query(None, max_length=20),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(suggestion_service.list_mine(db, user, page, size, status=status))


@router.delete("/{suggestion_id}")
def delete_my_suggestion(
    suggestion_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """撤回本人待处理的意见建议。"""
    return success(suggestion_service.delete_mine(db, user, suggestion_id))


@router.get("")
def list_suggestions(
    status: Optional[str] = None,
    category: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(require_role(Role.editor)),
):
    return success(
        suggestion_service.list_admin(
            db, {"status": status, "category": category}, page, size
        )
    )


@router.put("/{suggestion_id}")
def update_suggestion(
    suggestion_id: int,
    payload: SuggestionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(Role.editor)),
):
    return success(
        suggestion_service.update_status(db, user, suggestion_id, payload.model_dump())
    )
