"""P0/P1 增强单测：条文收藏、徽标聚合、知识库变更缓存失效、ApiReranker 与降级。"""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import Integer, MetaData, Text, create_engine
from sqlalchemy.orm import Session

from app.models.article_favorite import ArticleFavorite
from app.models.daily_stat import DailyStat
from app.models.feedback import QAFeedback
from app.models.suggestion import UserSuggestion
from app.rag import cache as answer_cache
from app.rag.retriever import reranker as reranker_mod
from app.rag.types import RetrievedItem
from app.services.article_favorite import ArticleFavoriteService
from app.services.stats import StatsService


def _sqlite_session(*models) -> Session:
    engine = create_engine("sqlite://")
    for model in models:
        table = model.__table__.to_metadata(MetaData())
        for column in table.columns:
            if column.type.__class__.__module__.startswith("sqlalchemy.dialects.mysql"):
                column.type = Text()
        if "id" in table.c:
            table.c.id.type = Integer()
        table.create(engine)
    return Session(engine)


@pytest.mark.unit
def test_article_favorite_crud_and_filter():
    with _sqlite_session(ArticleFavorite, DailyStat) as db:
        svc = ArticleFavoriteService()
        user = SimpleNamespace(id=1)

        added = svc.add(
            db,
            user,
            {
                "source_type": "chunk",
                "source_id": 501,
                "document_id": 12,
                "doc_title": "商业银行资本管理办法",
                "article_no": "第二十三条",
                "page_no": 8,
                "snippet": "核心一级资本充足率不得低于5%。",
            },
        )
        assert added["key"] == "chunk:501"
        assert svc.favorite_keys(db, user) == ["chunk:501"]

        svc.add(
            db,
            user,
            {
                "source_type": "knowledge_point",
                "source_id": 88,
                "doc_title": "流动性覆盖率监管标准",
                "snippet": "流动性覆盖率应当不低于100%。",
            },
        )
        assert svc.list(db, user, 1, 10)["total"] == 2
        assert svc.list(db, user, 1, 10, source_type="chunk")["total"] == 1
        assert svc.list(db, user, 1, 10, q="第二十三条")["total"] == 1

        updated = svc.update_note(db, user, "chunk", 501, "重点合规指标")
        assert updated["note"] == "重点合规指标"
        assert svc.list(db, user, 1, 10, q="合规指标")["total"] == 1

        removed = svc.remove(db, user, "chunk", 501)
        assert removed["deleted"] is True
        assert svc.list(db, user, 1, 10)["total"] == 1


@pytest.mark.unit
def test_stats_badges_for_viewer_and_admin():
    with _sqlite_session(QAFeedback, UserSuggestion) as db:
        db.add_all(
            [
                QAFeedback(
                    message_id=1,
                    user_id=2,
                    rating=-1,
                    status="handled",
                    handle_note="已修复",
                    handled_at=datetime(2026, 12, 28, 10, 0, 0),
                    created_at=datetime(2026, 12, 28, 9, 0, 0),
                    updated_at=datetime(2026, 12, 28, 10, 0, 0),
                ),
                QAFeedback(
                    message_id=2,
                    user_id=3,
                    rating=-1,
                    status="open",
                    created_at=datetime(2026, 12, 28, 9, 30, 0),
                    updated_at=datetime(2026, 12, 28, 9, 30, 0),
                ),
                UserSuggestion(
                    user_id=2,
                    category="feature",
                    content="建议增加导出",
                    status="open",
                    created_at=datetime(2026, 12, 28, 9, 40, 0),
                    updated_at=datetime(2026, 12, 28, 9, 40, 0),
                ),
            ]
        )
        db.commit()

        svc = StatsService()
        viewer_badges = svc.badges(db, SimpleNamespace(id=2, role="viewer"))
        assert viewer_badges["my_handled_total"] == 1
        assert viewer_badges["my_latest_reply_at"] == "2026-12-28 10:00:00"
        assert viewer_badges["pending_feedback_total"] == 0

        admin_badges = svc.badges(db, SimpleNamespace(id=1, role="admin"))
        assert admin_badges["pending_qa_feedback"] == 1
        assert admin_badges["pending_suggestions"] == 1
        assert admin_badges["pending_feedback_total"] == 2


@pytest.mark.unit
def test_invalidate_on_kb_change_clears_answers_keeps_frequency(tmp_path, monkeypatch):
    from app.rag import semantic_cache as sc

    monkeypatch.setattr(answer_cache.settings, "cache_dir", str(tmp_path), raising=False)
    monkeypatch.setattr(answer_cache.settings, "answer_cache_semantic_backend", "sqlite", raising=False)
    answer_cache.reset_for_tests()
    sc.reset_for_tests()
    try:
        for _ in range(3):
            answer_cache.record_question_ask("资本充足率要求是多少", "s1")
        answer_cache.put_answer("s1", "资本充足率要求是多少", {"answer": "旧答案"})
        assert answer_cache.stats()["answers"] == 1

        res = answer_cache.invalidate_on_kb_change("unit_test")
        assert res["exact_deleted"] == 1
        st = answer_cache.stats()
        assert st["answers"] == 0
        # 保留了 L0 频次跟踪记录，只清除了旧答案
        assert st["tracked_questions"] == 1
        assert st["promoted_hot_questions"] == 0
    finally:
        answer_cache.reset_for_tests()
        sc.reset_for_tests()


@pytest.mark.unit
def test_api_reranker_parses_scores_and_falls_back_on_error(monkeypatch):
    items = [
        RetrievedItem(source_type="chunk", source_id=1, kb_id=1, document_id=1, content="条文A", score=0.5),
        RetrievedItem(source_type="chunk", source_id=2, kb_id=1, document_id=1, content="条文B", score=0.4),
    ]

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "results": [
                    {"index": 1, "relevance_score": 0.92},
                    {"index": 0, "relevance_score": 0.61},
                ]
            }

    class _FakeClient:
        def __init__(self, timeout=5):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            return _FakeResp()

    import httpx

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    eng = reranker_mod.ApiReranker(
        api_url="https://example.com/rerank", api_key="k", model="m"
    )
    ranked = eng.rerank("测试查询", items, top_n=2)
    assert [it.source_id for it, _ in ranked] == [2, 1]

    class _BrokenClient(_FakeClient):
        def post(self, url, json=None, headers=None):
            raise RuntimeError("network down")

    monkeypatch.setattr(httpx, "Client", _BrokenClient)
    fallback = eng.rerank("测试查询", items, top_n=1)
    assert [it.source_id for it, _ in fallback] == [1]
