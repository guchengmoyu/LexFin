"""Milvus 读写封装（docs/03 §3.4 写入与删除约定）。

重要：document_chunk.id 为 MySQL 自增主键，入库流程必须
「先写 MySQL 拿到 id → 再写 Milvus」，保证 Milvus 失败可重放。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from loguru import logger

from app.core.config import settings
from app.core.constants import ErrorCode
from app.core.exceptions import BizError
from app.db.init_milvus import get_collection
from app.rag.types import RetrievedItem

OUTPUT_FIELDS = [
    "source_type", "source_id", "kb_id", "document_id", "category", "timeliness",
    "article_no", "page_no", "chunk_index", "content", "publish_year",
]
ARTICLE_NO_MAX_BYTES = 32


def _article_no_for_milvus(value: Optional[str]) -> str:
    """Keep exact short article labels; omit long ranges from the bounded scalar field."""
    article_no = value or ""
    return article_no if len(article_no.encode("utf-8")) <= ARTICLE_NO_MAX_BYTES else ""


class VectorIndexer:
    """Milvus 集合管理、批量 upsert/delete、向量检索。"""

    def _collection(self):
        try:
            return get_collection()
        except Exception as exc:
            raise BizError(ErrorCode.VECTOR_ERROR, "向量库连接失败，请稍后重试") from exc

    # ------------------------------------------------------------------ 写入
    def upsert(self, rows: List[Dict[str, Any]]) -> int:
        """rows 为 docs/03 §3.2 schema 字段字典列表，pk 形如 chunk_{id} / kp_{id}。"""
        if not rows:
            return 0
        try:
            col = self._collection()
            col.upsert(
                data=[
                    [r["pk"] for r in rows],
                    [r["embedding"] for r in rows],
                    [r["source_type"] for r in rows],
                    [r["source_id"] for r in rows],
                    [r["kb_id"] for r in rows],
                    [r["document_id"] for r in rows],
                    [r.get("category", "") for r in rows],
                    [r.get("timeliness", "unknown") for r in rows],
                    [_article_no_for_milvus(r.get("article_no")) for r in rows],
                    [int(r.get("page_no") or 0) for r in rows],
                    [int(r.get("chunk_index") or -1) for r in rows],
                    [int(r.get("publish_year") or 0) for r in rows],
                    [(r.get("content") or "")[:8000] for r in rows],
                ]
            )
            col.flush()
            self._bm25_upsert(rows)
            return len(rows)
        except BizError:
            raise
        except Exception as exc:
            logger.exception("Milvus upsert 失败")
            raise BizError(ErrorCode.VECTOR_ERROR, "向量库写入失败，请稍后重试") from exc

    # ------------------------------------------------------- BM25 双写（docs/05 §3.2.1）
    def _bm25_upsert(self, rows: List[Dict[str, Any]]) -> None:
        """同步写 Milvus 2.5 原生 BM25 集合；失败只告警，不影响主链路。"""
        if not settings.bm25_dual_write:
            return
        try:
            from app.db import milvus_bm25

            doc_meta = self._document_meta(rows)
            bm25_rows = []
            for r in rows:
                doc = doc_meta.get(int(r.get("document_id") or 0))
                content = (r.get("content") or "")[:8000]
                bm25_rows.append(
                    {
                        "pk": r["pk"],
                        "source_type": r["source_type"],
                        "source_id": int(r["source_id"]),
                        "kb_id": int(r["kb_id"] or 0),
                        "document_id": int(r.get("document_id") or 0),
                        "category": r.get("category", ""),
                        "timeliness": r.get("timeliness", "unknown"),
                        "article_no": _article_no_for_milvus(r.get("article_no")),
                        "page_no": int(r.get("page_no") or 0),
                        "chunk_index": int(r.get("chunk_index") or -1),
                        "publish_year": int(r.get("publish_year") or 0),
                        "doc_title": getattr(doc, "title", None),
                        "doc_no": getattr(doc, "doc_no", None),
                        "issuing_authority": getattr(doc, "issuing_authority", None),
                        "content": content,
                        "text": content,
                    }
                )
            milvus_bm25.upsert_rows(bm25_rows)
        except Exception as exc:  # pragma: no cover - 依赖外部服务
            logger.warning("BM25 双写失败（已跳过）：{}", exc)

    @staticmethod
    def _document_meta(rows: List[Dict[str, Any]]) -> Dict[int, Any]:
        ids = {int(r.get("document_id") or 0) for r in rows}
        ids.discard(0)
        if not ids:
            return {}
        try:
            from sqlalchemy import select

            from app.db.session import get_session_factory
            from app.models.document import Document

            with get_session_factory()() as db:
                return {
                    doc.id: doc
                    for doc in db.scalars(select(Document).where(Document.id.in_(ids))).all()
                }
        except Exception as exc:  # pragma: no cover
            logger.warning("BM25 双写查询文档元数据失败：{}", exc)
            return {}

    # ------------------------------------------------------------------ 删除
    def delete_by_document(self, document_id: int) -> int:
        return self._delete(f"document_id == {int(document_id)}")

    def delete_kp(self, kp_id: int) -> int:
        return self._delete(f'pk == "kp_{int(kp_id)}"')

    def delete_by_kb(self, kb_id: int) -> int:
        return self._delete(f"kb_id == {int(kb_id)}")

    def _delete(self, expr: str) -> int:
        try:
            col = self._collection()
            col.delete(expr)
            col.flush()
            self._bm25_delete(expr)
            return 0
        except Exception as exc:
            logger.exception("Milvus delete 失败 expr={}", expr)
            raise BizError(ErrorCode.VECTOR_ERROR, "向量库删除失败，请稍后重试") from exc

    @staticmethod
    def _bm25_delete(expr: str) -> None:
        if not settings.bm25_dual_write:
            return
        try:
            from app.db import milvus_bm25

            milvus_bm25.delete(expr)
        except Exception as exc:  # pragma: no cover - 依赖外部服务
            logger.warning("BM25 删除失败（已跳过）expr={}：{}", expr, exc)

    # ------------------------------------------------------------------ 检索
    def search(
        self,
        vector: List[float],
        expr: str,
        limit: int,
        output_fields: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        return self.search_multi([vector], expr, limit, output_fields)[0]

    def search_multi(
        self,
        vectors: List[List[float]],
        expr: str,
        limit: int,
        output_fields: Optional[Sequence[str]] = None,
    ) -> List[List[Dict[str, Any]]]:
        """多向量一次检索（nq=N）。

        检索式扩展场景下原本是 N 次独立 search，各自 load() + 建请求；
        合并成一次 nq=N 的请求可以省掉 N-1 次往返与 collection.load 开销。
        """
        if not vectors:
            return []
        try:
            col = self._collection()
            col.load()
            results = col.search(
                data=list(vectors),
                anns_field="embedding",
                param={
                    "metric_type": settings.milvus_metric_type,
                    "params": {"ef": settings.milvus_search_ef},
                },
                limit=limit,
                expr=expr or None,
                output_fields=list(output_fields or OUTPUT_FIELDS),
            )
            fields = list(output_fields or OUTPUT_FIELDS)
            out: List[List[Dict[str, Any]]] = []
            for hits in results:
                rows: List[Dict[str, Any]] = []
                for hit in hits:
                    row = {field: hit.entity.get(field) for field in fields}
                    row["distance"] = float(hit.distance)
                    row["pk"] = hit.id
                    rows.append(row)
                out.append(rows)
            return out
        except Exception as exc:
            logger.exception("Milvus 检索失败")
            raise BizError(ErrorCode.VECTOR_ERROR, "向量检索失败，请稍后重试") from exc


    # ------------------------------------------------------------------ 统计
    def count(self, expr: str = "") -> int:
        try:
            col = self._collection()
            col.load()
            return len(col.query(expr=expr or 'pk != ""', output_fields=["pk"]))
        except Exception as exc:
            logger.warning("Milvus count 失败: {}", exc)
            return 0

    def entities(self, expr: str = "") -> List[Dict[str, Any]]:
        try:
            col = self._collection()
            col.load()
            return col.query(expr=expr or 'pk != ""', output_fields=list(OUTPUT_FIELDS))
        except Exception as exc:
            logger.warning("Milvus query 失败: {}", exc)
            return []


# --------------------------------------------------------------------------- #
#  过滤表达式（docs/05 §3.1 build_filter）
# --------------------------------------------------------------------------- #
def build_filter(
    kb_ids: Optional[Sequence[int]] = None,
    categories: Optional[Sequence[str]] = None,
    timeliness: Optional[Sequence[str]] = None,
    source_types: Optional[Sequence[str]] = None,
    doc_ids: Optional[Sequence[int]] = None,
) -> str:
    parts: List[str] = []
    if kb_ids:
        parts.append(f"kb_id in [{','.join(str(int(k)) for k in kb_ids)}]")
    if doc_ids:
        parts.append("document_id in [" + ",".join(str(int(d)) for d in doc_ids) + "]")
    if categories:
        parts.append("category in [" + ",".join(f'"{c}"' for c in categories) + "]")
    if timeliness:
        parts.append("timeliness in [" + ",".join(f'"{t}"' for t in timeliness) + "]")
    st = list(source_types or ["chunk", "knowledge_point"])
    parts.append("source_type in [" + ",".join(f'"{s}"' for s in st) + "]")
    return " and ".join(parts)


def row_to_item(row: Dict[str, Any]) -> RetrievedItem:
    """Milvus 行 → RetrievedItem（content 冗余免回表 MySQL，docs/03 §3.2）。"""
    source_type = row.get("source_type", "chunk")
    article_no = row.get("article_no") or None
    if source_type == "chunk" and not article_no:
        # Long ranges exceed the 32-byte scalar. Read only the structured
        # prefix produced by Chunker.build_prefix, never the quoted body.
        header, sep, _ = (row.get("content") or "").partition("\n")
        if sep and header.startswith("【"):
            label = r"第[零〇一二三四五六七八九十百千0-9]+条"
            match = re.search(rf"(?:【|｜| )({label}~{label})】$", header)
            if match:
                article_no = match[1]
    return RetrievedItem(
        source_type=source_type,
        source_id=int(row.get("source_id") or 0),
        kb_id=int(row.get("kb_id") or 0),
        document_id=int(row.get("document_id") or 0),
        category=row.get("category") or "",
        timeliness=row.get("timeliness") or "unknown",
        article_no=article_no,
        page_no=int(row.get("page_no") or 0) or None,
        chunk_index=int(row.get("chunk_index") or -1),
        content=row.get("content") or "",
        raw_content=(row.get("content") or "").split("\n", 1)[-1],
        vector_similarity=float(row["distance"]) if row.get("distance") is not None else None,
    )


indexer = VectorIndexer()
