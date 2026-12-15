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
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import AnswerType, ErrorCode
from app.core.exceptions import BizError
from app.models.favorite import Favorite
from app.models.feedback import QAFeedback
from app.models.knowledge_point import KnowledgePoint
from app.models.qa import QACitation, QAMessage, QASession
from app.models.user import User
from app.rag import cache as answer_cache
from app.rag import citation as citation_mod
from app.rag import llm as llm_factory  # 运行期解析 get_llm，便于测试注入 FakeLLM
from app.rag import scorer
from app.rag.prompt import (
    build_messages,
    build_refusal_answer,
    effective_prompt_version,
)
from app.rag.query_expansion import expand_queries, should_expand
from app.rag.query_rewriter import analyze, need_rewrite, rewrite
from app.rag.smalltalk import detect_smalltalk
from app.rag.retriever.hybrid_retriever import hybrid_retriever
from app.rag.retriever.reranker import rerank
from app.rag.subcategories import route_question
from app.rag.types import Citation, RetrievedItem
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
        latency = {"rewrite": 0, "retrieve": 0, "rerank": 0, "llm_ttft": 0, "total": 0}

        session = self._get_or_create_session(db, user, payload)
        question = payload["question"].strip()

        # 落库 user 消息
        user_msg = QAMessage(
            session_id=session.id,
            user_id=user.id,
            role="user",
            content=question,
            kb_id=session.kb_id,
            created_at=now(),
        )
        db.add(user_msg)
        session.message_count += 1
        session.last_active_at = now()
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
        t_rewrite = time.perf_counter()
        query_info = analyze(question)
        history = self._history(db, session.id, user.id, payload.get("use_history", True))
        # P0 一致性：自包含问题先查答案缓存（同键直接回放，不再调 LLM/检索）。
        # 只对 need_rewrite 为 False 的问题生效：带指代/省略的多轮问题答案依赖上文，
        # 不能脱离上下文复用。
        cache_key = (
            self._answer_cache_key(db, question, payload)
            if settings.answer_cache_enabled and not need_rewrite(question, bool(history))
            else None
        )
        if cache_key:
            cached = answer_cache.get_answer(cache_key)
            if cached is not None:
                logger.info("答案缓存命中：{}", answer_cache.normalize_question(question))
                async for event in self._replay_cached(
                    db, user, session, user_msg, question, payload, cached, latency, t0
                ):
                    yield event
                return
        if need_rewrite(question, bool(history)):
            llm = llm_factory.get_llm()
            rewritten = await rewrite(question, history, llm)
            query_info.rewritten = rewritten
        # ②' 检索式扩展竞速（首 token 优化 ②）：默认只等 query_expansion_race_ms，
        # 超时就用原问题单路检索先把答案吐出来；扩展在后台继续跑并写进 L2 持久化缓存，
        # 下一次同问/相近问题即可命中。代价是首答证据可能少 1~3 条（evidence_incomplete）。
        query_infos = [query_info]
        expansion_timeout = False
        if should_expand(question) and not query_info.has_structured_clue:
            variants = await self._race_expansions(question)
            if variants is None:
                expansion_timeout = True
            else:
                for variant in variants:
                    query_infos.append(analyze(variant))
        latency["rewrite"] = int((time.perf_counter() - t_rewrite) * 1000)
        if expansion_timeout:
            latency["expansion"] = "timeout"

        # ③ 检索（向量 + 关键词并行 + RRF + 去重；扩展式走加权多路融合）
        t_retrieve = time.perf_counter()
        route = route_question(question, payload.get("kb_ids"))
        base_top_k = payload.get("top_k") or settings.final_top_n
        try:
            items = await hybrid_retriever.retrieve_multi(
                db,
                query_infos,
                mode=payload.get("mode") or "hybrid",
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
                    mode=payload.get("mode") or "hybrid",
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
        latency["rerank"] = int((time.perf_counter() - t_rerank) * 1000)

        # ⑤ 拒答判定（前置，docs/05 §5）
        citations = citation_mod.build_citations(items)
        refused_reason = self._pre_refuse(items, question)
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
            messages = build_messages(query_info.effective_query, items)
            llm = llm_factory.get_llm()
            model_name = getattr(llm, "model_name", settings.llm_model)
            assistant_msg_id = self._save_assistant_placeholder(db, session, user, user_msg, payload)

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
                        latency["llm_ttft"] = int((time.perf_counter() - t_llm_start) * 1000)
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
            if not citations_used or self._is_refusal_text(answer_text):
                if citations:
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
            confidence = scorer.score(
                answer_text, citations, [c.score for c in citations], citations_used
            )
            latency["total"] = int((time.perf_counter() - t0) * 1000)
            # 计时口径拆分：total 是端到端，拆成前置开销 + LLM 首字 + LLM 生成
            if settings.answer_metrics_enabled:
                pre_llm_ms = int((t_llm_start - t0) * 1000)
                latency["pre_llm_ms"] = pre_llm_ms  # 前置：改写+检索+重排+Prompt组装
                llm_ttft = int(latency.get("llm_ttft") or 0)
                gen_ms = max(latency["total"] - pre_llm_ms - llm_ttft, 0)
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
            # P0 一致性：写入答案缓存，供后续同键提问直接回放
            if cache_key:
                answer_cache.put_answer(
                    cache_key,
                    question,
                    {
                        "answer": final_answer,
                        "answer_type": answer_type,
                        "confidence": confidence,
                        "citations": [c.to_dict() for c in citations],
                        "used_citations": [c.cite_index for c in citations_used],
                        "suggestions": suggestions,
                        "model_name": model_name,
                        "token_usage": token_usage,
                        "prompt_version": effective_prompt_version(),
                    },
                )
            yield (
                "done",
                {
                    "answer": final_answer,
                    "answer_type": answer_type,
                    "confidence": confidence,
                    "confidence_level": scorer.level(confidence),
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
        # 拒答话术是确定性模板，同样写入缓存（回放时也会带「缓存命中」标记）
        if cache_key:
            answer_cache.put_answer(
                cache_key,
                question,
                {
                    "answer": answer_text,
                    "answer_type": answer_type,
                    "confidence": confidence,
                    "citations": [c.to_dict() for c in citations],
                    "used_citations": [],
                    "suggestions": [],
                    "model_name": "",
                    "token_usage": {},
                    "prompt_version": effective_prompt_version(),
                },
            )
        yield (
            "done",
            {
                "answer_type": answer_type,
                "confidence": confidence,
                "confidence_level": scorer.level(confidence),
                "latency_ms": latency["total"],
                "latency_detail": dict(latency),
                "token_usage": {},
                "used_citations": [],
                "suggestions": [],
                "model_name": "",
            },
        )

    # ================================================================ 会话
    def list_sessions(self, db: Session, user: User, page: int, size: int) -> dict:
        from app.core.response import paged

        total = db.scalar(
            select(func.count()).select_from(QASession).where(QASession.user_id == user.id)
        ) or 0
        rows = db.scalars(
            select(QASession)
            .where(QASession.user_id == user.id)
            .order_by(QASession.last_active_at.desc())
            .offset((page - 1) * size)
            .limit(size)
        ).all()
        items = [
            {
                "session_no": s.session_no,
                "title": s.title,
                "kb_id": s.kb_id,
                "message_count": s.message_count,
                "last_active_at": s.last_active_at.strftime("%Y-%m-%d %H:%M:%S")
                if s.last_active_at
                else None,
            }
            for s in rows
        ]
        return paged(total, page, size, items)

    def session_detail(self, db: Session, user: User, session_no: str) -> dict:
        session = self._get_session(db, user, session_no)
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
                        .where(Favorite.user_id == user.id, Favorite.message_id == m.id)
                    )
                    or 0
                ) > 0
                fb = db.scalar(
                    select(QAFeedback).where(
                        QAFeedback.user_id == user.id, QAFeedback.message_id == m.id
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
            "created_at": session.created_at.strftime("%Y-%m-%d %H:%M:%S")
            if session.created_at
            else None,
            "messages": out_messages,
        }

    def delete_session(self, db: Session, user: User, session_no: str) -> dict:
        session = self._get_session(db, user, session_no)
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

    def _get_session(self, db: Session, user: User, session_no: str) -> QASession:
        session = db.scalar(select(QASession).where(QASession.session_no == session_no))
        if session is None:
            raise BizError(ErrorCode.SESSION_NOT_FOUND, "会话不存在")
        if session.user_id != user.id:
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
        normalized_top1 = items[0].score / (settings.rrf_ref or 0.03)
        if normalized_top1 < settings.retrieval_min_score:
            return build_refusal_answer(question)
        return None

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
    def _answer_cache_key(db: Session, question: str, payload: dict) -> Optional[str]:
        """答案缓存的键（P0 一致性）；指纹计算失败时返回 None（跳过缓存，不影响问答）。"""
        try:
            fingerprint = answer_cache.index_fingerprint(db)
        except Exception as exc:  # pragma: no cover - 指纹是优化项，失败不应阻断问答
            logger.debug("索引指纹计算失败，本次跳过答案缓存: {}", exc)
            return None
        return answer_cache.make_key(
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
    ) -> AsyncIterator[Tuple[str, dict]]:
        """回放答案缓存（P0 一致性）：事件序列与正常回答一致，但不再调 LLM/检索。

        meta 阶段就把引用下发，token 按 120 字分块立即推送，前端体验与流式一致；
        latency_detail 带 ``cache="hit"``，便于报告区分「缓存回放」与「真实生成」。
        """
        assistant_msg_id = self._save_assistant_placeholder(db, session, user, user_msg, payload)
        citations = [
            Citation(**{k: d.get(k) for k in _CITATION_KEYS})
            for d in (cached.get("citations") or [])
            if isinstance(d, dict)
        ]
        latency["llm_ttft"] = int((time.perf_counter() - t0) * 1000)
        latency["cache"] = "hit"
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
                "confidence_level": scorer.level(cached.get("confidence")),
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
        latency["llm_ttft"] = int((time.perf_counter() - t0) * 1000)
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
            created_at=now(),
        )
        db.add(message)
        session.message_count += 1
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
