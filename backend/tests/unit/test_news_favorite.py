"""金融资讯收藏：独立于问答收藏、用户隔离、幂等与日快照。"""
import pytest
from pydantic import ValidationError
from sqlalchemy import Integer, MetaData, Text, create_engine, select
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.models.daily_stat import DailyStat
from app.models.news_favorite import NewsFavorite
from app.models.user import User
from app.schemas.misc import NewsFavoriteCreate
from app.services.news_favorite import NewsFavoriteService


def _item(**overrides) -> dict:
    item = {
        "news_id": "0123456789abcdef",
        "title": "国务院部署金融支持实体经济新举措",
        "summary": "摘要",
        "url": "https://www.gov.cn/zhengce/content/20261223/demo.htm",
        "source_key": "gov_policy",
        "source_name": "中国政府网",
        "publisher": "国务院",
        "is_official": True,
        "category": "policy",
        "category_label": "制度 / 监管",
        "region": "domestic",
        "region_label": "国内",
        "published_at": "2026-12-23 09:30",
        "published_ts": 1797999000,
    }
    item.update(overrides)
    return item


def _session() -> Session:
    engine = create_engine("sqlite://")
    for model in (User, NewsFavorite, DailyStat):
        table = model.__table__.to_metadata(MetaData())
        for column in table.columns:
            if column.type.__class__.__module__.startswith("sqlalchemy.dialects.mysql"):
                column.type = Text()
        if "id" in table.c and table.c.id.primary_key:
            # MySQL BIGINT AUTO_INCREMENT 在 SQLite 中不会自动生成主键。
            table.c.id.type = Integer()
        table.create(engine)
    db = Session(engine)
    db.add_all(
        [
            User(id=1, username="admin", password_hash="x", role="admin", status=1),
            User(id=2, username="reader", password_hash="x", role="viewer", status=1),
        ]
    )
    db.commit()
    return db


def test_add_is_idempotent_and_isolated_from_question_favorites():
    with _session() as db:
        svc = NewsFavoriteService()
        reader = db.get(User, 2)
        admin = db.get(User, 1)
        created = svc.add(db, reader, _item())
        assert created["id"] == "0123456789abcdef"
        assert created["is_favorited"] is True
        assert created["favorited_at"]
        assert svc.favorite_ids(db, reader) == {"0123456789abcdef"}
        assert svc.favorite_ids(db, admin) == set()

        # 同一用户重复收藏保持幂等，只更新快照，不再额外累计日快照。
        again = svc.add(db, reader, _item(title="更新后的标题"))
        assert again["title"] == "更新后的标题"
        rows = db.scalars(select(NewsFavorite).where(NewsFavorite.user_id == 2)).all()
        assert len(rows) == 1
        stats = db.get(DailyStat, (2, svc_row_date(db, 2)))
        assert stats is not None and stats.favorite_count == 1

        # 另一个用户可以单独收藏同一篇资讯，互不影响。
        svc.add(db, admin, _item())
        assert svc.favorite_ids(db, admin) == {"0123456789abcdef"}
        assert svc.list(db, reader, 1, 10)["total"] == 1
        assert svc.list(db, admin, 1, 10)["total"] == 1

        removed = svc.remove(db, reader, "0123456789abcdef")
        assert removed["deleted"] is True
        assert svc.list(db, reader, 1, 10)["total"] == 0
        assert svc.favorite_ids(db, admin) == {"0123456789abcdef"}
        with pytest.raises(BizError):
            svc.remove(db, reader, "0123456789abcdef")


def svc_row_date(db: Session, user_id: int):
    return db.scalar(
        select(DailyStat.stat_date).where(DailyStat.user_id == user_id)
    )


def test_news_favorite_snapshot_validation():
    valid = NewsFavoriteCreate(**_item())
    assert valid.news_id == "0123456789abcdef"
    with pytest.raises(ValidationError):
        NewsFavoriteCreate(**_item(url="javascript:alert(1)"))
    with pytest.raises(ValidationError):
        NewsFavoriteCreate(**_item(news_id="short"))
    with pytest.raises(ValidationError):
        NewsFavoriteCreate(**_item(category="other"))
    with pytest.raises(ValidationError):
        NewsFavoriteCreate(**_item(region="other"))
