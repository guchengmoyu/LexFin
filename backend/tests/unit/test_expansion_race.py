"""检索式扩展竞速（首 token 优化 ②）的语义：快到点用扩展式，慢到点走单路。"""
from __future__ import annotations

import asyncio

import pytest

from app.core.config import settings
from app.services import qa as qa_mod
from app.services.qa import QaService


@pytest.fixture(autouse=True)
def _fast_llm(monkeypatch):
    monkeypatch.setattr(qa_mod.llm_factory, "get_llm", lambda: None)


def _patch_expand(monkeypatch, impl):
    monkeypatch.setattr(qa_mod, "expand_queries", impl)


def test_fast_expansion_returns_variants(monkeypatch):
    async def _fast(question, llm=None):
        return ["制度原文式检索式 A", "制度原文式检索式 B"]

    _patch_expand(monkeypatch, _fast)
    monkeypatch.setattr(settings, "query_expansion_race_enabled", True)
    monkeypatch.setattr(settings, "query_expansion_race_ms", 200)
    assert asyncio.run(QaService._race_expansions("理财产品能提前赎回吗")) == [
        "制度原文式检索式 A",
        "制度原文式检索式 B",
    ]


def test_slow_expansion_times_out_and_keeps_running(monkeypatch):
    state = {"done": False}

    async def _slow(question, llm=None):
        await asyncio.sleep(0.25)
        state["done"] = True
        return ["迟到的扩展式"]

    _patch_expand(monkeypatch, _slow)
    monkeypatch.setattr(settings, "query_expansion_race_enabled", True)
    monkeypatch.setattr(settings, "query_expansion_race_ms", 50)

    async def scenario():
        result = await QaService._race_expansions("理财产品能提前赎回吗")
        assert result is None  # 走单路检索
        await asyncio.sleep(0.35)  # 后台任务不取消，继续跑
        return state["done"]

    assert asyncio.run(scenario()) is True


def test_race_disabled_waits_for_expansion(monkeypatch):
    async def _slow(question, llm=None):
        await asyncio.sleep(0.05)
        return ["慢但会等到"]

    _patch_expand(monkeypatch, _slow)
    monkeypatch.setattr(settings, "query_expansion_race_enabled", False)
    assert asyncio.run(QaService._race_expansions("理财产品能提前赎回吗")) == ["慢但会等到"]


def test_expansion_error_degrades_to_empty(monkeypatch):
    async def _boom(question, llm=None):
        raise RuntimeError("llm down")

    _patch_expand(monkeypatch, _boom)
    monkeypatch.setattr(settings, "query_expansion_race_enabled", True)
    assert asyncio.run(QaService._race_expansions("理财产品能提前赎回吗")) == []


def test_zero_race_budget_skips_expansion(monkeypatch):
    called = False

    async def _should_not_run(question, llm=None):
        nonlocal called
        called = True
        return ["不该启动的扩展式"]

    _patch_expand(monkeypatch, _should_not_run)
    monkeypatch.setattr(settings, "query_expansion_race_enabled", True)
    monkeypatch.setattr(settings, "query_expansion_race_ms", 0)
    assert asyncio.run(QaService._race_expansions("理财产品能提前赎回吗")) == []
    assert called is False
