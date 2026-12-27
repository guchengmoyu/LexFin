"""金融资讯收藏：与问答收藏分开存储，每用户每篇资讯最多一条。"""
from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.core.response import paged as paged_result
from app.models.news_favorite import NewsFavorite
from app.models.user import User
from app.services.stats import stats_service
from app.utils.time import now


class NewsFavoriteService:
    SNAPSHOT_FIELDS = (
        "title",
        "summary",
        "url",
        "source_key",
        "source_name",
        "publisher",
        "is_official",
        "category",
        "category_label",
        "region",
        "region_label",
        "published_at",
        "published_ts",
    )

    def favorite_ids(self, db: Session, user: User) -> set[str]:
        rows = db.scalars(
            select(NewsFavorite.news_id).where(NewsFavorite.user_id == user.id)
        ).all()
        return set(rows)

    def add(self, db: Session, user: User, item: dict) -> dict:
        news_id = str(item["news_id"])
        fav = db.scalar(
            select(NewsFavorite).where(
                NewsFavorite.user_id == user.id,
                NewsFavorite.news_id == news_id,
            )
        )
        if fav is None:
            fav = NewsFavorite(
                user_id=user.id,
                news_id=news_id,
                created_at=now(),
                **{k: item.get(k) for k in self.SNAPSHOT_FIELDS},
            )
            db.add(fav)
            # 与问答收藏共用“每日收藏”增量；取消收藏不回减历史日期的计数。
            stats_service.record_favorite(db, user.id, at=fav.created_at)
            db.commit()
            db.refresh(fav)
            return self._to_dict(fav)

        # 同一用户重复收藏同一篇资讯保持幂等，并刷新为最新的资讯快照。
        for key in self.SNAPSHOT_FIELDS:
            setattr(fav, key, item.get(key))
        db.commit()
        db.refresh(fav)
        return self._to_dict(fav)

    def list(
        self,
        db: Session,
        user: User,
        page: int,
        size: int,
        *,
        q: str = "",
        category: str = "all",
        region: str = "all",
    ) -> dict:
        stmt = select(NewsFavorite).where(NewsFavorite.user_id == user.id)
        keyword = (q or "").strip()
        if keyword:
            like = f"%{keyword}%"
            stmt = stmt.where(
                or_(
                    NewsFavorite.title.ilike(like),
                    NewsFavorite.summary.ilike(like),
                    NewsFavorite.source_name.ilike(like),
                    NewsFavorite.publisher.ilike(like),
                )
            )
        if category in {"policy", "market"}:
            stmt = stmt.where(NewsFavorite.category == category)
        if region in {"domestic", "overseas"}:
            stmt = stmt.where(NewsFavorite.region == region)
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(
            stmt.order_by(NewsFavorite.created_at.desc(), NewsFavorite.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        ).all()
        return paged_result(total or 0, page, size, [self._to_dict(fav) for fav in rows])

    def remove(self, db: Session, user: User, news_id: str) -> dict:
        fav = db.scalar(
            select(NewsFavorite).where(
                NewsFavorite.user_id == user.id,
                NewsFavorite.news_id == news_id,
            )
        )
        if fav is None:
            raise BizError(ErrorCode.NOT_FOUND, "资讯收藏不存在")
        db.delete(fav)
        db.commit()
        return {"news_id": news_id, "deleted": True}

    @staticmethod
    def _to_dict(fav: NewsFavorite) -> dict:
        return {
            "id": fav.news_id,
            "title": fav.title,
            "summary": fav.summary or "",
            "url": fav.url,
            "source_key": fav.source_key or "",
            "source_name": fav.source_name or "",
            "publisher": fav.publisher,
            "is_official": bool(fav.is_official),
            "category": fav.category,
            "category_label": fav.category_label,
            "region": fav.region,
            "region_label": fav.region_label,
            "published_at": fav.published_at or "",
            "published_ts": int(fav.published_ts or 0),
            "is_favorited": True,
            "favorited_at": fav.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if fav.created_at
            else None,
        }


news_favorite_service = NewsFavoriteService()
