"""向量化工厂（docs/00 ADR-02：本地 bge / 云 API 可切换，不改业务代码）。

约束：查询向量与写入向量必须同模型、同维度（EMBEDDING_DIM=1024）、同归一化方式。
"""
from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from typing import Dict, List, Optional, Protocol

from loguru import logger

from app.core.config import settings


class Embedder(Protocol):
    dim: int

    def encode(self, texts: List[str]) -> List[List[float]]:  # pragma: no cover
        ...


class LocalBgeEmbedder:
    """本地 sentence-transformers 推理（bge-large-zh-v1.5 / BGE-M3）。

    加载策略（首 token 优化 A1）：默认只读本地缓存（local_files_only=True），
    不再先向 HF Hub 请求元数据；本地确实没有权重时才回退联网下载。
    """

    def __init__(self) -> None:
        from sentence_transformers import SentenceTransformer

        self.dim = settings.embedding_dim
        # A1：固定 torch 线程数。检索阶段会把「原查询 + 3 条扩展式」并发编码，
        # 默认线程数（=逻辑核数）下多个 encode 互相抢核，反而慢 2 倍以上。
        if settings.embedding_num_threads > 0:
            try:
                import torch

                torch.set_num_threads(settings.embedding_num_threads)
                logger.info("torch 线程数固定为 {}", settings.embedding_num_threads)
            except Exception as exc:  # pragma: no cover - 纯性能项，失败不影响功能
                logger.warning("torch.set_num_threads 失败（忽略）: {}", exc)
        kwargs = dict(
            device=settings.embedding_device,
            cache_folder=settings.embedding_cache_dir or None,
        )
        if settings.embedding_local_files_only:
            try:
                self.model = SentenceTransformer(
                    settings.embedding_model, local_files_only=True, **kwargs
                )
                return
            except Exception as exc:  # 本地缺权重 → 退回联网下载，不能让服务起不来
                logger.warning("本地缓存加载 embedding 失败，回退联网加载: {}", exc)
        self.model = SentenceTransformer(settings.embedding_model, **kwargs)

    def encode(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        vectors = self.model.encode(
            texts,
            batch_size=settings.embedding_batch_size,
            normalize_embeddings=settings.embedding_normalize,
            show_progress_bar=False,
        )
        return [list(map(float, v)) for v in vectors]


class CloudEmbedder:
    """OpenAI 兼容 embedding 接口（如阿里云 text-embedding-v3，1024 维）。"""

    def __init__(self) -> None:
        from openai import OpenAI

        self.dim = settings.embedding_dim
        self.client = OpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key)
        self.model = settings.embedding_model

    def encode(self, texts: List[str]) -> List[List[float]]:
        out: List[List[float]] = []
        for i in range(0, len(texts), settings.embedding_batch_size):
            batch = texts[i : i + settings.embedding_batch_size]
            resp = self.client.embeddings.create(model=self.model, input=batch)
            out.extend([d.embedding for d in resp.data])
        return out


class FakeEmbedder:
    """确定性伪向量（测试/降级用，docs/09 §3.2）：字符 n-gram 哈希 → 相近文本相近向量。"""

    dim = 1024

    def encode(self, texts: List[str]) -> List[List[float]]:
        vecs: List[List[float]] = []
        for t in texts:
            v = [0.0] * self.dim
            for i, ch in enumerate(t):
                v[(ord(ch) + i) % self.dim] += 1.0
            norm = sum(x * x for x in v) ** 0.5 or 1.0
            vecs.append([x / norm for x in v])
        return vecs


_embedder: Optional[Embedder] = None
_lock = threading.Lock()
_query_cache: "OrderedDict[str, List[float]]" = OrderedDict()


def get_embedder() -> Embedder:
    """按 EMBEDDING_PROVIDER 装配（local / cloud / fake）。"""
    global _embedder
    if _embedder is not None:
        return _embedder
    with _lock:
        if _embedder is None:
            provider = (settings.embedding_provider or "local").lower()
            try:
                if provider == "cloud":
                    _embedder = CloudEmbedder()
                elif provider == "fake":
                    _embedder = FakeEmbedder()
                else:
                    _embedder = LocalBgeEmbedder()
                logger.info("Embedding 装配完成 provider={} model={}", provider, settings.embedding_model)
            except Exception as exc:
                logger.exception("Embedding 模型加载失败，拒绝使用错误向量继续入库: {}", exc)
                raise
    return _embedder


def encode_query(text: str) -> List[float]:
    """查询向量化 + LRU 缓存（docs/05 §10：缓存最近 QUERY_VECTOR_CACHE_SIZE 条）。

    查询侧指令前缀只加在这里：bge 官方建议为短查询补一句「为这个句子生成表示
    以用于检索相关文章：」，入库向量保持原样，否则文档与查询的空间会错位。
    """
    instruction = (settings.embedding_query_instruction or "").strip()
    key = hashlib.md5(text.encode("utf-8")).hexdigest()
    cached = _query_cache.get(key)
    if cached is not None:
        _query_cache.move_to_end(key)
        return cached
    vector = get_embedder().encode([f"{instruction}{text}" if instruction else text])[0]
    _query_cache[key] = vector
    while len(_query_cache) > settings.query_vector_cache_size:
        _query_cache.popitem(last=False)
    return vector


def reset_embedder() -> None:
    """测试用：清空单例与缓存。"""
    global _embedder
    _embedder = None
    _query_cache.clear()
