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
        max_tokens: Optional[float] = None,
    ) -> AsyncIterator[str]:
        """流式产出增量文本（delta）。

        默认顺序降级：主渠道失败/超时才切备用渠道重试 1 次；
        开启 LLM_HEDGE_ENABLED 后改成「对冲」：主渠道 LLM_HEDGE_DELAY_MS 内没有
        首 token 就并行补发备用渠道，取先到者、立刻取消另一条（尾部延迟从
        2.9s 量级压到 1.3s 量级，代价是抖动请求多付一份 token）。
        """
        if self._hedgable():
            async for chunk in self._stream_hedged(messages, temperature, max_tokens):
                yield chunk
            return
        last_exc: Optional[Exception] = None
        for llm, name in self._chain():
            try:
                async with self._semaphore:
                    async for chunk in self._stream_once(llm, messages, temperature, max_tokens):
                        yield chunk
                self._adopt_model(name)
                return
            except Exception as exc:
                last_exc = exc
                logger.warning("LLM 渠道 {} 流式失败，尝试降级: {}", name, exc)
        raise BizError(ErrorCode.LLM_ERROR, "大模型服务暂时不可用，请稍后重试") from last_exc

    def _hedgable(self) -> bool:
        return self._fallback is not None and bool(settings.llm_hedge_enabled)

    async def _stream_hedged(
        self,
        messages: Sequence[dict],
        temperature: Optional[float] = None,
        max_tokens: Optional[float] = None,
    ) -> AsyncIterator[str]:
        """对冲两条渠道：先到者出首字即赢，另一条立刻取消。"""
        loop = asyncio.get_running_loop()
        queue: "asyncio.Queue[tuple]" = asyncio.Queue()
        usages: dict = {"primary": {}, "fallback": {}}
        llms = {"primary": self._primary, "fallback": self._fallback}
        delay = max(0, settings.llm_hedge_delay_ms) / 1000
        deadline = loop.time() + delay

        primary_task = asyncio.create_task(
            self._pump(queue, "primary", messages, temperature, max_tokens, usages["primary"])
        )
        fallback_task: Optional[asyncio.Task] = None
        winner: Optional[str] = None
        errors: dict = {}

        def start_fallback() -> asyncio.Task:
            return asyncio.create_task(
                self._pump(queue, "fallback", messages, temperature, max_tokens, usages["fallback"])
            )

        try:
            while True:
                timeout: Optional[float] = None
                if winner is None and fallback_task is None:
                    timeout = max(0.0, deadline - loop.time())
                try:
                    if timeout is None:
                        event, name, payload = await queue.get()
                    else:
                        event, name, payload = await asyncio.wait_for(queue.get(), timeout)
                except asyncio.TimeoutError:
                    fallback_task = start_fallback()
                    logger.info(
                        "LLM 对冲：主渠道 {}ms 内无首 token，已补发备用渠道 {}",
                        int(delay * 1000),
                        settings.llm_fallback_model,
                    )
                    # 让刚补发的备用任务真正开始执行；否则主渠道的结果若已在这一轮
                    # 进入队列，下面 queue.get() 会立即返回并取消尚未启动的备用任务。
                    await asyncio.sleep(0)
                    continue

                if event == "delta":
                    if winner is None:
                        winner = name
                        self._adopt_model(name)
                        loser = fallback_task if name == "primary" else primary_task
                        if loser is not None:
                            loser.cancel()
                        logger.info(
                            "LLM 对冲：首 token 来自 {}（{}）",
                            name,
                            getattr(llms[name], "model_name", None)
                            or getattr(llms[name], "model", ""),
                        )
                    if name == winner:
                        yield payload
                elif event == "done":
                    if winner is None:
                        winner = name
                        self._adopt_model(name)
                    if name == winner:
                        self.last_usage = self._normalize_usage(usages[name])
                        return
                else:  # error
                    errors[name] = payload
                    if winner is not None:
                        if name == winner:
                            # 已经出字的一方中途失败：不能静默吞掉，否则客户端只会看到半句话
                            logger.error("LLM 对冲：选中的渠道 {} 中途失败 {}", name, payload)
                            raise BizError(
                                ErrorCode.LLM_ERROR, "大模型服务暂时不可用，请稍后重试"
                            ) from payload
                        continue  # 输家出错不影响已选中的渠道
                    if name == "fallback" and not primary_task.done():
                        continue  # 备用先崩，继续等主渠道
                    if name == "primary" and fallback_task is None:
                        fallback_task = start_fallback()
                        deadline = 0.0
                        logger.warning("LLM 对冲：主渠道首个响应前失败，立即补发备用渠道: {}", payload)
                        continue
                    logger.error("LLM 对冲：两条渠道都失败 {}", errors)
                    raise BizError(
                        ErrorCode.LLM_ERROR, "大模型服务暂时不可用，请稍后重试"
                    ) from errors.get(winner or "primary")
        finally:
            pending = [t for t in (primary_task, fallback_task) if t is not None and not t.done()]
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    async def _pump(
        self,
        queue: "asyncio.Queue[tuple]",
        name: str,
        messages: Sequence[dict],
        temperature: Optional[float],
        max_tokens: Optional[float],
        usage_sink: dict,
    ) -> None:
        """把某条渠道的流式事件转成队列事件（delta/done/error）。"""
        try:
            async with self._semaphore:
                async for chunk in self._stream_once(
                    self._llms[name], messages, temperature, max_tokens, usage_sink
                ):
                    await queue.put(("delta", name, chunk))
            await queue.put(("done", name, None))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 交给 astream 汇总
            await queue.put(("error", name, exc))

    @property
    def _llms(self) -> dict:
        llms = {"primary": self._primary}
        if self._fallback is not None:
            llms["fallback"] = self._fallback
        return llms

    def _adopt_model(self, name: str) -> None:
        llm = self._llms.get(name)
        if llm is None:
            return
        self.model_name = getattr(llm, "model_name", None) or getattr(llm, "model", name)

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
        self,
        llm,
        messages: Sequence[dict],
        temperature: Optional[float],
        max_tokens: Optional[float],
        usage_sink: Optional[dict] = None,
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
                normalized = self._normalize_usage(usage)
                if usage_sink is not None:
                    usage_sink.update(normalized)
                else:
                    self.last_usage = normalized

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
        """启动预热（A6）：并行对主备渠道发一次 1-token 请求，提前消化 DNS/TLS/鉴权。

        任一渠道预热失败只告警，不影响服务启动。
        """
        messages = [{"role": "user", "content": "ping"}]

        async def _warm(llm, name: str) -> None:
            try:
                await llm.ainvoke(messages, temperature=0.0, max_tokens=1)
                logger.debug("LLM 渠道 {} 预热成功", name)
            except Exception as exc:
                logger.warning("LLM 渠道 {} 预热失败（不影响启动）: {}", name, exc)

        tasks = [_warm(self._primary, "primary")]
        if self._fallback is not None:
            tasks.append(_warm(self._fallback, "fallback"))
        await asyncio.gather(*tasks)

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
