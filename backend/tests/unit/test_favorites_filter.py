"""收藏列表筛选（问答收藏 q / only_noted、资讯收藏 q / category / region）与备注更新单测。"""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.favorite import Favorite
from app.models.news_favorite import NewsFavorite
from app.models.qa import QASession
from app.services.favorite import FavoriteService
from app.services.news_favorite import NewsFavoriteService


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Favorite.__table__.create(engine)
    NewsFavorite.__table__.create(engine)
    QASession.__table__.create(engine)
    with Session(engine) as session:
        yield session


@pytest.mark.unit
def test_qa_favorite_filter_and_update_note(db_session: Session):
    user = SimpleNamespace(id=1)
    db_session.add(
        QASession(
            id=10,
            session_no="sess_demo_001",
            user_id=1,
            title="资本充足率咨询",
            created_at=datetime(2026, 12, 1, 10, 0, 0),
        )
    )
    db_session.add_all(
        [
            Favorite(
                id=1,
                user_id=1,
                message_id=101,
                session_id=10,
                question="核心一级资本充足率最低要求是多少？",
                answer_digest="商业银行核心一级资本充足率不得低于5%。",
                note="周会重点汇报",
                created_at=datetime(2026, 12, 1, 10, 5, 0),
            ),
            Favorite(
                id=2,
                user_id=1,
                message_id=102,
                session_id=10,
                question="流动性覆盖率（LCR）监管标准是什么？",
                answer_digest="商业银行流动性覆盖率应当不低于100%。",
                note=None,
                created_at=datetime(2026, 12, 2, 10, 5, 0),
            ),
            Favorite(
                id=3,
                user_id=2,
                message_id=103,
                session_id=None,
                question="其他用户的收藏",
                answer_digest="核心一级资本充足率",
                note="隔离校验",
                created_at=datetime(2026, 12, 3, 10, 5, 0),
            ),
        ]
    )
    db_session.commit()

    svc = FavoriteService()

    # 全量仅返回当前用户，且携带 session_no
    all_res = svc.list(db_session, user, page=1, size=10)
    assert all_res["total"] == 2
    assert all_res["items"][0]["message_id"] == 102
    assert all_res["items"][0]["session_no"] == "sess_demo_001"

    # 关键词可命中问题、摘要或笔记
    by_note = svc.list(db_session, user, page=1, size=10, q="周会")
    assert by_note["total"] == 1
    assert by_note["items"][0]["message_id"] == 101

    by_answer = svc.list(db_session, user, page=1, size=10, q="100%")
    assert by_answer["total"] == 1
    assert by_answer["items"][0]["message_id"] == 102

    # 仅看有笔记
    noted = svc.list(db_session, user, page=1, size=10, only_noted=True)
    assert noted["total"] == 1
    assert noted["items"][0]["message_id"] == 101

    # 空白笔记规范为 None，清空后不再命中 only_noted
    updated = svc.update_note(db_session, user, 101, "   ")
    assert updated["note"] is None
    assert svc.list(db_session, user, page=1, size=10, only_noted=True)["total"] == 0


@pytest.mark.unit
def test_news_favorite_filter(db_session: Session):
    user = SimpleNamespace(id=1)
    db_session.add_all(
        [
            NewsFavorite(
                id=1,
                user_id=1,
                news_id="aaaa1111bbbb2222",
                title="金融监管总局发布商业银行资本管理办法实施细则",
                summary="明确风险加权资产计量规则",
                url="https://example.com/1",
                source_key="nfra",
                source_name="国家金融监督管理总局",
                publisher="金融监管总局",
                is_official=True,
                category="policy",
                category_label="制度 / 监管",
                region="domestic",
                region_label="国内",
                published_at="2026-12-20 09:00",
                published_ts=1797728400,
                created_at=datetime(2026, 12, 20, 10, 0, 0),
            ),
            NewsFavorite(
                id=2,
                user_id=1,
                news_id="cccc3333dddd4444",
                title="美联储维持利率不变，关注跨境流动性波动",
                summary="海外市场债券收益率震荡",
                url="https://example.com/2",
                source_key="sina",
                source_name="新浪财经",
                publisher="环球市场播报",
                is_official=False,
                category="market",
                category_label="市场资讯",
                region="overseas",
                region_label="海外",
                published_at="2026-12-21 08:00",
                published_ts=1797811200,
                created_at=datetime(2026, 12, 21, 9, 0, 0),
            ),
        ]
    )
    db_session.commit()

    svc = NewsFavoriteService()
    assert svc.list(db_session, user, page=1, size=10)["total"] == 2
    assert svc.list(db_session, user, page=1, size=10, category="policy")["total"] == 1
    assert svc.list(db_session, user, page=1, size=10, region="overseas")["total"] == 1

    kw = svc.list(db_session, user, page=1, size=10, q="风险加权资产")
    assert kw["total"] == 1
    assert kw["items"][0]["id"] == "aaaa1111bbbb2222"

    combo = svc.list(db_session, user, page=1, size=10, category="policy", region="overseas")
    assert combo["total"] == 0
