"""问答服务（QaService）：docs/05 §1 在线问答链的业务编排。

链路：查询理解 →（多轮改写）→ 混合检索 → 拒答判定 → Prompt 组装 →
LLM 流式生成（SSE）→ 溯源解析 + 可信度评分 → 落库。
SSE 事件序列见 docs/06 §5.8：meta（检索完成立即下发）→ token* → done。
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import time
import unicodedata
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Set, Tuple

from loguru import logger
from sqlalchemy import case, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import AnswerType, ErrorCode, Role
from app.core.exceptions import BizError
from app.models.favorite import Favorite
from app.models.feedback import QAFeedback
from app.models.knowledge_base import KnowledgeBase
from app.models.knowledge_point import KnowledgePoint, KnowledgePointRelation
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
from app.rag.query_expansion import expand_queries, get_cached_expansions, should_expand
from app.rag.query_rewriter import (
    PRONOUNS,
    analyze,
    comparison_terms,
    need_rewrite,
    rewrite,
    role_clue,
)
from app.rag.smalltalk import detect_smalltalk
from app.rag.retriever.hybrid_retriever import hybrid_retriever
from app.rag.retriever.reranker import arerank, rerank
from app.rag.subcategories import RouteDecision, route_question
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

#: 欢迎页初始随机示例的内置兜底题库（覆盖银行/证券/保险三大条线）
DEFAULT_EXAMPLE_POOL: Dict[str, List[str]] = {
    "banking": [
        "商业银行资本管理办法中核心一级资本充足率的最低要求是多少？",
        "商业银行流动性覆盖率（LCR）的最低监管标准是什么？",
        "商业银行理财产品销售有哪些禁止性规定？",
        "银行开展互联网贷款业务对合作机构管理有哪些核心要求？",
        "商业银行大额风险暴露管理办法对单一非同业客户集中度有何限制？",
        "商业银行关联交易管理办法中重大关联交易的认定标准是什么？",
        "金融机构反洗钱客户尽职调查在什么情形下需要重新识别？",
        "商业银行金融资产风险分类为不良资产的判定标准是什么？",
    ],
    "securities": [
        "证券公司投资者适当性管理中普通投资者享有哪些特别保护？",
        "证券法对内幕信息知情人和内幕交易行为如何认定？",
        "上市公司重大事件临时信息披露的时间和内容要求是什么？",
        "证券投资基金和股票在风险特征与监管要求上有哪些区别？",
        "证券公司融资融券业务对客户准入和担保比例有哪些规定？",
        "私募投资基金募集过程中对合格投资者的认定标准是什么？",
        "公开发行公司债券需要满足哪些法定条件？",
        "证券经营机构从业人员违规买卖股票将面临哪些法律责任？",
    ],
    "insurance": [
        "保险公司偿付能力监管规则对核心偿付能力充足率的最低标准是多少？",
        "保险销售行为管理办法对保险产品适当性评估提出了哪些要求？",
        "互联网保险业务监管办法对第三方网络平台有哪些展业限制？",
        "保险法中投保人如实告知义务以及保险人解除合同的期限是多少？",
        "人身保险新型产品信息披露中对利益演示有哪些规范要求？",
        "保险资金运用在投资范围和大类资产比例上有哪些监管约束？",
        "保险公司关联交易的资金运用比例上限如何规定？",
        "保险理赔核定与赔付的法定时限是如何规定的？",
    ],
}

#: 判定标题本身是否已具备问句特征
_QUESTION_HINT_RE = re.compile(
    r"[?？]$|(?:如何|怎么|怎样|哪些|多少|什么|是否|能否|可否|为何|为什么|有何|区别|差异|标准|要求|条件|期限|比例|上限|下限|规定|罚则|责任)"
)
#: 不适合直接展示在欢迎页的法条残句/指代特征（需依赖上下文或为整段罚则原文）
_BAD_EXAMPLE_REF_RE = re.compile(
    r"(?:前条|前款|本条|本款|本法|本办法|本规定|本规则|本指引|上述|下列|以下|包括但不限于|所称|自\d{4}年.*施行|第[一二三四五六七八九十\d]+[款项]|\d+\.|（[一二三四五六七八九十\d]+）)"
)
_RAW_STATUTE_CLAUSE_RE = re.compile(
    r"(?:[，,；;：:]|应当|不得|依法|违反|责令改正|罚款|没收违法所得)"
)
_FOLLOWUP_TIMEOUT_S = 4.0


def _is_good_example_title(title: str) -> bool:
    """过滤法条原文长句、带「前条/本法」指代及编号碎片的知识点标题，确保首页示例自然可读。"""
    clean = re.sub(r"\s+", " ", (title or "").strip()).strip("。；;：:，, ")
    if len(clean) < 5 or len(clean) > 32:
        return False
    if _BAD_EXAMPLE_REF_RE.search(clean):
        return False
    # 非原生问句时，剔除像「商业银行应当……，不得……」或「……计算公式为」这类法条原文/半截引导语
    if not clean.endswith(("？", "?")) and (
        _RAW_STATUTE_CLAUSE_RE.search(clean)
        or clean.endswith(("为", "是", "是指", "包括", "如下", "即", "指", "的"))
    ):
        return False
    return True


def _norm_q(text: str) -> str:
    """问题去重归一化：NFKC + 去空白与标点 + 小写。"""
    s = unicodedata.normalize("NFKC", (text or "").strip()).lower()
    return re.sub(r"[\s?？!！。，,、；;：:\"'“”‘’（）()【】\[\]《》<>·—\-]+", "", s)


def _to_question_text(title: str) -> str:
    """把知识点标题整理为自然可读的问句。"""
    clean = re.sub(r"\s+", " ", (title or "").strip()).strip("。；;：:，, ")
    if not clean:
        return ""
    if clean.endswith(("？", "?")):
        return clean[:-1] + "？"
    # 过长标题先裁到可读长度
    if len(clean) > 36:
        clean = clean[:36].rstrip("，,、；;：:的")
    if _QUESTION_HINT_RE.search(clean):
        if clean.endswith(("要求", "标准", "条件", "规定", "期限", "比例", "范围", "原则", "义务", "责任")):
            return f"{clean}具体是什么？"
        return f"{clean}？"
    return f"关于“{clean}”，制度有哪些具体规定？"


def _parse_llm_questions(raw: str) -> List[str]:
    """解析 LLM 返回的追问列表（优先 JSON 数组，兼容编号行）。"""
    text = (raw or "").strip()
    if not text:
        return []
    # 剥离可能包裹的 Markdown 代码块
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
    if fence:
        text = fence.group(1).strip()

    # 1) 优先尝试 JSON 数组
    arr_match = re.search(r"\[[\s\S]*\]", text)
    if arr_match:
        try:
            parsed = json.loads(arr_match.group(0))
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if isinstance(x, str) and x.strip()]
        except Exception:
            pass

    # 2) 兜底按行拆解（兼容 "1. xxx" / "- xxx" / "• xxx"）
    out: List[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        s = re.sub(r"^(?:[\d一二三四五六七八九十]+[\.、\)）]|[-*•·])\s*", "", s).strip()
        s = s.strip("\"'“”")
        if s:
            out.append(s)
    return out


def _clean_followup_candidate(text: str) -> Optional[str]:
    """清洗并校验单条 LLM 追问，过滤过短/过长/含角标/元话术的噪声。"""
    s = re.sub(r"\s+", " ", (text or "").strip()).strip("\"'“” ")
    s = re.sub(r"\[\d{1,2}\]", "", s).strip()
    if not s:
        return None
    if len(s) < 6 or len(s) > 48:
        return None
    # 过滤模型偶发输出的解释性前缀或拒答套话
    if any(bad in s for bad in ("暂未检索到", "作为AI", "猜你想问", "以下是", "根据参考条文")):
        return None
    if not s.endswith(("？", "?")):
        s = s.rstrip("。！!；;，, ") + "？"
    else:
        s = s[:-1] + "？"
    return s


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
        # 纯异步非阻塞模式（方案 A）：先 0ms 读缓存，命中即用；未命中立即后台补缓存、不拖慢首字
        if getattr(settings, "query_expansion_async_only", False):
            cached = get_cached_expansions(question)
            if cached is not None:
                return cached
            task = asyncio.ensure_future(expand_queries(question, llm))
            task.add_done_callback(_consume_expansion_task)
            logger.debug("检索式扩展走纯异步后台补缓存（0ms 阻塞）")
            return None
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

        # ① 查询理解 + ② 两阶段热点缓存查询 + 多轮改写（P1）
        #   阶段一（改写前）：无历史、或不含指代词的问题先尝试查热点缓存；
        #     - 若是无历史自包含问题：完整查 L1 精确 + L2 语义缓存；
        #     - 若有历史且不含指代词的短问（如多轮中直接问「大额风险暴露怎么计算？」）：
        #       先快速试查 L1 精确热点（<1ms），命中则连多轮改写都省掉，直接回放；
        #   阶段二（改写后）：触发多轮改写后，用自包含的 effective_query 再查 L1 + L2，
        #     彻底解决短问在多轮会话中永远跳过缓存的问题。
        query_info = analyze(question)
        history = self._history(db, session.id, user.id, payload.get("use_history", True))
        needs_rw = need_rewrite(question, bool(history))
        has_pronoun = any(p in question for p in PRONOUNS)

        cache_scope: Optional[str] = None
        cache_key: Optional[str] = None
        cache_target_q: str = question
        semantic_vector = None

        if settings.answer_cache_enabled:
            if not needs_rw:
                cache_scope, cache_key = self._answer_cache_scope_key(db, question, payload)
                hit_kind, hit_payload, hit_score, hit_matched, semantic_vector = (
                    await self._lookup_answer_cache(
                        cache_scope, cache_key, question, latency, check_semantic=True
                    )
                )
                if hit_kind and hit_payload is not None:
                    self._touch_hot_frequency(db, cache_scope, question, semantic_vector)
                    async for event in self._replay_cached(
                        db, user, session, user_msg, question, payload, hit_payload, latency, t0,
                        cache_kind=hit_kind, score=hit_score, matched_question=hit_matched,
                    ):
                        yield event
                    return
            elif not has_pronoun:
                # 多轮短问但不含指代词：先做 <1ms 的 L1 精确热点快查，命中直接回放
                pre_scope, pre_key = self._answer_cache_scope_key(db, question, payload)
                hit_kind, hit_payload, hit_score, hit_matched, _ = (
                    await self._lookup_answer_cache(
                        pre_scope, pre_key, question, latency, check_semantic=False
                    )
                )
                if hit_kind and hit_payload is not None:
                    self._touch_hot_frequency(db, pre_scope, question, None)
                    async for event in self._replay_cached(
                        db, user, session, user_msg, question, payload, hit_payload, latency, t0,
                        cache_kind=hit_kind, score=hit_score, matched_question=hit_matched,
                    ):
                        yield event
                    return

        mode = payload.get("mode") or "hybrid"
        # prepare = 会话准备 + 用户消息落库 + 查询理解 + 历史/缓存键查询；
        # 改写单独计时，避免把「改写慢」误判成「本地开销大」
        latency["prepare"] = int((time.perf_counter() - t0) * 1000)
        t_rewrite = time.perf_counter()
        if needs_rw:
            llm = llm_factory.get_llm()
            rewritten = await rewrite(question, history, llm)
            query_info.rewritten = rewritten
        latency["rewrite"] = int((time.perf_counter() - t_rewrite) * 1000)

        # 阶段二：多轮改写完成后，若得到自包含问题（改写成功或本身无指代词），再查一次 L1 + L2
        if settings.answer_cache_enabled and needs_rw:
            effective_q = query_info.effective_query
            is_self_contained = (query_info.rewritten is not None) or (
                not any(p in effective_q for p in PRONOUNS)
            )
            if is_self_contained:
                cache_target_q = effective_q
                cache_scope, cache_key = self._answer_cache_scope_key(db, effective_q, payload)
                hit_kind, hit_payload, hit_score, hit_matched, semantic_vector = (
                    await self._lookup_answer_cache(
                        cache_scope, cache_key, effective_q, latency, check_semantic=True
                    )
                )
                if hit_kind and hit_payload is not None:
                    self._touch_hot_frequency(db, cache_scope, effective_q, semantic_vector)
                    async for event in self._replay_cached(
                        db, user, session, user_msg, question, payload, hit_payload, latency, t0,
                        cache_kind=hit_kind, score=hit_score, matched_question=hit_matched,
                    ):
                        yield event
                    return
        # 首 token 优化 ④（预编码）：若尚未在语义缓存阶段完成向量编码，则把当前查询提前放到
        # 线程池编码（与扩展竞速重叠）；若语义缓存阶段已编过同问，encode_queries 命中归一化 LRU 直接 0ms。
        encode_task: Optional[asyncio.Future] = None
        if mode in ("hybrid", "vector"):
            if semantic_vector is not None and not needs_rw:
                # 语义缓存查询已编好当前问的向量且写入 LRU，跳过重复任务调度
                encode_task = None
            else:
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
        requested_top_k = payload.get("top_k") or settings.final_top_n
        # 精排阶段要拿整个候选池重新打分：自动细分类硬过滤若把正确制度挡在候选池外，
        # 重排再强也无法召回（例如“买理财产品”可能实际问的是证券适当性义务）。
        # 开启 rerank 时只保留用户显式选择的 kb_ids；不自动做 subcategory 路由。
        # 明确传入的 kb_ids/categories/timeliness 过滤仍然生效。
        if settings.rerank_enabled:
            route = RouteDecision(kb_ids=list(payload.get("kb_ids")) if payload.get("kb_ids") else None)
        else:
            route = route_question(question, payload.get("kb_ids"))
        # 精排需要比最终引用更宽的候选池：融合分数只负责召回，CrossEncoder 再负责截到 Top-K。
        # passthrough 或显式请求更大的 top_k 时保持原有行为，不缩窄调用方给出的上限。
        candidate_top_k = (
            max(requested_top_k, settings.rerank_candidate_top_k)
            if settings.rerank_enabled
            else requested_top_k
        )
        try:
            items = await hybrid_retriever.retrieve_multi(
                db,
                query_infos,
                mode=mode,
                kb_ids=route.kb_ids,
                categories=payload.get("categories"),
                timeliness=payload.get("timeliness"),
                top_k=candidate_top_k,
                subcategories=route.subcategories,
            )
            # 路由命中但证据不足（误路由/跨库问法）→ 回退全库重检一次
            if route.enabled and len(items) < min(settings.subcategory_min_results, requested_top_k):
                logger.info("细分类路由证据不足，回退全库：{}", route.matched_terms)
                items = await hybrid_retriever.retrieve_multi(
                    db,
                    query_infos,
                    mode=mode,
                    kb_ids=payload.get("kb_ids"),
                    categories=payload.get("categories"),
                    timeliness=payload.get("timeliness"),
                    top_k=candidate_top_k,
                )
        except BizError as exc:
            yield ("error", {"code": exc.code, "message": exc.message})
            return
        latency["retrieve"] = int((time.perf_counter() - t_retrieve) * 1000)

        # ④ 重排（支持条件门控 / 本地轻量 / 云端 API / 本地+云端并行竞速）
        t_rerank = time.perf_counter()
        items, rerank_winner = await arerank(
            query_info.effective_query,
            items,
            requested_top_k,
            query_info=query_info,
        )
        if settings.rerank_enabled:
            latency["rerank_winner"] = rerank_winner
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
            suggestions = self._suggestions(
                db,
                items,
                session_id=session.id,
                current_question=question,
            )
            latency["suggestions"] = suggestions

            # L0 频次准入控制（借鉴 W-TinyLFU）：累计历史提问次数，
            # 达到阈值且通过质量门禁（非拒答/可信度达标）才晋升写入 L1/L2 热点缓存。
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
            if cache_key and cache_scope:
                freq_info = answer_cache.record_question_ask(
                    cache_scope, cache_target_q, db=db, vector=semantic_vector
                )
                admitted, admit_reason = answer_cache.should_admit(
                    ask_count=freq_info["ask_count"],
                    answer_type=answer_type,
                    confidence=confidence,
                )
                latency["cache_ask_count"] = freq_info["ask_count"]
                latency["cache_min_hits"] = freq_info["threshold"]
                latency["cache_admitted"] = admitted
                if admitted:
                    answer_cache.put_answer(cache_key, cache_target_q, cached_payload)
                    if semantic_vector is not None:
                        semantic_cache.put(
                            cache_scope,
                            answer_cache.normalize_question(cache_target_q),
                            semantic_vector,
                            cached_payload,
                        )
                    answer_cache.mark_promoted(cache_scope, freq_info["question"])
                    logger.info(
                        "热点缓存晋升：{}（累计 {} 次 ≥ {}，confidence={}）",
                        answer_cache.normalize_question(cache_target_q),
                        freq_info["ask_count"],
                        freq_info["threshold"],
                        confidence,
                    )
                else:
                    logger.debug(
                        "暂不写入缓存（{}）：{}（累计 {}/{}）",
                        admit_reason,
                        answer_cache.normalize_question(cache_target_q),
                        freq_info["ask_count"],
                        freq_info["threshold"],
                    )

            self._finalize(
                db, assistant_msg_id, final_answer, answer_type, payload,
                latency, citations_used, confidence, token_usage, model_name, t0,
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

        # 拒答路径：不调用 LLM，直接落库 + 返回（遵循 L0 质量门禁，拒答不写入热点缓存）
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
        days: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> dict:
        """分页查询历史会话。

        普通用户始终只能查自己的记录；管理员默认查看全体用户的记录，并可通过
        ``user_id`` 缩小到指定用户。``keyword`` 同时匹配会话标题和问答正文，
        ``date_str`` 按界面显示的“最后活跃时间”精确到自然日筛选，``days`` 支持
        近 N 天快捷筛选（1=今天，7=近7天，30=近30天）。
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
        elif days is not None and days >= 1:
            today_start = now().replace(hour=0, minute=0, second=0, microsecond=0)
            since = today_start - timedelta(days=days - 1)
            filters.append(QASession.last_active_at >= since)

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
        preview_map = self._session_previews(db, [s.id for s in rows], kw)
        items = []
        for s in rows:
            meta = preview_map.get(s.id, {})
            items.append(
                {
                    "session_no": s.session_no,
                    "title": s.title,
                    "kb_id": s.kb_id,
                    "user_id": s.user_id,
                    "username": names.get(s.user_id),
                    "message_count": s.message_count,
                    "last_preview": meta.get("last_preview"),
                    "matched_snippet": meta.get("matched_snippet"),
                    "last_answer_type": meta.get("last_answer_type"),
                    "last_active_at": s.last_active_at.strftime("%Y-%m-%d %H:%M:%S")
                    if s.last_active_at
                    else None,
                }
            )
        return paged(total, page, size, items)

    @staticmethod
    def _clean_preview_text(text: Optional[str]) -> str:
        if not text:
            return ""
        cleaned = re.sub(r"\[\d+\]", "", text)
        cleaned = re.sub(r"[#*`>_~]+", "", cleaned)
        return re.sub(r"\s+", " ", cleaned).strip()

    @classmethod
    def _extract_matched_snippet(cls, text: str, keyword: str, max_len: int = 120) -> Optional[str]:
        cleaned = cls._clean_preview_text(text)
        if not cleaned or not keyword:
            return None
        idx = cleaned.lower().find(keyword.lower())
        if idx < 0:
            return None
        start = max(0, idx - 32)
        end = min(len(cleaned), start + max_len)
        snippet = cleaned[start:end]
        if start > 0:
            snippet = "…" + snippet
        if end < len(cleaned):
            snippet = snippet + "…"
        return snippet

    def _session_previews(
        self, db: Session, session_ids: List[int], keyword: str = ""
    ) -> Dict[int, Dict[str, Optional[str]]]:
        """批量提取当前页会话的最新摘要、最新回答类型及关键词命中片段，避免 N+1。"""
        if not session_ids:
            return {}
        msg_rows = db.execute(
            select(
                QAMessage.session_id,
                QAMessage.role,
                QAMessage.content,
                QAMessage.answer_type,
            )
            .where(QAMessage.session_id.in_(session_ids))
            .order_by(QAMessage.id.desc())
        ).all()
        result: Dict[int, Dict[str, Optional[str]]] = {}
        fallback_preview: Dict[int, str] = {}
        for sid, role, content, answer_type in msg_rows:
            entry = result.setdefault(
                sid,
                {"last_preview": None, "matched_snippet": None, "last_answer_type": None},
            )
            if role == "assistant":
                if entry["last_answer_type"] is None and answer_type:
                    entry["last_answer_type"] = answer_type
                if entry["last_preview"] is None:
                    cleaned = self._clean_preview_text(content)
                    if cleaned:
                        entry["last_preview"] = (
                            cleaned[:120] + "…" if len(cleaned) > 120 else cleaned
                        )
            elif sid not in fallback_preview:
                cleaned = self._clean_preview_text(content)
                if cleaned:
                    fallback_preview[sid] = cleaned[:120] + "…" if len(cleaned) > 120 else cleaned
            if keyword and entry["matched_snippet"] is None and content:
                snippet = self._extract_matched_snippet(content, keyword)
                if snippet:
                    entry["matched_snippet"] = snippet
        for sid, entry in result.items():
            if entry["last_preview"] is None and sid in fallback_preview:
                entry["last_preview"] = fallback_preview[sid]
        return result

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
                    {
                        "rating": fb.rating,
                        "reason": fb.reason,
                        "comment": fb.comment,
                        "status": fb.status,
                        "handle_note": fb.handle_note,
                        "handled_at": fb.handled_at.strftime("%Y-%m-%d %H:%M:%S")
                        if fb.handled_at
                        else None,
                    }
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

    def rename_session(self, db: Session, user: User, session_no: str, title: str) -> dict:
        session = self._get_session(db, user, session_no, allow_admin=True)
        cleaned = (title or "").strip()
        if not cleaned:
            raise BizError(ErrorCode.PARAM_INVALID, "会话标题不能为空")
        session.title = cleaned[:120]
        db.commit()
        return {"session_no": session.session_no, "title": session.title}

    def delete_session(self, db: Session, user: User, session_no: str) -> dict:
        session = self._get_session(db, user, session_no, allow_admin=True)
        db.query(QAMessage).filter(QAMessage.session_id == session.id).delete()
        db.delete(session)
        db.commit()
        return {"session_no": session_no, "deleted": True}

    def batch_delete_sessions(self, db: Session, user: User, session_nos: List[str]) -> dict:
        nos = list(dict.fromkeys(s.strip() for s in session_nos if isinstance(s, str) and s.strip()))
        if not nos:
            return {"deleted_count": 0, "deleted_session_nos": []}
        rows = db.scalars(select(QASession).where(QASession.session_no.in_(nos))).all()
        if user.role != Role.admin.value:
            for s in rows:
                if s.user_id != user.id:
                    raise BizError(ErrorCode.FORBIDDEN, "无权删除他人会话")
        session_ids = [s.id for s in rows]
        deleted_nos = [s.session_no for s in rows]
        if session_ids:
            db.query(QAMessage).filter(QAMessage.session_id.in_(session_ids)).delete(
                synchronize_session=False
            )
            db.query(QASession).filter(QASession.id.in_(session_ids)).delete(
                synchronize_session=False
            )
            db.commit()
        return {"deleted_count": len(deleted_nos), "deleted_session_nos": deleted_nos}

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
            if similarities and max(similarities) < threshold:
                return build_refusal_answer(question)
        # 用归一化分（score_norm）最大值比较：
        # 1) 原始 score 随检索路数（检索式扩展缓存冷热）线性放大，热问时会凭空越过拒答门槛；
        # 2) 开启 Reranker 后，语义最准但 RRF 排名靠后的条文会被提到 items[0]，
        #    只看 items[0] 会因重排提权反而触发误拒答，故取候选池 max（与 scorer.py 一致）。
        rrf_ref = settings.rrf_ref or 0.0164
        best_fusion = max((it.score_norm or it.score) for it in items)
        normalized_top1 = best_fusion / rrf_ref
        if normalized_top1 < settings.retrieval_min_score:
            # 多路扩展查询各通道发散时，单条证据的 score_norm 会被全部权重和稀释；
            # 若向量通道已达到强语义命中阈值，不在此硬拒答，交由下游 LLM + coverage 精确裁决。
            bypass_sim = float(getattr(settings, "qa_pre_refuse_bypass_vector_sim", 0.58))
            sims = [it.vector_similarity for it in items if it.vector_similarity is not None]
            if bypass_sim > 0 and sims and max(sims) >= bypass_sim:
                return None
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

    async def _lookup_answer_cache(
        self,
        cache_scope: Optional[str],
        cache_key: Optional[str],
        target_question: str,
        latency: dict,
        *,
        check_semantic: bool = True,
    ) -> Tuple[Optional[str], Optional[dict], Optional[float], str, Any]:
        """统一执行 L1 精确热点 + L2 语义热点（GPTCache 两步法）查询。"""
        semantic_vector = None
        if not cache_key:
            return None, None, None, "", None

        cached = answer_cache.get_answer(cache_key)
        if cached is not None:
            logger.info("热点精确缓存命中：{}", answer_cache.normalize_question(target_question))
            return "hit", cached, None, "", None

        if not check_semantic or not cache_scope or not semantic_cache.enabled():
            return None, None, None, "", None

        t_cache = time.perf_counter()
        normalized = answer_cache.normalize_question(target_question)
        verify = bool(settings.answer_cache_semantic_verify)
        semantic_hit = None
        try:
            if semantic_cache.has_entries(cache_scope):
                semantic_vector = (await asyncio.to_thread(encode_queries, [normalized]))[0]
                # 第一档：余弦相似度 ≥ threshold（默认 0.80）→ 高置信直接回放
                semantic_hit = semantic_cache.lookup(cache_scope, normalized, semantic_vector)
                # 第二档（verify 开启时）：0.72~0.80 粗筛后由 LLM 轻量复核语义等价性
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
                            target_question, candidate.matched_question
                        ):
                            semantic_hit = candidate
                        latency["cache_verify_ms"] = int((time.perf_counter() - t_verify) * 1000)
        except Exception as exc:  # pragma: no cover - 语义缓存异常按未命中处理
            logger.debug("语义缓存查询异常，按未命中处理: {}", exc)
        latency["cache_lookup_ms"] = int((time.perf_counter() - t_cache) * 1000)

        if semantic_hit is not None:
            logger.info(
                "热点语义缓存命中：{} ≈ {}（score={:.4f}, backend={}）",
                target_question,
                semantic_hit.matched_question,
                semantic_hit.score,
                semantic_hit.backend,
            )
            return (
                "semantic",
                semantic_hit.payload,
                semantic_hit.score,
                semantic_hit.matched_question,
                semantic_vector,
            )
        return None, None, None, "", semantic_vector

    @staticmethod
    def _touch_hot_frequency(
        db: Session, cache_scope: Optional[str], question: str, vector: Any
    ) -> None:
        """缓存命中时顺带刷新热点提问频次（失败不影响回放）。"""
        if not cache_scope:
            return
        try:
            answer_cache.record_question_ask(cache_scope, question, db=db, vector=vector)
        except Exception as exc:  # pragma: no cover
            logger.debug("更新热点缓存频次失败: {}", exc)

    @staticmethod
    def cache_stats(top_n: int = 10) -> dict:
        """汇总 L0 频次准入 + L1 精确热点 + L2 语义热点统计（管理员接口用）。"""
        return {
            "exact_and_frequency": answer_cache.hot_stats(top_n=top_n),
            "semantic": semantic_cache.stats(),
        }

    @staticmethod
    def invalidate_cache(
        *, question: Optional[str] = None, include_frequency: bool = False
    ) -> dict:
        """管理员按问题失效或全量清空 L1/L2 热点缓存。"""
        if question and question.strip():
            exact_res = answer_cache.invalidate_question(question)
            sem_deleted = semantic_cache.invalidate_question(question)
            return {
                "mode": "question",
                "question": answer_cache.normalize_question(question),
                **exact_res,
                "semantic_deleted": sem_deleted,
            }
        exact_res = answer_cache.clear_answers(include_frequency=include_frequency)
        sem_deleted = semantic_cache.clear()
        return {
            "mode": "all",
            "include_frequency": include_frequency,
            **exact_res,
            "semantic_deleted": sem_deleted,
        }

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
        # 缓存回放不照搬旧缓存的静态建议：按当前会话去重并重新生成快速候选
        excluded_norm = self._session_excluded_norms(db, session.id, extra=[question])
        cached_sugs = [
            s for s in (cached.get("suggestions") or [])
            if isinstance(s, str) and _norm_q(s) and _norm_q(s) not in excluded_norm
        ]
        if len(cached_sugs) < 3:
            extra_sugs = self._kb_random_suggestions(
                db,
                citations=citations,
                excluded_norm=excluded_norm | {_norm_q(s) for s in cached_sugs},
                kb_ids=payload.get("kb_ids"),
                limit=3 - len(cached_sugs),
            )
            cached_sugs = (cached_sugs + extra_sugs)[:3]
        latency["suggestions"] = cached_sugs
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
                "suggestions": cached_sugs,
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

    # ================================================================ 示例与追问
    def random_examples(
        self,
        db: Session,
        *,
        kb_ids: Optional[Sequence[int]] = None,
        count: int = 3,
        exclude: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """欢迎页随机示例问题：优先按分类均衡抽取已发布知识点，不足用精选池随机补足。"""
        target = max(1, min(int(count or 3), 8))
        excluded_norm: Set[str] = {_norm_q(x) for x in (exclude or []) if x and _norm_q(x)}
        kb_id_list = [int(k) for k in (kb_ids or []) if k]

        # 1) 从知识库抽样候选池（优先原生问句与短主题标题，剔除法条残句原文）
        stmt = select(KnowledgePoint.title, KnowledgePoint.category).where(
            KnowledgePoint.status == "published"
        )
        if kb_id_list:
            stmt = stmt.where(KnowledgePoint.kb_id.in_(kb_id_list))
        rows = db.execute(
            stmt.order_by(
                case(
                    (
                        or_(
                            KnowledgePoint.title.like("%？"),
                            KnowledgePoint.title.like("%?"),
                        ),
                        0,
                    ),
                    else_=1,
                ),
                case((KnowledgePoint.verify_status == "passed", 0), else_=1),
                KnowledgePoint.id.asc(),
            ).limit(500)
        ).all()

        buckets: Dict[str, List[str]] = {}
        for title, cat in rows:
            if not _is_good_example_title(title):
                continue
            q = _to_question_text(title)
            if not q:
                continue
            buckets.setdefault(cat or "other", []).append(q)

        # 合并对应分类的内置高频精选问题池，避免小库/单分类下示例单调
        preferred_cats: List[str] = []
        if kb_id_list:
            preferred_cats = [
                c for c in db.scalars(
                    select(KnowledgeBase.category).where(KnowledgeBase.id.in_(kb_id_list))
                ).all()
                if c
            ]
        pool_keys = [c for c in preferred_cats if c in DEFAULT_EXAMPLE_POOL] or list(
            DEFAULT_EXAMPLE_POOL.keys()
        )
        for pk in pool_keys:
            buckets.setdefault(pk, []).extend(DEFAULT_EXAMPLE_POOL[pk])

        for cat_items in buckets.values():
            random.shuffle(cat_items)

        picked: List[str] = []
        seen: Set[str] = set()

        def _try_add(candidate: str, *, allow_excluded: bool = False) -> bool:
            norm = _norm_q(candidate)
            if not norm or norm in seen:
                return False
            if not allow_excluded and norm in excluded_norm:
                return False
            seen.add(norm)
            picked.append(candidate)
            return True

        # 跨分类轮询抽样，让首页 3 题尽量覆盖不同条线
        cat_keys = list(buckets.keys())
        random.shuffle(cat_keys)
        while len(picked) < target and cat_keys:
            next_keys: List[str] = []
            for ck in cat_keys:
                pool = buckets[ck]
                added = False
                while pool and not added:
                    added = _try_add(pool.pop())
                if pool:
                    next_keys.append(ck)
                if len(picked) >= target:
                    break
            cat_keys = next_keys

        # 若 exclude 耗尽了全部候选，放宽 exclude 再补满，确保不返回空
        if len(picked) < target:
            all_defaults = [q for qs in DEFAULT_EXAMPLE_POOL.values() for q in qs]
            random.shuffle(all_defaults)
            for q in all_defaults:
                _try_add(q, allow_excluded=True)
                if len(picked) >= target:
                    break

        return picked[:target]

    async def generate_followup_suggestions(
        self,
        db: Session,
        user: User,
        message_id: int,
        *,
        limit: int = 3,
    ) -> dict:
        """为指定助手消息生成「猜你想问」（LLM 上下文预测 + 会话去重 + 知识库随机兜底）。

        设计为回答完成后的独立异步接口：不增加主回答首字与完成耗时，生成后写回
        message.latency_detail["suggestions"]，重开历史会话也能保留。
        """
        target = max(1, min(int(limit or 3), 5))
        message = db.get(QAMessage, message_id)
        if message is None or message.role != "assistant":
            raise BizError(ErrorCode.NOT_FOUND, "消息不存在")
        if message.user_id != user.id:
            raise BizError(ErrorCode.FORBIDDEN, "无操作权限")

        # 找到本轮对应的用户问题
        question = ""
        if message.parent_id:
            parent = db.get(QAMessage, message.parent_id)
            if parent is not None:
                question = parent.content or ""
        if not question:
            prev_user = db.scalar(
                select(QAMessage)
                .where(
                    QAMessage.session_id == message.session_id,
                    QAMessage.role == "user",
                    QAMessage.id < message.id,
                )
                .order_by(QAMessage.id.desc())
                .limit(1)
            )
            if prev_user is not None:
                question = prev_user.content or ""

        # 收集当前会话所有已问过、已推荐过的问题（排除自身旧 suggestions，避免二次刷新自锁）
        excluded_texts, excluded_norm = self._session_excluded(
            db, message.session_id, exclude_msg_id=message.id, extra=[question]
        )

        # 寒暄类直接从知识库/示例池给随机引导问题，无需调 LLM
        if message.answer_type == AnswerType.smalltalk.value:
            suggestions = self.random_examples(
                db,
                kb_ids=[message.kb_id] if message.kb_id else None,
                count=target,
                exclude=excluded_texts,
            )
            self._persist_message_suggestions(db, message, suggestions)
            return {"message_id": message_id, "suggestions": suggestions, "source": "examples"}

        # 查询该条回答的引用证据，供 LLM 与知识库兜底使用
        cite_rows = db.scalars(
            select(QACitation)
            .where(QACitation.message_id == message.id)
            .order_by(QACitation.cite_index)
        ).all()

        llm_sugs: List[str] = []
        if question and (message.content or "").strip():
            llm_sugs = await self._predict_followups_with_llm(
                question=question,
                answer=message.content or "",
                answer_type=message.answer_type or AnswerType.answered.value,
                citations=cite_rows,
                excluded_texts=excluded_texts,
                excluded_norm=excluded_norm,
                limit=target,
            )

        final: List[str] = []
        seen_norm: Set[str] = set(excluded_norm)
        for s in llm_sugs:
            norm = _norm_q(s)
            if norm and norm not in seen_norm:
                seen_norm.add(norm)
                final.append(s)
            if len(final) >= target:
                break

        source = "llm" if len(final) >= target else ("hybrid" if final else "kb")
        if len(final) < target:
            kb_fill = self._kb_random_suggestions(
                db,
                citations=cite_rows,
                excluded_norm=seen_norm,
                kb_ids=[message.kb_id] if message.kb_id else None,
                limit=target - len(final),
            )
            for s in kb_fill:
                norm = _norm_q(s)
                if norm and norm not in seen_norm:
                    seen_norm.add(norm)
                    final.append(s)
                if len(final) >= target:
                    break

        if len(final) < target:
            ex_fill = self.random_examples(
                db,
                kb_ids=[message.kb_id] if message.kb_id else None,
                count=target - len(final),
                exclude=list(excluded_texts) + final,
            )
            for s in ex_fill:
                norm = _norm_q(s)
                if norm and norm not in seen_norm:
                    seen_norm.add(norm)
                    final.append(s)
                if len(final) >= target:
                    break

        final = final[:target]
        self._persist_message_suggestions(db, message, final)
        return {"message_id": message_id, "suggestions": final, "source": source}

    async def _predict_followups_with_llm(
        self,
        *,
        question: str,
        answer: str,
        answer_type: str,
        citations: Sequence[Any],
        excluded_texts: Sequence[str],
        excluded_norm: Set[str],
        limit: int = 3,
    ) -> List[str]:
        """调用 LLM 结合本轮问答与引用条文猜测用户接下来最想问的 3 个问题。"""
        llm = llm_factory.get_llm()
        ainvoke = getattr(llm, "ainvoke", None)
        if ainvoke is None:
            return []
        # 默认确定性 FakeLLM 不会产出追问列表，直接跳过走知识库随机兜底
        if isinstance(llm, llm_factory.FakeLLM):
            return []

        cite_lines: List[str] = []
        for c in list(citations)[:4]:
            title = getattr(c, "doc_title", None) or ""
            art = getattr(c, "article_no", None) or ""
            if title or art:
                cite_lines.append(f"- 《{title}》{art}")
        cite_block = "\n".join(cite_lines) if cite_lines else "（无具体条文引用）"

        avoid_lines = [t[:60] for t in excluded_texts[-12:] if t]
        avoid_block = "\n".join(f"- {t}" for t in avoid_lines) if avoid_lines else "（无）"

        if answer_type == AnswerType.refused.value:
            task_hint = (
                "本次未能直接检索到对应条文。请结合用户意图，推荐 3 个更聚焦金融监管制度"
                "（可补充业务主体、具体指标或相关法规名称）的替代提问。"
            )
        else:
            task_hint = (
                "请站在金融合规/业务人员的视角，猜测用户看完上述回答后，接下来最可能紧接着追问的 "
                f"{limit} 个具体问题。可以从以下角度自然延展（不要局限于单一角度）："
                "适用范围或例外情形、计算口径或量化标准、违规处罚/法律责任、流程时限或配套关联规定。"
            )

        prompt = (
            "你是金融制度知识问答系统的追问推荐助手。\n"
            f"【用户刚问】\n{question[:300]}\n\n"
            f"【系统刚给出的回答】\n{answer[:500]}\n\n"
            f"【涉及条文】\n{cite_block}\n\n"
            f"【本会话已问或已推荐过的问题（严禁重复或同义复述）】\n{avoid_block}\n\n"
            f"【任务要求】\n{task_hint}\n"
            f"1. 恰好输出 {limit} 个问题，每个问题 10~32 字，简明自然、以中文问号结尾；\n"
            "2. 必须与上面已问/已推荐问题明显不同，不要简单换个语序复述原问题；\n"
            "3. 不要包含 [1] 等角标编号；\n"
            '4. 只输出 JSON 字符串数组，例如：["问题一？", "问题二？", "问题三？"]，不要输出任何额外文字。'
        )
        try:
            raw = await asyncio.wait_for(
                ainvoke(prompt, temperature=0.7, max_tokens=220),
                timeout=_FOLLOWUP_TIMEOUT_S,
            )
            content = str(getattr(raw, "content", raw) or "")
        except Exception as exc:  # pragma: no cover - 网络/超时平滑降级
            logger.debug("LLM 追问预测失败，降级知识库随机推荐: {}", exc)
            return []

        candidates = _parse_llm_questions(content)
        out: List[str] = []
        seen: Set[str] = set(excluded_norm)
        for cand in candidates:
            cleaned = _clean_followup_candidate(cand)
            if not cleaned:
                continue
            norm = _norm_q(cleaned)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            out.append(cleaned)
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _persist_message_suggestions(db: Session, message: QAMessage, suggestions: List[str]) -> None:
        """将追问建议落盘到 message.latency_detail（赋新 dict 以触发 SQLAlchemy 变更检测）。"""
        detail = dict(message.latency_detail) if isinstance(message.latency_detail, dict) else {}
        detail["suggestions"] = list(suggestions)
        message.latency_detail = detail
        db.commit()

    @staticmethod
    def _session_excluded(
        db: Session,
        session_id: int,
        *,
        exclude_msg_id: Optional[int] = None,
        extra: Optional[Sequence[str]] = None,
    ) -> Tuple[List[str], Set[str]]:
        """提取当前会话所有用户已问问题 + 历史助手消息已推荐过的建议。"""
        rows = db.execute(
            select(QAMessage.id, QAMessage.role, QAMessage.content, QAMessage.latency_detail)
            .where(QAMessage.session_id == session_id)
            .order_by(QAMessage.id)
        ).all()
        texts: List[str] = []
        norms: Set[str] = set()

        def _add(val: Optional[str]) -> None:
            if not val:
                return
            norm = _norm_q(val)
            if norm and norm not in norms:
                norms.add(norm)
                texts.append(val.strip())

        for mid, role, content, detail in rows:
            if role == "user":
                _add(content)
            elif role == "assistant" and mid != exclude_msg_id and isinstance(detail, dict):
                for s in detail.get("suggestions") or []:
                    if isinstance(s, str):
                        _add(s)
        for item in extra or []:
            _add(item)
        return texts, norms

    @classmethod
    def _session_excluded_norms(
        cls,
        db: Session,
        session_id: int,
        *,
        exclude_msg_id: Optional[int] = None,
        extra: Optional[Sequence[str]] = None,
    ) -> Set[str]:
        _, norms = cls._session_excluded(
            db, session_id, exclude_msg_id=exclude_msg_id, extra=extra
        )
        return norms

    @staticmethod
    def _kb_random_suggestions(
        db: Session,
        *,
        items: Optional[Sequence[RetrievedItem]] = None,
        citations: Optional[Sequence[Any]] = None,
        excluded_norm: Optional[Set[str]] = None,
        kb_ids: Optional[Sequence[int]] = None,
        limit: int = 3,
    ) -> List[str]:
        """知识库动态随机兜底：按「关联知识点 → 同文档 → 同分类」分层随机抽样并严格去重。"""
        if limit <= 0:
            return []
        seen: Set[str] = set(excluded_norm or set())
        kp_ids: Set[int] = set()
        doc_ids: Set[int] = set()
        categories: Set[str] = set()

        for it in items or []:
            if it.source_type == "knowledge_point" and it.source_id:
                kp_ids.add(int(it.source_id))
            if it.document_id:
                doc_ids.add(int(it.document_id))
            if it.category:
                categories.add(it.category)
            if it.title:
                seen.add(_norm_q(it.title))
                seen.add(_norm_q(_to_question_text(it.title)))

        for c in citations or []:
            kpid = getattr(c, "knowledge_point_id", None)
            did = getattr(c, "document_id", None)
            if kpid:
                kp_ids.add(int(kpid))
            if did:
                doc_ids.add(int(did))

        # 若仅有 doc_id/kp_id 但未收集到 category，反查一次
        if not categories and kp_ids:
            categories.update(
                c for c in db.scalars(
                    select(KnowledgePoint.category).where(KnowledgePoint.id.in_(kp_ids))
                ).all()
                if c
            )
        if not categories and doc_ids:
            categories.update(
                c for c in db.scalars(
                    select(KnowledgePoint.category).where(
                        KnowledgePoint.primary_document_id.in_(doc_ids)
                    )
                ).all()
                if c
            )
        if not categories and kb_ids:
            categories.update(
                c for c in db.scalars(
                    select(KnowledgeBase.category).where(KnowledgeBase.id.in_(kb_ids))
                ).all()
                if c
            )

        out: List[str] = []

        def _pick_from_titles(titles: Sequence[str]) -> None:
            pool = list(titles)
            random.shuffle(pool)
            for t in pool:
                if len(out) >= limit:
                    return
                q = _to_question_text(t)
                if not q:
                    continue
                n_raw = _norm_q(t)
                n_q = _norm_q(q)
                if (n_raw and n_raw in seen) or (n_q and n_q in seen):
                    continue
                if n_raw:
                    seen.add(n_raw)
                if n_q:
                    seen.add(n_q)
                out.append(q)

        # 第 1 层：显式关联知识点（same_topic / supersede）
        if kp_ids and len(out) < limit:
            rel_ids = db.scalars(
                select(KnowledgePointRelation.target_kp_id)
                .where(KnowledgePointRelation.source_kp_id.in_(kp_ids))
                .limit(30)
            ).all()
            if rel_ids:
                rel_titles = db.scalars(
                    select(KnowledgePoint.title).where(
                        KnowledgePoint.id.in_(rel_ids),
                        KnowledgePoint.status == "published",
                    )
                ).all()
                _pick_from_titles(rel_titles)

        # 第 2 层：同一法规文档下的其他知识点（最贴近当前上下文）
        if doc_ids and len(out) < limit:
            doc_stmt = select(KnowledgePoint.title).where(
                KnowledgePoint.primary_document_id.in_(doc_ids),
                KnowledgePoint.status == "published",
            )
            if kp_ids:
                doc_stmt = doc_stmt.where(KnowledgePoint.id.notin_(kp_ids))
            _pick_from_titles(db.scalars(doc_stmt.limit(60)).all())

        # 第 3 层：同分类已发布知识点（大候选池随机抽样，告别 ORDER BY id LIMIT 8）
        if categories and len(out) < limit:
            cat_stmt = select(KnowledgePoint.title).where(
                KnowledgePoint.category.in_(categories),
                KnowledgePoint.status == "published",
            )
            if kp_ids:
                cat_stmt = cat_stmt.where(KnowledgePoint.id.notin_(kp_ids))
            _pick_from_titles(db.scalars(cat_stmt.limit(150)).all())

        return out[:limit]

    @classmethod
    def _suggestions(
        cls,
        db: Session,
        items: Sequence[RetrievedItem],
        *,
        session_id: Optional[int] = None,
        current_question: Optional[str] = None,
    ) -> List[str]:
        """快速兜底追问（毫秒级，用于非流式 /qa/ask 与 SSE done 保底，带会话去重与随机化）。"""
        excluded_norm: Set[str] = set()
        if session_id is not None:
            excluded_norm = cls._session_excluded_norms(
                db, session_id, extra=[current_question] if current_question else None
            )
        elif current_question:
            norm = _norm_q(current_question)
            if norm:
                excluded_norm.add(norm)
        return cls._kb_random_suggestions(
            db, items=items, excluded_norm=excluded_norm, limit=3
        )


qa_service = QaService()
