"""L0 频次准入热点缓存 + LFU-LRU 淘汰 + 多轮复用 + 负反馈失效单元测试。"""
from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import Text, create_engine
from sqlalchemy.orm import Session

from app.core.constants import AnswerType
from app.models.chunk import DocumentChunk
from app.models.daily_stat import DailyStat
from app.models.document import Document
from app.models.feedback import QAFeedback
from app.models.knowledge_point import KnowledgePoint
from app.models.qa import QACitation, QAMessage, QASession
from app.models.user import User
from app.rag import cache, llm as llm_factory, semantic_cache as sc
from app.rag.retriever import hybrid_retriever as hr_mod
from app.rag.types import RetrievedItem
from app.services.favorite import feedback_service
from app.services.qa import qa_service

pytestmark = pytest.mark.unit


def _vec(cos: float) -> np.ndarray:
    return np.array([cos, math.sqrt(max(0.0, 1 - cos * cos))], dtype=np.float32)


@pytest.fixture()
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache.settings, "cache_dir", str(tmp_path), raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_enabled", True, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_min_hits", 3, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_window_days", 30, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_min_confidence", 0.60, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_freq_merge_threshold", 0.88, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_invalidate_on_dislike", True, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_semantic_enabled", True, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_semantic_backend", "sqlite", raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_semantic_threshold", 0.80, raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_semantic_verify", False, raising=False)
    cache.reset_for_tests()
    sc.reset_for_tests()
    yield tmp_path
    cache.reset_for_tests()
    sc.reset_for_tests()


@pytest.fixture()
def mem_db():
    engine = create_engine("sqlite://")
    QAMessage.__table__.c.content.type = Text()
    QACitation.__table__.c.snippet.type = Text()
    DocumentChunk.__table__.c.content.type = Text()
    DocumentChunk.__table__.c.raw_content.type = Text()
    for tbl in (
        User.__table__,
        Document.__table__,
        DocumentChunk.__table__,
        KnowledgePoint.__table__,
        QASession.__table__,
        QAMessage.__table__,
        QACitation.__table__,
        QAFeedback.__table__,
        DailyStat.__table__,
    ):
        tbl.create(engine)
    with Session(engine) as session:
        session.add(User(id=1, username="tester", password_hash="x", role="viewer", status=1))
        session.commit()
        yield session


def test_frequency_admission_threshold_and_quality_gate(isolated_cache):
    scope = "scope-hot-1"
    q = "商业银行杠杆率的最低要求是多少？"

    r1 = cache.record_question_ask(scope, q, vector=_vec(1.0))
    assert r1["ask_count"] == 1 and r1["eligible"] is False
    ok1, reason1 = cache.should_admit(ask_count=r1["ask_count"], answer_type="answered", confidence=0.9)
    assert ok1 is False and reason1 == "below_min_hits"

    r2 = cache.record_question_ask(scope, q, vector=_vec(1.0))
    assert r2["ask_count"] == 2 and r2["eligible"] is False

    # 第 3 次达到阈值：高质量答案允许晋升，但拒答或低可信度仍被质量门禁拦截
    r3 = cache.record_question_ask(scope, q, vector=_vec(1.0))
    assert r3["ask_count"] == 3 and r3["eligible"] is True
    assert cache.should_admit(ask_count=3, answer_type="refused", confidence=0.0) == (False, "answer_type:refused")
    assert cache.should_admit(ask_count=3, answer_type="answered", confidence=0.45) == (False, "low_confidence")
    assert cache.should_admit(ask_count=3, answer_type="answered", confidence=0.82) == (True, "admitted")


def test_frequency_semantic_merge_and_number_guard(isolated_cache):
    scope = "scope-merge"
    # 同义表述余弦 0.95 ≥ 0.88 → 归并到同一热点计数
    cache.record_question_ask(scope, "大额风险暴露怎么计算？", vector=_vec(1.0))
    cache.record_question_ask(scope, "大额风险暴露如何计算？", vector=_vec(0.95))
    r3 = cache.record_question_ask(scope, "大额风险暴露计算方法是什么？", vector=_vec(0.94))
    assert r3["ask_count"] == 3 and r3["eligible"] is True

    # 带不同数字的问题不归并（数字护栏，使用独立 scope 隔离向量）
    cache.record_question_ask("scope-num", "资本充足率低于8%怎么办？", vector=_vec(1.0))
    r_num = cache.record_question_ask("scope-num", "资本充足率低于5%怎么办？", vector=_vec(0.99))
    assert r_num["ask_count"] == 1


def test_history_bootstrap_counts_existing_mysql_messages(isolated_cache, mem_db):
    # 预先写入 3 条窗口内的历史提问，首次查频次应直接识别为热点
    now_dt = datetime.now()
    mem_db.add(QASession(id=1, session_no="s-hist", user_id=1, title="历史", message_count=3))
    for i in range(1, 4):
        mem_db.add(
            QAMessage(
                id=i, session_id=1, user_id=1, role="user",
                content="流动性覆盖率的最低要求是什么？",
                created_at=now_dt - timedelta(days=i),
            )
        )
    mem_db.commit()

    info = cache.record_question_ask("scope-boot", "流动性覆盖率的最低要求是什么", db=mem_db)
    assert info["ask_count"] >= 3
    assert info["eligible"] is True


def test_lfu_lru_eviction_protects_hot_entries(isolated_cache, monkeypatch):
    monkeypatch.setattr(cache.settings, "answer_cache_max_entries", 2, raising=False)
    cache.put_answer("k-hot", "热点问题", {"answer": "hot"})
    cache.put_answer("k-cold", "冷门问题", {"answer": "cold"})
    # 给热点问题累计多次命中
    assert cache.get_answer("k-hot") is not None
    assert cache.get_answer("k-hot") is not None
    time.sleep(0.01)
    # 写入第 3 条触发淘汰：应淘汰 hits=0 的冷门问题，保留高频热点问题
    cache.put_answer("k-new", "新晋问题", {"answer": "new"})
    assert cache.get_answer("k-hot") is not None
    assert cache.get_answer("k-cold") is None


def test_dislike_feedback_invalidates_exact_and_semantic_cache(isolated_cache, mem_db):
    q = "大额风险暴露集中度限制是多少？"
    key = cache.make_key(
        question=q, kb_ids=None, mode="hybrid", categories=None, timeliness=None,
        top_k=5, fingerprint="fp1", prompt_version="v1.3", model="deepseek-chat",
    )
    cache.record_question_ask("s-fb", q, vector=_vec(1.0))
    cache.mark_promoted("s-fb", q)
    cache.put_answer(key, q, {"answer": "旧答案[1]"})
    sc.put("s-fb", cache.normalize_question(q), _vec(1.0), {"answer": "旧答案[1]"})

    mem_db.add_all([
        QASession(id=10, session_no="s-fb", user_id=1, title=q, message_count=2),
        QAMessage(id=101, session_id=10, user_id=1, role="user", content=q),
        QAMessage(
            id=102, session_id=10, user_id=1, role="assistant", parent_id=101,
            content="旧答案[1]", answer_type=AnswerType.answered.value,
            latency_detail={"cache": "hit"},
        ),
    ])
    mem_db.commit()

    user = mem_db.get(User, 1)
    from sqlalchemy import event

    def _fb_pk(mapper, connection, target):
        if target.id is None:
            target.id = 9001

    event.listen(QAFeedback, "before_insert", _fb_pk)
    try:
        feedback_service.submit(mem_db, user, 102, {"rating": -1, "reason": "inaccurate"})
    finally:
        event.remove(QAFeedback, "before_insert", _fb_pk)

    assert cache.get_answer(key) is None
    assert sc.lookup("s-fb", cache.normalize_question(q), _vec(1.0)) is None


def test_multiturn_same_short_question_promotes_on_3rd_and_hits_on_4th(
    isolated_cache, mem_db, monkeypatch
):
    """回归用户实测场景：同一会话内连问 4 次 <25 字的短问题：
    第 1、2 次未达阈值不入缓存；第 3 次达到阈值晋升；第 4 次在多轮会话中直接命中缓存！
    """
    user = mem_db.get(User, 1)
    # 使用显式高置信度命中条目，确保通过可信度门禁
    fake_item = RetrievedItem(
        source_type="chunk",
        source_id=1,
        kb_id=1,
        document_id=1,
        doc_title="商业银行大额风险暴露管理办法",
        article_no="第七条",
        page_no=3,
        timeliness="effective",
        category="banking",
        content="商业银行对非同业单一客户的贷款余额不得超过资本净额的10%。",
        raw_content="商业银行对非同业单一客户的贷款余额不得超过资本净额的10%。",
        score=0.05,
        score_norm=0.05,
    )

    async def fake_retrieve_multi(*args, **kwargs):
        return [fake_item]

    class CountingLLM:
        def __init__(self):
            self.stream_calls = 0
            self.model_name = "stub-llm"
            self.last_usage = {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}

        async def astream(self, messages, **kw):
            self.stream_calls += 1
            yield "非同业单一客户贷款余额不得超过资本净额的10%[1]。"

        async def ainvoke(self, prompt: str, **kw) -> str:
            return "大额风险暴露怎么计算？"

    stub_llm = CountingLLM()
    monkeypatch.setattr(hr_mod.hybrid_retriever, "retrieve_multi", fake_retrieve_multi)
    monkeypatch.setattr(llm_factory, "get_llm", lambda **kw: stub_llm)
    monkeypatch.setattr("app.services.qa.encode_queries", lambda qs: [_vec(1.0) for _ in qs])
    monkeypatch.setattr(cache.settings, "query_expansion_enabled", False, raising=False)
    monkeypatch.setattr(cache.settings, "rerank_enabled", False, raising=False)
    monkeypatch.setattr(cache.settings, "rrf_ref", 0.03, raising=False)
    # 避免内存 SQLite 无表自增冲突：为 QAMessage/QASession/QACitation 使用单调计数器
    seq = {"s": 100, "m": 1000, "c": 5000}

    def _next_pk(mapper, connection, target):
        if target.id is None:
            key = "s" if isinstance(target, QASession) else ("m" if isinstance(target, QAMessage) else "c")
            seq[key] += 1
            target.id = seq[key]

    from sqlalchemy import event

    event.listen(QASession, "before_insert", _next_pk)
    event.listen(QAMessage, "before_insert", _next_pk)
    event.listen(QACitation, "before_insert", _next_pk)

    try:
        # 第 1 次（新会话）：频次=1 < 3 → 走 LLM，不入缓存
        r1 = asyncio.run(qa_service.ask(mem_db, user, {"question": "大额风险暴露怎么计算？"}))
        sess_no = r1["session_no"]
        assert stub_llm.stream_calls == 1
        assert r1["latency_detail"].get("cache") is None
        assert r1["latency_detail"].get("cache_ask_count") == 1
        assert r1["latency_detail"].get("cache_admitted") is False

        # 第 2 次（同会话多轮）：频次=2 < 3 → 走 LLM，不入缓存
        r2 = asyncio.run(
            qa_service.ask(mem_db, user, {"question": "大额风险暴露怎么计算？", "session_no": sess_no})
        )
        assert stub_llm.stream_calls == 2
        assert r2["latency_detail"].get("cache") is None
        assert r2["latency_detail"].get("cache_ask_count") == 2
        assert r2["latency_detail"].get("cache_admitted") is False

        # 第 3 次（同会话多轮）：频次=3 == 3 → 走 LLM 并自动晋升热点缓存
        r3 = asyncio.run(
            qa_service.ask(mem_db, user, {"question": "大额风险暴露怎么计算？", "session_no": sess_no})
        )
        assert stub_llm.stream_calls == 3
        assert r3["latency_detail"].get("cache") is None
        assert r3["latency_detail"].get("cache_ask_count") == 3
        assert r3["latency_detail"].get("cache_admitted") is True

        # 第 4 次（同会话多轮！）：直接命中热点精确缓存，不再调 LLM！
        r4 = asyncio.run(
            qa_service.ask(mem_db, user, {"question": "大额风险暴露怎么计算？", "session_no": sess_no})
        )
        assert stub_llm.stream_calls == 3  # 未再调用 LLM
        assert r4["latency_detail"].get("cache") == "hit"
        assert "10%" in r4["answer"]
    finally:
        event.remove(QASession, "before_insert", _next_pk)
        event.remove(QAMessage, "before_insert", _next_pk)
        event.remove(QACitation, "before_insert", _next_pk)
