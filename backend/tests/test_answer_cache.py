"""P0 一致性缓存单元测试（不依赖 LLM / MySQL / Milvus）。"""
from __future__ import annotations

import time

import pytest

from app.rag import cache


@pytest.fixture()
def local_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache.settings, "cache_dir", str(tmp_path), raising=False)
    monkeypatch.setattr(cache.settings, "answer_cache_enabled", True, raising=False)
    cache.reset_for_tests()
    yield tmp_path
    cache.reset_for_tests()


def _payload(answer: str = "答案正文[1]") -> dict:
    return {
        "answer": answer,
        "answer_type": "answered",
        "confidence": 0.88,
        "citations": [
            {
                "cite_index": 1,
                "chunk_id": 1,
                "knowledge_point_id": None,
                "document_id": 2,
                "doc_title": "某办法",
                "doc_no": "银发〔2020〕1号",
                "issuing_authority": "某监管机构",
                "article_no": "第1条",
                "page_no": 3,
                "timeliness": "effective",
                "snippet": "条文摘要",
                "score": 0.0321,
                "source_url": "/api/v1/documents/2/download#page=3",
            }
        ],
        "used_citations": [1],
        "suggestions": [],
        "model_name": "deepseek-chat",
        "token_usage": {"completion_tokens": 10},
        "prompt_version": "v1.2",
    }


def test_normalize_question_ignores_spacing_and_trailing_punct():
    a = cache.normalize_question("  信用卡逾期会有什么后果？ ")
    b = cache.normalize_question("信用卡逾期会有什么后果")
    assert a == b == "信用卡逾期会有什么后果"


def test_answer_cache_roundtrip(local_cache):
    key = cache.make_key(
        question="信用卡逾期会有什么后果",
        kb_ids=[1],
        mode="hybrid",
        categories=None,
        timeliness=None,
        top_k=5,
        fingerprint="abc123",
        prompt_version="v1.2",
        model="deepseek-chat",
    )
    assert cache.get_answer(key) is None
    cache.put_answer(key, "信用卡逾期会有什么后果？", _payload())
    hit = cache.get_answer(key)
    assert hit is not None
    assert hit["answer"] == "答案正文[1]"
    assert hit["citations"][0]["article_no"] == "第1条"
    assert cache.stats()["answers"] == 1


def test_answer_cache_key_separates_scope_and_version():
    base = dict(
        question="存款准备金率调整对银行有什么影响",
        kb_ids=[1],
        mode="hybrid",
        categories=None,
        timeliness=None,
        top_k=5,
        fingerprint="abc123",
        prompt_version="v1.2",
        model="deepseek-chat",
    )
    k1 = cache.make_key(**base)
    assert k1 != cache.make_key(**{**base, "kb_ids": [2]})
    assert k1 != cache.make_key(**{**base, "fingerprint": "def456"})
    assert k1 != cache.make_key(**{**base, "prompt_version": "v1.2+concise300"})
    assert k1 != cache.make_key(**{**base, "model": "qwen-plus"})
    # 空白与末尾标点不影响命中
    assert k1 == cache.make_key(**{**base, "question": "存款准备金率调整对银行有什么影响？ "})


def test_answer_cache_ttl_expires(local_cache, monkeypatch):
    key = cache.make_key(
        question="q",
        kb_ids=None,
        mode=None,
        categories=None,
        timeliness=None,
        top_k=5,
        fingerprint="x",
        prompt_version="v1.2",
        model="m",
    )
    cache.put_answer(key, "q", _payload())
    conn = cache._connect()
    conn.execute(
        "UPDATE answer_cache SET created_at = ? WHERE key = ?", (time.time() - 10, key)
    )
    conn.commit()
    monkeypatch.setattr(cache.settings, "answer_cache_ttl_hours", 0, raising=False)
    assert cache.get_answer(key) is not None

    monkeypatch.setattr(cache.settings, "answer_cache_enabled", True, raising=False)
    conn.execute("UPDATE answer_cache SET created_at = ? WHERE key = ?", (time.time() - 7200, key))
    conn.commit()
    monkeypatch.setattr(cache.settings, "answer_cache_ttl_hours", 1, raising=False)
    assert cache.get_answer(key) is None


def test_expansion_cache_persists_across_reconnect(local_cache):
    assert cache.expansion_get("理财产品销售要注意什么") is None
    cache.expansion_put("理财产品销售要注意什么", ["理财产品销售 风险揭示", "适当性义务"])
    cache.reset_for_tests()  # 模拟进程重启
    assert cache.expansion_get("理财产品销售要注意什么？") == [
        "理财产品销售 风险揭示",
        "适当性义务",
    ]
