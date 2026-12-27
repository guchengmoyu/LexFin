"""相似问题语义缓存（semantic answer cache）。

背景（2026-12）：原答案缓存是**精确键**匹配（问题规范化后哈希），只有逐字相同的问题
才命中；用户换个说法（「逾期会怎样」→「逾期有什么后果」）就得重新检索 + 生成。
本模块在精确键之外再加一层**语义命中**：把问题编码成向量，在同一 scope 内找余弦相似度
最高且不低于阈值的缓存条目，命中后直接回放答案。

开源方案对照（都做成可切换后端，便于控制变量实验）：

==================  ============================================================  ==========
后端                做法                                                          依赖
==================  ============================================================  ==========
``sqlite``          自研：SQLite 存向量 + 进程内矩阵检索（默认，零新依赖）          无
``faiss``           FAISS IndexFlatIP 做近邻，SQLite 只存 payload（GPTCache 路线）  faiss-cpu
``milvus``          复用项目 Milvus，独立集合 answer_semantic_cache                  pymilvus
``gptcache``        zilliztech/GPTCache 官方库（embedding func 用本地 bge）         gptcache
``redis``           RedisVL ``SemanticCache``（COSINE 距离阈值）                    redisvl + Redis
``langchain``       langchain_community ``RedisSemanticCache``                      langchain-community
==================  ============================================================  ==========

约束与口径：
- **scope 隔离**：库范围、检索模式、分类、时效、top_k、Prompt 版本、模型、索引指纹
  任一不同即不同 scope，语义相似只在同 scope 内生效（复用 ``cache.make_scope``）。
- 阈值是**余弦相似度下限**（bge 向量已归一化，dot 即余弦），默认 0.93；
  Redis 系后端的 distance = 1 - cosine，内部自动换算。
- 配置的后端未安装/连不上时自动降级 ``sqlite`` 并记一条 warning，不阻断问答。
- 只缓存自包含问题（与精确缓存同一判定），拒答答案默认不入库
  （``answer_cache_semantic_cache_refusals``）。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from loguru import logger

from app.core.config import settings

_LOCK = threading.Lock()
_CONN: Optional[sqlite3.Connection] = None
_CONN_PATH: Optional[str] = None

# 进程内统计（报告/健康检查用；不持久化）
_STATS = {"hits": 0, "misses": 0, "errors": 0, "guard_rejects": 0, "scores": 0.0, "hits_by_backend": {}}


@dataclass(frozen=True)
class SemanticHit:
    """一次语义命中：payload 与精确缓存同构，score 为余弦相似度。"""

    payload: Dict[str, Any]
    score: float
    matched_question: str
    backend: str
    entry_id: Any = None


# --------------------------------------------------------------------------- #
#  向量工具
# --------------------------------------------------------------------------- #
def _normalize(vector: Any) -> np.ndarray:
    arr = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm <= 0:  # pragma: no cover - bge 不会产出零向量，防御性处理
        return arr
    return (arr / norm).astype(np.float32)


def _to_blob(arr: np.ndarray) -> bytes:
    return arr.astype(np.float32).tobytes()


def _from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


# 数字护栏：金融问答里「100%」「80%」「30 天」是区分问题的关键实体。
# 两个问题都带数字且数字集合不同 → 视为不同问题，即使向量很像也不回放
# （例：「流动性覆盖率不得低于多少」vs「流动性覆盖率跌破 80% 怎么办」）。
_DIGITS = re.compile(r"\d+(?:\.\d+)?%?")


def _digit_set(text: str) -> frozenset:
    return frozenset(_DIGITS.findall(text or ""))


def same_numbers(a: str, b: str) -> bool:
    da, db = _digit_set(a), _digit_set(b)
    return not (da and db and da != db)


# --------------------------------------------------------------------------- #
#  存储层（SQLite：向量 + payload 同库，供 sqlite / faiss 后端共用）
# --------------------------------------------------------------------------- #
def _db_path() -> Path:
    path = Path(settings.cache_dir) / "answer_cache.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect() -> sqlite3.Connection:
    global _CONN, _CONN_PATH
    path = str(_db_path())
    with _LOCK:
        if _CONN is not None and _CONN_PATH == path:
            return _CONN
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:  # pragma: no cover
                pass
        conn = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS semantic_cache (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                scope       TEXT NOT NULL,
                question    TEXT NOT NULL,
                payload     TEXT NOT NULL,
                vector      BLOB NOT NULL,
                dim         INTEGER NOT NULL,
                hits        INTEGER NOT NULL DEFAULT 0,
                created_at  REAL NOT NULL,
                last_hit_at REAL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_semantic_scope ON semantic_cache(scope)")
        conn.commit()
        _CONN, _CONN_PATH = conn, path
        return conn


def reset_for_tests() -> None:
    """测试用：断开连接、清空进程内索引、统计与后端解析状态。"""
    global _CONN, _CONN_PATH, _BACKEND
    with _LOCK:
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:
                pass
        _CONN, _CONN_PATH = None, None
        _ROW_INDEX.clear()
        _BACKEND = None
        _RESOLVED.update({"name": "", "requested": "", "reason": ""})
        _STATS.update(
            {"hits": 0, "misses": 0, "errors": 0, "guard_rejects": 0, "scores": 0.0, "hits_by_backend": {}}
        )


def _ttl_seconds() -> int:
    return max(0, int(settings.answer_cache_ttl_hours)) * 3600


def _limit() -> int:
    return max(1, int(settings.answer_cache_semantic_max_entries))


# 进程内矩阵索引：scope -> (count, max_id, ids, mat, questions)
_ROW_INDEX: Dict[str, Tuple[int, int, List[int], np.ndarray, List[str]]] = {}
_ROW_INDEX_MAX = 8


def _load_scope(scope: str) -> Tuple[List[int], np.ndarray, List[str]]:
    """把某 scope 的未过期向量读进内存（按 (条数, 最大 id) 判失效）。"""
    conn = _connect()
    with _LOCK:
        count, max_id = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(id), 0) FROM semantic_cache WHERE scope = ?",
            (scope,),
        ).fetchone()
        cached = _ROW_INDEX.get(scope)
        if cached is not None and cached[0] == count and cached[1] == max_id:
            return cached[2], cached[3], cached[4]
        ttl = _ttl_seconds()
        sql = "SELECT id, question, vector FROM semantic_cache WHERE scope = ?"
        params: List[Any] = [scope]
        if ttl > 0:
            sql += " AND created_at >= ?"
            params.append(time.time() - ttl)
        rows = conn.execute(sql, params).fetchall()
    if not rows:
        empty = np.zeros((0, 0), dtype=np.float32)
        _remember(scope, (count, max_id, [], empty, []))
        return [], empty, []
    ids = [int(r[0]) for r in rows]
    questions = [str(r[1]) for r in rows]
    mat = np.vstack([_from_blob(r[2]) for r in rows]).astype(np.float32)
    _remember(scope, (count, max_id, ids, mat, questions))
    return ids, mat, questions


def _remember(scope: str, entry: Tuple[int, int, List[int], np.ndarray, List[str]]) -> None:
    with _LOCK:
        if len(_ROW_INDEX) >= _ROW_INDEX_MAX and scope not in _ROW_INDEX:
            _ROW_INDEX.pop(next(iter(_ROW_INDEX)))
        _ROW_INDEX[scope] = entry


# --------------------------------------------------------------------------- #
#  后端实现
# --------------------------------------------------------------------------- #
class _BaseBackend:
    name = "base"

    def available(self) -> Tuple[bool, str]:
        return True, ""

    def has_entries(self, scope: str) -> bool:
        return self.count(scope) > 0

    def lookup(
        self, scope: str, question: str, vector: np.ndarray, floor: float
    ) -> Optional[SemanticHit]:
        """按向量检索；文本型后端（gptcache/redis/langchain）用 question 自行编码。

        floor 是调用方给定的相似度下限（默认配置阈值；开启 LLM 复核时会调低）。
        """
        raise NotImplementedError

    def put(self, scope: str, question: str, vector: np.ndarray, payload: Dict[str, Any]) -> None:
        raise NotImplementedError

    def count(self, scope: Optional[str] = None) -> int:
        conn = _connect()
        with _LOCK:
            if scope is None:
                return int(conn.execute("SELECT COUNT(*) FROM semantic_cache").fetchone()[0])
            return int(
                conn.execute("SELECT COUNT(*) FROM semantic_cache WHERE scope = ?", (scope,)).fetchone()[0]
            )

    def delete_by_question(self, question: str) -> int:
        conn = _connect()
        with _LOCK:
            cur = conn.execute("DELETE FROM semantic_cache WHERE question = ?", (question,))
            conn.commit()
            _ROW_INDEX.clear()
        return int(cur.rowcount or 0)

    def clear(self) -> int:
        conn = _connect()
        with _LOCK:
            n = conn.execute("SELECT COUNT(*) FROM semantic_cache").fetchone()[0]
            conn.execute("DELETE FROM semantic_cache")
            conn.commit()
            _ROW_INDEX.clear()
        return int(n)


class _SQLiteBackend(_BaseBackend):
    """自研实现：SQLite 持久化 + numpy 矩阵内积（向量已归一化，dot=cosine）。"""

    name = "sqlite"

    def lookup(
        self, scope: str, question: str, vector: np.ndarray, floor: float
    ) -> Optional[SemanticHit]:
        ids, mat, questions = _load_scope(scope)
        if not ids:
            return None
        sims = mat @ vector
        best = int(np.argmax(sims))
        score = float(sims[best])
        if score < floor:
            return None
        conn = _connect()
        with _LOCK:
            row = conn.execute(
                "SELECT payload FROM semantic_cache WHERE id = ?", (ids[best],)
            ).fetchone()
            if row is None:  # 并发删除
                return None
            conn.execute(
                "UPDATE semantic_cache SET hits = hits + 1, last_hit_at = ? WHERE id = ?",
                (time.time(), ids[best]),
            )
            conn.commit()
        try:
            payload = json.loads(row[0])
        except (TypeError, ValueError):  # pragma: no cover
            return None
        return SemanticHit(payload, score, questions[best], self.name, ids[best])

    def put(self, scope: str, question: str, vector: np.ndarray, payload: Dict[str, Any]) -> None:
        conn = _connect()
        with _LOCK:
            # 同 scope + question 覆盖旧条目，避免重复写入
            conn.execute(
                "DELETE FROM semantic_cache WHERE scope = ? AND question = ?",
                (scope, question[:500]),
            )
            conn.execute(
                """INSERT INTO semantic_cache (scope, question, payload, vector, dim, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    scope,
                    question[:500],
                    json.dumps(payload, ensure_ascii=False),
                    _to_blob(vector),
                    int(vector.shape[0]),
                    time.time(),
                ),
            )
            total = conn.execute("SELECT COUNT(*) FROM semantic_cache").fetchone()[0]
            limit = _limit()
            if total > limit:
                # LFU-LRU 复合淘汰：优先淘汰低频且最久未命中的冷条目
                conn.execute(
                    """DELETE FROM semantic_cache WHERE id IN (
                         SELECT id FROM semantic_cache
                         ORDER BY hits ASC, COALESCE(last_hit_at, created_at) ASC LIMIT ?)""",
                    (total - limit,),
                )
            conn.commit()
        _ROW_INDEX.pop(scope, None)  # 下次 lookup 重建


class _FaissBackend(_SQLiteBackend):
    """FAISS 近邻（IndexFlatIP）+ SQLite 只存 payload，对应 GPTCache 的向量库路线。"""

    name = "faiss"

    def __init__(self) -> None:
        self._index: Dict[str, Any] = {}
        self._ids: Dict[str, List[int]] = {}
        self._questions: Dict[str, List[str]] = {}

    def available(self) -> Tuple[bool, str]:
        try:
            import faiss  # noqa: F401
        except Exception as exc:
            return False, f"faiss 未安装（{exc.__class__.__name__}）"
        return True, ""

    def _build(self, scope: str) -> None:
        import faiss

        ids, mat, questions = _load_scope(scope)
        self._ids[scope], self._questions[scope] = ids, questions
        if not ids:
            self._index.pop(scope, None)
            return
        index = faiss.IndexFlatIP(mat.shape[1])
        index.add(mat)
        self._index[scope] = index

    def lookup(
        self, scope: str, question: str, vector: np.ndarray, floor: float
    ) -> Optional[SemanticHit]:
        if scope not in self._index or len(self._ids.get(scope, [])) != self.count(scope):
            self._build(scope)
        index = self._index.get(scope)
        if index is None or index.ntotal == 0:
            return None
        scores, idx = index.search(vector.reshape(1, -1), 1)
        score = float(scores[0][0])
        if score < floor:
            return None
        i = int(idx[0][0])
        entry_id = self._ids[scope][i]
        conn = _connect()
        with _LOCK:
            row = conn.execute(
                "SELECT payload FROM semantic_cache WHERE id = ?", (entry_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE semantic_cache SET hits = hits + 1, last_hit_at = ? WHERE id = ?",
                (time.time(), entry_id),
            )
            conn.commit()
        try:
            payload = json.loads(row[0])
        except (TypeError, ValueError):  # pragma: no cover
            return None
        return SemanticHit(payload, score, self._questions[scope][i], self.name, entry_id)

    def put(self, scope: str, question: str, vector: np.ndarray, payload: Dict[str, Any]) -> None:
        super().put(scope, question, vector, payload)
        self._build(scope)

    def delete_by_question(self, question: str) -> int:
        conn = _connect()
        with _LOCK:
            cur = conn.execute("DELETE FROM semantic_cache WHERE question = ?", (question,))
            conn.commit()
            _ROW_INDEX.clear()
        return int(cur.rowcount or 0)

    def clear(self) -> int:
        n = super().clear()
        self._index.clear(), self._ids.clear(), self._questions.clear()
        return n


class _MilvusBackend(_BaseBackend):
    """复用项目 Milvus：独立集合 answer_semantic_cache，FLAT + IP（向量归一化）。"""

    name = "milvus"
    COLLECTION = "answer_semantic_cache"

    def __init__(self) -> None:
        self._client = None

    def available(self) -> Tuple[bool, str]:
        try:
            from pymilvus import MilvusClient

            self._client = MilvusClient(
                uri=f"http://{settings.milvus_host}:{settings.milvus_port}", timeout=5
            )
            self._ensure_collection()
            return True, ""
        except Exception as exc:
            self._client = None
            return False, f"Milvus 不可用（{exc.__class__.__name__}: {exc}）"

    def _ensure_collection(self) -> None:
        from pymilvus import DataType

        client = self._client
        index_params = client.prepare_index_params()
        index_params.add_index(
            field_name="vector",
            index_type="FLAT",
            metric_type="IP",
            params={},
            index_name="vector_idx",
        )
        if client.has_collection(self.COLLECTION):
            # 上次可能在建索引前中断：没有索引就补建，否则 load 会报 index not found
            if not client.list_indexes(self.COLLECTION):
                client.create_index(self.COLLECTION, index_params)
            client.load_collection(self.COLLECTION)
            return
        schema = client.create_schema(auto_id=True, enable_dynamic_field=False)
        schema.add_field("id", DataType.INT64, is_primary=True)
        schema.add_field("scope", DataType.VARCHAR, max_length=64)
        schema.add_field("question", DataType.VARCHAR, max_length=1024)
        schema.add_field("payload", DataType.VARCHAR, max_length=60000)
        schema.add_field("vector", DataType.FLOAT_VECTOR, dim=int(settings.embedding_dim))
        # MilvusClient.create_index 的第二个位置参数是 index_params，不能把字段名放上去；
        # 建索引与建集合分成两步，索引没建好就 load 会报 code=700 index not found。
        client.create_collection(self.COLLECTION, schema=schema)
        client.create_index(self.COLLECTION, index_params)
        client.load_collection(self.COLLECTION)

    def has_entries(self, scope: str) -> bool:
        return self.count(scope) > 0

    def count(self, scope: Optional[str] = None) -> int:
        expr = f'scope == "{scope}"' if scope else ""
        rows = self._client.query(self.COLLECTION, filter=expr, output_fields=["count(*)"])
        return int(rows[0].get("count(*)", 0)) if rows else 0

    def lookup(
        self, scope: str, question: str, vector: np.ndarray, floor: float
    ) -> Optional[SemanticHit]:
        rows = self._client.search(
            self.COLLECTION,
            data=[vector.tolist()],
            anns_field="vector",
            search_params={"metric_type": "IP", "params": {}},
            limit=max(1, int(settings.answer_cache_semantic_top_k)),
            filter=f'scope == "{scope}"',
            output_fields=["question", "payload"],
        )
        if not rows or not rows[0]:
            return None
        top = rows[0][0]
        score = float(top["distance"])
        if score < floor:
            return None
        entity = top.get("entity") or {}
        try:
            payload = json.loads(entity.get("payload") or "{}")
        except (TypeError, ValueError):  # pragma: no cover
            return None
        return SemanticHit(
            payload, score, str(entity.get("question") or ""), self.name, top.get("id")
        )

    def put(self, scope: str, question: str, vector: np.ndarray, payload: Dict[str, Any]) -> None:
        self._client.insert(
            self.COLLECTION,
            [
                {
                    "scope": scope,
                    "question": question[:1000],
                    "payload": json.dumps(payload, ensure_ascii=False)[:60000],
                    "vector": vector.tolist(),
                }
            ],
        )

    def delete_by_question(self, question: str) -> int:
        conn = _connect()
        with _LOCK:
            cur = conn.execute("DELETE FROM semantic_cache WHERE question = ?", (question,))
            conn.commit()
            _ROW_INDEX.clear()
        return int(cur.rowcount or 0)

    def clear(self) -> int:
        n = self.count()
        self._client.delete(self.COLLECTION, filter='scope != ""')
        return n


class _GPTCacheBackend(_BaseBackend):
    """zilliztech/GPTCache：官方语义缓存库（sqlite 存标量 + faiss 存向量）。

    这里直接用它的 DataManager（``save`` / ``search`` / ``get_scalar_data``），
    不经过 ``Cache.init`` 的 adapter 层：向量由本项目统一计算（bge 同一空间），
    scope 校验放在存储值里。faiss 用的是 L2 距离且向量已归一化，cos = 1 - d/2。
    """

    name = "gptcache"

    def __init__(self) -> None:
        self._dm = None

    def available(self) -> Tuple[bool, str]:
        try:
            from gptcache.manager import manager_factory

            self._dm = manager_factory(
                "sqlite,faiss",
                data_dir=str(_db_path().parent / "gptcache"),
                max_size=_limit(),
                # 必须显式给维度，否则 faiss 建索引报 ParamError: dim=0
                vector_params={"dimension": int(settings.embedding_dim)},
            )
            return True, ""
        except Exception as exc:
            self._dm = None
            return False, f"gptcache 不可用（{exc.__class__.__name__}: {exc}）"

    def has_entries(self, scope: str) -> bool:
        return self._dm is not None  # GPTCache 不暴露按 scope 计数，交给 lookup 判定

    def count(self, scope: Optional[str] = None) -> int:
        return -1  # 未知：条目在 GPTCache 自己的 SQLite/FAISS 里

    def lookup(
        self, scope: str, question: str, vector: np.ndarray, floor: float
    ) -> Optional[SemanticHit]:
        if self._dm is None:
            return None
        res = self._dm.search(vector.tolist(), top_k=1)
        if not res:
            return None
        res_row = res[0]
        sim = 1.0 - float(res_row[0]) / 2.0
        if sim < floor:
            return None
        cache_data = self._dm.get_scalar_data(res_row)
        if cache_data is None or not cache_data.answers:
            return None
        raw = getattr(cache_data.answers[0], "answer", cache_data.answers[0])
        # GPTCache 会把 dict 拆成多条 Answer（answer='scope'/'question'/'payload'），
        # 所以写入时先 json.dumps 成字符串，读时再反序列化。
        try:
            value = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return None
        if not isinstance(value, dict) or value.get("scope") != scope:
            return None
        return SemanticHit(
            value.get("payload") or {},
            sim,
            str(value.get("question") or ""),
            self.name,
            res_row[1],
        )

    def put(self, scope: str, question: str, vector: np.ndarray, payload: Dict[str, Any]) -> None:
        if self._dm is None:
            return
        self._dm.save(
            question,
            json.dumps(
                {"scope": scope, "question": question, "payload": payload},
                ensure_ascii=False,
            ),
            vector.tolist(),
        )


# --------------------------------------------------------------------------- #
#  文本型后端共用：GPTCache/Redis 只按 prompt 文本检索，scope 写进存储值里校验
# --------------------------------------------------------------------------- #
class _RedisBackend(_BaseBackend):
    """RedisVL ``SemanticCache``：Redis Stack 上的向量缓存，distance=1-cosine。"""

    name = "redis"
    CACHE_NAME = "finrag_semantic"

    def __init__(self) -> None:
        self._cache = None

    def available(self) -> Tuple[bool, str]:
        try:
            from redisvl.extensions.llmcache import SemanticCache

            self._cache = SemanticCache(
                name=self.CACHE_NAME,
                redis_url=settings.answer_cache_redis_url,
                distance_threshold=1.0 - float(settings.answer_cache_semantic_threshold),
            )
            self._cache.clear()  # 进程重启后旧数据仍在 Redis，留着也会被 scope 校验挡掉
            return True, ""
        except Exception as exc:
            self._cache = None
            return False, f"RedisVL 不可用（{exc.__class__.__name__}: {exc}）"

    def _entries(self) -> int:
        try:
            return int(len(self._cache._index.index._redis.keys("*")))  # noqa: SLF001
        except Exception:
            return -1

    def has_entries(self, scope: str) -> bool:
        return True  # Redis 里的条目无法按 scope 廉价计数，交给 lookup 判定

    def count(self, scope: Optional[str] = None) -> int:
        return -1  # 未知：条目在 Redis 里

    def lookup(
        self, scope: str, question: str, vector: np.ndarray, floor: float
    ) -> Optional[SemanticHit]:
        if not question or self._cache is None:
            return None
        hits = self._cache.check(prompt=question)
        if not hits:
            return None
        top = hits[0]
        distance = top.get("distance")
        score = 1.0 - float(distance) if distance is not None else 1.0
        if score < floor:
            return None
        try:
            record = json.loads(top.get("response") or "{}")
        except (TypeError, ValueError):
            return None
        if record.get("scope") != scope:
            return None
        return SemanticHit(record.get("payload") or {}, score, str(record.get("question") or ""), self.name)

    def put(self, scope: str, question: str, vector: np.ndarray, payload: Dict[str, Any]) -> None:
        if self._cache is None:
            return
        self._cache.store(
            prompt=question,
            response=json.dumps({"scope": scope, "question": question, "payload": payload}, ensure_ascii=False),
        )


class _LangChainBackend(_BaseBackend):
    """langchain_community 的 ``RedisSemanticCache``（LangChain 生态兼容层）。"""

    name = "langchain"

    def __init__(self) -> None:
        self._cache = None
        self._llm_string = "finrag-answer-cache"

    def available(self) -> Tuple[bool, str]:
        try:
            from langchain_community.cache import RedisSemanticCache

            from app.rag.embedder import encode_queries

            class _Embeddings:
                def embed_query(self, text: str) -> List[float]:
                    return [float(x) for x in encode_queries([text])[0]]

                def embed_documents(self, texts: List[str]) -> List[List[float]]:
                    return [[float(x) for x in v] for v in encode_queries(list(texts))]

            self._cache = RedisSemanticCache(
                redis_url=settings.answer_cache_redis_url,
                embedding=_Embeddings(),
                score_threshold=1.0 - float(settings.answer_cache_semantic_threshold),
            )
            return True, ""
        except Exception as exc:
            self._cache = None
            return False, f"langchain_community 不可用（{exc.__class__.__name__}: {exc}）"

    def has_entries(self, scope: str) -> bool:
        return True  # LangChain 存储不暴露按 scope 计数

    def count(self, scope: Optional[str] = None) -> int:
        return -1

    def lookup(
        self, scope: str, question: str, vector: np.ndarray, floor: float
    ) -> Optional[SemanticHit]:
        if not question or self._cache is None:
            return None
        found = self._cache.lookup(question, self._llm_string)
        if not found:
            return None
        raw = found[0] if isinstance(found, (list, tuple)) else found
        try:
            record = json.loads(raw if isinstance(raw, str) else json.dumps(raw))
        except (TypeError, ValueError):
            return None
        if not isinstance(record, dict) or record.get("scope") != scope:
            return None
        return SemanticHit(record.get("payload") or {}, 1.0, str(record.get("question") or ""), self.name)

    def put(self, scope: str, question: str, vector: np.ndarray, payload: Dict[str, Any]) -> None:
        if self._cache is None:
            return
        self._cache.update(
            question,
            self._llm_string,
            [json.dumps({"scope": scope, "question": question, "payload": payload}, ensure_ascii=False)],
        )


_BACKENDS = {
    "sqlite": _SQLiteBackend,
    "faiss": _FaissBackend,
    "milvus": _MilvusBackend,
    "gptcache": _GPTCacheBackend,
    "redis": _RedisBackend,
    "langchain": _LangChainBackend,
}

_BACKEND: Optional[_BaseBackend] = None
_RESOLVED = {"name": "", "requested": "", "reason": ""}


def _backend() -> Optional[_BaseBackend]:
    """按配置解析后端；不可用时降级 sqlite（只提示一次）。"""
    global _BACKEND
    if not settings.answer_cache_semantic_enabled:
        return None
    if _BACKEND is not None:
        return _BACKEND
    requested = (settings.answer_cache_semantic_backend or "sqlite").strip().lower()
    factory = _BACKENDS.get(requested)
    if factory is None:
        logger.warning("未知语义缓存后端 {}，降级 sqlite", requested)
        requested, factory = "sqlite", _SQLiteBackend
    backend = factory()
    ok, reason = backend.available()
    if not ok:
        logger.warning("语义缓存后端 {} 不可用（{}），降级 sqlite", requested, reason)
        backend, reason = _SQLiteBackend(), f"{requested} 不可用：{reason}"
        requested = "sqlite"
    _RESOLVED.update({"name": backend.name, "requested": settings.answer_cache_semantic_backend, "reason": reason})
    _BACKEND = backend
    logger.info("语义缓存后端：{}（阈值 {:.2f}）", backend.name, settings.answer_cache_semantic_threshold)
    return backend


# --------------------------------------------------------------------------- #
#  对外接口（qa.py 只依赖这几个函数）
# --------------------------------------------------------------------------- #
def enabled() -> bool:
    return bool(settings.answer_cache_semantic_enabled and settings.answer_cache_enabled)


def has_entries(scope: str) -> bool:
    backend = _backend()
    if backend is None:
        return False
    try:
        return backend.has_entries(scope)
    except Exception as exc:  # pragma: no cover - 后端异常不影响问答
        _STATS["errors"] += 1
        logger.debug("语义缓存 has_entries 失败: {}", exc)
        return False


def lookup(
    scope: str, question: str, vector: Any, threshold: Optional[float] = None
) -> Optional[SemanticHit]:
    """找同 scope 下最相似的缓存条目。

    ``threshold`` 不传用配置阈值；开启 LLM 复核时调用方会传更低的下限，
    先粗筛出候选再让 LLM 判定是否同一问题。
    """
    backend = _backend()
    if backend is None:
        return None
    floor = float(
        threshold if threshold is not None else settings.answer_cache_semantic_threshold
    )
    vec = _normalize(vector)
    try:
        hit = backend.lookup(scope, question, vec, floor)
    except Exception as exc:  # pragma: no cover
        _STATS["errors"] += 1
        logger.warning("语义缓存查询失败（{}）: {}", backend.name, exc)
        return None
    if hit is None:
        _STATS["misses"] += 1
        return None
    if settings.answer_cache_semantic_number_guard and not same_numbers(question, hit.matched_question):
        _STATS["guard_rejects"] += 1
        return None
    _STATS["hits"] += 1
    _STATS["scores"] += float(hit.score)
    _STATS["hits_by_backend"][hit.backend] = _STATS["hits_by_backend"].get(hit.backend, 0) + 1
    return hit


def put(scope: str, question: str, vector: Any, payload: Dict[str, Any]) -> None:
    backend = _backend()
    if backend is None:
        return
    try:
        backend.put(scope.strip(), question, _normalize(vector), payload)
    except Exception as exc:  # pragma: no cover
        _STATS["errors"] += 1
        logger.warning("语义缓存写入失败（{}）: {}", backend.name, exc)


def count(scope: Optional[str] = None) -> int:
    backend = _backend()
    if backend is None:
        return 0
    try:
        return backend.count(scope)
    except Exception:  # pragma: no cover
        return 0


def invalidate_question(question: str) -> int:
    """按规范化问题删除语义缓存条目（供负反馈联动/管理员清理）。"""
    from app.rag import cache as exact_cache

    backend = _backend()
    if backend is None:
        return 0
    norm_q = exact_cache.normalize_question(question)
    if not norm_q:
        return 0
    try:
        deleted = backend.delete_by_question(norm_q)
        if hasattr(backend, "_index") and isinstance(getattr(backend, "_index"), dict):
            backend._index.clear()
        return int(deleted)
    except Exception as exc:  # pragma: no cover
        _STATS["errors"] += 1
        logger.debug("语义缓存按问题失效失败: {}", exc)
        return 0


def clear() -> int:
    backend = _backend()
    if backend is None:
        return 0
    try:
        return backend.clear()
    except Exception:  # pragma: no cover
        return 0


def stats() -> Dict[str, Any]:
    """进程内命中统计 + 后端解析结果（报告/健康检查用）。"""
    hits, misses = _STATS["hits"], _STATS["misses"]
    total = hits + misses
    entries = count(None)
    return {
        "enabled": enabled(),
        "requested_backend": settings.answer_cache_semantic_backend,
        "backend": _RESOLVED["name"] or (settings.answer_cache_semantic_backend if enabled() else ""),
        "degraded": bool(_RESOLVED["reason"]),
        "degraded_reason": _RESOLVED["reason"],
        "threshold": float(settings.answer_cache_semantic_threshold),
        "number_guard": bool(settings.answer_cache_semantic_number_guard),
        "verify": bool(settings.answer_cache_semantic_verify),
        "verify_threshold": float(settings.answer_cache_semantic_verify_threshold),
        "entries": entries if entries >= 0 else None,
        "hits": hits,
        "misses": misses,
        "errors": _STATS["errors"],
        "guard_rejects": _STATS["guard_rejects"],
        "hit_rate": round(hits / total, 4) if total else 0.0,
        "avg_score": round(_STATS["scores"] / hits, 4) if hits else 0.0,
        "hits_by_backend": dict(_STATS["hits_by_backend"]),
    }


def scope_digest(scope: str) -> str:
    """日志里只打印 scope 摘要，避免泄露库/参数字面量。"""
    return hashlib.sha256(scope.encode("utf-8")).hexdigest()[:8]

