"""批量查询向量化（首 token 优化 ①）的缓存与 batch 语义。"""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.rag import embedder as embedder_mod
from app.rag.embedder import encode_queries, encode_query


class _CountingEmbedder:
    """记录被编码了多少条/多少次，验证「命中缓存的不再进模型」。"""

    dim = 1024

    def __init__(self):
        self.calls = []

    def encode(self, texts):
        self.calls.append(list(texts))
        return [[float(len(t))] * self.dim for t in texts]


@pytest.fixture()
def counting(monkeypatch):
    fake = _CountingEmbedder()
    embedder_mod.reset_embedder()
    monkeypatch.setattr(embedder_mod, "get_embedder", lambda: fake)
    yield fake
    embedder_mod.reset_embedder()


def test_batch_encode_is_single_model_call(counting):
    texts = ["理财产品销售要求", "理财产品风险评级", "理财产品适当性管理"]
    vectors = encode_queries(texts)
    assert len(vectors) == 3
    assert len(counting.calls) == 1
    # 查询侧统一补 bge 的指令前缀（与入库向量空间对齐）
    assert [t.split("：", 1)[-1] for t in counting.calls[0]] == texts
    assert all(len(v) == 1024 for v in vectors)


def test_batch_encode_reuses_cache_for_hits(counting):
    encode_queries(["信用卡逾期后果", "信用卡逾期后果", "反洗钱记录保存期限"])
    # 两条相同 → 只编码两次（一次首现 + 一次另一条），且第二次只发未命中的那条
    assert sum(len(c) for c in counting.calls) == 2


def test_encode_query_keeps_compatibility(counting):
    vector = encode_query("存款准备金率调整")
    assert len(vector) == 1024
    assert counting.calls == [["为这个句子生成表示以用于检索相关文章：存款准备金率调整"]] or counting.calls == [["存款准备金率调整"]]


def test_duplicate_texts_share_one_embedding(counting):
    vectors = encode_queries(["同业业务期限错配", "同业业务期限错配"])
    assert vectors[0] == vectors[1]
    assert sum(len(c) for c in counting.calls) == 1


def test_punctuation_variants_share_cache_entry(counting):
    """语义缓存（去问号）与检索阶段（带问号）必须命中同一个向量缓存，避免重复编码。"""
    v1 = encode_queries(["商业银行流动性覆盖率标准是什么"])[0]
    v2 = encode_queries(["商业银行流动性覆盖率标准是什么？"])[0]
    assert v1 == v2
    assert sum(len(c) for c in counting.calls) == 1
