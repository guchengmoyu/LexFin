"""重排 Reranker（docs/05 §4）。

支持四种模式：
- PassthroughReranker：RERANK_ENABLED=false 时按融合分截断；
- BgeReranker：本地 bge-reranker-base CrossEncoder，支持 CPU 动态 int8 量化与 max_length 控制；
- ApiReranker：兼容 SiliconFlow / Jina / DashScope 风格 /rerank HTTP 接口（复用异步连接池），失败自动降级；
- RaceReranker：本地 BGE 与云端 API 并行竞速，谁先返回有效结果即刻采用谁，任一路失败另一路无感兜底。
"""
from __future__ import annotations

import asyncio
from typing import List, Optional, Sequence, Tuple

from loguru import logger

from app.core.config import settings
from app.rag.types import RetrievedItem


def _consume_bg_task(task: asyncio.Task) -> None:
    """消费后台被抛弃任务的异常，避免出现 Task exception was never retrieved。"""
    if task.cancelled():
        return
    try:
        exc = task.exception()
    except asyncio.CancelledError:
        return
    if exc is not None:
        logger.debug("竞速重排落败通道后台结束（已忽略）: {}", exc)


class PassthroughReranker:
    """按融合分数截断，不改变顺序。"""

    def rerank(
        self, query: str, items: Sequence[RetrievedItem], top_n: Optional[int] = None
    ) -> List[RetrievedItem]:
        limit = top_n or settings.final_top_n
        return list(items)[:limit]


class BgeReranker:
    """本地 CrossEncoder 精排：支持 CPU 动态 int8 量化与可控截断长度。"""

    def __init__(
        self,
        model_name: Optional[str] = None,
        *,
        quantize: Optional[bool] = None,
        max_length: Optional[int] = None,
    ) -> None:
        import torch
        from sentence_transformers import CrossEncoder

        if settings.embedding_num_threads > 0 and settings.embedding_device == "cpu":
            torch.set_num_threads(settings.embedding_num_threads)

        self.max_length = int(max_length or settings.rerank_max_length or 160)
        self.model = CrossEncoder(
            model_name or settings.rerank_model,
            max_length=self.max_length,
            cache_dir=settings.embedding_cache_dir,
            device=settings.embedding_device,
            local_files_only=settings.embedding_local_files_only,
        )
        use_quant = settings.rerank_quantize if quantize is None else quantize
        if use_quant and settings.embedding_device == "cpu":
            try:
                self.model.model = torch.ao.quantization.quantize_dynamic(
                    self.model.model, {torch.nn.Linear}, dtype=torch.qint8
                )
                logger.info(
                    "Reranker 已启用 CPU 动态 int8 量化 (max_length={})",
                    self.max_length,
                )
            except Exception as exc:
                logger.warning("Reranker 动态量化失败，回退 fp32: {}", exc)

    def warmup(self) -> None:
        """执行一次单样本前向推理，消除首次真实精排的 JIT/内存冷启动。"""
        self.model.predict([("预热查询", "预热制度条文内容")], show_progress_bar=False)

    def rerank(
        self, query: str, items: Sequence[RetrievedItem], top_n: Optional[int] = None
    ) -> List[Tuple[RetrievedItem, float]]:
        import numpy as np

        limit = top_n or settings.rerank_top_n
        if not items:
            return []
        pairs = [(query, it.content_for_rerank) for it in items]
        scores = self.model.predict(pairs, show_progress_bar=False)
        probs = 1 / (1 + np.exp(-scores))
        ranked = sorted(zip(items, probs), key=lambda x: -float(x[1]))
        filtered = [
            (it, float(p))
            for it, p in ranked[:limit]
            if float(p) >= settings.rerank_min_score
        ]
        if filtered:
            return filtered
        # 全低于阈值时按精排顺序保底保留最多 3 条，避免因口语/标度差异冤杀召回，
        # 交由下游 _pre_refuse 与 coverage 模块做最终拒答把关。
        return [(it, float(p)) for it, p in ranked[: min(3, limit)]]


class ApiReranker:
    """云端 Rerank API（兼容 SiliconFlow / Jina / DashScope 风格 JSON 响应）。"""

    def __init__(
        self,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> None:
        self.api_url = (api_url or settings.rerank_api_url or "").strip()
        self.api_key = (api_key or settings.rerank_api_key or "").strip()
        self.model = (model or settings.rerank_api_model or "").strip()
        self.timeout = int(timeout or settings.rerank_api_timeout or 5)
        self._async_client = None
        if not self.api_url or not self.api_key:
            raise ValueError("启用 API Reranker 需要配置 RERANK_API_URL 与 RERANK_API_KEY")

    def _build_request(
        self, query: str, items: Sequence[RetrievedItem], limit: int
    ) -> Tuple[dict, dict]:
        payload = {
            "model": self.model,
            "query": query,
            "documents": [it.content_for_rerank[:1000] for it in items],
            "top_n": min(limit, len(items)),
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        return payload, headers

    @staticmethod
    def _parse_response(
        body: dict, items: Sequence[RetrievedItem], limit: int
    ) -> List[Tuple[RetrievedItem, float]]:
        results = body.get("results") or (body.get("output") or {}).get("results") or []
        min_score = float(getattr(settings, "rerank_api_min_score", 0.10))
        all_ranked: List[Tuple[RetrievedItem, float]] = []
        for entry in results:
            idx = entry.get("index")
            score = float(entry.get("relevance_score", entry.get("score", 0.0)))
            if isinstance(idx, int) and 0 <= idx < len(items):
                all_ranked.append((items[idx], score))
        all_ranked.sort(key=lambda x: -x[1])
        filtered = [(it, sc) for it, sc in all_ranked[:limit] if sc >= min_score]
        if filtered:
            return filtered
        # 不同云端模型的分数标度差异较大（如 bge-reranker-v2-m3 对极简口语问常在 0.02~0.08，
        # 而彻底无关项通常 < 0.001）：全低于阈值时，仅对高于 0.01 噪声地板的候选按相对顺序保底 Top-3。
        return [(it, sc) for it, sc in all_ranked[: min(3, limit)] if sc >= 0.01]

    def _get_async_client(self):
        import httpx

        if self._async_client is None or self._async_client.is_closed:
            self._async_client = httpx.AsyncClient(
                timeout=self.timeout,
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return self._async_client

    async def awarmup(self) -> None:
        """启动预热：发一次单条探测请求建立 DNS/TLS 持久连接并校验凭证可用性。"""
        probe = RetrievedItem(
            source_type="chunk",
            source_id=0,
            kb_id=0,
            document_id=0,
            content="商业银行资本管理办法预热条文",
        )
        await self.arerank("资本充足率", [probe], top_n=1, raise_on_error=True)

    def rerank(
        self, query: str, items: Sequence[RetrievedItem], top_n: Optional[int] = None
    ) -> List[Tuple[RetrievedItem, float]]:
        import httpx

        limit = top_n or settings.rerank_top_n
        if not items:
            return []
        payload, headers = self._build_request(query, items, limit)
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(self.api_url, json=payload, headers=headers)
                resp.raise_for_status()
                body = resp.json()
            return self._parse_response(body, items, limit)
        except Exception as exc:
            logger.warning("API Reranker 调用失败，降级为按分截断: {}", exc)
            return [(it, float(it.score)) for it in list(items)[:limit]]

    async def arerank(
        self,
        query: str,
        items: Sequence[RetrievedItem],
        top_n: Optional[int] = None,
        *,
        raise_on_error: bool = False,
    ) -> List[Tuple[RetrievedItem, float]]:
        limit = top_n or settings.rerank_top_n
        if not items:
            return []
        payload, headers = self._build_request(query, items, limit)
        try:
            client = self._get_async_client()
            resp = await client.post(self.api_url, json=payload, headers=headers)
            resp.raise_for_status()
            body = resp.json()
            return self._parse_response(body, items, limit)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if raise_on_error:
                raise
            logger.warning("API Reranker 异步调用失败，降级为按分截断: {}", exc)
            return [(it, float(it.score)) for it in list(items)[:limit]]


class RaceReranker:
    """本地 BGE + 云端 API 并行竞速重排：先返回有效结果者胜出，单路故障另一路无感兜底。"""

    def __init__(
        self,
        local_reranker: BgeReranker,
        api_reranker: ApiReranker,
        *,
        local_delay_ms: Optional[int] = None,
    ) -> None:
        self.local_reranker = local_reranker
        self.api_reranker = api_reranker
        self.local_delay_ms = (
            max(0, int(settings.rerank_race_local_delay_ms))
            if local_delay_ms is None
            else max(0, int(local_delay_ms))
        )
        # 保护本地 CPU 推理线程不被高并发同时打满；每个事件循环懒初始化
        self._local_sem_loop = None
        self._local_sem: Optional[asyncio.Semaphore] = None

    def _get_local_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._local_sem is None or self._local_sem_loop is not loop:
            self._local_sem = asyncio.Semaphore(1)
            self._local_sem_loop = loop
        return self._local_sem

    async def awarmup(self) -> None:
        """并行预热本地 BGE 前向推理与云端 API TLS 连接，互不阻断。"""

        async def _warm_local():
            try:
                await asyncio.to_thread(self.local_reranker.warmup)
            except Exception as exc:
                logger.warning("竞速重排-本地模型预热失败: {}", exc)

        async def _warm_api():
            try:
                await self.api_reranker.awarmup()
                logger.info(
                    "竞速重排-云端 API 连接预热成功 (model={})",
                    self.api_reranker.model,
                )
            except Exception as exc:
                logger.warning("竞速重排-云端 API 预热失败（运行期将由本地兜底）: {}", exc)

        await asyncio.gather(_warm_local(), _warm_api())

    def rerank(
        self, query: str, items: Sequence[RetrievedItem], top_n: Optional[int] = None
    ) -> List[Tuple[RetrievedItem, float]]:
        """同步兼容入口：直接走本地精排。"""
        return self.local_reranker.rerank(query, items, top_n)

    async def arerank(
        self,
        query: str,
        items: Sequence[RetrievedItem],
        top_n: Optional[int] = None,
    ) -> Tuple[List[RetrievedItem], str]:
        """并发竞速重排，返回 ``(重排结果列表, 胜出方)``，胜出方为 ``api`` / ``local`` / ``fallback``。"""
        limit = top_n or settings.rerank_top_n
        if not items:
            return [], "empty"

        async def _run_api() -> Tuple[str, List[Tuple[RetrievedItem, float]]]:
            ranked = await self.api_reranker.arerank(
                query, items, limit, raise_on_error=True
            )
            return "api", ranked

        async def _run_local() -> Tuple[str, List[Tuple[RetrievedItem, float]]]:
            if self.local_delay_ms > 0:
                await asyncio.sleep(self.local_delay_ms / 1000.0)
            sem = self._get_local_semaphore()
            async with sem:
                ranked = await asyncio.to_thread(
                    self.local_reranker.rerank, query, items, limit
                )
            return "local", ranked

        api_task = asyncio.create_task(_run_api())
        local_task = asyncio.create_task(_run_local())
        pending = {api_task, local_task}

        while pending:
            done, pending = await asyncio.wait(
                pending, return_when=asyncio.FIRST_COMPLETED
            )
            winner_result: Optional[Tuple[str, List[Tuple[RetrievedItem, float]]]] = None
            for task in done:
                try:
                    winner_result = task.result()
                    break
                except asyncio.CancelledError:
                    continue
                except Exception as exc:
                    loser_name = "api" if task is api_task else "local"
                    logger.warning("竞速重排 {} 通道失败，等待另一通道兜底: {}", loser_name, exc)

            if winner_result is not None:
                winner_name, ranked = winner_result
                # 通知落败通道清理：本地胜出时立即取消云端 HTTP；云端胜出时若本地仍在延迟等待也可取消
                for rest in pending:
                    if rest is api_task or self.local_delay_ms > 0:
                        rest.cancel()
                    rest.add_done_callback(_consume_bg_task)
                logger.debug(
                    "竞速重排胜出方={} (candidates={}, kept={})",
                    winner_name,
                    len(items),
                    len(ranked),
                )
                return [it for it, _ in ranked], winner_name

        logger.warning("竞速重排双通道均失败，降级为按融合分截断")
        return list(items)[:limit], "fallback"


_reranker = None


def reset_reranker() -> None:
    """重置单例缓存（供单测与动态切换使用）。"""
    global _reranker
    _reranker = None


def get_reranker():
    """按 RERANK_ENABLED / RERANK_PROVIDER 装配；加载失败时优雅降级（不阻断问答）。"""
    global _reranker
    if _reranker is not None:
        return _reranker
    if settings.rerank_enabled:
        provider = (getattr(settings, "rerank_provider", "local") or "local").strip().lower()
        if provider == "race":
            local_eng = None
            api_eng = None
            try:
                local_eng = BgeReranker()
            except Exception as exc:
                logger.warning("竞速模式-本地重排模型加载失败: {}", exc)
            try:
                api_eng = ApiReranker()
            except Exception as exc:
                logger.warning("竞速模式-云端重排初始化跳过/失败（将退化为纯本地）: {}", exc)

            if local_eng is not None and api_eng is not None:
                _reranker = RaceReranker(local_eng, api_eng)
                logger.info(
                    "并行竞速重排已启用 local={} + api={} (local_delay={}ms)",
                    settings.rerank_model,
                    settings.rerank_api_model,
                    settings.rerank_race_local_delay_ms,
                )
                return _reranker
            if local_eng is not None:
                _reranker = local_eng
                logger.info("竞速模式降级为本地重排 {}", settings.rerank_model)
                return _reranker
            if api_eng is not None:
                _reranker = api_eng
                logger.info("竞速模式降级为云端重排 {}", settings.rerank_api_model)
                return _reranker
        else:
            try:
                if provider == "api":
                    _reranker = ApiReranker()
                    logger.info("云端 Reranker 已启用 {}", settings.rerank_api_model)
                    return _reranker
                _reranker = BgeReranker()
                logger.info("本地重排模型已启用 {}", settings.rerank_model)
                return _reranker
            except Exception as exc:
                logger.warning("重排模型加载失败，降级为按分截断: {}", exc)
    _reranker = PassthroughReranker()
    return _reranker


def should_skip_rerank(
    items: Sequence[RetrievedItem],
    query_info=None,
) -> Tuple[bool, str]:
    """条件触发重排门控（方案 A）：判断重排是否可以安全跳过。

    返回 ``(skip, reason)``。满足以下任一高置信初检条件即跳过（0ms）：
    1. 候选不足 2 条（无需重排）；
    2. 问题含明确条号/文号线索，且 Top-1 精确命中该条号或文号；
    3. 双通道全票第一（vector_rank == 1 且 keyword_rank == 1）且向量余弦 ≥ 阈值；
    4. Top-1 融合分高且相对 Top-2 领先幅度明显，同时具备高向量相似度。
    """
    if len(items) <= 1:
        return True, "few_candidates"

    top1 = items[0]
    if query_info is not None:
        article_nos = getattr(query_info, "article_nos", None) or []
        doc_nos = getattr(query_info, "doc_nos", None) or []
        if article_nos and top1.article_no and top1.article_no in article_nos:
            return True, "structured_article_hit"
        if doc_nos and top1.doc_no and any(
            top1.doc_no in d or (d and d in top1.doc_no) for d in doc_nos
        ):
            return True, "structured_doc_no_hit"

    sim1 = float(top1.vector_similarity or 0.0)
    if (
        top1.vector_rank == 1
        and top1.keyword_rank == 1
        and sim1 >= settings.rerank_skip_vector_sim
    ):
        return True, "dual_channel_top1"

    top2 = items[1]
    score1 = float(top1.score_norm or top1.score or 0.0)
    score2 = float(top2.score_norm or top2.score or 0.0)
    if (
        score1 >= settings.rerank_skip_min_score_norm
        and sim1 >= max(0.65, settings.rerank_skip_vector_sim - 0.03)
        and score1 > 0
        and ((score1 - score2) / score1) >= settings.rerank_skip_margin_ratio
    ):
        return True, "clear_margin"

    return False, "triggered"


def rerank(
    query: str,
    items: Sequence[RetrievedItem],
    top_n: Optional[int] = None,
    *,
    query_info=None,
) -> List[RetrievedItem]:
    """同步统一入口：返回重排后的条目（精排模式下丢弃低于阈值的条目）。"""
    engine = get_reranker()
    limit = top_n or settings.final_top_n
    if (
        isinstance(engine, (BgeReranker, RaceReranker))
        and getattr(settings, "rerank_conditional_enabled", True)
    ):
        skip, reason = should_skip_rerank(items, query_info=query_info)
        if skip:
            logger.debug("条件跳过重排 (reason={}, candidates={})", reason, len(items))
            return list(items)[:limit]
    result = engine.rerank(query, items, top_n)
    if result and isinstance(result[0], tuple):
        return [it for it, _ in result]
    return list(result)  # type: ignore[arg-type]


async def arerank(
    query: str,
    items: Sequence[RetrievedItem],
    top_n: Optional[int] = None,
    *,
    query_info=None,
) -> Tuple[List[RetrievedItem], str]:
    """异步统一入口：支持本地 / 云端 / 双路并行竞速，返回 ``(items, winner)``。"""
    engine = get_reranker()
    limit = top_n or settings.final_top_n

    if isinstance(engine, PassthroughReranker):
        return engine.rerank(query, items, limit), "passthrough"

    if (
        isinstance(engine, (BgeReranker, RaceReranker))
        and getattr(settings, "rerank_conditional_enabled", True)
    ):
        skip, reason = should_skip_rerank(items, query_info=query_info)
        if skip:
            logger.debug("条件跳过重排 (reason={}, candidates={})", reason, len(items))
            return list(items)[:limit], "skip"

    if isinstance(engine, RaceReranker):
        return await engine.arerank(query, items, limit)

    if isinstance(engine, ApiReranker):
        ranked = await engine.arerank(query, items, limit, raise_on_error=False)
        return [it for it, _ in ranked], "api"

    ranked = await asyncio.to_thread(engine.rerank, query, items, limit)
    if ranked and isinstance(ranked[0], tuple):
        return [it for it, _ in ranked], "local"
    return list(ranked), "local"  # type: ignore[arg-type]
