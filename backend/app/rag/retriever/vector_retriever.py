"""通道 A · 向量语义检索（docs/05 §3.1）。"""
from __future__ import annotations

from typing import List, Optional, Sequence

from app.core.config import settings
from app.rag.embedder import encode_queries, encode_query
from app.rag.indexer import build_filter, indexer, row_to_item
from app.rag.types import RetrievedItem


def search_vector(
    query: str,
    kb_ids: Optional[Sequence[int]] = None,
    categories: Optional[Sequence[str]] = None,
    timeliness: Optional[Sequence[str]] = None,
    source_types: Optional[Sequence[str]] = None,
    top_k: Optional[int] = None,
    doc_ids: Optional[Sequence[int]] = None,
) -> List[RetrievedItem]:
    """查询向量化 + Milvus HNSW/COSINE 检索，返回带 vector_rank 的候选集。"""
    limit = top_k or settings.vector_top_k
    vector = encode_query(query)
    expr = build_filter(kb_ids, categories, timeliness, source_types, doc_ids)
    rows = indexer.search(vector=vector, expr=expr, limit=limit)
    items: List[RetrievedItem] = []
    for rank, row in enumerate(rows, start=1):
        item = row_to_item(row)
        item.vector_rank = rank
        items.append(item)
    return items


def search_vectors(
    queries: Sequence[str],
    kb_ids: Optional[Sequence[int]] = None,
    categories: Optional[Sequence[str]] = None,
    timeliness: Optional[Sequence[str]] = None,
    source_types: Optional[Sequence[str]] = None,
    top_k: Optional[int] = None,
    doc_ids: Optional[Sequence[int]] = None,
) -> List[List[RetrievedItem]]:
    """多查询向量检索（首 token 优化）：一次 batch 编码 + 一次 nq=N 的 Milvus 检索。

    与逐条调用 search_vector 结果等价（每条 query 的 top_k 相同、filter 相同），
    但省掉了 N-1 次模型推理和 N-1 次 Milvus 往返。
    """
    queries = [q for q in queries]
    if not queries:
        return []
    limit = top_k or settings.vector_top_k
    vectors = [v for v in encode_queries(list(queries)) if v]
    if len(vectors) != len(queries):
        # 编码失败（空向量）时退回逐条，保证可用性
        return [search_vector(q, kb_ids, categories, timeliness, source_types, top_k, doc_ids) for q in queries]
    expr = build_filter(kb_ids, categories, timeliness, source_types, doc_ids)
    rows_per_query = indexer.search_multi(vectors=vectors, expr=expr, limit=limit)
    out: List[List[RetrievedItem]] = []
    for rows in rows_per_query:
        items: List[RetrievedItem] = []
        for rank, row in enumerate(rows, start=1):
            item = row_to_item(row)
            item.vector_rank = rank
            items.append(item)
        out.append(items)
    return out

