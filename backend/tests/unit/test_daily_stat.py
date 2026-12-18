"""每日计数快照：累加、口径隔离与按日期分组。"""
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.daily_stat import DailyStat
from app.services.stats import StatsService


def _session():
    engine = create_engine("sqlite://")
    DailyStat.__table__.create(engine)
    return Session(engine)


def test_daily_stat_accumulates_instead_of_overwriting():
    with _session() as db:
        day = date(2026, 12, 18)
        StatsService._increment_daily(db, 2, day, question_delta=1)
        StatsService._increment_daily(db, 2, day, question_delta=1)
        StatsService._increment_daily(db, 2, day, favorite_delta=1)
        db.commit()

        row = db.get(DailyStat, (2, day))
        assert (row.question_count, row.favorite_count) == (2, 1)


def test_daily_stat_keeps_personal_and_global_counters_separate_by_day():
    with _session() as db:
        day1 = date(2026, 12, 18)
        day2 = date(2026, 12, 19)
        for _ in range(3):
            StatsService._increment_daily(db, 0, day1, question_delta=1)
        StatsService._increment_daily(db, 2, day1, question_delta=1)
        StatsService._increment_daily(db, 2, day1, favorite_delta=1)
        # record_favorite 的两条口径
        StatsService._increment_daily(db, 0, day1, favorite_delta=1)
        StatsService._increment_daily(db, 2, day2, question_delta=1)
        db.commit()

        qa_rows, fav_rows = StatsService._daily_rows(db, 2, day1, day2)
        assert dict(qa_rows) == {day1: 1, day2: 1}
        assert dict(fav_rows) == {day1: 1, day2: 0}
        glob_qa, glob_fav = StatsService._daily_rows(db, 0, day1, day2)
        assert dict(glob_qa) == {day1: 3}
        assert dict(glob_fav) == {day1: 1}


def test_daily_stat_rows_are_independent_per_day():
    with _session() as db:
        StatsService._increment_daily(db, 2, date(2026, 12, 18), question_delta=2)
        StatsService._increment_daily(db, 2, date(2026, 12, 19), question_delta=1)
        db.commit()

        assert db.get(DailyStat, (2, date(2026, 12, 18))).question_count == 2
        assert db.get(DailyStat, (2, date(2026, 12, 19))).question_count == 1
