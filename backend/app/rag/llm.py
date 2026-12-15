"""LLM 调用与降级（docs/05 §7）。

主渠道失败/超时 → 自动切 LLM_FALLBACK_MODEL 重试 1 次；
备用也失败 → 抛 BizError(50030)，上层返回「检索证据列表 + 提示稍后重试」。
计费与配额保护：token_usage 全量落库（由 QaService 记录）。
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator, List, Optional, Sequence

import requests
from loguru import logger

from app.core.config import settings
from app.core.constants import ErrorCode
from app.core.exceptions import BizError


class LLMClient:
    """OpenAI 兼容协议客户端（DeepSeek / 通义千问 / 智谱 / Kimi 可切换，ADR-03）。"""

    def __init__(self) -> None:
        self._primary = self._build(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
        self._fallback = None
        if settings.llm_fallback_enabled and settings.llm_fallback_api_key:
            self._fallback = self._build(
                settings.llm_fallback_base_url,
                settings.llm_fallback_api_key,
                settings.llm_fallback_model,
            )
        self.model_name = settings.llm_model
        self.last_usage: dict = {}
        self._semaphore = asyncio.Semaphore(settings.llm_max_concurrency)

    @staticmethod
    def _build(base_url: str, api_key: str, model: str):
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=model,
            base_url=base_url,
            api_key=api_key,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout,
            streaming=True,
        )

    # ---------------------------------------------------------------- 流式
    async def astream(
        self,
        messages: Sequence[dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[str]:
        """流式产出增量文本（delta）。

        延迟对冲（A7）：主渠道先跑，``LLM_HEDGE_DELAY_MS`` 内没出首字才并发启动备用渠道，
        先出首字者胜出并锁定，另一路立刻取消。未配备用渠道时退化为原有的顺序降级。
        """
        chain = self._chain()
        if settings.llm_hedge_enabled and len(chain) > 1:
            async for chunk in self._stream_hedged(chain, messages, temperature, max_tokens):
                yield chunk
            return
        last_exc: Optional[Exception] = None
        for llm, name in chain:
            try:
                async with self._semaphore:
                    async for chunk in self._stream_once(llm, messages, temperature, max_tokens):
                        yield chunk
                self.model_name = getattr(llm, "model_name", None) or getattr(llm, "model", name)
                return
            except Exception as exc:
                last_exc = exc
                logger.warning("LLM 渠道 {} 流式失败，尝试降级: {}", name, exc)
        raise BizError(ErrorCode.LLM_ERROR, "大模型服务暂时不可用，请稍后重试") from last_exc

    @staticmethod
    def _model_of(llm, name: str) -> str:
        return getattr(llm, "model_name", None) or getattr(llm, "model", name) or name

    async def _stream_hedged(
        self,
        chain: List[tuple],
        messages: Sequence[dict],
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> AsyncIterator[str]:
        """两路并发、先出首字者胜（hedged request）。

        主渠道先启动；``llm_hedge_delay_ms`` 内拿不到首字才拉起备用渠道。
        一旦某一路产出首个 chunk 就锁定它，另一路在下一个 chunk 处静默退出，
        因此用户看到的始终是同一个模型的连续输出，不会中途换腔调。
        """
        queue: "asyncio.Queue" = asyncio.Queue()
        winner: dict = {"idx": None}
        started = 1
        failed = 0

        async def pump(idx: int, llm) -> None:
            try:
                async with self._semaphore:
                    async for chunk in self._stream_once(llm, messages, temperature, max_tokens):
                        if winner["idx"] is None:
                            winner["idx"] = idx
                        if winner["idx"] != idx:
                            return  # 另一路已胜出，安静退出，不再消耗额度
                        await queue.put(("chunk", idx, chunk))
                    # 空流（模型未产出任何内容）也要发结束信号，否则主循环会一直等
                    if winner["idx"] in (None, idx):
                        await queue.put(("done", idx, None))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 由主流程决定是否再启动下一路
                await queue.put(("error", idx, exc))

        def start_next() -> None:
            nonlocal started
            started += 1
            tasks.append(asyncio.create_task(pump(started - 1, chain[started - 1][0])))

        tasks: List["asyncio.Task"] = [asyncio.create_task(pump(0, chain[0][0]))]
        hedge_delay = max(0, settings.llm_hedge_delay_ms) / 1000.0
        if hedge_delay <= 0 and started < len(chain):
            start_next()
        wait_timeout: Optional[float] = hedge_delay or None
        getter: Optional["asyncio.Task"] = None
        try:
            while True:
                if getter is None:
                    getter = asyncio.create_task(queue.get())
                timeout = wait_timeout if started < len(chain) else None
                done, _ = await asyncio.wait({getter}, timeout=timeout)
                if not done:
                    # 首字迟迟不来 → 拉起备用渠道对冲；getter 继续等，不丢已入队结果
                    logger.warning(
                        "主渠道 {}ms 未出首字，启动备用渠道 {} 对冲",
                        settings.llm_hedge_delay_ms,
                        chain[started][1],
                    )
                    start_next()
                    wait_timeout = None
                    continue
                kind, idx, payload = getter.result()
                getter = None
                wait_timeout = None
                if kind == "chunk":
                    self.model_name = self._model_of(chain[idx][0], chain[idx][1])
                    yield payload
                elif kind == "done":
                    self.model_name = self._model_of(chain[idx][0], chain[idx][1])
                    return
                else:
                    failed += 1
                    logger.warning("LLM 渠道 {} 流式失败: {}", chain[idx][1], payload)
                    if winner["idx"] == idx:
                        raise BizError(
                            ErrorCode.LLM_ERROR, "大模型服务暂时不可用，请稍后重试"
                        ) from payload
                    if started < len(chain):
                        start_next()
                    elif failed >= started:
                        raise BizError(
                            ErrorCode.LLM_ERROR, "大模型服务暂时不可用，请稍后重试"
                        ) from payload
        finally:
            if getter is not None:
                getter.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*(tasks + ([getter] if getter is not None else [])),
                                 return_exceptions=True)

    @staticmethod
    def _normalize_usage(usage: dict) -> dict:
        """langchain 的 usage_metadata 用 input/output_tokens，统一成 prompt/completion/total。

        否则落库的 token_usage 只有 total，无法按 input/output 计费（docs/05 §7）。
        """
        return {
            "prompt_tokens": int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
            "completion_tokens": int(
                usage.get("completion_tokens") or usage.get("output_tokens") or 0
            ),
            "total_tokens": int(usage.get("total_tokens") or 0),
        }

    async def _stream_once(
        self, llm, messages: Sequence[dict], temperature: Optional[float], max_tokens: Optional[int]
    ) -> AsyncIterator[str]:
        kwargs: dict[str, Any] = {}
        if temperature is not None:
            kwargs["temperature"] = temperature
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        async for chunk in llm.astream(list(messages), **kwargs):
            content = getattr(chunk, "content", None)
            if content:
                yield content
            usage = (getattr(chunk, "usage_metadata", None)
                     or (getattr(chunk, "response_metadata", None) or {}).get("token_usage"))
            if usage:
                self.last_usage = self._normalize_usage(usage)

    # ---------------------------------------------------------------- 非流式
    async def ainvoke(
        self,
        prompt: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> str:
        """非流式调用（查询改写等轻量调用也走这里）。"""
        messages = [{"role": "user", "content": prompt}]
        last_exc: Optional[Exception] = None
        for llm, name in self._chain():
            try:
                async with self._semaphore:
                    kwargs: dict[str, Any] = {}
                    if temperature is not None:
                        kwargs["temperature"] = temperature
                    if max_tokens is not None:
                        kwargs["max_tokens"] = max_tokens
                    result = await llm.ainvoke(list(messages), **kwargs)
                self.model_name = getattr(llm, "model_name", None) or getattr(llm, "model", name)
                usage = getattr(result, "usage_metadata", None)
                if usage:
                    self.last_usage = self._normalize_usage(usage)
                return getattr(result, "content", "") or ""
            except Exception as exc:
                last_exc = exc
                logger.warning("LLM 渠道 {} 调用失败，尝试降级: {}", name, exc)
        raise BizError(ErrorCode.LLM_ERROR, "大模型服务暂时不可用，请稍后重试") from last_exc

    # ---------------------------------------------------------------- 预热
    async def prewarm(self) -> None:
        """启动预热（A6）：一次 1-token 请求，提前消化 DNS/TLS/鉴权与模型侧排队。

        预热失败不应影响服务启动，异常交给调用方记录。
        """
        await self.ainvoke("ping", temperature=0.0, max_tokens=1)

    async def keep_alive(self, duration: str = "24h") -> float:
        """Ollama 模型常驻续期。

        OpenAI 兼容接口（/v1）不透传 keep_alive，必须走原生 /api/generate；
        非 Ollama 渠道直接返回 0，不产生额外开销。
        """
        base = (settings.llm_base_url or "").rstrip("/")
        if ":11434" not in base:
            return 0.0
        url = base.replace("/v1", "", 1) + "/api/generate"
        started = time.perf_counter()
        resp = await asyncio.to_thread(
            requests.post,
            url,
            json={"model": settings.llm_model, "prompt": "", "keep_alive": duration, "stream": False},
            timeout=settings.llm_warmup_timeout,
        )
        resp.raise_for_status()
        return (time.perf_counter() - started) * 1000

    def _chain(self) -> List[tuple]:
        chain = [(self._primary, "primary")]
        if self._fallback is not None:
            chain.append((self._fallback, "fallback"))
        return chain


class FakeLLM:
    """测试/降级用确定性 LLM（docs/09 §3.2）。"""

    def __init__(self, answer: Optional[str] = None) -> None:
        self.answer = answer or "根据参考条文，该指标应当不低于100%[1]。"
        self.model_name = "fake-llm"
        self.last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    async def astream(self, messages, **kw) -> AsyncIterator[str]:
        for ch in self.answer:
            yield ch

    async def ainvoke(self, messages, **kw) -> str:
        return self.answer


_llm: Optional[Any] = None


def get_llm(**kwargs) -> Any:
    """装配 LLM 客户端。LLM_PROVIDER=fake 或初始化失败时降级 FakeLLM。"""
    global _llm
    if _llm is not None:
        return _llm
    if (settings.llm_provider or "").lower() == "fake":
        logger.warning("LLM_PROVIDER=fake：使用确定性 FakeLLM（仅联调/测试，不产生真实回答）")
        _llm = FakeLLM()
        return _llm
    try:
        _llm = LLMClient()
    except Exception as exc:  # pragma: no cover - 依赖缺失兜底
        logger.error("LLM 客户端初始化失败，降级 FakeLLM: {}", exc)
        _llm = FakeLLM()
    return _llm


def reset_llm() -> None:
    global _llm
    _llm = None
