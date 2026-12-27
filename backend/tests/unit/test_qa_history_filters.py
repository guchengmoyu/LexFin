"""问答历史多条件检索：日期、关键词以及管理员的用户编号筛选。"""
from datetime import datetime

import pytest
from sqlalchemy import Text, create_engine
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.models.qa import QAMessage, QASession
from app.models.user import User
from app.services.qa import qa_service


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    # MySQL 的 MEDIUMTEXT 没有 SQLite 编译器；本测试只验证查询语义，用 TEXT 建表即可。
    QAMessage.__table__.c.content.type = Text()
    for table in (User.__table__, QASession.__table__, QAMessage.__table__):
        table.create(engine)
    with Session(engine) as session:
        session.add_all(
            [
                User(id=1, username="admin", password_hash="x", role="admin", status=1),
                User(id=2, username="reader", password_hash="x", role="viewer", status=1),
            ]
        )
        session.add_all(
            [
                QASession(
                    id=1, session_no="s-a1", user_id=1, title="银行流动性问答",
                    message_count=2, last_active_at=datetime(2026, 12, 21, 9, 30),
                    created_at=datetime(2026, 12, 21, 9, 0), updated_at=datetime(2026, 12, 21, 9, 30),
                ),
                QASession(
                    id=2, session_no="s-a2", user_id=1, title="保险销售规范",
                    message_count=2, last_active_at=datetime(2026, 12, 20, 18, 0),
                    created_at=datetime(2026, 12, 20, 17, 0), updated_at=datetime(2026, 12, 20, 18, 0),
                ),
                QASession(
                    id=3, session_no="s-v1", user_id=2, title="资本管理办法",
                    message_count=2, last_active_at=datetime(2026, 12, 21, 10, 0),
                    created_at=datetime(2026, 12, 21, 9, 50), updated_at=datetime(2026, 12, 21, 10, 0),
                ),
                QASession(
                    id=4, session_no="s-v2", user_id=2, title="证券法解读",
                    message_count=2, last_active_at=datetime(2026, 11, 30, 12, 0),
                    created_at=datetime(2026, 11, 30, 11, 0), updated_at=datetime(2026, 11, 30, 12, 0),
                ),
                QAMessage(id=1, session_id=1, user_id=1, role="user", content="什么是流动性覆盖率？"),
                QAMessage(id=2, session_id=1, user_id=1, role="assistant", content="流动性覆盖率最低要求为100%。"),
                QAMessage(id=3, session_id=2, user_id=1, role="user", content="保险销售要注意什么？"),
                QAMessage(id=4, session_id=2, user_id=1, role="assistant", content="还需关注流动性风险管理。"),
                QAMessage(id=5, session_id=3, user_id=2, role="user", content="资本充足率怎么计算？"),
                QAMessage(id=6, session_id=4, user_id=2, role="user", content="内幕交易如何认定？"),
            ]
        )
        session.commit()
        yield session


def _nos(result: dict) -> list[str]:
    return [item["session_no"] for item in result["items"]]


def test_admin_lists_all_users_with_owner_info_and_latest_first(db):
    admin = db.get(User, 1)
    result = qa_service.list_sessions(db, admin, 1, 20)
    assert result["total"] == 4
    assert _nos(result) == ["s-v1", "s-a1", "s-a2", "s-v2"]
    assert result["items"][0]["user_id"] == 2
    assert result["items"][0]["username"] == "reader"


def test_admin_can_narrow_to_user_number(db):
    admin = db.get(User, 1)
    result = qa_service.list_sessions(db, admin, 1, 20, user_id=2)
    assert result["total"] == 2
    assert _nos(result) == ["s-v1", "s-v2"]
    assert all(item["user_id"] == 2 for item in result["items"])


def test_viewer_only_sees_own_history(db):
    reader = db.get(User, 2)
    result = qa_service.list_sessions(db, reader, 1, 20)
    assert result["total"] == 2
    assert _nos(result) == ["s-v1", "s-v2"]


def test_viewer_cannot_query_another_user_number(db):
    reader = db.get(User, 2)
    with pytest.raises(BizError) as exc:
        qa_service.list_sessions(db, reader, 1, 20, user_id=1)
    assert exc.value.code == ErrorCode.FORBIDDEN


def test_keyword_matches_title_and_any_message_content(db):
    admin = db.get(User, 1)
    result = qa_service.list_sessions(db, admin, 1, 20, keyword="流动性")
    # s-a1 由标题命中；s-a2 的标题没有关键词，但正文命中。
    assert result["total"] == 2
    assert _nos(result) == ["s-a1", "s-a2"]


def test_keyword_wildcards_are_treated_as_literals(db):
    admin = db.get(User, 1)
    # 百分号是字面量：只命中正文里真正写着“100%”的 s-a1，不会变成匹配全部。
    percent = qa_service.list_sessions(db, admin, 1, 20, keyword="%")
    assert percent["total"] == 1
    assert _nos(percent) == ["s-a1"]
    assert qa_service.list_sessions(db, admin, 1, 20, keyword="_")["total"] == 0


def test_date_filter_uses_the_whole_natural_day(db):
    admin = db.get(User, 1)
    result = qa_service.list_sessions(db, admin, 1, 20, date_str="2026-12-21")
    assert result["total"] == 2
    assert _nos(result) == ["s-v1", "s-a1"]


def test_invalid_date_is_rejected(db):
    admin = db.get(User, 1)
    with pytest.raises(BizError) as exc:
        qa_service.list_sessions(db, admin, 1, 20, date_str="2026-02-30")
    assert exc.value.code == ErrorCode.PARAM_INVALID


def test_filters_combine_with_keyword_and_user_number(db):
    admin = db.get(User, 1)
    result = qa_service.list_sessions(
        db, admin, 1, 20, keyword="流动性", date_str="2026-12-21", user_id=1
    )
    assert result["total"] == 1
    assert _nos(result) == ["s-a1"]


def test_list_returns_preview_and_keyword_matched_snippet(db):
    admin = db.get(User, 1)
    result = qa_service.list_sessions(db, admin, 1, 20, keyword="流动性")
    by_no = {item["session_no"]: item for item in result["items"]}
    assert "100%" in (by_no["s-a1"]["last_preview"] or "")
    assert "流动性" in (by_no["s-a2"]["matched_snippet"] or "")


def test_days_filter_limits_by_recent_days(db, monkeypatch):
    from app.services import qa as qa_mod

    monkeypatch.setattr(qa_mod, "now", lambda: datetime(2026, 12, 21, 15, 0))
    admin = db.get(User, 1)
    today_only = qa_service.list_sessions(db, admin, 1, 20, days=1)
    assert _nos(today_only) == ["s-v1", "s-a1"]

    last_7 = qa_service.list_sessions(db, admin, 1, 20, days=7)
    assert _nos(last_7) == ["s-v1", "s-a1", "s-a2"]


def test_rename_and_batch_delete_sessions(db):
    reader = db.get(User, 2)
    admin = db.get(User, 1)

    renamed = qa_service.rename_session(db, reader, "s-v1", "新版资本管理办法复盘")
    assert renamed["title"] == "新版资本管理办法复盘"
    assert db.get(QASession, 3).title == "新版资本管理办法复盘"

    # 非管理员不能重命名或批量删除他人会话
    with pytest.raises(BizError) as exc:
        qa_service.rename_session(db, reader, "s-a1", "越权改名")
    assert exc.value.code == ErrorCode.FORBIDDEN

    with pytest.raises(BizError) as exc2:
        qa_service.batch_delete_sessions(db, reader, ["s-v1", "s-a1"])
    assert exc2.value.code == ErrorCode.FORBIDDEN

    # 批量删除本人会话成功
    res = qa_service.batch_delete_sessions(db, reader, ["s-v1", "s-v2"])
    assert res["deleted_count"] == 2
    assert qa_service.list_sessions(db, reader, 1, 20)["total"] == 0
    # 管理员自己的会话不受影响
    assert qa_service.list_sessions(db, admin, 1, 20)["total"] == 2
