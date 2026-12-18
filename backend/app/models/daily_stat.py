"""daily_stat · 每日问答/收藏计数快照（user_id=0 为全站汇总）。

每天一行、只增不减：删除历史会话或取消收藏不会回写已经发生的每日记录。
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DailyStat(Base):
    __tablename__ = "daily_stat"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    stat_date: Mapped[date] = mapped_column(Date, primary_key=True)
    question_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    favorite_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
