"""语义缓存单元测试（不依赖 LLM / MySQL / Milvus / 外部 Redis）。"""
from __future__ import annotations

import math

import numpy as np
import pytest

from app.rag import cache
from app.rag import semantic_cache as sc


@pytest.fixture()
def local_semantic(tmp_path, monkeypatch):
    monkeypatch.setattr(sc.settings, "cache_dir", str(tmp_path), raising=False)
    monkeypatch.setattr(sc.settings, "answer_cache_enabled", True, raising=False)
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_enabled", True, raising=False)
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_backend", "sqlite", raising=False)
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_threshold", 0.93, raising=False)
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_max_entries", 100, raising=False)
    sc.reset_for_tests()
    cache.reset_for_tests()
    yield tmp_path
    sc.reset_for_tests()
    cache.reset_for_tests()


def _vec(cos: float) -> np.ndarray:
    """构造与 [1,0] 夹角余弦为 ``cos`` 的二维单位向量。"""
    return np.array([cos, math.sqrt(max(0.0, 1 - cos * cos))], dtype=np.float32)


def _payload(text: str) -> dict:
    return {"answer": text, "answer_type": "answered", "confidence": 0.9, "citations": []}


def test_identical_vector_hits(local_semantic):
    vec = _vec(1.0)
    assert sc.has_entries("s1") is False
    sc.put("s1", "信用卡逾期会有什么后果", vec, _payload("逾期后果 A"))
    assert sc.has_entries("s1") is True
    hit = sc.lookup("s1", "信用卡逾期会有什么后果", vec)
    assert hit is not None
    assert hit.payload["answer"] == "逾期后果 A"
    assert hit.score == pytest.approx(1.0, abs=1e-5)
    assert hit.backend == "sqlite"
    assert sc.count("s1") == 1


def test_paraphrase_hits_and_unrelated_misses(local_semantic):
    sc.put("s1", "信用卡逾期会有什么后果", _vec(1.0), _payload("逾期后果"))
    # 同一件事换个说法：向量余弦 0.96 → 命中
    hit = sc.lookup("s1", "信用卡逾期了会怎么样", _vec(0.96))
    assert hit is not None and hit.matched_question == "信用卡逾期会有什么后果"
    # 不相干问题：余弦 0.30 → 不命中
    assert sc.lookup("s1", "证券法对信息披露有什么要求", _vec(0.30)) is None
    stats = sc.stats()
    assert stats["hits"] == 1 and stats["misses"] == 1
    assert stats["hit_rate"] == 0.5


def test_threshold_is_respected(local_semantic, monkeypatch):
    sc.put("s1", "存款准备金率下调有什么影响", _vec(1.0), _payload("影响"))
    assert sc.lookup("s1", "降准有什么影响", _vec(0.94)) is not None
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_threshold", 0.98, raising=False)
    assert sc.lookup("s1", "降准有什么影响", _vec(0.94)) is None


def test_scope_isolation(local_semantic):
    sc.put("scope-A", "银行流动性要求", _vec(1.0), _payload("A 的答案"))
    assert sc.lookup("scope-B", "银行流动性要求", _vec(1.0)) is None
    assert sc.lookup("scope-A", "银行流动性要求", _vec(1.0)).payload["answer"] == "A 的答案"


def test_disabled_switches_off(local_semantic, monkeypatch):
    sc.put("s1", "q", _vec(1.0), _payload("x"))
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_enabled", False, raising=False)
    sc.reset_for_tests()
    assert sc.enabled() is False
    assert sc.lookup("s1", "q", _vec(1.0)) is None
    sc.put("s1", "q2", _vec(1.0), _payload("y"))
    assert sc.count() == 0


def test_unavailable_backend_degrades_to_sqlite(local_semantic, monkeypatch):
    # 本机没装 redisvl / Redis Stack → 配置成 redis 时应降级 sqlite 而不是报错
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_backend", "redis", raising=False)
    sc.reset_for_tests()
    sc.put("s1", "q", _vec(1.0), _payload("x"))
    assert sc.count("s1") == 1
    stats = sc.stats()
    assert stats["backend"] == "sqlite"
    assert stats["degraded"] is True
    assert "redis" in stats["degraded_reason"]


def test_eviction_keeps_newest(local_semantic, monkeypatch):
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_max_entries", 2, raising=False)
    sc.put("s1", "q1", _vec(1.0), _payload("1"))
    sc.put("s1", "q2", _vec(1.0), _payload("2"))
    sc.put("s1", "q3", _vec(1.0), _payload("3"))
    assert sc.count("s1") == 2


def test_scope_digest_separates_parameters():
    base = dict(
        kb_ids=[1], mode="hybrid", categories=None, timeliness=None, top_k=10,
        fingerprint="abc", prompt_version="v1.2", model="deepseek-chat",
    )
    s1 = cache.make_scope(**base)
    assert s1 == cache.make_scope(**base)
    assert s1 != cache.make_scope(**{**base, "kb_ids": [2]})
    assert s1 != cache.make_scope(**{**base, "fingerprint": "def"})
    assert s1 != cache.make_scope(**{**base, "prompt_version": "v1.2+concise300"})
    # scope 不能等于任何问题键（不同前缀域）
    key = cache.make_key(question="x", **base)
    assert s1 != key


def test_number_guard_blocks_different_numbers(local_semantic, monkeypatch):
    """金融问答里数字是实体：「100%」和「80%」即使语义相近也不能互相回放。"""
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_threshold", 0.5, raising=False)
    vec = _vec(1.0)
    sc.put("s1", "流动性覆盖率不得低于 100% 吗", vec, _payload("不得低于 100%"))
    # 数字不同 → 护栏拒绝（相似度 1.0 也不回放）
    assert sc.lookup("s1", "流动性覆盖率跌破 80% 怎么办", vec) is None
    assert sc.stats()["guard_rejects"] == 1
    # 两个问题都不带数字 → 正常回放
    hit = sc.lookup("s1", "流动性覆盖率最低要求是多少", vec)
    assert hit is not None and hit.matched_question == "流动性覆盖率不得低于 100% 吗"


def test_number_guard_can_be_disabled(local_semantic, monkeypatch):
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_threshold", 0.5, raising=False)
    monkeypatch.setattr(sc.settings, "answer_cache_semantic_number_guard", False, raising=False)
    vec = _vec(1.0)
    sc.put("s1", "流动性覆盖率不得低于多少", vec, _payload("100%"))
    assert sc.lookup("s1", "流动性覆盖率跌破 80% 怎么办", vec) is not None
