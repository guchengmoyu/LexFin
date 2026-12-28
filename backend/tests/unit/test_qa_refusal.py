"""拒答判定的门槛测试（docs/05 §5）：前置拒答必须用归一化融合分。

历史 bug：门槛用原始 `item.score` 比较，而原始分随「这次跑了几路检索」线性放大
（检索式扩展缓存热了以后 1 路变 4 路，同一批证据放大 ~2.95 倍），于是热问时
一个本该拒答的问题会越过 0.30 门槛、被送去生成答案。
"""
from __future__ import annotations

import pytest

from app.services.qa import QaService

pytestmark = pytest.mark.unit


def test_pre_refuse_passes_on_normalized_score(make_item):
    """原始分低但归一化分达标时不拒答（冷路径单路检索的正常情况）。"""
    items = [make_item(score=0.001, score_norm=0.020)]

    assert QaService._pre_refuse(items, "商业银行流动性覆盖率的最低要求") is None


def test_pre_refuse_blocks_on_low_normalized_score(make_item):
    """原始分被路数放大、但归一化后仍低于门槛时必须拒答。"""
    items = [make_item(score=0.050, score_norm=0.003)]

    refusal = QaService._pre_refuse(items, "库里没有的主题")

    assert refusal and "未检索到" in refusal


def test_pre_refuse_falls_back_when_score_norm_missing(make_item):
    """老数据/单通道分支没有 score_norm 时退回 score，不因缺字段直接放行。"""
    items = [make_item(score=0.001, score_norm=0.0)]

    assert QaService._pre_refuse(items, "库里没有的主题") is not None


def test_pre_refuse_uses_max_score_norm_after_rerank(make_item):
    """重排把语义精准但 RRF 分较低的条文提到首位时，不得因仅看 items[0] 误拒答。"""
    items = [
        make_item(source_id=1, score=0.003, score_norm=0.003),
        make_item(source_id=2, score=0.015, score_norm=0.015),
    ]
    assert QaService._pre_refuse(items, "买理财亏了银行要赔吗") is None


def test_pre_refuse_bypasses_diluted_multi_route_when_vector_sim_strong(make_item):
    """多路扩展稀释 score_norm 时，强向量相似度命中放行交给下游裁决；弱相似度仍拒答。"""
    strong_semantic = [
        make_item(source_id=1, score=0.012, score_norm=0.004, vector_similarity=0.63)
    ]
    assert QaService._pre_refuse(strong_semantic, "买理财亏了银行要赔吗") is None

    weak_semantic = [
        make_item(source_id=2, score=0.012, score_norm=0.004, vector_similarity=0.42)
    ]
    assert QaService._pre_refuse(weak_semantic, "如何制作红烧肉") is not None


@pytest.mark.parametrize(
    "answer_type,confidence,expected",
    [
        ("refused", 0.0, None),  # 拒答/无覆盖：没有可评分的答案，前端不渲染标签
        ("partial", 0.52, "low"),
        ("answered", 0.85, "high"),
        ("answered", None, None),
        ("smalltalk", 0.0, None),
    ],
)
def test_confidence_level_skips_tag_for_refused(answer_type, confidence, expected):
    """拒答时不再下发 low 档位（否则前端渲染「可信度低 0分」，看着像算错）。"""
    assert QaService._confidence_level(answer_type, confidence) == expected
