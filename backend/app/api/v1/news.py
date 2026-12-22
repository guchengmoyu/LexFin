"""近期金融资讯：后台自动刷新 + 手动刷新。"""
from __future__ import annotations

from datetime import date as Date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.core.response import success
from app.models.user import User
from app.services.news import news_service
from app.services.news_favorite import news_favorite_service

router = APIRouter(prefix="/news", tags=["11 Finance News"])


def _filter(
    data: dict,
    category: str = "all",
    q: str = "",
    region: str = "all",
    on_date: str = "",
) -> dict:
    items = data.get("items") or []
    if on_date:
        items = [x for x in items if str(x.get("published_at") or "")[:10] == on_date]
    if region in {"domestic", "overseas"}:
        items = [x for x in items if x.get("region") == region]
    if category in {"policy", "market"}:
        items = [x for x in items if x.get("category") == category]
    keyword = (q or "").strip().lower()
    if keyword:
        items = [
            x
            for x in items
            if keyword
            in f"{x.get('title', '')} {x.get('summary', '')} {x.get('publisher', '')}".lower()
        ]
    out = dict(data)
    out["items"] = items
    out["filtered_total"] = len(items)
    return out


@router.get("")
async def get_news(
    category: str = Query("all"),
    q: str = Query("", max_length=80),
    region: str = Query("all"),
    date: Optional[Date] = Query(None),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if region not in {"all", "domestic", "overseas"}:
        raise HTTPException(status_code=400, detail="地区筛选值无效")
    data = await news_service.get_feed()
    out = _filter(
        data, category, q, region=region, on_date=date.isoformat() if date else ""
    )
    # 复制条目后再写用户状态，不能改动 news_service 共享快照里的 dict。
    favorited = news_favorite_service.favorite_ids(db, _user)
    out["items"] = [
        {**item, "is_favorited": item.get("id") in favorited}
        for item in (out.get("items") or [])
    ]
    return success(out)


@router.post("/refresh")
async def refresh_news(_user: User = Depends(get_current_user)):
    """管理员/普通用户均可手动触发一次刷新；服务端互斥并去重。"""
    data = await news_service.refresh(force=True)
    return success(data)
