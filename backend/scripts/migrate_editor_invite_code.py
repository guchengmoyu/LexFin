# -*- coding: utf-8 -*-
"""创建 editor_invite_code 表（幂等，不写入任何固定邀请码）。

用法（在 backend 目录执行）：
    python scripts/migrate_editor_invite_code.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.db.session import get_engine  # noqa: E402


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `editor_invite_code` (
    `id`         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `code`       VARCHAR(32)     NOT NULL COMMENT '编辑邀请码（管理员生成）',
    `created_by` BIGINT UNSIGNED DEFAULT NULL COMMENT '生成该码的管理员 user.id',
    `created_at` DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `expires_at` DATETIME        NOT NULL COMMENT '过期时间（生成后 24 小时）',
    `revoked_at` DATETIME        DEFAULT NULL COMMENT '被新码替换而提前失效的时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_editor_invite_code_code` (`code`),
    KEY `idx_editor_invite_code_active` (`revoked_at`, `expires_at`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '编辑邀请码（动态、限时）'
"""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    with get_engine().begin() as conn:
        conn.execute(text(CREATE_TABLE_SQL))
        total = conn.execute(text("SELECT COUNT(*) FROM editor_invite_code")).scalar() or 0
    print(f"editor_invite_code ready, rows={int(total)}")


if __name__ == "__main__":
    main()
