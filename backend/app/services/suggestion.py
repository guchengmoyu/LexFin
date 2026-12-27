"""用户直接提交的意见与建议：提交、本人查看、编辑/管理员处理闭环。"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.core.response import paged as paged_result
from app.models.suggestion import UserSuggestion
from app.models.user import User
from app.schemas.misc import SUGGESTION_CATEGORIES
from app.utils.time import now


class SuggestionService:
    def create(self, db: Session, user: User, payload: dict) -> dict:
        at = now()
        row = UserSuggestion(
            user_id=user.id,
            category=payload.get("category") or "other",
            content=payload["content"].strip(),
            status="open",
            created_at=at,
            updated_at=at,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return self._to_dict(row)

    def list_mine(
        self, db: Session, user: User, page: int, size: int, status: str | None = None
    ) -> dict:
        base = select(UserSuggestion).where(UserSuggestion.user_id == user.id)
        if status in {"open", "handled", "ignored"}:
            base = base.where(UserSuggestion.status == status)
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.scalars(
            base.order_by(UserSuggestion.created_at.desc(), UserSuggestion.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        ).all()
        count_rows = db.execute(
            select(UserSuggestion.status, func.count())
            .where(UserSuggestion.user_id == user.id)
            .group_by(UserSuggestion.status)
        ).all()
        status_counts = {"open": 0, "handled": 0, "ignored": 0}
        for st, cnt in count_rows:
            if st in status_counts:
                status_counts[st] = int(cnt)
        res = paged_result(total, page, size, [self._to_dict(r) for r in rows])
        res["status_counts"] = status_counts
        return res

    def delete_mine(self, db: Session, user: User, suggestion_id: int) -> dict:
        """允许本人撤回/删除仍处于待处理状态的意见。"""
        row = db.get(UserSuggestion, suggestion_id)
        if row is None:
            raise BizError(ErrorCode.NOT_FOUND, "意见建议不存在")
        if row.user_id != user.id:
            raise BizError(ErrorCode.FORBIDDEN, "只能撤回本人提交的意见")
        if row.status != "open":
            raise BizError(ErrorCode.PARAM_INVALID, "已处理或已忽略的意见不可撤回")
        db.delete(row)
        db.commit()
        return {"id": suggestion_id, "deleted": True}

    def list_admin(self, db: Session, filters: dict, page: int, size: int) -> dict:
        query = select(UserSuggestion)
        if filters.get("status"):
            query = query.where(UserSuggestion.status == filters["status"])
        if filters.get("category"):
            query = query.where(UserSuggestion.category == filters["category"])
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = db.scalars(
            query.order_by(UserSuggestion.created_at.desc(), UserSuggestion.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        ).all()
        user_ids = {r.user_id for r in rows}
        users = {
            u.id: u
            for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()
        } if user_ids else {}
        return paged_result(total, page, size, [self._to_dict(r, users.get(r.user_id)) for r in rows])

    def update_status(self, db: Session, handler: User, suggestion_id: int, payload: dict) -> dict:
        row = db.get(UserSuggestion, suggestion_id)
        if row is None:
            raise BizError(ErrorCode.NOT_FOUND, "意见建议不存在")
        status = payload["status"]
        row.status = status
        if status == "open":
            row.handled_by = None
            row.handled_at = None
            row.reply = None
        else:
            row.handled_by = handler.id
            row.handled_at = now()
            row.reply = (payload.get("reply") or "").strip() or None
        row.updated_at = now()
        db.commit()
        db.refresh(row)
        owner = db.get(User, row.user_id)
        return self._to_dict(row, owner)

    @staticmethod
    def _to_dict(row: UserSuggestion, user: User | None = None) -> dict:
        return {
            "id": row.id,
            "user_id": row.user_id,
            "username": user.username if user else None,
            "real_name": user.real_name if user else None,
            "category": row.category,
            "category_label": SUGGESTION_CATEGORIES.get(row.category, row.category),
            "content": row.content,
            "status": row.status,
            "handled_by": row.handled_by,
            "handled_at": row.handled_at.strftime("%Y-%m-%d %H:%M:%S") if row.handled_at else None,
            "reply": row.reply,
            "created_at": row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else None,
            "updated_at": row.updated_at.strftime("%Y-%m-%d %H:%M:%S") if row.updated_at else None,
        }


suggestion_service = SuggestionService()
