"""article_favorite · 法规条文/知识点收藏表（与问答收藏、资讯收藏并列）。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ArticleFavorite(Base):
    __tablename__ = "article_favorite"
    __table_args__ = (
        UniqueConstraint("user_id", "source_type", "source_id", name="uk_article_fav_user_src"),
        Index("idx_article_fav_user_time", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)  # chunk | knowledge_point
    source_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    document_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    doc_title: Mapped[str] = mapped_column(String(300), nullable=False)
    doc_no: Mapped[Optional[str]] = mapped_column(String(120))
    article_no: Mapped[Optional[str]] = mapped_column(String(80))
    page_no: Mapped[Optional[int]] = mapped_column(Integer)
    category: Mapped[Optional[str]] = mapped_column(String(50))
    timeliness: Mapped[Optional[str]] = mapped_column(String(30))
    snippet: Mapped[Optional[str]] = mapped_column(String(1000))
    note: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
