"""数据概览每日趋势：缺失日期补零、日期格式统一。"""
from datetime import date, datetime

from app.services.stats import StatsService


def test_build_daily_trend_fills_missing_days():
    qa_rows = [
        (date(2026, 12, 1), 2),
        (datetime(2026, 12, 3, 10, 30), 1),
    ]
    fav_rows = [
        ("2026-12-02", 3),
    ]

    result = StatsService._build_daily_trend(
        date(2026, 12, 1), date(2026, 12, 4), qa_rows, fav_rows
    )

    assert result == [
        {"date": "2026-12-01", "questions": 2, "favorites": 0},
        {"date": "2026-12-02", "questions": 0, "favorites": 3},
        {"date": "2026-12-03", "questions": 1, "favorites": 0},
        {"date": "2026-12-04", "questions": 0, "favorites": 0},
    ]


def test_build_daily_trend_ignores_null_dates_and_zero_counts():
    result = StatsService._build_daily_trend(
        date(2026, 12, 1), date(2026, 12, 1), [(None, 9)], [(date(2026, 12, 1), 0)]
    )

    assert result == [{"date": "2026-12-01", "questions": 0, "favorites": 0}]
