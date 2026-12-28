"""向量化工厂（docs/00 ADR-02：本地 bge / 云 API 可切换，不改业务代码）。

约束：查询向量与写入向量必须同模型、同维度（EMBEDDING_DIM=1024）、同归一化方式。
"""
from __future__ import annotations

import hashlib
import threading
import time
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
        self.model = self._load_model(kwargs)
        self._maybe_quantize()

    @staticmethod
    def _load_model(kwargs: dict):
        from sentence_transformers import SentenceTransformer

        if settings.embedding_local_files_only:
            try:
                return SentenceTransformer(
                    settings.embedding_model, local_files_only=True, **kwargs
                )
            except Exception as exc:  # 本地缺权重 → 退回联网下载，不能让服务起不来
                logger.warning("本地缓存加载 embedding 失败，回退联网加载: {}", exc)
        return SentenceTransformer(settings.embedding_model, **kwargs)

    def _maybe_quantize(self) -> None:
        """把 transformer 的 Linear 层换成动态 int8（EMBEDDING_QUANTIZE=true）。

        CPU 上 bge-large 的瓶颈是纯算力：21 token 就要约 14 GFLOP，实测 965ms；
        调线程（4→8 无收益、16 更慢）与 inference_mode 都无效。动态量化后同一条
        实测 186ms（5.2x），与 fp32 向量余弦 0.96~0.97。失败不影响服务，回退 fp32。
        """
        if not settings.embedding_quantize:
            return
        try:
            import torch

            started = time.perf_counter()
            self.model[0].auto_model = torch.quantization.quantize_dynamic(
                self.model[0].auto_model, {torch.nn.Linear}, dtype=torch.qint8
            )
            logger.info(
                "Embedding 已动态量化 int8（{:.1f}s）：确认向量库已用同一模型重嵌入",
                time.perf_counter() - started,
            )
        except Exception as exc:  # pragma: no cover - 纯性能项
            logger.warning("Embedding 量化失败，继续用 fp32: {}", exc)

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
    """单条查询向量化（兼容旧调用；内部走 batch 版，缓存行为一致）。"""
    return encode_queries([text])[0]


def _query_cache_key(text: str) -> str:
    """归一化查询缓存键：忽略首尾空白与末尾问号/句号等标点，避免语义缓存与检索阶段重复编码同一问题。"""
    norm = " ".join((text or "").strip().split()).rstrip("？?。！!；;")
    return hashlib.md5((norm or text).encode("utf-8")).hexdigest()


def encode_queries(texts: List[str]) -> List[List[float]]:
    """多条查询一次性向量化 + LRU 缓存（首 token 优化：检索式 batch 编码）。

    检索时「原查询 + 扩展式」原本各调一次 encode，多线程互相抢核；
    合并成一次 batch 显著提速。先查归一化缓存，只把未命中的拼成 batch 送进模型，再回填缓存。
    """
    instruction = (settings.embedding_query_instruction or "").strip()
    results: List[Optional[List[float]]] = [None] * len(texts)
    pending: List[tuple] = []  # (缓存 key, 待编码文本)
    pending_index: Dict[str, List[int]] = {}  # key → 需要回填的结果下标
    for idx, text in enumerate(texts):
        key = _query_cache_key(text)
        cached = _query_cache.get(key)
        if cached is not None:
            _query_cache.move_to_end(key)
            results[idx] = cached
            continue
        if key in pending_index:
            pending_index[key].append(idx)
            continue
        pending_index[key] = [idx]
        pending.append((key, f"{instruction}{text}" if instruction else text))
    if pending:
        vectors = get_embedder().encode([p[1] for p in pending])
        for (key, _text), vector in zip(pending, vectors):
            for idx in pending_index[key]:
                results[idx] = vector
            _query_cache[key] = vector
        while len(_query_cache) > settings.query_vector_cache_size:
            _query_cache.popitem(last=False)
    return [v if v is not None else [] for v in results]



def reset_embedder() -> None:
    """测试用：清空单例与缓存。"""
    global _embedder
    _embedder = None
    _query_cache.clear()
