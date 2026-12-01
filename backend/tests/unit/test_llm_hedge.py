"""LLM 对冲（hedged request）单测：首字竞速、取消、降级（docs/05 §7）。"""
from __future__ import annotations

import asyncio

import pytest

from app.core.config import settings
from app.core.exceptions import BizError
from app.rag.llm import LLMClient

pytestmark = pytest.mark.unit


class _Chunk:
    def __init__(self, content: str) -> None:
        self.content = content
        self.usage_metadata = None


class FakeLLM:
    """按 token 逐个产出，每次产出前睡对应秒数；可配置「首 token 前抛错」。"""

    def __init__(self, tokens, delays, model: str = "fake", error_before=None, error_mid=None) -> None:
        self.tokens = list(tokens)
        self.delays = list(delays)
        self.model = model
        self.calls = 0
        self.cancelled = False
        self._error_before = error_before
        self._error_mid = error_mid

    async def astream(self, messages, **kwargs):
        self.calls += 1
        try:
            if self._error_before is not None:
                await asyncio.sleep(self._error_before)
                raise RuntimeError(f"{self.model} boom")
            for i, (token, delay) in enumerate(zip(self.tokens, self.delays)):
                await asyncio.sleep(delay)
                if self._error_mid is not None and i == self._error_mid:
                    raise RuntimeError(f"{self.model} broke mid-stream")
                yield _Chunk(token)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


def make_client(primary, fallback) -> LLMClient:
    client = object.__new__(LLMClient)
    client._primary = primary
    client._fallback = fallback
    client.model_name = primary.model
    client.last_usage = {}
    client._semaphore = asyncio.Semaphore(2)
    return client


async def _collect(client) -> str:
    return "".join([chunk async for chunk in client.astream([{"role": "user", "content": "q"}])])


@pytest.mark.asyncio
async def test_primary_wins_when_fast(monkeypatch):
    """主渠道在阈值内出首字：备用渠道根本不该被调用。"""
    monkeypatch.setattr(settings, "llm_hedge_enabled", True)
    monkeypatch.setattr(settings, "llm_hedge_delay_ms", 60)
    primary = FakeLLM(["你", "好"], [0.01, 0.01], model="primary")
    fallback = FakeLLM(["错"], [0.01], model="fallback")

    assert await _collect(make_client(primary, fallback)) == "你好"
    assert fallback.calls == 0
    assert not primary.cancelled


@pytest.mark.asyncio
async def test_fallback_wins_when_primary_stalls(monkeypatch):
    """主渠道超阈值没首字 → 补发备用，备用先出字即赢，主渠道被取消。"""
    monkeypatch.setattr(settings, "llm_hedge_enabled", True)
    monkeypatch.setattr(settings, "llm_hedge_delay_ms", 40)
    primary = FakeLLM(["主", "渠道"], [0.5, 0.01], model="primary")
    fallback = FakeLLM(["备用", "答案"], [0.01, 0.01], model="fallback")
    client = make_client(primary, fallback)

    assert await _collect(client) == "备用答案"
    assert fallback.calls == 1
    assert primary.cancelled
    assert client.model_name == "fallback"


@pytest.mark.asyncio
async def test_primary_can_still_win_after_fallback_started(monkeypatch):
    """备用已补发但主渠道先出字：主渠道赢，备用被取消（不会两段文本混在一起）。"""
    monkeypatch.setattr(settings, "llm_hedge_enabled", True)
    monkeypatch.setattr(settings, "llm_hedge_delay_ms", 30)
    primary = FakeLLM(["主", "渠道"], [0.06, 0.01], model="primary")
    fallback = FakeLLM(["备用"], [0.3], model="fallback")
    client = make_client(primary, fallback)

    assert await _collect(client) == "主渠道"
    assert fallback.calls == 1
    assert fallback.cancelled
    assert client.model_name == "primary"


@pytest.mark.asyncio
async def test_primary_error_before_first_token_triggers_fallback_at_once(monkeypatch):
    """主渠道首响前就失败：不必等满阈值，立即补发备用。"""
    monkeypatch.setattr(settings, "llm_hedge_enabled", True)
    monkeypatch.setattr(settings, "llm_hedge_delay_ms", 500)
    primary = FakeLLM([], [], model="primary", error_before=0.01)
    fallback = FakeLLM(["兜底"], [0.01], model="fallback")

    assert await _collect(make_client(primary, fallback)) == "兜底"


@pytest.mark.asyncio
async def test_both_channels_failing_raises_biz_error(monkeypatch):
    monkeypatch.setattr(settings, "llm_hedge_enabled", True)
    monkeypatch.setattr(settings, "llm_hedge_delay_ms", 20)
    primary = FakeLLM([], [], model="primary", error_before=0.01)
    fallback = FakeLLM([], [], model="fallback", error_before=0.01)

    with pytest.raises(BizError):
        await _collect(make_client(primary, fallback))


@pytest.mark.asyncio
async def test_winner_failing_mid_stream_raises(monkeypatch):
    """已选中的渠道说到一半断流：必须抛错让上层走 error 分支，而不是静默半句话。"""
    monkeypatch.setattr(settings, "llm_hedge_enabled", True)
    monkeypatch.setattr(settings, "llm_hedge_delay_ms", 500)
    primary = FakeLLM(["半", "句"], [0.01, 0.01], model="primary", error_mid=1)
    fallback = FakeLLM(["备用"], [0.01], model="fallback")

    with pytest.raises(BizError):
        await _collect(make_client(primary, fallback))
    assert fallback.calls == 0


@pytest.mark.asyncio
async def test_hedge_disabled_keeps_sequential_chain(monkeypatch):
    """关掉对冲后退回顺序降级：主渠道失败才轮到备用。"""
    monkeypatch.setattr(settings, "llm_hedge_enabled", False)
    primary = FakeLLM([], [], model="primary", error_before=0.01)
    fallback = FakeLLM(["降级", "成功"], [0.01, 0.01], model="fallback")

    assert await _collect(make_client(primary, fallback)) == "降级成功"
    assert fallback.calls == 1
