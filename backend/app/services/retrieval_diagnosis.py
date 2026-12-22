"""On-demand retrieval audit. No LLM, no writes, no change to ranking."""
import asyncio
import json

from loguru import logger
from sqlalchemy import select

from app.db.init_milvus import get_collection
from app.models.chunk import DocumentChunk as Chunk
from app.models.document import Document
from app.models.knowledge_point import KnowledgePoint as KP
from app.rag.article_match import covers, first_hit
from app.services.retrieval import retrieval_service


def vector_count(keys):
    col = get_collection()
    found = set()
    for i in range(0, len(keys), 200):
        rows = col.query(expr="pk in " + json.dumps(keys[i:i + 200]),
                         output_fields=["pk"], consistency_level="Strong", timeout=5)
        found.update(r["pk"] for r in rows)
    return len(found)


def verdict(ranks, found, total):
    if ranks["hybrid"]:
        return "hit", "混合检索已命中。若问答仍失败，核对问答实际引用、重排和拒答条件。"
    if ranks["hybrid"] is None:
        return "error", "混合检索请求失败，请检查后端日志。"
    if found is None or None in ranks.values():
        return "unknown", "部分通道或向量库检查失败，恢复服务后重试。"
    if found < total:
        return "index_gap", "目标向量不全，先核对索引任务并补齐缺项。"
    if ranks["keyword"] or ranks["vector"]:
        return "fusion", "单路命中，混合前十未命中。检查融合排序与去重。"
    return "miss", "已有条文和索引，三路前十均未命中。检查问法、同义词和候选排名。"


async def diagnose(db, request):
    title, article = request.doc_title, request.article_no
    docs = db.scalars(select(Document).where(Document.title == title)).all()
    if not docs:
        return dict(code="no_doc", advice="未找到同名文档，先核对题库标题，再决定是否补资料。")
    if request.kb_id:
        docs = [d for d in docs if d.kb_id == request.kb_id]
    if not docs:
        return dict(code="scope", advice="目标文档在其他知识库，检查题目的 kb_id。")
    if len(docs) > 1:
        return dict(code="ambiguous", advice="存在同名版本，请先核对知识库和版本。")
    doc = docs[0]
    if doc.status != "ready":
        return dict(code="pending", advice=f"文档状态为 {doc.status}，请检查入库任务。")
    chunks = db.execute(select(Chunk.id, Chunk.article_no).where(Chunk.document_id == doc.id)).all()
    chunk_ids = {i for i, _ in chunks}
    keys = [f"chunk_{i}" for i, label in chunks if covers(label, article)]
    points = db.execute(select(KP.id, KP.article_no, KP.primary_chunk_id).where(
        KP.primary_document_id == doc.id, KP.status == "published", KP.verify_status == "passed",
        KP.kb_id == doc.kb_id)).all()
    keys.extend(f"kp_{i}" for i, label, cid in points if cid in chunk_ids and covers(label, article))
    if not keys:
        return dict(code="no_article", advice="没有匹配条号的切片或可用知识点，请核对条号、版本和切片边界。")
    try:
        found = await asyncio.to_thread(vector_count, keys)
    except Exception:
        logger.exception("向量核验失败")
        found = None
    ranks = {}
    for mode in ("keyword", "vector", "hybrid"):
        try:
            result = await retrieval_service.retrieve(db, dict(
                query=request.query, mode=mode, top_k=10,
                kb_ids=[request.kb_id] if request.kb_id else None))
            ranks[mode] = first_hit(result["items"], title, article)
        except Exception:
            logger.exception("检索诊断失败 {}", mode)
            db.rollback()
            ranks[mode] = None
    code, advice = verdict(ranks, found, len(keys))
    return dict(code=code, advice=advice, ranks=ranks, vectors=found, expected=len(keys))
