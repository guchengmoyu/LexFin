"""方案 A 单元测试：条件触发本地重排门控 + 纯异步非阻塞查询扩展。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.rag import query_expansion
from app.rag.retriever import reranker as reranker_mod
from app.rag.types import RetrievedItem
from app.services import qa as qa_mod
from app.services.qa import QaService


def _item(
    source_id: int,
    *,
    score_norm: float = 0.018,
    vector_similarity: float = 0.60,
    vector_rank: int | None = 1,
    keyword_rank: int | None = 1,
    article_no: str | None = None,
    doc_no: str | None = None,
) -> RetrievedItem:
    return RetrievedItem(
        source_type="chunk",
        source_id=source_id,
        kb_id=1,
        document_id=1,
        content=f"条文内容 {source_id}",
        score=score_norm,
        score_norm=score_norm,
        vector_similarity=vector_similarity,
        vector_rank=vector_rank,
        keyword_rank=keyword_rank,
        article_no=article_no,
        doc_no=doc_no,
    )


@pytest.mark.unit
def test_should_skip_rerank_on_structured_clue_hit():
    items = [
        _item(1, score_norm=0.014, vector_similarity=0.55, vector_rank=3, keyword_rank=2, article_no="第二十六条"),
        _item(2, score_norm=0.013, vector_similarity=0.54, vector_rank=4, keyword_rank=5, article_no="第二十七条"),
    ]
    qi = SimpleNamespace(article_nos=["第二十六条"], doc_nos=[])
    skip, reason = reranker_mod.should_skip_rerank(items, query_info=qi)
    assert skip is True
    assert reason == "structured_article_hit"


@pytest.mark.unit
def test_should_skip_rerank_on_dual_channel_top1():
    items = [
        _item(1, score_norm=0.019, vector_similarity=0.72, vector_rank=1, keyword_rank=1),
        _item(2, score_norm=0.018, vector_similarity=0.65, vector_rank=2, keyword_rank=3),
    ]
    skip, reason = reranker_mod.should_skip_rerank(items)
    assert skip is True
    assert reason == "dual_channel_top1"


@pytest.mark.unit
def test_should_skip_rerank_on_clear_margin():
    items = [
        _item(1, score_norm=0.019, vector_similarity=0.66, vector_rank=1, keyword_rank=2),
        _item(2, score_norm=0.015, vector_similarity=0.60, vector_rank=3, keyword_rank=1),
    ]
    skip, reason = reranker_mod.should_skip_rerank(items)
    assert skip is True
    assert reason == "clear_margin"


@pytest.mark.unit
def test_should_trigger_rerank_on_close_candidates():
    items = [
        _item(1, score_norm=0.0186, vector_similarity=0.69, vector_rank=2, keyword_rank=1),
        _item(2, score_norm=0.0183, vector_similarity=0.75, vector_rank=1, keyword_rank=5),
    ]
    skip, reason = reranker_mod.should_skip_rerank(items)
    assert skip is False
    assert reason == "triggered"


@pytest.mark.unit
def test_rerank_skips_local_bge_when_high_confidence_but_calls_when_ambiguous(monkeypatch):
    calls = {"n": 0}

    class _FakeLocalBge(reranker_mod.BgeReranker):
        def __init__(self):
            pass

        def rerank(self, query, items, top_n=None):
            calls["n"] += 1
            return [(it, 0.9 - idx * 0.1) for idx, it in enumerate(reversed(items))][:(top_n or 5)]

    monkeypatch.setattr(reranker_mod, "get_reranker", lambda: _FakeLocalBge())
    monkeypatch.setattr(settings, "rerank_conditional_enabled", True)

    confident = [
        _item(10, score_norm=0.020, vector_similarity=0.76, vector_rank=1, keyword_rank=1),
        _item(11, score_norm=0.018, vector_similarity=0.65, vector_rank=2, keyword_rank=3),
    ]
    out_fast = reranker_mod.rerank("核心一级资本充足率", confident, top_n=2)
    assert [it.source_id for it in out_fast] == [10, 11]
    assert calls["n"] == 0

    ambiguous = [
        _item(20, score_norm=0.014, vector_similarity=0.62, vector_rank=4, keyword_rank=7),
        _item(21, score_norm=0.013, vector_similarity=0.64, vector_rank=2, keyword_rank=9),
    ]
    out_rr = reranker_mod.rerank("买理财亏了怎么办", ambiguous, top_n=2)
    assert [it.source_id for it in out_rr] == [21, 20]
    assert calls["n"] == 1


@pytest.mark.unit
def test_async_only_expansion_uses_cache_or_runs_in_background(monkeypatch):
    query_expansion._CACHE.clear()
    monkeypatch.setattr(qa_mod.llm_factory, "get_llm", lambda: None)
    monkeypatch.setattr(settings, "query_expansion_enabled", True)
    monkeypatch.setattr(settings, "query_expansion_race_enabled", True)
    monkeypatch.setattr(settings, "query_expansion_race_ms", 200)
    monkeypatch.setattr(settings, "query_expansion_async_only", True)
    monkeypatch.setattr(settings, "query_expansion_cache_ttl_hours", 0)

    state = {"bg_done": False}

    async def _slow_expand(question, llm=None):
        await asyncio.sleep(0.05)
        state["bg_done"] = True
        query_expansion._CACHE[question] = ["商业银行理财产品刚性兑付禁止性规定"]
        return list(query_expansion._CACHE[question])

    monkeypatch.setattr(qa_mod, "expand_queries", _slow_expand)

    async def scenario():
        # 首次未命中缓存：0ms 立即返回 None，不等待 50ms 的 _slow_expand
        first = await QaService._race_expansions("买理财亏了银行要赔吗")
        assert first is None
        assert state["bg_done"] is False
        await asyncio.sleep(0.1)
        assert state["bg_done"] is True
        # 第二次命中缓存：0ms 直接返回扩展式
        second = await QaService._race_expansions("买理财亏了银行要赔吗")
        assert second == ["商业银行理财产品刚性兑付禁止性规定"]

    try:
        asyncio.run(scenario())
    finally:
        query_expansion._CACHE.clear()


@pytest.mark.unit
def test_race_reranker_api_wins_when_faster():
    import time

    items = [
        _item(1, score_norm=0.014, vector_similarity=0.60, vector_rank=4, keyword_rank=7),
        _item(2, score_norm=0.013, vector_similarity=0.62, vector_rank=2, keyword_rank=9),
    ]

    class _SlowLocal:
        def rerank(self, query, items, top_n=None):
            time.sleep(0.15)
            return [(items[0], 0.8), (items[1], 0.7)]

    class _FastApi:
        async def arerank(self, query, items, top_n=None, *, raise_on_error=False):
            await asyncio.sleep(0.01)
            return [(items[1], 0.95), (items[0], 0.6)]

    racer = reranker_mod.RaceReranker(_SlowLocal(), _FastApi(), local_delay_ms=0)  # type: ignore[arg-type]
    out, winner = asyncio.run(racer.arerank("买理财亏了怎么办", items, top_n=2))
    assert winner == "api"
    assert [it.source_id for it in out] == [2, 1]


@pytest.mark.unit
def test_race_reranker_local_wins_and_cancels_slow_api():
    items = [
        _item(1, score_norm=0.014, vector_similarity=0.60, vector_rank=4, keyword_rank=7),
        _item(2, score_norm=0.013, vector_similarity=0.62, vector_rank=2, keyword_rank=9),
    ]
    api_state = {"cancelled": False}

    class _FastLocal:
        def rerank(self, query, items, top_n=None):
            return [(items[0], 0.88), (items[1], 0.77)]

    class _SlowApi:
        async def arerank(self, query, items, top_n=None, *, raise_on_error=False):
            try:
                await asyncio.sleep(2.0)
                return [(items[1], 0.99)]
            except asyncio.CancelledError:
                api_state["cancelled"] = True
                raise

    async def scenario():
        racer = reranker_mod.RaceReranker(_FastLocal(), _SlowApi(), local_delay_ms=0)  # type: ignore[arg-type]
        out, winner = await racer.arerank("买理财亏了怎么办", items, top_n=2)
        await asyncio.sleep(0.02)
        return out, winner

    out, winner = asyncio.run(scenario())
    assert winner == "local"
    assert [it.source_id for it in out] == [1, 2]
    assert api_state["cancelled"] is True


@pytest.mark.unit
def test_race_reranker_falls_back_to_local_when_api_errors():
    items = [
        _item(1, score_norm=0.014, vector_similarity=0.60, vector_rank=4, keyword_rank=7),
        _item(2, score_norm=0.013, vector_similarity=0.62, vector_rank=2, keyword_rank=9),
    ]

    class _WorkingLocal:
        def rerank(self, query, items, top_n=None):
            return [(items[1], 0.85), (items[0], 0.72)]

    class _FailingApi:
        async def arerank(self, query, items, top_n=None, *, raise_on_error=False):
            raise RuntimeError("429 Too Many Requests")

    racer = reranker_mod.RaceReranker(_WorkingLocal(), _FailingApi(), local_delay_ms=0)  # type: ignore[arg-type]
    out, winner = asyncio.run(racer.arerank("买理财亏了怎么办", items, top_n=2))
    assert winner == "local"
    assert [it.source_id for it in out] == [2, 1]


@pytest.mark.unit
def test_race_reranker_falls_back_to_rrf_when_both_fail():
    items = [
        _item(101, score_norm=0.014, vector_similarity=0.60, vector_rank=4, keyword_rank=7),
        _item(102, score_norm=0.013, vector_similarity=0.62, vector_rank=2, keyword_rank=9),
    ]

    class _BrokenLocal:
        def rerank(self, query, items, top_n=None):
            raise RuntimeError("local boom")

    class _BrokenApi:
        async def arerank(self, query, items, top_n=None, *, raise_on_error=False):
            raise RuntimeError("api boom")

    racer = reranker_mod.RaceReranker(_BrokenLocal(), _BrokenApi(), local_delay_ms=0)  # type: ignore[arg-type]
    out, winner = asyncio.run(racer.arerank("买理财亏了怎么办", items, top_n=1))
    assert winner == "fallback"
    assert [it.source_id for it in out] == [101]


@pytest.mark.unit
def test_arerank_skips_race_when_high_confidence(monkeypatch):
    called = {"n": 0}

    class _SpyRace(reranker_mod.RaceReranker):
        def __init__(self):
            pass

        async def arerank(self, query, items, top_n=None):
            called["n"] += 1
            return list(items)[: (top_n or 5)], "api"

    monkeypatch.setattr(reranker_mod, "get_reranker", lambda: _SpyRace())
    monkeypatch.setattr(settings, "rerank_conditional_enabled", True)

    confident = [
        _item(10, score_norm=0.020, vector_similarity=0.76, vector_rank=1, keyword_rank=1),
        _item(11, score_norm=0.018, vector_similarity=0.65, vector_rank=2, keyword_rank=3),
    ]
    out, winner = asyncio.run(reranker_mod.arerank("核心一级资本充足率", confident, top_n=2))
    assert winner == "skip"
    assert [it.source_id for it in out] == [10, 11]
    assert called["n"] == 0


@pytest.mark.unit
def test_api_reranker_uses_independent_min_score_for_colloquial_queries(monkeypatch):
    items = [_item(1), _item(2), _item(3)]
    monkeypatch.setattr(settings, "rerank_min_score", 0.35)
    monkeypatch.setattr(settings, "rerank_api_min_score", 0.10)
    body = {
        "results": [
            {"index": 0, "relevance_score": 0.24},
            {"index": 1, "relevance_score": 0.14},
            {"index": 2, "relevance_score": 0.03},
        ]
    }
    parsed = reranker_mod.ApiReranker._parse_response(body, items, limit=5)
    assert [it.source_id for it, _ in parsed] == [1, 2]

    # 当全部结果低于阈值时，按云端重排后的相对顺序保底保留最多 3 条，不冤杀为空
    low_body = {
        "results": [
            {"index": 2, "relevance_score": 0.041},
            {"index": 0, "relevance_score": 0.035},
            {"index": 1, "relevance_score": 0.012},
        ]
    }
    preserved = reranker_mod.ApiReranker._parse_response(low_body, items, limit=5)
    assert [it.source_id for it, _ in preserved] == [3, 1, 2]

    # 彻底无关项（得分 < 0.01 噪声地板）不保底保留，避免给无关题强行拼凑证据
    noise_body = {
        "results": [
            {"index": 0, "relevance_score": 0.00002},
            {"index": 1, "relevance_score": 0.00001},
        ]
    }
    assert reranker_mod.ApiReranker._parse_response(noise_body, items, limit=5) == []
