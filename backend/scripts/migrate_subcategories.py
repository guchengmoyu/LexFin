# -*- coding: utf-8 -*-
"""给 document 增加 subcategories 列，并按规则回填多标签。

用法（在 backend 目录执行）：
    python scripts/migrate_subcategories.py
幂等：列已存在则跳过；已有标签的文档不覆盖。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.db.session import get_engine  # noqa: E402
from app.rag.subcategories import assign_subcategories  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    engine = get_engine()
    with engine.begin() as conn:
        exists = conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.columns "
            "WHERE table_schema = DATABASE() AND table_name = 'document' AND column_name = 'subcategories'"
        )).scalar()
        if not exists:
            conn.execute(text("ALTER TABLE document ADD COLUMN subcategories VARCHAR(200) NULL"))
            print("added column document.subcategories")
        else:
            print("column exists")

        rows = conn.execute(text(
            "SELECT id, kb_id, title, keywords, subcategories FROM document ORDER BY kb_id, id"
        )).all()
        filled = 0
        for doc_id, kb_id, title, keywords, current in rows:
            if current:
                continue
            codes = assign_subcategories(int(kb_id), title or "", keywords or "")
            if codes:
                conn.execute(
                    text("UPDATE document SET subcategories = :codes WHERE id = :id"),
                    {"codes": ",".join(codes), "id": doc_id},
                )
                filled += 1
            print(f"[kb{kb_id}] {doc_id} {title[:28]} -> {','.join(codes) or '(未命中)'}")
        print(f"backfilled: {filled}")


if __name__ == "__main__":
    main()
