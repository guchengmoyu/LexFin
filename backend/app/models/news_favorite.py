"""news_favorite · 金融资讯收藏快照（与问答收藏 favorite 分开存放）。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class NewsFavorite(Base):
    __tablename__ = "news_favorite"
    __table_args__ = (
        UniqueConstraint("user_id", "news_id", name="uk_news_user"),
        Index("idx_news_fav_user_time", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    news_id: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[Optional[str]] = mapped_column(String(1000))
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_key: Mapped[Optional[str]] = mapped_column(String(50))
    source_name: Mapped[Optional[str]] = mapped_column(String(100))
    publisher: Mapped[Optional[str]] = mapped_column(String(200))
    is_official: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    category: Mapped[str] = mapped_column(String(20), nullable=False, default="market")
    category_label: Mapped[str] = mapped_column(String(50), nullable=False, default="市场资讯")
    region: Mapped[str] = mapped_column(String(20), nullable=False, default="domestic")
    region_label: Mapped[str] = mapped_column(String(20), nullable=False, default="国内")
    published_at: Mapped[Optional[str]] = mapped_column(String(40))
    published_ts: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
