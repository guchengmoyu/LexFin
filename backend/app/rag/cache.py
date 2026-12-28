"""P0 一致性缓存：答案级回放 + 检索式扩展持久化（docs/05 §2.4、docs/06 §5.8）。

问题（2026-11-18 诊断）：同一问题两次提问，检索式扩展、生成措辞、引用密度都会变，
因而「答案、可信度、参考依据」都不稳定；且每次都要重跑
「改写 → 扩展 → 检索 → 生成」，首字与总时长都吃满。

方案：SQLite（标准库，无新依赖）持久化两类缓存，重启不丢：
1. ``answer_cache``：整条答案 + 引用 + 可信度的回放，命中后**不再调用 LLM / 检索**，
   首字从秒级降到毫秒级；只缓存「自包含问题」（need_rewrite=False），
   避免把多轮指代问题（「那处罚措施呢」）的答案错误复用到别的上下文。
2. ``query_expansion``：口语问题 → 检索式，持久化后同一问题的证据集也稳定。

缓存键包含：问题（规范化）、KB 范围、检索模式、分类、时效、top_k、
Prompt 版本、模型名、**索引指纹**（文档/切片/知识点规模与最新更新时间）。
任一变化即不复用；知识库重新入库会改变指纹，旧条目自然失效。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings

_LOCK = threading.Lock()
_CONN: Optional[sqlite3.Connection] = None
_CONN_PATH: Optional[str] = None

_TRAILING_PUNCT = " \t\r\n。，！？；：、,.!?;:"


# --------------------------------------------------------------------------- #
#  存储
# --------------------------------------------------------------------------- #
def _db_path() -> Path:
    path = Path(settings.cache_dir) / "answer_cache.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect() -> sqlite3.Connection:
    """单连接 + 线程锁：问答是单进程，SQLite 足够；连接按 cache_dir 变更重建（测试用）。"""
    global _CONN, _CONN_PATH
    path = str(_db_path())
    with _LOCK:
        if _CONN is not None and _CONN_PATH == path:
            return _CONN
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:  # pragma: no cover - 关闭失败不影响主流程
                pass
        conn = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS answer_cache (
                key         TEXT PRIMARY KEY,
                question    TEXT NOT NULL,
                payload     TEXT NOT NULL,
                hits        INTEGER NOT NULL DEFAULT 0,
                created_at  REAL NOT NULL,
                last_hit_at REAL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS query_expansion (
                question   TEXT PRIMARY KEY,
                variants   TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS question_frequency (
                scope        TEXT NOT NULL,
                question     TEXT NOT NULL,
                ask_count    INTEGER NOT NULL DEFAULT 0,
                first_asked  REAL NOT NULL,
                last_asked   REAL NOT NULL,
                promoted     INTEGER NOT NULL DEFAULT 0,
                bootstrapped INTEGER NOT NULL DEFAULT 0,
                vector       BLOB,
                dim          INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (scope, question)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_qfreq_scope_count "
            "ON question_frequency(scope, ask_count DESC)"
        )
        conn.commit()
        _CONN, _CONN_PATH = conn, path
        return conn


def reset_for_tests() -> None:
    """测试用：断开连接（下次调用按新路径重连）。"""
    global _CONN, _CONN_PATH
    with _LOCK:
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:
                pass
        _CONN, _CONN_PATH = None, None


# --------------------------------------------------------------------------- #
#  规范化与指纹
# --------------------------------------------------------------------------- #
def normalize_question(question: str) -> str:
    """去空白、去首尾标点：让「逾期会怎样？」与「逾期会怎样」落到同一条缓存。"""
    q = re.sub(r"\s+", " ", (question or "")).strip()
    return q.strip(_TRAILING_PUNCT)


def index_fingerprint(db: Session) -> str:
    """知识库索引指纹：文档/切片/已发布知识点的规模 + 最新更新时间。

    入库、删除、重新解析都会改变它；问答时约 3 次 COUNT，实测 < 3ms。
    """
    from app.models.chunk import DocumentChunk
    from app.models.document import Document
    from app.models.knowledge_point import KnowledgePoint

    doc_n, doc_ts = db.execute(
        select(func.count(), func.max(Document.updated_at)).where(Document.status == "ready")
    ).one()
    chunk_n = db.scalar(select(func.count()).select_from(DocumentChunk)) or 0
    kp_n = db.scalar(
        select(func.count())
        .select_from(KnowledgePoint)
        .where(KnowledgePoint.status == "published")
    ) or 0
    raw = f"{doc_n}|{doc_ts}|{chunk_n}|{kp_n}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def make_key(
    *,
    question: str,
    kb_ids: Optional[List[int]],
    mode: Optional[str],
    categories: Optional[List[str]],
    timeliness: Optional[str],
    top_k: int,
    fingerprint: str,
    prompt_version: str,
    model: str,
) -> str:
    """缓存键：同一问题在「同库 / 同参数 / 同版本 / 同模型」下唯一。"""
    material = {
        "q": normalize_question(question),
        "kb": sorted(int(x) for x in (kb_ids or [])),
        "mode": mode or "hybrid",
        "cat": sorted(str(x) for x in (categories or [])),
        "tl": timeliness or "",
        "top_k": int(top_k),
        # 检索链路版本：路由/过滤逻辑变更时递增，避免复用旧答案
        "ret": 2,
        "idx": fingerprint,
        "prompt": prompt_version,
        "model": model,
    }
    raw = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def make_scope(
    *,
    kb_ids: Optional[List[int]],
    mode: Optional[str],
    categories: Optional[List[str]],
    timeliness: Optional[str],
    top_k: int,
    fingerprint: str,
    prompt_version: str,
    model: str,
) -> str:
    """语义缓存的 scope：与 ``make_key`` 同源，但不含问题本身。

    语义相似只在同 scope 内生效——换库、换检索模式/参数、换 Prompt 版本、换模型、
    或知识库重新入库（指纹变）都会落到新 scope，避免把 A 场景的答案套到 B 场景。
    """
    material = {
        "kb": sorted(int(x) for x in (kb_ids or [])),
        "mode": mode or "hybrid",
        "cat": sorted(str(x) for x in (categories or [])),
        "tl": timeliness or "",
        "top_k": int(top_k),
        "idx": fingerprint,
        "prompt": prompt_version,
        "model": model,
    }
    raw = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(("scope:" + raw).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
#  答案缓存
# --------------------------------------------------------------------------- #
def get_answer(key: str) -> Optional[Dict[str, Any]]:
    """命中返回 payload；过期/不存在返回 None。"""
    if not settings.answer_cache_enabled:
        return None
    ttl = settings.answer_cache_ttl_hours * 3600
    now = time.time()
    conn = _connect()
    with _LOCK:
        row = conn.execute(
            "SELECT payload, created_at FROM answer_cache WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        payload, created_at = row
        if ttl > 0 and now - float(created_at) > ttl:
            conn.execute("DELETE FROM answer_cache WHERE key = ?", (key,))
            conn.commit()
            return None
        conn.execute(
            "UPDATE answer_cache SET hits = hits + 1, last_hit_at = ? WHERE key = ?",
            (now, key),
        )
        conn.commit()
    try:
        return json.loads(payload)
    except (TypeError, ValueError):  # pragma: no cover - 损坏条目按未命中处理
        logger.warning("答案缓存条目损坏，已忽略: {}", key[:12])
        return None


def put_answer(key: str, question: str, payload: Dict[str, Any]) -> None:
    """写入/覆盖一条答案缓存，并按上限淘汰最久未命中的条目。"""
    if not settings.answer_cache_enabled:
        return
    now = time.time()
    conn = _connect()
    with _LOCK:
        conn.execute(
            """INSERT INTO answer_cache (key, question, payload, hits, created_at, last_hit_at)
               VALUES (?, ?, ?, 0, ?, NULL)
               ON CONFLICT(key) DO UPDATE SET
                 payload = excluded.payload, created_at = excluded.created_at""",
            (key, normalize_question(question), json.dumps(payload, ensure_ascii=False), now),
        )
        limit = max(1, int(settings.answer_cache_max_entries))
        total = conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0]
        if total > limit:
            # LFU-LRU 复合淘汰：优先淘汰命中次数最少且最久未访问的冷条目，保护高频热点
            conn.execute(
                """DELETE FROM answer_cache WHERE key IN (
                     SELECT key FROM answer_cache
                     ORDER BY hits ASC, COALESCE(last_hit_at, created_at) ASC LIMIT ?)""",
                (total - limit,),
            )
        conn.commit()


# --------------------------------------------------------------------------- #
#  L0 频次准入控制（借鉴 W-TinyLFU：历史累计提问达阈值才晋升热缓存）
# --------------------------------------------------------------------------- #
_DIGITS_RE = re.compile(r"\d+(?:\.\d+)?%?")


def _same_numbers(a: str, b: str) -> bool:
    da = frozenset(_DIGITS_RE.findall(a or ""))
    db = frozenset(_DIGITS_RE.findall(b or ""))
    return not (da and db and da != db)


def _norm_vec(vector: Any) -> Optional[np.ndarray]:
    if vector is None:
        return None
    arr = np.asarray(vector, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return None
    norm = float(np.linalg.norm(arr))
    if norm <= 0:
        return None
    return (arr / norm).astype(np.float32)


def _count_history_asks(db: Optional[Session], norm_q: str) -> int:
    """回填 MySQL 历史记录中该问题的出现次数（滑动窗口内，毫秒级）。"""
    if db is None or not norm_q:
        return 0
    try:
        from app.models.qa import QAMessage

        candidates = list({norm_q, f"{norm_q}？", f"{norm_q}?", f"{norm_q}。"})
        stmt = select(func.count()).select_from(QAMessage).where(
            QAMessage.role == "user",
            QAMessage.content.in_(candidates),
        )
        days = int(getattr(settings, "answer_cache_window_days", 30) or 0)
        if days > 0:
            cutoff = datetime.now() - timedelta(days=days)
            stmt = stmt.where(QAMessage.created_at >= cutoff)
        return int(db.scalar(stmt) or 0)
    except Exception as exc:  # pragma: no cover - 历史回填失败不阻断问答
        logger.debug("频次准入历史回填跳过: {}", exc)
        return 0


def record_question_ask(
    scope: str,
    question: str,
    *,
    db: Optional[Session] = None,
    vector: Optional[Any] = None,
    increment: int = 1,
) -> Dict[str, Any]:
    """记录一次提问频次并返回准入判定状态。

    - 支持滑动时间窗口（超出窗口未再提问自动重置计数）；
    - 支持首次回填 MySQL 历史记录次数（已有老高频问题不需从 0 计数）；
    - 支持高相似度语义归并计数（余弦 ≥ answer_cache_freq_merge_threshold 且数字一致）。
    """
    norm_q = normalize_question(question)
    min_hits = max(1, int(getattr(settings, "answer_cache_min_hits", 3) or 1))
    if not scope or not norm_q:
        return {
            "question": norm_q,
            "ask_count": 0,
            "threshold": min_hits,
            "eligible": False,
            "promoted": False,
        }

    now = time.time()
    window_days = int(getattr(settings, "answer_cache_window_days", 30) or 0)
    window_s = window_days * 86400 if window_days > 0 else 0
    vec_arr = _norm_vec(vector)
    merge_floor = float(getattr(settings, "answer_cache_freq_merge_threshold", 0.88) or 0.88)

    conn = _connect()
    with _LOCK:
        row = conn.execute(
            """SELECT question, ask_count, first_asked, last_asked, promoted, bootstrapped
               FROM question_frequency WHERE scope = ? AND question = ?""",
            (scope, norm_q),
        ).fetchone()

        # 精确未找到时，尝试按高相似度语义归并到同 scope 已有热点簇
        canonical_q = norm_q
        if row is None and vec_arr is not None and merge_floor > 0:
            candidates = conn.execute(
                """SELECT question, ask_count, first_asked, last_asked, promoted, bootstrapped, vector, dim
                   FROM question_frequency
                   WHERE scope = ? AND vector IS NOT NULL AND dim = ?""",
                (scope, int(vec_arr.size)),
            ).fetchall()
            best_sim = -1.0
            best_row = None
            for cand in candidates:
                c_q, c_cnt, c_first, c_last, c_prom, c_boot, c_blob, _c_dim = cand
                if window_s > 0 and now - float(c_last) > window_s:
                    continue
                if settings.answer_cache_semantic_number_guard and not _same_numbers(norm_q, c_q):
                    continue
                c_vec = np.frombuffer(c_blob, dtype=np.float32)
                if c_vec.size != vec_arr.size:
                    continue
                sim = float(np.dot(c_vec, vec_arr))
                if sim >= merge_floor and sim > best_sim:
                    best_sim = sim
                    best_row = (c_q, c_cnt, c_first, c_last, c_prom, c_boot)
            if best_row is not None:
                row = best_row
                canonical_q = best_row[0]

        if row is None:
            history_count = _count_history_asks(db, norm_q)
            ask_count = max(int(increment), history_count)
            promoted = 0
            conn.execute(
                """INSERT INTO question_frequency
                   (scope, question, ask_count, first_asked, last_asked, promoted, bootstrapped, vector, dim)
                   VALUES (?, ?, ?, ?, ?, 0, 1, ?, ?)""",
                (
                    scope,
                    canonical_q,
                    ask_count,
                    now,
                    now,
                    vec_arr.tobytes() if vec_arr is not None else None,
                    int(vec_arr.size) if vec_arr is not None else 0,
                ),
            )
        else:
            c_q, old_count, first_asked, last_asked, promoted, bootstrapped = row
            if window_s > 0 and now - float(last_asked) > window_s:
                old_count = 0
                first_asked = now
                promoted = 0
                bootstrapped = 0
            if not bootstrapped:
                history_count = _count_history_asks(db, c_q)
                ask_count = max(int(old_count) + int(increment), history_count)
            else:
                ask_count = int(old_count) + int(increment)
            if vec_arr is not None:
                conn.execute(
                    """UPDATE question_frequency
                       SET ask_count = ?, first_asked = ?, last_asked = ?, promoted = ?,
                           bootstrapped = 1, vector = COALESCE(vector, ?),
                           dim = CASE WHEN dim > 0 THEN dim ELSE ? END
                       WHERE scope = ? AND question = ?""",
                    (
                        ask_count,
                        first_asked,
                        now,
                        promoted,
                        vec_arr.tobytes(),
                        int(vec_arr.size),
                        scope,
                        c_q,
                    ),
                )
            else:
                conn.execute(
                    """UPDATE question_frequency
                       SET ask_count = ?, first_asked = ?, last_asked = ?, promoted = ?, bootstrapped = 1
                       WHERE scope = ? AND question = ?""",
                    (ask_count, first_asked, now, promoted, scope, c_q),
                )
        conn.commit()

    return {
        "question": canonical_q,
        "ask_count": int(ask_count),
        "threshold": min_hits,
        "eligible": int(ask_count) >= min_hits,
        "promoted": bool(promoted),
    }


def should_admit(
    *,
    ask_count: int,
    answer_type: str,
    confidence: Optional[float],
) -> Tuple[bool, str]:
    """L0 准入双闸门：频次达标 + 答案质量达标（非拒答/非报错 + 可信度达下限）。"""
    if not settings.answer_cache_enabled:
        return False, "disabled"
    if answer_type != "answered":
        return False, f"answer_type:{answer_type}"
    min_conf = float(getattr(settings, "answer_cache_min_confidence", 0.60) or 0.0)
    if min_conf > 0 and (confidence is None or float(confidence) < min_conf):
        return False, "low_confidence"
    min_hits = max(1, int(getattr(settings, "answer_cache_min_hits", 3) or 1))
    if int(ask_count) < min_hits:
        return False, "below_min_hits"
    return True, "admitted"


def mark_promoted(scope: str, question: str) -> None:
    norm_q = normalize_question(question)
    if not scope or not norm_q:
        return
    conn = _connect()
    with _LOCK:
        conn.execute(
            "UPDATE question_frequency SET promoted = 1 WHERE scope = ? AND question = ?",
            (scope, norm_q),
        )
        conn.commit()


def invalidate_question(question: str) -> Dict[str, int]:
    """按问题失效精确缓存并重置其热点晋升状态（供负反馈联动/管理员手动清理）。"""
    norm_q = normalize_question(question)
    if not norm_q:
        return {"answers_deleted": 0, "frequency_reset": 0}
    conn = _connect()
    with _LOCK:
        cur1 = conn.execute("DELETE FROM answer_cache WHERE question = ?", (norm_q,))
        cur2 = conn.execute(
            "UPDATE question_frequency SET promoted = 0, ask_count = 0 WHERE question = ?",
            (norm_q,),
        )
        conn.commit()
    return {
        "answers_deleted": int(cur1.rowcount or 0),
        "frequency_reset": int(cur2.rowcount or 0),
    }


def clear_answers(include_frequency: bool = False) -> Dict[str, int]:
    """清空精确答案缓存（可选同步清空频次表）。"""
    conn = _connect()
    with _LOCK:
        ans = conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0]
        conn.execute("DELETE FROM answer_cache")
        freq = 0
        if include_frequency:
            freq = conn.execute("SELECT COUNT(*) FROM question_frequency").fetchone()[0]
            conn.execute("DELETE FROM question_frequency")
        else:
            conn.execute("UPDATE question_frequency SET promoted = 0")
        conn.commit()
    return {"answers_deleted": int(ans), "frequency_deleted": int(freq)}


def invalidate_on_kb_change(reason: str = "") -> Dict[str, int]:
    """文档/知识点变更时联动清理旧问答答案缓存（保留 L0 高频问题统计）。"""
    from app.rag import semantic_cache

    exact_deleted = 0
    semantic_deleted = 0
    try:
        res = clear_answers(include_frequency=False)
        exact_deleted = int(res.get("answers_deleted", 0))
    except Exception as exc:
        logger.debug("知识库变更清理精确缓存失败({}): {}", reason, exc)
    try:
        semantic_deleted = int(semantic_cache.clear() or 0)
    except Exception as exc:
        logger.debug("知识库变更清理语义缓存失败({}): {}", reason, exc)
    if exact_deleted or semantic_deleted:
        logger.info(
            "知识库变更触发问答缓存失效({})：exact={} semantic={}",
            reason or "kb_change",
            exact_deleted,
            semantic_deleted,
        )
    return {"exact_deleted": exact_deleted, "semantic_deleted": semantic_deleted}


def stats() -> Dict[str, int]:
    """缓存规模（健康检查 / 报告用）。"""
    conn = _connect()
    with _LOCK:
        answers = conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0]
        expansions = conn.execute("SELECT COUNT(*) FROM query_expansion").fetchone()[0]
        tracked = conn.execute("SELECT COUNT(*) FROM question_frequency").fetchone()[0]
        promoted = conn.execute(
            "SELECT COUNT(*) FROM question_frequency WHERE promoted = 1"
        ).fetchone()[0]
    return {
        "answers": int(answers),
        "expansions": int(expansions),
        "tracked_questions": int(tracked),
        "promoted_hot_questions": int(promoted),
    }


def hot_stats(top_n: int = 10) -> Dict[str, Any]:
    """热点缓存详细统计（供管理员观测接口使用）。"""
    conn = _connect()
    with _LOCK:
        answers = conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0]
        total_exact_hits = conn.execute(
            "SELECT COALESCE(SUM(hits), 0) FROM answer_cache"
        ).fetchone()[0]
        tracked = conn.execute("SELECT COUNT(*) FROM question_frequency").fetchone()[0]
        promoted = conn.execute(
            "SELECT COUNT(*) FROM question_frequency WHERE promoted = 1"
        ).fetchone()[0]
        rows = conn.execute(
            """SELECT question, SUM(ask_count) AS total_asks, MAX(promoted) AS is_promoted,
                      MAX(last_asked) AS last_ts
               FROM question_frequency
               GROUP BY question
               ORDER BY total_asks DESC, last_ts DESC
               LIMIT ?""",
            (max(1, min(int(top_n), 50)),),
        ).fetchall()
    top_questions = [
        {
            "question": r[0],
            "ask_count": int(r[1]),
            "promoted": bool(r[2]),
            "last_asked_at": datetime.fromtimestamp(float(r[3])).strftime("%Y-%m-%d %H:%M:%S")
            if r[3]
            else None,
        }
        for r in rows
    ]
    return {
        "enabled": bool(settings.answer_cache_enabled),
        "min_hits": max(1, int(getattr(settings, "answer_cache_min_hits", 3) or 1)),
        "window_days": int(getattr(settings, "answer_cache_window_days", 30) or 0),
        "min_confidence": float(getattr(settings, "answer_cache_min_confidence", 0.60) or 0.0),
        "invalidate_on_dislike": bool(
            getattr(settings, "answer_cache_invalidate_on_dislike", True)
        ),
        "exact_entries": int(answers),
        "exact_hits": int(total_exact_hits),
        "tracked_questions": int(tracked),
        "promoted_hot_questions": int(promoted),
        "top_questions": top_questions,
    }


# --------------------------------------------------------------------------- #
#  检索式扩展缓存（持久化）
# --------------------------------------------------------------------------- #
def expansion_get(question: str) -> Optional[List[str]]:
    q = normalize_question(question)
    if not q:
        return None
    ttl = settings.query_expansion_cache_ttl_hours * 3600
    conn = _connect()
    with _LOCK:
        row = conn.execute(
            "SELECT variants, created_at FROM query_expansion WHERE question = ?", (q,)
        ).fetchone()
    if row is None:
        return None
    variants, created_at = row
    if ttl > 0 and time.time() - float(created_at) > ttl:
        return None
    try:
        data = json.loads(variants)
    except (TypeError, ValueError):
        return None
    return [str(x) for x in data] if isinstance(data, list) else None


def expansion_put(question: str, variants: List[str]) -> None:
    q = normalize_question(question)
    if not q or not variants:
        return
    conn = _connect()
    with _LOCK:
        conn.execute(
            """INSERT INTO query_expansion (question, variants, created_at) VALUES (?, ?, ?)
               ON CONFLICT(question) DO UPDATE SET
                 variants = excluded.variants, created_at = excluded.created_at""",
            (q, json.dumps(variants, ensure_ascii=False), time.time()),
        )
        conn.commit()
