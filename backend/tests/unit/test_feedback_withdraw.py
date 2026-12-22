"""答案反馈可撤回：只能撤回自己的记录，重复撤回保持幂等。"""
from types import SimpleNamespace

import pytest
from sqlalchemy import MetaData, Text, create_engine
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.models.feedback import QAFeedback
from app.models.qa import QAMessage
from app.services.favorite import FeedbackService


def _session():
    engine = create_engine("sqlite://")
    # 模型使用了 MySQL 的 MEDIUMTEXT/JSON；只在 SQLite 建表副本上换成 TEXT，
    # 被测服务仍操作原模型，避免依赖真实 MySQL。
    for model in (QAMessage, QAFeedback):
        table = model.__table__.to_metadata(MetaData())
        for column in table.columns:
            if column.type.__class__.__module__.startswith("sqlalchemy.dialects.mysql"):
                column.type = Text()
        table.create(engine)
    return Session(engine)


def _seed(db: Session, user_id: int = 2) -> int:
    # SQLite 的 BigInteger 主键不会自增，测试里显式指定 id。
    db.add(
        QAMessage(
            id=100,
            session_id=1,
            user_id=user_id,
            role="assistant",
            content="测试答案",
        )
    )
    db.add(
        QAFeedback(
            id=1,
            message_id=100,
            user_id=user_id,
            rating=1,
            status="open",
        )
    )
    db.commit()
    return 100


def test_withdraw_removes_only_own_feedback_and_is_idempotent():
    with _session() as db:
        message_id = _seed(db)
        svc = FeedbackService()
        owner = SimpleNamespace(id=2)

        assert svc.withdraw(db, owner, message_id) == {
            "message_id": message_id,
            "deleted": True,
        }
        assert db.get(QAFeedback, 1) is None

        assert svc.withdraw(db, owner, message_id) == {
            "message_id": message_id,
            "deleted": False,
        }


def test_withdraw_does_not_remove_another_users_feedback():
    with _session() as db:
        message_id = _seed(db, user_id=2)
        result = FeedbackService().withdraw(db, SimpleNamespace(id=3), message_id)
        assert result == {"message_id": message_id, "deleted": False}
        assert db.get(QAFeedback, 1) is not None


def test_withdraw_missing_message_returns_not_found():
    with _session() as db, pytest.raises(BizError):
        FeedbackService().withdraw(db, SimpleNamespace(id=2), 999)
