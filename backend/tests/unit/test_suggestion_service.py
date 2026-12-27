"""用户直接提交意见与建议：提交、本人查询、管理员处理与回复闭环。"""
import pytest
from pydantic import ValidationError
from sqlalchemy import Integer, MetaData, Text, create_engine, select
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.models.suggestion import UserSuggestion
from app.models.user import User
from app.schemas.misc import SuggestionCreate, SuggestionUpdate
from app.services.suggestion import SuggestionService


def _session() -> Session:
    engine = create_engine("sqlite://")
    for model in (User, UserSuggestion):
        table = model.__table__.to_metadata(MetaData())
        for column in table.columns:
            if column.type.__class__.__module__.startswith("sqlalchemy.dialects.mysql"):
                column.type = Text()
        # MySQL 的 BIGINT AUTO_INCREMENT 在 SQLite 中不会自动生成主键。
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


def test_create_and_mine_are_isolated_by_user():
    with _session() as db:
        svc = SuggestionService()
        created = svc.create(
            db,
            db.get(User, 2),
            {"category": "feature", "content": "  希望增加金融资讯页面  "},
        )
        assert created["category"] == "feature"
        assert created["content"] == "希望增加金融资讯页面"
        assert created["status"] == "open"

        svc.create(db, db.get(User, 1), {"category": "other", "content": "管理员自己的建议"})

        mine = svc.list_mine(db, db.get(User, 2), 1, 10)
        assert mine["total"] == 1
        assert mine["items"][0]["content"] == "希望增加金融资讯页面"
        assert mine["status_counts"] == {"open": 1, "handled": 0, "ignored": 0}
        assert all(row["user_id"] == 2 for row in mine["items"])

        # 按状态筛选与待处理撤回
        assert svc.list_mine(db, db.get(User, 2), 1, 10, status="handled")["total"] == 0
        # 不能撤回他人意见
        with pytest.raises(BizError):
            svc.delete_mine(db, db.get(User, 1), created["id"])
        # 本人撤回待处理意见成功
        deleted = svc.delete_mine(db, db.get(User, 2), created["id"])
        assert deleted["deleted"] is True
        assert svc.list_mine(db, db.get(User, 2), 1, 10)["total"] == 0


def test_handled_suggestion_cannot_be_withdrawn():
    with _session() as db:
        svc = SuggestionService()
        reader = db.get(User, 2)
        admin = db.get(User, 1)
        row = svc.create(db, reader, {"category": "feature", "content": "支持导出 PDF"})
        svc.update_status(db, admin, row["id"], {"status": "handled", "reply": "已排期"})
        with pytest.raises(BizError):
            svc.delete_mine(db, reader, row["id"])


def test_admin_lists_with_owner_info_filters_and_handles_with_reply():
    with _session() as db:
        svc = SuggestionService()
        a = svc.create(db, db.get(User, 2), {"category": "content", "content": "法条引用有误"})
        b = svc.create(db, db.get(User, 2), {"category": "experience", "content": "移动端按钮太小"})
        admin = db.get(User, 1)

        listed = svc.list_admin(db, {"category": "content"}, 1, 10)
        assert [row["id"] for row in listed["items"]] == [a["id"]]
        assert listed["items"][0]["username"] == "reader"

        handled = svc.update_status(
            db, admin, a["id"], {"status": "handled", "reply": " 感谢，已修正。 "}
        )
        assert handled["status"] == "handled"
        assert handled["handled_by"] == 1
        assert handled["handled_at"]
        assert handled["reply"] == "感谢，已修正。"

        ignored = svc.update_status(db, admin, b["id"], {"status": "ignored", "reply": "暂不处理"})
        assert ignored["status"] == "ignored"

        opened = svc.update_status(db, admin, a["id"], {"status": "open"})
        assert opened["status"] == "open"
        assert opened["handled_by"] is None
        assert opened["handled_at"] is None
        assert opened["reply"] is None

        rows = db.scalars(select(UserSuggestion)).all()
        assert len(rows) == 2


def test_missing_suggestion_and_validation_errors():
    with _session() as db:
        with pytest.raises(BizError):
            SuggestionService().update_status(db, db.get(User, 1), 999, {"status": "handled"})

    with pytest.raises(ValidationError):
        SuggestionCreate(category="unknown", content="有效内容")
    with pytest.raises(ValidationError):
        SuggestionCreate(category="feature", content=" ")
    with pytest.raises(ValidationError):
        SuggestionUpdate(status="done")
    assert SuggestionUpdate(status="handled", reply="  ").reply is None
