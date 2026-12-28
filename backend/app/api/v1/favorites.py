"""收藏接口（docs/06 §5.10）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.core.response import success
from app.models.user import User
from app.schemas.misc import (
    ArticleFavoriteCreate,
    ArticleFavoriteUpdate,
    FavoriteCreate,
    FavoriteUpdate,
    NewsFavoriteCreate,
)
from app.services.article_favorite import article_favorite_service
from app.services.favorite import favorite_service
from app.services.news_favorite import news_favorite_service

router = APIRouter(prefix="/favorites", tags=["09 Favorites"])


@router.get("/news")
def list_news_favorites(
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=100),
    q: str = Query("", max_length=100),
    category: str = Query("all", max_length=20),
    region: str = Query("all", max_length=20),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """我的资讯收藏（与 /favorites 的问答收藏分开），支持关键词、领域与地区筛选。"""
    return success(
        news_favorite_service.list(
            db, user, page, size, q=q, category=category, region=region
        )
    )


@router.post("/news")
def add_news_favorite(
    payload: NewsFavoriteCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(news_favorite_service.add(db, user, payload.model_dump()))


@router.delete("/news/{news_id}")
def remove_news_favorite(
    news_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(news_favorite_service.remove(db, user, news_id))


@router.get("/articles/keys")
def list_article_favorite_keys(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """返回当前用户已收藏条文/知识点的 key 列表（格式 source_type:source_id）。"""
    return success({"keys": article_favorite_service.favorite_keys(db, user)})


@router.get("/articles")
def list_article_favorites(
    page: int = Query(1, ge=1),
    size: int = Query(12, ge=1, le=100),
    q: str = Query("", max_length=100),
    source_type: str = Query("all", max_length=30),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(
        article_favorite_service.list(db, user, page, size, q=q, source_type=source_type)
    )


@router.post("/articles")
def add_article_favorite(
    payload: ArticleFavoriteCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(article_favorite_service.add(db, user, payload.model_dump()))


@router.put("/articles/{source_type}/{source_id}")
def update_article_favorite_note(
    source_type: str,
    source_id: int,
    payload: ArticleFavoriteUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(
        article_favorite_service.update_note(db, user, source_type, source_id, payload.note)
    )


@router.delete("/articles/{source_type}/{source_id}")
def remove_article_favorite(
    source_type: str,
    source_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(article_favorite_service.remove(db, user, source_type, source_id))


@router.get("")
def list_favorites(
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=100),
    q: str = Query("", max_length=100),
    only_noted: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(
        favorite_service.list(db, user, page, size, q=q, only_noted=only_noted)
    )


@router.post("")
def add_favorite(
    payload: FavoriteCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(favorite_service.add(db, user, payload.message_id, payload.note))


@router.put("/{message_id}")
def update_favorite(
    message_id: int,
    payload: FavoriteUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(favorite_service.update_note(db, user, message_id, payload.note))


@router.delete("/{message_id}")
def remove_favorite(
    message_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return success(favorite_service.remove(db, user, message_id))
