"""近期金融资讯：后台自动刷新、业务条线与制度变动信号筛选、AI 简报、RAG 条文对照与草稿入库。"""
from __future__ import annotations

from datetime import date as Date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.constants import Role
from app.core.deps import get_current_user, get_db, require_role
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
    sector: str = "all",
    signal: str = "all",
) -> dict:
    items = data.get("items") or []
    if on_date:
        items = [x for x in items if str(x.get("published_at") or "")[:10] == on_date]
    if region in {"domestic", "overseas"}:
        items = [x for x in items if x.get("region") == region]
    if category in {"policy", "market"}:
        items = [x for x in items if x.get("category") == category]
    if sector in {"banking", "securities", "insurance", "macro"}:
        items = [x for x in items if x.get("sector") == sector]
    if signal == "change":
        items = [x for x in items if x.get("is_regulation_change")]
    elif signal in {"revision", "penalty", "policy", "market"}:
        items = [x for x in items if x.get("signal_type") == signal]
    keyword = (q or "").strip().lower()
    if keyword:
        items = [
            x
            for x in items
            if keyword
            in f"{x.get('title', '')} {x.get('summary', '')} {x.get('publisher', '')} {x.get('sector_label', '')}".lower()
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
    sector: str = Query("all"),
    signal: str = Query("all"),
    date: Optional[Date] = Query(None),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if region not in {"all", "domestic", "overseas"}:
        raise HTTPException(status_code=400, detail="地区筛选值无效")
    if sector not in {"all", "banking", "securities", "insurance", "macro"}:
        raise HTTPException(status_code=400, detail="业务条线筛选值无效")
    if signal not in {"all", "change", "revision", "penalty", "policy", "market"}:
        raise HTTPException(status_code=400, detail="信号筛选值无效")
    data = await news_service.get_feed()
    out = _filter(
        data,
        category,
        q,
        region=region,
        on_date=date.isoformat() if date else "",
        sector=sector,
        signal=signal,
    )
    # 复制条目后再写用户收藏状态与库内受影响文档提示，不污染 news_service 共享快照。
    favorited = news_favorite_service.favorite_ids(db, _user)
    matched_docs = news_service.match_documents(db, out.get("items") or [])
    out["items"] = [
        {
            **item,
            "is_favorited": item.get("id") in favorited,
            "matched_docs": matched_docs.get(str(item.get("id")), []),
        }
        for item in (out.get("items") or [])
    ]
    return success(out)


@router.get("/briefing")
async def get_news_briefing(
    force: bool = Query(False, description="是否忽略缓存强制重新生成速览"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """顶部「AI 今日监管速览」与热点关键词。"""
    data = await news_service.get_briefing(db, force=force)
    return success(data)


@router.post("/refresh")
async def refresh_news(_user: User = Depends(get_current_user)):
    """管理员/普通用户均可手动触发一次刷新；服务端互斥并去重。"""
    data = await news_service.refresh(force=True)
    return success(data)


@router.post("/{news_id}/analyze")
async def analyze_news_item(
    news_id: str,
    force: bool = Query(False, description="是否忽略缓存重新分析"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """站内 30 秒合规速读 + RAG 关联现行条文 + 推荐追问。"""
    data = await news_service.analyze_item(db, news_id, force=force)
    return success(data)


@router.post("/{news_id}/draft-kp")
async def create_news_draft_kp(
    news_id: str,
    user: User = Depends(require_role(Role.editor)),
    db: Session = Depends(get_db),
):
    """编辑/管理员将监管资讯一键转为知识点草稿，形成知识库时效维护闭环。"""
    data = await news_service.create_draft_kp(db, user, news_id)
    return success(data)
