"""法规条文 / 知识点收藏服务。"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.core.response import paged as paged_result
from app.models.article_favorite import ArticleFavorite
from app.models.user import User
from app.services.stats import stats_service
from app.utils.time import now


class ArticleFavoriteService:
    SNAPSHOT_FIELDS = (
        "document_id",
        "doc_title",
        "doc_no",
        "article_no",
        "page_no",
        "category",
        "timeliness",
        "snippet",
    )

    def favorite_keys(self, db: Session, user: User) -> list[str]:
        rows = db.execute(
            select(ArticleFavorite.source_type, ArticleFavorite.source_id).where(
                ArticleFavorite.user_id == user.id
            )
        ).all()
        return [f"{st}:{sid}" for st, sid in rows]

    def add(self, db: Session, user: User, payload: dict) -> dict:
        source_type = str(payload["source_type"])
        source_id = int(payload["source_id"])
        fav = db.scalar(
            select(ArticleFavorite).where(
                ArticleFavorite.user_id == user.id,
                ArticleFavorite.source_type == source_type,
                ArticleFavorite.source_id == source_id,
            )
        )
        note = (payload.get("note") or "").strip() or None
        if fav is None:
            fav = ArticleFavorite(
                user_id=user.id,
                source_type=source_type,
                source_id=source_id,
                note=note,
                created_at=now(),
                **{k: payload.get(k) for k in self.SNAPSHOT_FIELDS},
            )
            db.add(fav)
            stats_service.record_favorite(db, user.id, at=fav.created_at)
            db.commit()
            db.refresh(fav)
            return self._to_dict(fav)

        for key in self.SNAPSHOT_FIELDS:
            if payload.get(key) is not None:
                setattr(fav, key, payload.get(key))
        if "note" in payload and payload.get("note") is not None:
            fav.note = note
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
        source_type: str = "all",
    ) -> dict:
        stmt = select(ArticleFavorite).where(ArticleFavorite.user_id == user.id)
        if source_type in {"chunk", "knowledge_point"}:
            stmt = stmt.where(ArticleFavorite.source_type == source_type)
        keyword = (q or "").strip()
        if keyword:
            like = f"%{keyword}%"
            stmt = stmt.where(
                or_(
                    ArticleFavorite.doc_title.ilike(like),
                    ArticleFavorite.article_no.ilike(like),
                    ArticleFavorite.doc_no.ilike(like),
                    ArticleFavorite.snippet.ilike(like),
                    ArticleFavorite.note.ilike(like),
                )
            )
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = db.scalars(
            stmt.order_by(ArticleFavorite.created_at.desc(), ArticleFavorite.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        ).all()
        return paged_result(total, page, size, [self._to_dict(r) for r in rows])

    def update_note(
        self, db: Session, user: User, source_type: str, source_id: int, note: Optional[str]
    ) -> dict:
        fav = db.scalar(
            select(ArticleFavorite).where(
                ArticleFavorite.user_id == user.id,
                ArticleFavorite.source_type == source_type,
                ArticleFavorite.source_id == source_id,
            )
        )
        if fav is None:
            raise BizError(ErrorCode.NOT_FOUND, "条文收藏不存在")
        fav.note = (note or "").strip() or None
        db.commit()
        return self._to_dict(fav)

    def remove(self, db: Session, user: User, source_type: str, source_id: int) -> dict:
        fav = db.scalar(
            select(ArticleFavorite).where(
                ArticleFavorite.user_id == user.id,
                ArticleFavorite.source_type == source_type,
                ArticleFavorite.source_id == source_id,
            )
        )
        if fav is None:
            raise BizError(ErrorCode.NOT_FOUND, "条文收藏不存在")
        db.delete(fav)
        db.commit()
        return {"source_type": source_type, "source_id": source_id, "deleted": True}

    @staticmethod
    def _to_dict(fav: ArticleFavorite) -> dict:
        return {
            "id": fav.id,
            "key": f"{fav.source_type}:{fav.source_id}",
            "source_type": fav.source_type,
            "source_id": fav.source_id,
            "document_id": fav.document_id,
            "doc_title": fav.doc_title,
            "doc_no": fav.doc_no,
            "article_no": fav.article_no,
            "page_no": fav.page_no,
            "category": fav.category,
            "timeliness": fav.timeliness,
            "snippet": fav.snippet or "",
            "note": fav.note,
            "created_at": fav.created_at.strftime("%Y-%m-%d %H:%M:%S") if fav.created_at else None,
        }


article_favorite_service = ArticleFavoriteService()
