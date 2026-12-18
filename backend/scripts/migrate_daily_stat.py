# -*- coding: utf-8 -*-
"""创建 daily_stat 每日统计快照表，并从现有问答/收藏记录回填。

用法（在 backend 目录执行）：
    python scripts/migrate_daily_stat.py

幂等：表已存在则跳过建表；已有 (user_id, stat_date) 的行不覆盖，
所以线上启用后才产生的只增计数不会被重复回填。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.db.session import get_engine  # noqa: E402


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `daily_stat` (
    `user_id`         BIGINT UNSIGNED NOT NULL              COMMENT '用户 ID；0 表示全站汇总',
    `stat_date`       DATE            NOT NULL              COMMENT '统计自然日',
    `question_count`  INT             NOT NULL DEFAULT 0    COMMENT '当日提问/问答数',
    `favorite_count`  INT             NOT NULL DEFAULT 0    COMMENT '当日新增收藏数',
    `updated_at`      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`user_id`, `stat_date`),
    KEY `idx_daily_stat_date` (`stat_date`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '每日问答与收藏计数快照'
"""


# 各来源先各自按 user/date 聚合，再 UNION ALL 合并同一 (user_id, date) 的问答与收藏。
# question：个人口径 = user 消息；全站口径 = assistant 消息（沿用原概览口径）。
BACKFILL_SQL = """
INSERT IGNORE INTO `daily_stat`
    (`user_id`, `stat_date`, `question_count`, `favorite_count`, `updated_at`)
SELECT `user_id`, `stat_date`,
       SUM(`q`) AS `question_count`,
       SUM(`f`) AS `favorite_count`,
       NOW() AS `updated_at`
FROM (
    SELECT `user_id`, DATE(`created_at`) AS `stat_date`, COUNT(*) AS `q`, 0 AS `f`
    FROM `qa_message`
    WHERE `role` = 'user'
    GROUP BY `user_id`, DATE(`created_at`)
    UNION ALL
    SELECT 0 AS `user_id`, DATE(`created_at`) AS `stat_date`, COUNT(*) AS `q`, 0 AS `f`
    FROM `qa_message`
    WHERE `role` = 'assistant'
    GROUP BY DATE(`created_at`)
    UNION ALL
    SELECT `user_id`, DATE(`created_at`) AS `stat_date`, 0 AS `q`, COUNT(*) AS `f`
    FROM `favorite`
    GROUP BY `user_id`, DATE(`created_at`)
    UNION ALL
    SELECT 0 AS `user_id`, DATE(`created_at`) AS `stat_date`, 0 AS `q`, COUNT(*) AS `f`
    FROM `favorite`
    GROUP BY DATE(`created_at`)
) `daily_sources`
GROUP BY `user_id`, `stat_date`
"""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text(CREATE_TABLE_SQL))
        before = conn.execute(text("SELECT COUNT(*) FROM daily_stat")).scalar() or 0
        result = conn.execute(text(BACKFILL_SQL))
        total = conn.execute(text("SELECT COUNT(*) FROM daily_stat")).scalar() or 0
        summary = conn.execute(
            text(
                "SELECT user_id, SUM(question_count), SUM(favorite_count) "
                "FROM daily_stat GROUP BY user_id ORDER BY user_id"
            )
        ).all()
    print(f"daily_stat rows: before={before}, inserted={result.rowcount}, total={total}")
    for uid, questions, favorites in summary:
        label = "global" if int(uid) == 0 else f"user {uid}"
        print(f"  {label}: questions={int(questions or 0)}, favorites={int(favorites or 0)}")


if __name__ == "__main__":
    main()
