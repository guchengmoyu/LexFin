"""问答服务（QaService）：docs/05 §1 在线问答链的业务编排。

链路：查询理解 →（多轮改写）→ 混合检索 → 拒答判定 → Prompt 组装 →
LLM 流式生成（SSE）→ 溯源解析 + 可信度评分 → 落库。
SSE 事件序列见 docs/06 §5.8：meta（检索完成立即下发）→ token* → done。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

from loguru import logger
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import AnswerType, ErrorCode, Role
from app.core.exceptions import BizError
from app.models.favorite import Favorite
from app.models.feedback import QAFeedback
from app.models.knowledge_point import KnowledgePoint
from app.models.qa import QACitation, QAMessage, QASession
from app.models.user import User
from app.rag import cache as answer_cache
from app.rag import citation as citation_mod
from app.rag import coverage as coverage_mod
from app.rag import llm as llm_factory  # 运行期解析 get_llm，便于测试注入 FakeLLM
from app.rag import scorer
from app.rag import semantic_cache
from app.rag.embedder import encode_queries
from app.rag.prompt import (
    build_messages,
    build_no_coverage_note,
    build_refusal_answer,
    effective_prompt_version,
)
from app.rag.query_expansion import expand_queries, should_expand
from app.rag.query_rewriter import analyze, need_rewrite, rewrite, role_clue, comparison_terms
from app.rag.smalltalk import detect_smalltalk
from app.rag.retriever.hybrid_retriever import hybrid_retriever
from app.rag.retriever.reranker import rerank
from app.rag.subcategories import route_question
from app.rag.types import Citation, RetrievedItem
from app.services.stats import stats_service
from app.utils.time import gen_no, now


#: 答案缓存里引用 dict 的字段（与 Citation.to_dict 一致），回放时重建 Citation
_CITATION_KEYS = (
    "cite_index",
    "chunk_id",
    "knowledge_point_id",
    "document_id",
    "doc_title",
    "doc_no",
    "issuing_authority",
    "article_no",
    "page_no",
    "timeliness",
    "snippet",
    "score",
    "source_url",
)


def _consume_expansion_task(task: asyncio.Future) -> None:
    """后台扩展任务的异常只记日志，避免「Task exception was never retrieved」。"""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.debug("后台检索式扩展失败: {}", exc)


#: 首字链路的层级（key 必须与 latency_detail 里的字段同名），顺序即执行顺序
_STAGE_LABELS: Tuple[Tuple[str, str], ...] = (
    ("prepare", "会话与理解"),
    ("rewrite", "查询改写"),
    ("race_ms", "扩展竞速"),
    ("pre_encode_ms", "向量编码"),
    ("retrieve", "检索"),
    ("rerank", "重排"),
    ("pre_refuse", "拒答判定"),
    ("prompt", "组装提示"),
    ("llm_wait", "模型首字"),
    ("gen_ms", "生成"),
)


def latency_stages(latency: dict) -> List[dict]:
    """把 latency_detail 拆成「按耗时降序」的层级，供前端定位首字瓶颈（docs/06 §5.8）。

    只输出有耗时的层级（0ms 的分支不展示，避免 keyword/vector 模式下出现一排 0ms）；
    各层之外未计入的部分归到「其他开销」，保证总和与 total 对得上。

    竞速与预编码：race_ms 是等扩展结果的墙钟时间，pre_encode_ms 是竞速**结束后**
    再等编码任务返回的时间（计时起点在竞速之后），所以两者是同一段墙钟的前后两半，
    直接相加即等于该段真实耗时，**不需要再做重叠扣减**——早期版本减过一次 race，
    导致 hybrid/vector 每条都多出一个约 200ms 的「其他开销」。
    """
    total = int(latency.get("total") or 0)
    durations = {key: int(latency.get(key) or 0) for key, _ in _STAGE_LABELS}
    stages: List[dict] = []
    for key, label in _STAGE_LABELS:
        ms = durations[key]
        if ms <= 0:
            continue
        stages.append(
            {
                "key": key,
                "label": label,
                "ms": ms,
                "share": round(ms / total, 3) if total else 0.0,
            }
        )
    other = total - sum(s["ms"] for s in stages)
    if total and other > 1:
        stages.append(
            {"key": "other", "label": "其他开销", "ms": other, "share": round(other / total, 3)}
        )
    stages.sort(key=lambda s: s["ms"], reverse=True)
    return stages


class QaService:
    # ================================================================ 对外
    async def ask(self, db: Session, user: User, payload: dict) -> dict:
        """非流式问答（docs/06 §5.8）：内部复用事件流，收集后一次性返回。"""
        events: List[Tuple[str, dict]] = []
        async for event in self.ask_stream(db, user, payload):
            events.append(event)
        meta = next((d for e, d in events if e == "meta"), {})
        done = next((d for e, d in events if e == "done"), {})
        error = next((d for e, d in events if e == "error"), {})
        answer_parts = [d.get("delta", "") for e, d in events if e == "token"]
        if error:
            raise BizError(error.get("code", ErrorCode.LLM_ERROR), error.get("message", "生成失败"))
        message = db.get(QAMessage, meta.get("message_id")) if meta.get("message_id") else None
        # 落库内容为最终答案（拒答/替换场景与流式中间态可能不同），以落库为准
        final_answer = message.content if message is not None and message.content else "".join(answer_parts)
        # citations 仅包含答案实际引用的条目（docs/06 §5.8）；refused 时为 []
        used_indexes = set(done.get("used_citations") or [])
        all_citations = meta.get("citations", [])
        citations = (
            [c for c in all_citations if c.get("cite_index") in used_indexes]
            if "used_citations" in done
            else all_citations
        )
        result = {
            "message_id": meta.get("message_id"),
            "session_no": meta.get("session_no"),
            "question": payload["question"],
            "answer": final_answer,
            "answer_type": done.get("answer_type", "answered"),
            "retrieval_mode": payload.get("mode") or "hybrid",
            "confidence": done.get("confidence", 0.0),
            "confidence_level": done.get("confidence_level", "low"),
            "latency_ms": done.get("latency_ms"),
            "latency_detail": done.get("latency_detail"),
            "model_name": done.get("model_name"),
            "prompt_version": effective_prompt_version(),
            "token_usage": done.get("token_usage"),
            "citations": citations,
            "related": done.get("related", []),
            "suggestions": done.get("suggestions", []),
        }
        return result

    @staticmethod
    async def _race_expansions(question: str) -> Optional[List[str]]:
        """检索式扩展竞速（首 token 优化 ②）。

        返回扩展式列表；返回 None 表示「扩展到点没回来，本问按原问题单路检索」——
        后台任务不取消，跑完后仍会写入 `app.rag.cache` 的持久化表，供下一次复用。
        开关 `query_expansion_race_enabled=false` 时退回旧行为（等扩展完）。
        """
        llm = llm_factory.get_llm()
        if not settings.query_expansion_race_enabled:
            try:
                return await expand_queries(question, llm)
            except Exception as exc:  # pragma: no cover - 兜底，绝不阻断问答
                logger.debug("检索式扩展跳过: {}", exc)
                return []
        race_ms = max(0, settings.query_expansion_race_ms)
        # race_ms=0：直接跳过扩展，不启动后台任务。Ollama 单并发槽下，
        # 后台扩展会和答案生成抢同一个模型，反而把首字拖慢 0.5~1s。
        if race_ms <= 0:
            return []
        task = asyncio.ensure_future(expand_queries(question, llm))
        try:
            return await asyncio.wait_for(asyncio.shield(task), race_ms / 1000)
        except asyncio.TimeoutError:
            logger.info("检索式扩展超时 {}ms：先按原问题检索，扩展结果后台补缓存", race_ms)
            task.add_done_callback(_consume_expansion_task)
            return None
        except Exception as exc:  # pragma: no cover - 兜底
            logger.debug("检索式扩展跳过: {}", exc)
            return []

    async def ask_stream(
        self, db: Session, user: User, payload: dict
    ) -> AsyncIterator[Tuple[str, dict]]:
        """SSE 事件流：(event_name, data)。客户端断开也会把已生成内容落库。"""
        t0 = time.perf_counter()
        # 各字段都是「该层级自己的耗时」（不是累计值），由 latency_stages 汇总成 breakdown；
        # llm_ttft / total 仍保留累计口径，兼容既有前端与文档中的旧字段。
        latency = {
            "prepare": 0,
            "rewrite": 0,
            "race_ms": 0,
            "pre_encode_ms": 0,
            "retrieve": 0,
            "rerank": 0,
            "pre_refuse": 0,
            "prompt": 0,
            "llm_wait": 0,
            "llm_ttft": 0,
            "total": 0,
        }

        session = self._get_or_create_session(db, user, payload)
        question = payload["question"].strip()

        # 落库 user 消息
        asked_at = now()
        user_msg = QAMessage(
            session_id=session.id,
            user_id=user.id,
            role="user",
            content=question,
            kb_id=session.kb_id,
            created_at=asked_at,
        )
        db.add(user_msg)
        session.message_count += 1
        session.last_active_at = now()
        # 累计提问 + 当日快照只增不减，删除会话不会回写这里。
        stats_service.record_user_question(db, user.id, at=asked_at)
        db.commit()

        # ③ 寒暄/能力咨询快速通道（首 token 优化）：不检索、不调模型。
        # 「你好」这类输入走完整 RAG 要 1~2 秒，还会检出无关条文塞进证据面板；
        # 直接回固定话术，首字基本就是「本地往返」的耗时。
        smalltalk_reply = detect_smalltalk(question)
        if smalltalk_reply is not None:
            async for event in self._replay_smalltalk(
                db, user, session, user_msg, question, payload,
                smalltalk_reply, latency, t0,
            ):
                yield event
            return

        # ① 查询理解 + ② 多轮改写（P1）
        query_info = analyze(question)
        history = self._history(db, session.id, user.id, payload.get("use_history", True))
        # P0 一致性：自包含问题先查答案缓存（同键直接回放，不再调 LLM/检索）。
        # 只对 need_rewrite 为 False 的问题生效：带指代/省略的多轮问题答案依赖上文，
        # 不能脱离上下文复用。
        # 2026-12：精确键未命中时，再查「相似问题语义缓存」——换个说法问同一件事，
        # 向量相似度达标即可回放，不再走检索+生成（开关：answer_cache_semantic_enabled）。
        cache_scope: Optional[str] = None
        cache_key: Optional[str] = None
        if settings.answer_cache_enabled and not need_rewrite(question, bool(history)):
            cache_scope, cache_key = self._answer_cache_scope_key(db, question, payload)
        semantic_hit = None
        semantic_vector = None
        if cache_key:
            cached = answer_cache.get_answer(cache_key)
            if cached is not None:
                logger.info("答案缓存命中：{}", answer_cache.normalize_question(question))
                async for event in self._replay_cached(
                    db, user, session, user_msg, question, payload, cached, latency, t0,
                    cache_kind="hit",
                ):
                    yield event
                return
            if cache_scope and semantic_cache.enabled():
                t_cache = time.perf_counter()
                normalized = answer_cache.normalize_question(question)
                verify = bool(settings.answer_cache_semantic_verify)
                try:
                    if semantic_cache.has_entries(cache_scope):
                        # 编码结果会进 embedder 的 LRU，后面的预编码直接命中，不重复算
                        semantic_vector = encode_queries([normalized])[0]
                        # 第一档：相似度达到配置阈值（默认 0.80）→ 高置信，直接回放
                        semantic_hit = semantic_cache.lookup(
                            cache_scope, normalized, semantic_vector
                        )
                        # 第二档（verify 开启时）：阈值下探到 0.72 粗筛候选，再让 LLM
                        # 判定「是否同一件事」，通过才回放。兼顾召回与准确，代价是一次
                        # 约 0.3~0.8s 的轻量调用（GPTCache 两步法）。
                        if semantic_hit is None and verify:
                            candidate = semantic_cache.lookup(
                                cache_scope,
                                normalized,
                                semantic_vector,
                                threshold=float(settings.answer_cache_semantic_verify_threshold),
                            )
                            if candidate is not None:
                                t_verify = time.perf_counter()
                                if await self._semantic_equivalent(
                                    question, candidate.matched_question
                                ):
                                    semantic_hit = candidate
                                latency["cache_verify_ms"] = int(
                                    (time.perf_counter() - t_verify) * 1000
                                )
                except Exception as exc:  # pragma: no cover - 语义缓存是优化项
                    logger.debug("语义缓存查询异常，按未命中处理: {}", exc)
                latency["cache_lookup_ms"] = int((time.perf_counter() - t_cache) * 1000)
            if semantic_hit is not None:
                logger.info(
                    "语义缓存命中：{} ≈ {}（score={:.4f}, backend={}）",
                    question, semantic_hit.matched_question, semantic_hit.score, semantic_hit.backend,
                )
                async for event in self._replay_cached(
                    db, user, session, user_msg, question, payload, semantic_hit.payload,
                    latency, t0,
                    cache_kind="semantic",
                    score=semantic_hit.score,
                    matched_question=semantic_hit.matched_question,
                ):
                    yield event
                return
        mode = payload.get("mode") or "hybrid"
        # prepare = 会话准备 + 用户消息落库 + 查询理解 + 历史/缓存键查询；
        # 改写单独计时，避免把「改写慢」误判成「本地开销大」
        latency["prepare"] = int((time.perf_counter() - t0) * 1000)
        t_rewrite = time.perf_counter()
        if need_rewrite(question, bool(history)):
            llm = llm_factory.get_llm()
            rewritten = await rewrite(question, history, llm)
            query_info.rewritten = rewritten
        latency["rewrite"] = int((time.perf_counter() - t_rewrite) * 1000)
        # 首 token 优化 ④（预编码）：把「要检索的那条问题」的向量编码提前到扩展竞速之前，
        # 与竞速等待重叠。encode_queries 自带 LRU 缓存，检索阶段编码同一条问题直接命中，
        # 于是 bge 编码（实测 bge-large-zh CPU 单条约 700ms）不再串在竞速之后。
        # 必须放在多轮改写之后：改写会换掉 query_info.effective_query，提前编码会打不中。
        # keyword 模式不做向量检索，不预编码。
        encode_task: Optional[asyncio.Future] = None
        if mode in ("hybrid", "vector"):
            encode_task = asyncio.ensure_future(
                asyncio.to_thread(encode_queries, [query_info.effective_query])
            )
        # ②' 检索式扩展竞速（首 token 优化 ②）：竞速最多等 query_expansion_race_ms（默认
        # 200ms），超时就用原问题单路检索先把答案吐出来；扩展在后台继续跑并写进 L2 持久化
        # 缓存，下一次同问/相近问题即可命中。
        query_infos = [query_info]
        expansion_timeout = False
        if should_expand(question) and not query_info.has_structured_clue:
            t_race = time.perf_counter()
            variants = await self._race_expansions(question)
            latency["race_ms"] = int((time.perf_counter() - t_race) * 1000)
            if variants is None:
                expansion_timeout = True
            else:
                for variant in variants:
                    query_infos.append(analyze(variant))
        if encode_task is not None:
            t_encode = time.perf_counter()
            try:
                encoded = await encode_task
                # 复用这次编码给语义缓存写回用（省一次 300ms 的 bge 编码）
                if semantic_vector is None and encoded:
                    semantic_vector = encoded[0]
            except Exception as exc:  # pragma: no cover - 编码失败由检索阶段兜底
                logger.debug("预编码失败（检索阶段会重试）: {}", exc)
            latency["pre_encode_ms"] = int((time.perf_counter() - t_encode) * 1000)
        if expansion_timeout:
            latency["expansion"] = "timeout"

        # ③ 检索（向量 + 关键词 + RRF + 去重；扩展式走加权多路融合。
        # 单查询时两通道串行：bge 编码已吃满 CPU，并行反而抢核，见 hybrid_retriever.retrieve）
        t_retrieve = time.perf_counter()
        route = route_question(question, payload.get("kb_ids"))
        base_top_k = payload.get("top_k") or settings.final_top_n
        try:
            items = await hybrid_retriever.retrieve_multi(
                db,
                query_infos,
                mode=mode,
                kb_ids=route.kb_ids,
                categories=payload.get("categories"),
                timeliness=payload.get("timeliness"),
                top_k=base_top_k,
                subcategories=route.subcategories,
            )
            # 路由命中但证据不足（误路由/跨库问法）→ 回退全库重检一次
            if route.enabled and len(items) < min(settings.subcategory_min_results, base_top_k):
                logger.info("细分类路由证据不足，回退全库：{}", route.matched_terms)
                items = await hybrid_retriever.retrieve_multi(
                    db,
                    query_infos,
                    mode=mode,
                    kb_ids=payload.get("kb_ids"),
                    categories=payload.get("categories"),
                    timeliness=payload.get("timeliness"),
                    top_k=base_top_k,
                )
        except BizError as exc:
            yield ("error", {"code": exc.code, "message": exc.message})
            return
        latency["retrieve"] = int((time.perf_counter() - t_retrieve) * 1000)

        # ④ 重排（一期为按分截断）
        t_rerank = time.perf_counter()
        items = rerank(query_info.effective_query, items, payload.get("top_k") or settings.final_top_n)
        if comparison_terms(question):
            direct = [i for i in items if i.comparison_rank]
            if len({i.document_id for i in direct}) >= 2:
                items = direct
        # Explicit joint roles: avoid mixing unrelated products with a matching
        # statute. Only narrow when the statute title also names the subject.
        role = role_clue(question)
        if role:
            direct = [i for i in items if i.role_match and role[0] in (i.doc_title or "")]
            if len(direct) == 1:
                items = [i for i in items if i.document_id == direct[0].document_id]
        latency["rerank"] = int((time.perf_counter() - t_rerank) * 1000)

        # ⑤ 拒答判定（前置，docs/05 §5）
        citations = citation_mod.build_citations(items)
        t_pre_refuse = time.perf_counter()
        refused_reason = self._pre_refuse(items, question)
        latency["pre_refuse"] = int((time.perf_counter() - t_pre_refuse) * 1000)
        answer_text = ""
        answer_type = AnswerType.answered.value
        token_usage: dict = {}
        model_name = ""

        if refused_reason is not None:
            answer_type = AnswerType.refused.value
            answer_text = refused_reason
            citations_used: List[Citation] = []
        else:
            # ⑥ Prompt 组装 + ⑦ LLM 流式生成
            t_prompt = time.perf_counter()
            messages = build_messages(query_info.effective_query, items)
            llm = llm_factory.get_llm()
            model_name = getattr(llm, "model_name", settings.llm_model)
            assistant_msg_id = self._save_assistant_placeholder(db, session, user, user_msg, payload)
            latency["prompt"] = int((time.perf_counter() - t_prompt) * 1000)
            # 「模型首字」= 从 meta 发出到第一个 token，含 SSE 下发与 LLM 排队/TTFT
            t_meta = time.perf_counter()

            # meta 事件：检索完成立即下发引用列表（docs/05 §8.1）
            yield (
                "meta",
                {
                    "message_id": assistant_msg_id,
                    "session_no": session.session_no,
                    "citations": [c.to_dict() for c in citations],
                    "answer_type_pending": True,
                    # 扩展竞速超时：本问只做了原问题单路检索，证据可能不全（前端可提示）
                    "evidence_incomplete": expansion_timeout,
                },
            )

            chunks: List[str] = []
            t_llm_start = time.perf_counter()  # LLM 调用起点，llm_ttft 从此开始计
            try:
                async for delta in llm.astream(messages):
                    if not delta:
                        continue
                    if not chunks:
                        latency["llm_ttft"] = int((time.perf_counter() - t0) * 1000)
                        latency["llm_wait"] = int((time.perf_counter() - t_meta) * 1000)
                    chunks.append(delta)
                    yield ("token", {"delta": delta})
            except asyncio.CancelledError:
                # 客户端断开：取消 LLM 请求，但已生成内容仍落库（docs/06 §5.8 规则 4）
                self._finalize(
                    db, assistant_msg_id, "".join(chunks) or "（用户中断生成）",
                    AnswerType.error.value, payload, latency, [], None, {}, model_name, t0,
                )
                raise
            except BizError as exc:
                # 备用渠道也失败：返回 error + 检索证据列表（docs/05 §7）
                answer_text = "".join(chunks)
                yield ("error", {"code": exc.code, "message": exc.message})
                self._finalize(
                    db, assistant_msg_id, answer_text or "（生成失败）",
                    AnswerType.error.value, payload, latency, [], None, {}, model_name, t0,
                )
                return
            answer_text = "".join(chunks)
            # 流式真正产出的字符数（不含下面「部分命中」追加的证据原文），
            # 用于把总时长拆成「首字 + 生成」，见 settings.answer_metrics_enabled。
            streamed_text = answer_text
            token_usage = getattr(llm, "last_usage", {}) or {}

            # ⑧ 溯源解析 + 后置拒答判定（docs/05 §5 后置规则）
            citations_used = citation_mod.resolve(answer_text, citations)
            final_answer = answer_text
            no_coverage = False
            if not citations_used or self._is_refusal_text(answer_text):
                # 模型已经拒答：先分清「库里没有这个主题」还是「有相关条文但没答上」
                # （docs/05 §5.1）。判据是问题内容 4-gram 在证据里的命中率，
                # 与关键词分词无关，避免把「非银行支付机构」这类长实体判丢。
                coverage = (
                    coverage_mod.assess(question, items, query_info.keywords)
                    if items
                    else None
                )
                if coverage is not None and not coverage.covered:
                    logger.debug("无覆盖拒答: {}", coverage.as_dict())
                    no_coverage = True
                    answer_type = AnswerType.refused.value
                    note = build_no_coverage_note(
                        coverage.missing_terms, coverage.containment
                    )
                    prefix = answer_text.strip()
                    # 模型文本已流出无法撤回，只能在后面补一段说明并把「无关条文清单」去掉
                    final_answer = f"{prefix}{note}" if prefix else note.lstrip("\n")
                    yield ("token", {"delta": note if prefix else final_answer})
                    answer_text = final_answer
                    citations_used = []
                elif citations:
                    # 证据存在但模型没给出结论：降级为「部分命中」
                    # （docs/05 §5）——保留检索到的最相关条文与角标，而不是空拒答，
                    # 这样用户至少能看到库里有什么、并据此改写提问。
                    answer_type = AnswerType.partial.value
                    evidence = self._evidence_answer(items, citations)
                    prefix = answer_text.strip()
                    final_answer = f"{prefix}\n\n{evidence}" if prefix else evidence
                    citations_used = citations[:min(3, len(items))]
                    yield ("token", {"delta": ("\n\n" if prefix else "") + evidence})
                    answer_text = final_answer
                else:
                    answer_type = AnswerType.refused.value
                    # 丢弃 LLM 生成内容，改用标准拒答话术（若尚未流出文本则直接下发模板）
                    final_answer = build_refusal_answer(
                        question, query_info.cleaned, query_info.keywords
                    )
                    if not answer_text:
                        answer_text = final_answer
                        yield ("token", {"delta": answer_text})
                    citations_used = []
            # ⑨ 清理答案末尾孤立的角标行（LLM 有时把 [1][3] 集中放在最后一行而非内联正文）
            final_answer = self._strip_trailing_badges(final_answer)
            # 可信度用「按通道权重和归一化」的融合分（retrieve_multi 写入的 score_norm）：
            # 直接用 item.score 会让路数参与评分——检索式扩展命中（缓存热）后路数从 1 涨到
            # 4，同一批证据的 RRF 分被放大 ~3 倍，s1/s3 顶到 1.0，可信度从 52 漂到 80。
            # 无覆盖时证据本身与问题无关，分数没有解释力，直接给 0（前端显示「可信度低」）。
            confidence = 0.0 if no_coverage else scorer.score(
                answer_text,
                citations,
                # items 已按融合分降序，取 Top-5 与 docs/05 §9 的 s3 口径一致
                [i.score_norm or i.score for i in items[:5]],
                citations_used,
            )
            latency["total"] = int((time.perf_counter() - t0) * 1000)
            # 计时口径拆分：total 是端到端；llm_ttft 是首字累计值（兼容旧字段），
            # gen_ms 是首字之后的生成时长，pre_llm_ms 是进入 LLM 调用前的耗时（兼容字段）。
            # 分层明细由 latency_stages 按各阶段自身耗时计算。
            if settings.answer_metrics_enabled:
                pre_llm_ms = int((t_llm_start - t0) * 1000)
                latency["pre_llm_ms"] = pre_llm_ms
                llm_ttft = int(latency.get("llm_ttft") or 0)
                gen_ms = max(latency["total"] - llm_ttft, 0)
                latency["gen_ms"] = gen_ms
                latency["streamed_chars"] = len(streamed_text)
                latency["answer_chars"] = len(final_answer)
                completion_tokens = int((token_usage or {}).get("completion_tokens") or 0)
                if completion_tokens and gen_ms > 0:
                    latency["otps"] = round(completion_tokens * 1000 / gen_ms, 1)
            self._finalize(
                db, assistant_msg_id, final_answer, answer_type, payload,
                latency, citations_used, confidence, token_usage, model_name, t0,
            )
            suggestions = self._suggestions(db, items)
            # P0 一致性：写入答案缓存，供后续同键提问直接回放；
            # 同时写语义缓存（带问题向量），供「换个说法」的提问命中。
            cached_payload = {
                "answer": final_answer,
                "answer_type": answer_type,
                "confidence": confidence,
                "citations": [c.to_dict() for c in citations],
                "used_citations": [c.cite_index for c in citations_used],
                "suggestions": suggestions,
                "model_name": model_name,
                "token_usage": token_usage,
                "prompt_version": effective_prompt_version(),
            }
            if cache_key:
                answer_cache.put_answer(cache_key, question, cached_payload)
            # 语义缓存默认不收拒答：拒答是「库里没有」的结论，换一种说法问同一件事
            # 仍应重新检索一遍（也许新说法能召回），而不是把「答不了」扩散出去。
            if (
                semantic_vector is not None
                and cache_scope
                and (
                    answer_type != AnswerType.refused.value
                    or settings.answer_cache_semantic_cache_refusals
                )
            ):
                semantic_cache.put(
                    cache_scope,
                    answer_cache.normalize_question(question),
                    semantic_vector,
                    cached_payload,
                )
            yield (
                "done",
                {
                    "answer": final_answer,
                    "answer_type": answer_type,
                    "confidence": confidence,
                    "confidence_level": self._confidence_level(answer_type, confidence),
                    "latency_ms": latency["total"],
                    "latency_detail": dict(latency),
                    "token_usage": token_usage,
                    "used_citations": [c.cite_index for c in citations_used],
                    "suggestions": suggestions,
                    "model_name": model_name,
                },
            )
            return

        # 拒答路径：不调用 LLM，直接落库 + 返回
        assistant_msg_id = self._save_assistant_placeholder(db, session, user, user_msg, payload)
        yield (
            "meta",
            {
                "message_id": assistant_msg_id,
                "session_no": session.session_no,
                "citations": [c.to_dict() for c in citations],
                "answer_type_pending": True,
            },
        )
        yield ("token", {"delta": answer_text})
        confidence = 0.0
        latency["total"] = int((time.perf_counter() - t0) * 1000)
        self._finalize(
            db, assistant_msg_id, answer_text, answer_type, payload,
            latency, [], confidence, {}, "", t0,
        )
        # 拒答话术是确定性模板，同样写入精确缓存（回放时也会带「缓存命中」标记）；
        # 语义缓存默认不收拒答（answer_cache_semantic_cache_refusals=false），
        # 避免一条「答不了」被相似问题复用。
        if cache_key:
            refused_payload = {
                "answer": answer_text,
                "answer_type": answer_type,
                "confidence": confidence,
                "citations": [c.to_dict() for c in citations],
                "used_citations": [],
                "suggestions": [],
                "model_name": "",
                "token_usage": {},
                "prompt_version": effective_prompt_version(),
            }
            answer_cache.put_answer(cache_key, question, refused_payload)
            if (
                semantic_vector is not None
                and cache_scope
                and settings.answer_cache_semantic_cache_refusals
            ):
                semantic_cache.put(
                    cache_scope,
                    answer_cache.normalize_question(question),
                    semantic_vector,
                    refused_payload,
                )
        yield (
            "done",
            {
                "answer_type": answer_type,
                "confidence": confidence,
                "confidence_level": self._confidence_level(answer_type, confidence),
                "latency_ms": latency["total"],
                "latency_detail": dict(latency),
                "token_usage": {},
                "used_citations": [],
                "suggestions": [],
                "model_name": "",
            },
        )

    # ================================================================ 会话
    def list_sessions(
        self,
        db: Session,
        user: User,
        page: int,
        size: int,
        keyword: Optional[str] = None,
        date_str: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> dict:
        """分页查询历史会话。

        普通用户始终只能查自己的记录；管理员默认查看全体用户的记录，并可通过
        ``user_id`` 缩小到指定用户。``keyword`` 同时匹配会话标题和问答正文，
        ``date_str`` 按界面显示的“最后活跃时间”精确到自然日筛选。
        """
        from app.core.response import paged

        filters = []
        if user.role == Role.admin.value:
            # 管理员视图默认查看全部用户；输入用户编号后再缩小到指定用户。
            if user_id is not None:
                filters.append(QASession.user_id == user_id)
        else:
            if user_id is not None and user_id != user.id:
                raise BizError(ErrorCode.FORBIDDEN, "仅管理员可按用户编号筛选")
            filters.append(QASession.user_id == user.id)
        kw = (keyword or "").strip()
        if kw:
            # autoescape 避免用户输入的 % / _ 被当作 LIKE 通配符。
            filters.append(
                or_(
                    QASession.title.contains(kw, autoescape=True),
                    exists(
                        select(QAMessage.id).where(
                            QAMessage.session_id == QASession.id,
                            QAMessage.content.contains(kw, autoescape=True),
                        )
                    ),
                )
            )
        if date_str:
            try:
                day_start = datetime.strptime(date_str.strip(), "%Y-%m-%d")
            except ValueError:
                raise BizError(ErrorCode.PARAM_INVALID, "日期格式应为 YYYY-MM-DD")
            filters.append(QASession.last_active_at >= day_start)
            filters.append(QASession.last_active_at < day_start + timedelta(days=1))

        total = db.scalar(select(func.count()).select_from(QASession).where(*filters)) or 0
        rows = db.scalars(
            select(QASession)
            .where(*filters)
            .order_by(QASession.last_active_at.desc(), QASession.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        ).all()
        names: Dict[int, str] = {}
        owner_ids = {s.user_id for s in rows}
        if owner_ids:
            names = dict(
                db.execute(select(User.id, User.username).where(User.id.in_(owner_ids))).all()
            )
        items = [
            {
                "session_no": s.session_no,
                "title": s.title,
                "kb_id": s.kb_id,
                "user_id": s.user_id,
                "username": names.get(s.user_id),
                "message_count": s.message_count,
                "last_active_at": s.last_active_at.strftime("%Y-%m-%d %H:%M:%S")
                if s.last_active_at
                else None,
            }
            for s in rows
        ]
        return paged(total, page, size, items)

    def session_detail(self, db: Session, user: User, session_no: str) -> dict:
        session = self._get_session(db, user, session_no, allow_admin=True)
        # 管理员查看他人会话时，收藏/反馈状态应以会话所有者为口径，
        # 不能误用管理员自己的点赞收藏记录。
        owner_id = session.user_id
        messages = db.scalars(
            select(QAMessage)
            .where(QAMessage.session_id == session.id)
            .order_by(QAMessage.id)
        ).all()
        out_messages = []
        for m in messages:
            item = {
                "message_id": m.id,
                "role": m.role,
                "content": m.content,
                "answer_type": m.answer_type,
                "confidence": float(m.confidence) if m.confidence is not None else None,
                "latency_ms": m.latency_ms,
                "created_at": m.created_at.strftime("%Y-%m-%d %H:%M:%S") if m.created_at else None,
            }
            if m.role == "assistant":
                # 历史消息也带上计时明细，前端重新打开会话时同样能展示三段式耗时
                item["latency_detail"] = m.latency_detail
                cites = self._citations_of(db, m.id)
                item["citations"] = cites
                # 从已落库的引用反推 used_citations（落库的 QACitation 本身就是被采用的）
                item["used_citations"] = [c["cite_index"] for c in cites]
                item["suggestions"] = (m.latency_detail or {}).get("suggestions", []) if isinstance(m.latency_detail, dict) else []
                item["favorited"] = (
                    db.scalar(
                        select(func.count())
                        .select_from(Favorite)
                        .where(Favorite.user_id == owner_id, Favorite.message_id == m.id)
                    )
                    or 0
                ) > 0
                fb = db.scalar(
                    select(QAFeedback).where(
                        QAFeedback.user_id == owner_id, QAFeedback.message_id == m.id
                    )
                )
                item["feedback"] = (
                    {"rating": fb.rating, "reason": fb.reason, "comment": fb.comment}
                    if fb
                    else None
                )
            out_messages.append(item)
        return {
            "session_no": session.session_no,
            "title": session.title,
            "kb_id": session.kb_id,
            "user_id": session.user_id,
            "username": db.scalar(select(User.username).where(User.id == session.user_id)),
            "created_at": session.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if session.created_at
            else None,
            "messages": out_messages,
        }

    def delete_session(self, db: Session, user: User, session_no: str) -> dict:
        session = self._get_session(db, user, session_no, allow_admin=True)
        db.query(QAMessage).filter(QAMessage.session_id == session.id).delete()
        db.delete(session)
        db.commit()
        return {"session_no": session_no, "deleted": True}

    def message_detail(self, db: Session, user: User, message_id: int) -> dict:
        message = db.get(QAMessage, message_id)
        if message is None or message.user_id != user.id:
            raise BizError(ErrorCode.NOT_FOUND, "消息不存在")
        cites = self._citations_of(db, message.id)
        return {
            "message_id": message.id,
            "session_id": message.session_id,
            "role": message.role,
            "content": message.content,
            "answer_type": message.answer_type,
            "retrieval_mode": message.retrieval_mode,
            "confidence": float(message.confidence) if message.confidence is not None else None,
            "latency_ms": message.latency_ms,
            "latency_detail": message.latency_detail,
            "prompt_version": message.prompt_version,
            "model_name": message.model_name,
            "token_usage": message.token_usage,
            "citations": cites,
            "used_citations": [c["cite_index"] for c in cites],
            "created_at": message.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if message.created_at
            else None,
        }

    # ================================================================ 内部
    def _get_or_create_session(self, db: Session, user: User, payload: dict) -> QASession:
        session_no = payload.get("session_no")
        if session_no:
            session = db.scalar(select(QASession).where(QASession.session_no == session_no))
            if session is None:
                raise BizError(ErrorCode.SESSION_NOT_FOUND, "会话不存在")
            if session.user_id != user.id:
                raise BizError(ErrorCode.FORBIDDEN, "无操作权限")
            return session
        kb_ids = payload.get("kb_ids")
        session = QASession(
            session_no=gen_no("s"),
            user_id=user.id,
            title=payload["question"][:50],
            kb_id=kb_ids[0] if kb_ids else None,
            message_count=0,
            last_active_at=now(),
            created_at=now(),
            updated_at=now(),
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        return session

    def _get_session(
        self, db: Session, user: User, session_no: str, *, allow_admin: bool = False
    ) -> QASession:
        session = db.scalar(select(QASession).where(QASession.session_no == session_no))
        if session is None:
            raise BizError(ErrorCode.SESSION_NOT_FOUND, "会话不存在")
        if session.user_id != user.id and not (allow_admin and user.role == Role.admin.value):
            raise BizError(ErrorCode.FORBIDDEN, "无操作权限")
        return session

    @staticmethod
    def _history(
        db: Session, session_id: int, user_id: int, use_history: bool
    ) -> List[Tuple[str, str]]:
        """最近 N 轮（question, answer 摘要），供多轮改写（docs/05 §2.3）。"""
        if not use_history or not settings.multi_turn_enabled:
            return []
        rows = db.scalars(
            select(QAMessage)
            .where(QAMessage.session_id == session_id)
            .order_by(QAMessage.id.desc())
            .limit(settings.multi_turn_history_size * 2)
        ).all()
        rows = list(reversed(rows))
        history: List[Tuple[str, str]] = []
        i = 0
        while i < len(rows) - 1:
            if rows[i].role == "user" and rows[i + 1].role == "assistant":
                history.append((rows[i].content, rows[i + 1].content[:120]))
                i += 2
            else:
                i += 1
        return history[-settings.multi_turn_history_size :]

    @staticmethod
    def _pre_refuse(items: Sequence[RetrievedItem], question: str) -> Optional[str]:
        """前置拒答（docs/05 §5）：无结果或 Top-1 融合分低于阈值。

        注（ADR-10）：RRF 融合分为 1/(K+rank) 量纲（经验值约 0.01~0.05，
        故 docs/05 §9 以 RRF_REF=0.03 作归一化基准）；RETRIEVAL_MIN_SCORE=0.30
        因此按 `top1 / RRF_REF` 归一化后与阈值比较，而非与原始 RRF 分直接比较。
        """
        if not items:
            return build_refusal_answer(question)
        # Optional calibrated gate for vector-only evidence. Keyword/structured
        # evidence keeps its separate contract; no uncalibrated default cutoff.
        threshold = settings.qa_min_vector_similarity
        if threshold > 0 and not any(item.keyword_rank is not None for item in items):
            similarities = [item.vector_similarity for item in items if item.vector_similarity is not None]
            if not similarities or max(similarities) < threshold:
                return build_refusal_answer(question)
        # 用归一化分（score_norm）比较：原始 score 随检索路数（检索式扩展缓存冷热）线性
        # 放大，热问时会凭空越过拒答门槛（同 docs/05 §9 的漂移问题）。
        normalized_top1 = (items[0].score_norm or items[0].score) / (
            settings.rrf_ref or 0.03
        )
        if normalized_top1 < settings.retrieval_min_score:
            return build_refusal_answer(question)
        return None

    @staticmethod
    def _confidence_level(answer_type: str, confidence: Optional[float]) -> Optional[str]:
        """可信度档位（docs/06 §5.8）：拒答/寒暄没有可评分的答案，返回 None。

        拒答（含无覆盖）时的 0 分不是「几乎可信」，而是「没有依据可言」；若照常下发
        `low`，前端会渲染成「可信度低 0分」，看起来像算错了。返回 None 让前端不渲染
        这个标签（前端另有兜底，历史数据里的 refused 消息同样不显示）。
        """
        if answer_type in (AnswerType.refused.value, AnswerType.smalltalk.value):
            return None
        if confidence is None:
            return None
        return scorer.level(confidence)

    @staticmethod
    def _is_refusal_text(text: str) -> bool:
        markers = ("暂未检索到", "未检索到相关规定", "无法回答", "根据现有知识库，暂未检索到")
        return any(m in (text or "") for m in markers)

    @staticmethod
    def _strip_trailing_badges(text: str) -> str:
        """把 LLM 输出末尾的"角标汇总行"清掉。

        qwen2.5 有时不把角标内联正文，而是集中放在答案末尾单独一行，
        格式五花八门：``[1][3]``、``依据：[1][2][3][4][5]``、
        ``参考[2][5]``、``依据与适用条件：[1]``…… 前端把这些渲染成
        「脱离正文的蓝色圆标」，观感很差。证据面板的"已采用"标签
        已经足够表达引用关系，这里统一删掉。

        判定规则（从末尾往前逐行删，直到碰到非汇总行）：
        - 一行有角标 ``[n]``，且角标数量 ≥ 1，且角标字符占比 ≥ 30%
          （"角标汇总"的特征：角标密集、有效文字少；证据清单里的
          ``[n]《条文》：正文`` 中文字远多于角标，不会误删）
        """
        if not text:
            return text
        # 单行内容（无 \n）不处理，避免把整段正文当"角标汇总"删掉
        if "\n" not in text:
            return text
        badge_pat = re.compile(r"\[\d{1,2}\]")
        lines = text.split("\n")
        while len(lines) >= 2:  # 至少留一行正文，不能全删空
            line = lines[-1].strip()
            if not line:
                lines.pop()
                continue
            badges = badge_pat.findall(line)
            if not badges:
                break
            badge_chars = sum(len(b) for b in badges)
            density = badge_chars / max(len(line), 1)
            if density >= 0.25:
                lines.pop()
            else:
                break
        return "\n".join(lines).rstrip()

    @staticmethod
    def _evidence_answer(
        items: Sequence[RetrievedItem], citations: Sequence[Citation], limit: int = 3
    ) -> str:
        """部分命中时的证据清单（docs/05 §5）：只给条文，不给结论。"""
        lines = ["【未检索到可直接回答该问题的条文，以下为检索到的最相关依据，供参考】"]
        for cite in list(citations)[:limit]:
            head = f"[{cite.cite_index}]《{cite.doc_title or '未知文档'}》"
            if cite.article_no:
                head += cite.article_no
            if cite.page_no:
                head += f"（第 {cite.page_no} 页）"
            snippet = (cite.snippet or "").strip().replace("\n", " ")
            if len(snippet) > 120:
                snippet = snippet[:120] + "……"
            lines.append(f"{head}：{snippet}")
        lines.append("如需直接结论，建议补充主体、业务环节或指标名称后再提问。")
        return "\n".join(lines)

    @staticmethod
    def _answer_cache_scope_key(
        db: Session, question: str, payload: dict
    ) -> Tuple[Optional[str], Optional[str]]:
        """返回 (语义 scope, 精确键)；指纹计算失败时返回 (None, None)，不影响问答。"""
        try:
            fingerprint = answer_cache.index_fingerprint(db)
        except Exception as exc:  # pragma: no cover - 指纹是优化项，失败不应阻断问答
            logger.debug("索引指纹计算失败，本次跳过答案缓存: {}", exc)
            return None, None
        if comparison_terms(question):
            fingerprint = f"{fingerprint}:comparison-v1"
        if role_clue(question):
            fingerprint = f"{fingerprint}:joint-roles-v3"
        scope = answer_cache.make_scope(
            kb_ids=payload.get("kb_ids"),
            mode=payload.get("mode"),
            categories=payload.get("categories"),
            timeliness=payload.get("timeliness"),
            top_k=payload.get("top_k") or settings.final_top_n,
            fingerprint=fingerprint,
            prompt_version=effective_prompt_version(),
            model=settings.llm_model,
        )
        key = answer_cache.make_key(
            question=question,
            kb_ids=payload.get("kb_ids"),
            mode=payload.get("mode"),
            categories=payload.get("categories"),
            timeliness=payload.get("timeliness"),
            top_k=payload.get("top_k") or settings.final_top_n,
            fingerprint=fingerprint,
            prompt_version=effective_prompt_version(),
            model=settings.llm_model,
        )
        return scope, key

    async def _semantic_equivalent(self, asked: str, cached: str) -> bool:
        """LLM 复核：两个问题是否在问同一件事（GPTCache 两步法的第二步）。

        只在 ``answer_cache_semantic_verify=true`` 时调用：先用较低的
        ``verify_threshold`` 粗筛出候选，再让它挡掉「数字相同但问的不是一回事」
        这类高相似度误命中。失败/超时一律按未命中处理 —— 宁可多检索一次，
        也不回放错答案。
        """
        prompt = (
            "判断下面两个用户问题是否在问同一件事，即能否用同一个答案回答。\n"
            "只要问的对象、指标或结论不同，就判为“否”。\n"
            f"问题A：{asked}\n"
            f"问题B：{cached}\n"
            "只输出一个字：是 或 否。"
        )
        try:
            llm = llm_factory.get_llm()
            reply = await asyncio.wait_for(llm.ainvoke(prompt), timeout=3.0)
            text = str(getattr(reply, "content", reply)).strip()
            return text.startswith("是") or text.lower().startswith("yes")
        except Exception as exc:  # pragma: no cover - 复核失败不影响主流程
            logger.debug("语义复核调用失败，按未命中处理: {}", exc)
            return False

    async def _replay_cached(
        self,
        db: Session,
        user: User,
        session: QASession,
        user_msg: QAMessage,
        question: str,
        payload: dict,
        cached: dict,
        latency: dict,
        t0: float,
        cache_kind: str = "hit",
        score: Optional[float] = None,
        matched_question: str = "",
    ) -> AsyncIterator[Tuple[str, dict]]:
        """回放答案缓存：事件序列与正常回答一致，但不再调 LLM/检索。

        meta 阶段就把引用下发，token 按 120 字分块立即推送，前端体验与流式一致；
        latency_detail 带 ``cache="hit"|"semantic"``，语义命中再带 ``cache_score`` 与
        ``cache_matched``，便于报告区分「精确回放 / 语义回放 / 真实生成」。
        """
        assistant_msg_id = self._save_assistant_placeholder(db, session, user, user_msg, payload)
        citations = [
            Citation(**{k: d.get(k) for k in _CITATION_KEYS})
            for d in (cached.get("citations") or [])
            if isinstance(d, dict)
        ]
        latency["prepare"] = int((time.perf_counter() - t0) * 1000)
        latency["llm_ttft"] = latency["prepare"]
        latency["cache"] = cache_kind
        if score is not None:
            latency["cache_score"] = round(float(score), 4)
        if matched_question:
            latency["cache_matched"] = matched_question
        yield (
            "meta",
            {
                "message_id": assistant_msg_id,
                "session_no": session.session_no,
                "citations": [c.to_dict() for c in citations],
                "answer_type_pending": True,
            },
        )
        answer = self._strip_trailing_badges(str(cached.get("answer") or ""))
        for i in range(0, len(answer), 120):
            yield ("token", {"delta": answer[i : i + 120]})
        latency["total"] = int((time.perf_counter() - t0) * 1000)
        if settings.answer_metrics_enabled:
            latency["gen_ms"] = max(latency["total"] - int(latency.get("llm_ttft") or 0), 0)
            latency["streamed_chars"] = len(answer)
            latency["answer_chars"] = len(answer)
        used_indexes = set(cached.get("used_citations") or [])
        used_citations = [c for c in citations if c.cite_index in used_indexes]
        self._finalize(
            db,
            assistant_msg_id,
            answer,
            str(cached.get("answer_type") or AnswerType.answered.value),
            payload,
            latency,
            used_citations,
            cached.get("confidence"),
            cached.get("token_usage") or {},
            str(cached.get("model_name") or ""),
            t0,
        )
        yield (
            "done",
            {
                "answer_type": str(cached.get("answer_type") or AnswerType.answered.value),
                "confidence": cached.get("confidence"),
                "confidence_level": self._confidence_level(str(cached.get("answer_type") or AnswerType.answered.value), cached.get("confidence")),
                "latency_ms": latency["total"],
                "latency_detail": dict(latency),
                "token_usage": cached.get("token_usage") or {},
                "used_citations": sorted(used_indexes),
                "suggestions": cached.get("suggestions") or [],
                "model_name": str(cached.get("model_name") or ""),
                "cached": True,
            },
        )

    async def _replay_smalltalk(
        self,
        db: Session,
        user: User,
        session: QASession,
        user_msg: QAMessage,
        question: str,
        payload: dict,
        reply: str,
        latency: dict,
        t0: float,
    ) -> AsyncIterator[Tuple[str, dict]]:
        """寒暄/能力咨询的固定话术回放（docs/05 §2 快速通道）。

        事件序列与正常回答一致（meta → token* → done），但 citations 为空、
        不写入答案缓存（话术是确定性的，缓存没有意义）。
        """
        assistant_msg_id = self._save_assistant_placeholder(db, session, user, user_msg, payload)
        latency["prepare"] = int((time.perf_counter() - t0) * 1000)
        latency["llm_ttft"] = latency["prepare"]
        latency["smalltalk"] = 1
        yield (
            "meta",
            {
                "message_id": assistant_msg_id,
                "session_no": session.session_no,
                "citations": [],
                "answer_type_pending": True,
                "smalltalk": True,
            },
        )
        for i in range(0, len(reply), 40):
            yield ("token", {"delta": reply[i : i + 40]})
        latency["total"] = int((time.perf_counter() - t0) * 1000)
        if settings.answer_metrics_enabled:
            latency["gen_ms"] = max(latency["total"] - int(latency.get("llm_ttft") or 0), 0)
            latency["streamed_chars"] = len(reply)
            latency["answer_chars"] = len(reply)
        self._finalize(
            db, assistant_msg_id, reply, AnswerType.smalltalk.value, payload,
            latency, [], 0.0, {}, "", t0,
        )
        yield (
            "done",
            {
                "answer_type": AnswerType.smalltalk.value,
                "confidence": 0.0,
                # 寒暄不基于条文，不展示「可信度」标签
                "confidence_level": None,
                "latency_ms": latency["total"],
                "latency_detail": dict(latency),
                "token_usage": {},
                "used_citations": [],
                "suggestions": [],
                "model_name": "",
                "smalltalk": True,
            },
        )

    def _save_assistant_placeholder(
        self, db: Session, session: QASession, user: User, user_msg: QAMessage, payload: dict
    ) -> int:
        """检索完成后立即占位落库（meta 事件需要 message_id）。"""
        answered_at = now()
        message = QAMessage(
            session_id=session.id,
            user_id=user.id,
            parent_id=user_msg.id,
            role="assistant",
            content="",
            answer_type=None,
            retrieval_mode=payload.get("mode") or "hybrid",
            prompt_version=effective_prompt_version(),
            kb_id=session.kb_id,
            created_at=answered_at,
        )
        db.add(message)
        session.message_count += 1
        # 全站趋势按 assistant 消息计数，与原来的“问答总数”口径一致。
        stats_service.record_assistant_answer(db, at=answered_at)
        db.commit()
        db.refresh(message)
        return int(message.id)

    def _finalize(
        self,
        db: Session,
        message_id: int,
        answer_text: str,
        answer_type: str,
        payload: dict,
        latency: dict,
        used_citations: Sequence[Citation],
        confidence: Optional[float],
        token_usage: dict,
        model_name: str,
        t0: float,
    ) -> None:
        """落库 assistant 消息 + 引用（含客户端断开场景）。"""
        message = db.get(QAMessage, message_id)
        if message is None:
            return
        message.content = answer_text or ""
        message.answer_type = answer_type
        message.confidence = confidence
        message.latency_ms = int((time.perf_counter() - t0) * 1000)
        # 首字分层拆解写进落库与 done 事件，前端「耗时明细」直接渲染，无需自己拼口径
        latency["stages"] = latency_stages(latency)
        message.latency_detail = dict(latency)
        message.model_name = model_name or None
        message.token_usage = dict(token_usage) if token_usage else None
        for c in used_citations:
            db.add(
                QACitation(
                    message_id=message_id,
                    cite_index=c.cite_index,
                    chunk_id=c.chunk_id,
                    knowledge_point_id=c.knowledge_point_id,
                    document_id=c.document_id,
                    doc_title=(c.doc_title or "")[:300] or None,
                    doc_no=(c.doc_no or "")[:100] or None,
                    issuing_authority=(c.issuing_authority or "")[:100] or None,
                    article_no=(c.article_no or "")[:50] or None,
                    page_no=c.page_no,
                    timeliness=c.timeliness,
                    snippet=(c.snippet or "") or None,
                    score=c.score,
                    created_at=now(),
                )
            )
        session = db.get(QASession, message.session_id)
        if session is not None:
            session.last_active_at = now()
        db.commit()

    @staticmethod
    def _citations_of(db: Session, message_id: int) -> List[dict]:
        rows = db.scalars(
            select(QACitation)
            .where(QACitation.message_id == message_id)
            .order_by(QACitation.cite_index)
        ).all()
        return [
            {
                "cite_index": c.cite_index,
                "chunk_id": c.chunk_id,
                "knowledge_point_id": c.knowledge_point_id,
                "document_id": c.document_id,
                "doc_title": c.doc_title,
                "doc_no": c.doc_no,
                "issuing_authority": c.issuing_authority,
                "article_no": c.article_no,
                "page_no": c.page_no,
                "timeliness": c.timeliness,
                "snippet": c.snippet,
                "score": float(c.score) if c.score is not None else None,
                "source_url": f"/api/v1/documents/{c.document_id}/download#page={c.page_no}"
                if c.document_id
                else None,
            }
            for c in rows
        ]

    @staticmethod
    def _suggestions(db: Session, items: Sequence[RetrievedItem]) -> List[str]:
        """推荐追问：取同主题知识点标题，最多 3 条（docs/06 §5.8）。"""
        categories = list({i.category for i in items if i.category})
        if not categories:
            return []
        rows = db.scalars(
            select(KnowledgePoint.title)
            .where(
                KnowledgePoint.category.in_(categories),
                KnowledgePoint.status == "published",
            )
            .order_by(KnowledgePoint.id)
            .limit(8)
        ).all()
        used_titles = {i.title for i in items if i.title}
        suggestions = [t for t in rows if t not in used_titles][:3]
        return suggestions


qa_service = QaService()
