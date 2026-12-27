"""反馈处理状态流转：open → handled/ignored，可重新打开；新的用户反馈重新进入待处理。"""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import MetaData, Text, create_engine
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.models.feedback import QAFeedback
from app.models.qa import QAMessage
from app.schemas.misc import FeedbackUpdate
from app.services.favorite import FeedbackService


def _session():
    engine = create_engine("sqlite://")
    for model in (QAMessage, QAFeedback):
        table = model.__table__.to_metadata(MetaData())
        for column in table.columns:
            if column.type.__class__.__module__.startswith("sqlalchemy.dialects.mysql"):
                column.type = Text()
        table.create(engine)
    return Session(engine)


def _seed(db: Session, status: str = "open") -> None:
    db.add(
        QAMessage(
            id=99,
            session_id=1,
            user_id=2,
            role="user",
            content="核心一级资本充足率最低是多少？",
        )
    )
    db.add(
        QAMessage(
            id=100,
            session_id=1,
            user_id=2,
            parent_id=99,
            role="assistant",
            content="测试答案",
        )
    )
    db.add(
        QAFeedback(
            id=1,
            message_id=100,
            user_id=2,
            rating=-1,
            reason="inaccurate",
            status=status,
        )
    )
    db.commit()


def test_handle_records_operator_and_reopen_clears_it():
    with _session() as db:
        _seed(db)
        svc = FeedbackService()
        handler = SimpleNamespace(id=7)

        handled = svc.update_status(db, handler, 1, {"status": "handled", "handle_note": " 已修正引用 "})
        assert handled["status"] == "handled"
        assert handled["handled_by"] == 7
        assert handled["handled_at"]
        assert handled["handle_note"] == "已修正引用"
        assert handled["answer_digest"] == "测试答案"
        assert handled["question"] == "核心一级资本充足率最低是多少？"
        assert handled["answer_content"] == "测试答案"

        listed = svc.list(db, {"status": "handled"}, 1, 10)
        assert listed["total"] == 1
        assert listed["items"][0]["handled_by"] == 7
        assert listed["items"][0]["handle_note"] == "已修正引用"

        mine = svc.list_mine(db, SimpleNamespace(id=2), 1, 10)
        assert mine["total"] == 1
        assert mine["items"][0]["status"] == "handled"
        assert mine["items"][0]["handle_note"] == "已修正引用"
        assert mine["status_counts"] == {"open": 0, "handled": 1, "ignored": 0}
        assert svc.list_mine(db, SimpleNamespace(id=99), 1, 10)["total"] == 0

        reopened = svc.update_status(db, handler, 1, {"status": "open"})
        assert reopened["status"] == "open"
        assert reopened["handled_by"] is None
        assert reopened["handled_at"] is None
        assert reopened["handle_note"] is None


def test_ignored_and_success_statuses_are_supported():
    with _session() as db:
        _seed(db)
        svc = FeedbackService()
        result = svc.update_status(db, SimpleNamespace(id=3), 1, {"status": "ignored"})
        assert result["status"] == "ignored"
        assert result["handled_by"] == 3
        assert result["handle_note"] is None


def test_missing_feedback_returns_not_found():
    with _session() as db, pytest.raises(BizError):
        FeedbackService().update_status(db, SimpleNamespace(id=7), 999, {"status": "handled"})


def test_new_user_feedback_reopens_a_handled_record_without_stale_handler():
    with _session() as db:
        _seed(db, status="handled")
        feedback = db.get(QAFeedback, 1)
        feedback.handled_by = 7
        feedback.handle_note = "旧说明"
        db.commit()

        result = FeedbackService().submit(
            db,
            SimpleNamespace(id=2),
            100,
            {"rating": -1, "reason": "outdated", "comment": "用户补充反馈"},
        )
        assert result["status"] == "open"
        db.refresh(feedback)
        assert feedback.handled_by is None
        assert feedback.handle_note is None
        assert feedback.handled_at is None


def test_feedback_update_schema_rejects_unknown_status():
    with pytest.raises(ValidationError):
        FeedbackUpdate(status="done")
    assert FeedbackUpdate(status="handled", handle_note="x").status == "handled"
