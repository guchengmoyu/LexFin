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
from pathlib import Path
from typing import Any, Dict, List, Optional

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
            conn.execute(
                """DELETE FROM answer_cache WHERE key IN (
                     SELECT key FROM answer_cache
                     ORDER BY COALESCE(last_hit_at, created_at) ASC LIMIT ?)""",
                (total - limit,),
            )
        conn.commit()


def stats() -> Dict[str, int]:
    """缓存规模（健康检查 / 报告用）。"""
    conn = _connect()
    with _LOCK:
        answers = conn.execute("SELECT COUNT(*) FROM answer_cache").fetchone()[0]
        expansions = conn.execute("SELECT COUNT(*) FROM query_expansion").fetchone()[0]
    return {"answers": int(answers), "expansions": int(expansions)}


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
