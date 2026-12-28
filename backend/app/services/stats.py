"""统计服务（docs/06 §5.2 /stats/overview）：首页统计与系统配置字典。"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import (
    CATEGORY_LABELS,
    CATEGORY_SUB,
    DOC_TYPE_LABELS,
    RETRIEVAL_MODE_LABELS,
    TIMELINESS_LABELS,
)
from app.models.article_favorite import ArticleFavorite
from app.models.chunk import DocumentChunk
from app.models.daily_stat import DailyStat
from app.models.document import Document
from app.models.favorite import Favorite
from app.models.feedback import QAFeedback
from app.models.news_favorite import NewsFavorite
from app.models.knowledge_base import KnowledgeBase
from app.models.knowledge_point import KnowledgePoint
from app.models.qa import QAMessage, QASession
from app.models.suggestion import UserSuggestion
from app.models.task import QAReview
from app.utils.time import now


class StatsService:
    TREND_DAYS = 30
    #: daily_stat 中 0 表示全站汇总，真实用户 ID 从 1 开始
    GLOBAL_SCOPE_ID = 0

    @classmethod
    def _increment_daily(
        cls,
        db: Session,
        user_id: int,
        stat_date,
        *,
        question_delta: int = 0,
        favorite_delta: int = 0,
    ) -> None:
        """原子累加某天的计数；只增不减，因此历史日期不会被后续删除改写。"""
        if not question_delta and not favorite_delta:
            return
        table = DailyStat.__table__
        timestamp = now()
        if db.get_bind().dialect.name == "mysql":
            stmt = mysql_insert(table).values(
                user_id=user_id,
                stat_date=stat_date,
                question_count=question_delta,
                favorite_count=favorite_delta,
                updated_at=timestamp,
            )
            stmt = stmt.on_duplicate_key_update(
                question_count=table.c.question_count + question_delta,
                favorite_count=table.c.favorite_count + favorite_delta,
                updated_at=timestamp,
            )
            db.execute(stmt)
            return
        row = db.get(DailyStat, (user_id, stat_date))
        if row is None:
            row = DailyStat(
                user_id=user_id,
                stat_date=stat_date,
                question_count=0,
                favorite_count=0,
                updated_at=timestamp,
            )
            db.add(row)
        row.question_count = (row.question_count or 0) + question_delta
        row.favorite_count = (row.favorite_count or 0) + favorite_delta
        row.updated_at = timestamp

    def record_user_question(self, db: Session, user_id: int, at=None) -> None:
        """用户发出一个提问时记入个人日快照（同事务提交）。"""
        stat_date = (at or now()).date()
        self._increment_daily(db, int(user_id), stat_date, question_delta=1)

    def record_assistant_answer(self, db: Session, at=None) -> None:
        """生成一条 assistant 消息时记入全站日快照，口径与后台“问答总数”一致。"""
        stat_date = (at or now()).date()
        self._increment_daily(
            db, self.GLOBAL_SCOPE_ID, stat_date, question_delta=1
        )

    def record_favorite(self, db: Session, user_id: int, at=None) -> None:
        """新增一条收藏时同时记入个人与全站的日快照。"""
        stat_date = (at or now()).date()
        self._increment_daily(db, int(user_id), stat_date, favorite_delta=1)
        self._increment_daily(
            db, self.GLOBAL_SCOPE_ID, stat_date, favorite_delta=1
        )

    @staticmethod
    def _daily_rows(db: Session, user_id: int, start_day, end_day):
        """取指定口径的日快照并转成 _build_daily_trend 需要的两个行集合。"""
        rows = db.execute(
            select(
                DailyStat.stat_date,
                DailyStat.question_count,
                DailyStat.favorite_count,
            ).where(
                DailyStat.user_id == user_id,
                DailyStat.stat_date >= start_day,
                DailyStat.stat_date <= end_day,
            )
        ).all()
        return (
            [(r[0], int(r[1] or 0)) for r in rows],
            [(r[0], int(r[2] or 0)) for r in rows],
        )

    @staticmethod
    def _day_key(value) -> str:
        """把 SQL 日期（date / datetime / str）统一成 YYYY-MM-DD。"""
        if hasattr(value, "isoformat"):
            return str(value.isoformat())[:10]
        return str(value)[:10]

    @classmethod
    def _build_daily_trend(cls, start_day, end_day, qa_rows, fav_rows) -> list[dict]:
        """补齐没有数据的日期，供前端直接绘制连续的每日趋势图。"""
        qa_by_day = {
            cls._day_key(day): int(cnt or 0) for day, cnt in qa_rows if day is not None
        }
        fav_by_day = {
            cls._day_key(day): int(cnt or 0) for day, cnt in fav_rows if day is not None
        }
        items: list[dict] = []
        cursor = start_day
        while cursor <= end_day:
            key = cursor.isoformat()
            items.append(
                {
                    "date": key,
                    "questions": qa_by_day.get(key, 0),
                    "favorites": fav_by_day.get(key, 0),
                }
            )
            cursor += timedelta(days=1)
        return items

    def overview(self, db: Session, user=None) -> dict:
        kb_count = db.scalar(
            select(func.count()).select_from(KnowledgeBase).where(KnowledgeBase.status == 1)
        ) or 0
        document_count = db.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.status.in_(["ready", "embedding", "parsing", "pending"]))
        ) or 0
        chunk_count = db.scalar(select(func.count()).select_from(DocumentChunk)) or 0
        kp_count = db.scalar(select(func.count()).select_from(KnowledgePoint)) or 0
        published = db.scalar(
            select(func.count())
            .select_from(KnowledgePoint)
            .where(KnowledgePoint.status == "published")
        ) or 0
        verified = db.scalar(
            select(func.count())
            .select_from(KnowledgePoint)
            .where(KnowledgePoint.verify_status == "passed")
        ) or 0
        judged = db.scalar(
            select(func.count())
            .select_from(KnowledgePoint)
            .where(KnowledgePoint.verify_status.in_(["passed", "doubted", "rejected"]))
        ) or 0

        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_date = today.date()
        trend_start = today - timedelta(days=self.TREND_DAYS - 1)
        # 概览与趋势都读持久化日快照：累计数字不会随历史会话/收藏的删除而回落。
        qa_total = db.scalar(
            select(func.sum(DailyStat.question_count)).where(
                DailyStat.user_id == self.GLOBAL_SCOPE_ID
            )
        ) or 0
        qa_today = db.scalar(
            select(DailyStat.question_count).where(
                DailyStat.user_id == self.GLOBAL_SCOPE_ID,
                DailyStat.stat_date == today_date,
            )
        ) or 0
        avg_latency = db.scalar(
            select(func.avg(QAMessage.latency_ms)).where(QAMessage.role == "assistant")
        )
        avg_confidence = db.scalar(
            select(func.avg(QAMessage.confidence)).where(QAMessage.role == "assistant")
        )

        category_rows = db.execute(
            select(KnowledgePoint.category, func.count())
            .where(KnowledgePoint.status == "published")
            .group_by(KnowledgePoint.category)
        ).all()
        doc_category_rows = db.execute(
            select(Document.category, func.count())
            .where(Document.status == "ready")
            .group_by(Document.category)
        ).all()
        docs_by_cat = {r[0]: int(r[1]) for r in doc_category_rows}

        recent_docs = db.scalars(
            select(Document)
            .where(Document.status != "archived")
            .order_by(Document.created_at.desc())
            .limit(5)
        ).all()

        qa_trend_rows, fav_trend_rows = self._daily_rows(
            db,
            self.GLOBAL_SCOPE_ID,
            trend_start.date(),
            today_date,
        )

        data = {
            "kb_count": int(kb_count),
            "document_count": int(document_count),
            "chunk_count": int(chunk_count),
            "knowledge_point_count": int(kp_count),
            "published_kp_count": int(published),
            "verified_kp_count": int(verified),
            "verify_pass_rate": round(verified / judged, 3) if judged else None,
            "qa_total": int(qa_total),
            "qa_today": int(qa_today),
            "avg_latency_ms": int(avg_latency) if avg_latency else None,
            "avg_confidence": round(float(avg_confidence), 3) if avg_confidence else None,
            "category_distribution": [
                {"category": r[0], "docs": docs_by_cat.get(r[0], 0), "kps": int(r[1])}
                for r in category_rows
            ],
            "recent_documents": [
                {"id": d.id, "title": d.title, "status": d.status,
                 "created_at": d.created_at.strftime("%Y-%m-%d %H:%M:%S") if d.created_at else None}
                for d in recent_docs
            ],
            "daily_trend": self._build_daily_trend(
                trend_start.date(), today.date(), qa_trend_rows, fav_trend_rows
            ),
        }
        # 数据概览的全站版仅 admin 可见；viewer 和 editor 都只看个人问答/收藏动态。
        if user is not None and getattr(user, "role", "viewer") != "admin":
            uid = user.id
            my_questions = db.scalar(
                select(func.sum(DailyStat.question_count)).where(
                    DailyStat.user_id == uid
                )
            ) or 0
            my_questions_today = db.scalar(
                select(DailyStat.question_count).where(
                    DailyStat.user_id == uid,
                    DailyStat.stat_date == today_date,
                )
            ) or 0
            my_sessions = db.scalar(
                select(func.count()).select_from(QASession).where(QASession.user_id == uid)
            ) or 0
            my_favorites = db.scalar(
                select(func.count()).select_from(Favorite).where(Favorite.user_id == uid)
            ) or 0
            my_news_favorites = db.scalar(
                select(func.count()).select_from(NewsFavorite).where(NewsFavorite.user_id == uid)
            ) or 0
            try:
                my_article_favorites = db.scalar(
                    select(func.count())
                    .select_from(ArticleFavorite)
                    .where(ArticleFavorite.user_id == uid)
                ) or 0
            except Exception:
                my_article_favorites = 0

            try:
                fb_open = (
                    db.scalar(
                        select(func.count())
                        .select_from(QAFeedback)
                        .where(QAFeedback.user_id == uid, QAFeedback.status == "open")
                    )
                    or 0
                ) + (
                    db.scalar(
                        select(func.count())
                        .select_from(UserSuggestion)
                        .where(UserSuggestion.user_id == uid, UserSuggestion.status == "open")
                    )
                    or 0
                )
                fb_handled = (
                    db.scalar(
                        select(func.count())
                        .select_from(QAFeedback)
                        .where(
                            QAFeedback.user_id == uid,
                            QAFeedback.status.in_(["handled", "ignored"]),
                        )
                    )
                    or 0
                ) + (
                    db.scalar(
                        select(func.count())
                        .select_from(UserSuggestion)
                        .where(
                            UserSuggestion.user_id == uid,
                            UserSuggestion.status.in_(["handled", "ignored"]),
                        )
                    )
                    or 0
                )
            except Exception:
                fb_open, fb_handled = 0, 0

            recent_sessions = db.scalars(
                select(QASession)
                .where(QASession.user_id == uid)
                .order_by(QASession.last_active_at.desc())
                .limit(5)
            ).all()

            recent_favs: list[dict] = []
            for f in db.scalars(
                select(Favorite)
                .where(Favorite.user_id == uid)
                .order_by(Favorite.created_at.desc())
                .limit(4)
            ).all():
                recent_favs.append(
                    {
                        "kind": "qa",
                        "title": f.question or f"问答 #{f.message_id}",
                        "created_at": f.created_at.strftime("%Y-%m-%d %H:%M:%S")
                        if f.created_at
                        else None,
                    }
                )
            try:
                for af in db.scalars(
                    select(ArticleFavorite)
                    .where(ArticleFavorite.user_id == uid)
                    .order_by(ArticleFavorite.created_at.desc())
                    .limit(4)
                ).all():
                    recent_favs.append(
                        {
                            "kind": "article",
                            "title": f"{af.doc_title}{(' ' + af.article_no) if af.article_no else ''}",
                            "created_at": af.created_at.strftime("%Y-%m-%d %H:%M:%S")
                            if af.created_at
                            else None,
                        }
                    )
            except Exception:
                pass
            for nf in db.scalars(
                select(NewsFavorite)
                .where(NewsFavorite.user_id == uid)
                .order_by(NewsFavorite.created_at.desc())
                .limit(4)
            ).all():
                recent_favs.append(
                    {
                        "kind": "news",
                        "title": nf.title,
                        "created_at": nf.created_at.strftime("%Y-%m-%d %H:%M:%S")
                        if nf.created_at
                        else None,
                    }
                )
            recent_favs.sort(key=lambda x: x.get("created_at") or "", reverse=True)
            recent_favs = recent_favs[:5]

            my_qa_trend_rows, my_fav_trend_rows = self._daily_rows(
                db, uid, trend_start.date(), today_date
            )
            return {
                "kb_count": int(kb_count),
                "document_count": int(document_count),
                "knowledge_point_count": int(kp_count),
                "my_question_count": int(my_questions),
                "my_question_today": int(my_questions_today),
                "my_session_count": int(my_sessions),
                "my_favorite_count": int(my_favorites)
                + int(my_news_favorites)
                + int(my_article_favorites),
                "my_favorite_qa_count": int(my_favorites),
                "my_favorite_article_count": int(my_article_favorites),
                "my_favorite_news_count": int(my_news_favorites),
                "my_feedback_open": int(fb_open),
                "my_feedback_handled": int(fb_handled),
                "category_distribution": [
                    {"category": r[0], "kps": int(r[1])} for r in category_rows
                ],
                "recent_sessions": [
                    {
                        "session_no": s.session_no,
                        "title": s.title,
                        "message_count": s.message_count,
                        "last_active_at": s.last_active_at.strftime("%Y-%m-%d %H:%M:%S")
                        if s.last_active_at
                        else None,
                    }
                    for s in recent_sessions
                ],
                "recent_favorites": recent_favs,
                "daily_trend": self._build_daily_trend(
                    trend_start.date(), today.date(), my_qa_trend_rows, my_fav_trend_rows
                ),
            }
        return data

    def badges(self, db: Session, user) -> dict:
        """侧边栏轻角标：管理端待处理总数 + 本人已处理反馈最新时间。"""
        uid = int(user.id)
        role = getattr(user, "role", "viewer")

        my_fb_handled = db.scalar(
            select(func.count())
            .select_from(QAFeedback)
            .where(QAFeedback.user_id == uid, QAFeedback.status.in_(["handled", "ignored"]))
        ) or 0
        my_sug_handled = db.scalar(
            select(func.count())
            .select_from(UserSuggestion)
            .where(UserSuggestion.user_id == uid, UserSuggestion.status.in_(["handled", "ignored"]))
        ) or 0
        latest_fb = db.scalar(
            select(func.max(QAFeedback.handled_at)).where(
                QAFeedback.user_id == uid, QAFeedback.status.in_(["handled", "ignored"])
            )
        )
        latest_sug = db.scalar(
            select(func.max(UserSuggestion.handled_at)).where(
                UserSuggestion.user_id == uid, UserSuggestion.status.in_(["handled", "ignored"])
            )
        )
        latest_dt = max((dt for dt in (latest_fb, latest_sug) if dt is not None), default=None)

        out: dict = {
            "my_handled_total": int(my_fb_handled) + int(my_sug_handled),
            "my_latest_reply_at": latest_dt.strftime("%Y-%m-%d %H:%M:%S") if latest_dt else None,
            "pending_qa_feedback": 0,
            "pending_suggestions": 0,
            "pending_feedback_total": 0,
        }
        if role in {"editor", "admin"}:
            p_qa = db.scalar(
                select(func.count()).select_from(QAFeedback).where(QAFeedback.status == "open")
            ) or 0
            p_sug = db.scalar(
                select(func.count()).select_from(UserSuggestion).where(UserSuggestion.status == "open")
            ) or 0
            out["pending_qa_feedback"] = int(p_qa)
            out["pending_suggestions"] = int(p_sug)
            out["pending_feedback_total"] = int(p_qa) + int(p_sug)
        return out

    @staticmethod
    def system_config() -> dict:
        """前端所有下拉选项必须来自此接口（docs/06 §5.2）。"""
        return {
            "categories": [
                {
                    "value": key,
                    "label": CATEGORY_LABELS[key],
                    "sub_categories": CATEGORY_SUB[key],
                }
                for key in ("banking", "securities", "insurance")
            ],
            "doc_types": [
                {"value": k, "label": v} for k, v in DOC_TYPE_LABELS.items()
            ],
            "timeliness": [
                {"value": k, "label": v} for k, v in TIMELINESS_LABELS.items()
            ],
            "retrieval_modes": [
                {"value": k, "label": v} for k, v in RETRIEVAL_MODE_LABELS.items()
            ],
            "allowed_extensions": settings.allowed_extension_list,
            "max_file_size_mb": settings.max_file_size_mb,
            "features": {
                "multi_turn": settings.multi_turn_enabled,
                "rerank": settings.rerank_enabled,
                "knowledge_verify": True,
                "favorite": True,
            },
        }


stats_service = StatsService()
