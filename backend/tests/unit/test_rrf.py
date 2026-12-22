"""RRF 融合与去重单元测试（docs/09 §3.3 test_rrf ★）。

覆盖 rrf_fuse 纯函数：加权 RRF 公式（docs/05 §3.3）、双通道累加、
时效加权、知识点加权、结构化线索加成、空输入、同分稳定排序；
以及 dedup_items 三条去重规则（docs/05 §3.4）。
"""
from __future__ import annotations

import pytest

from app.rag.retriever.hybrid_retriever import (
    CLUE_BOOST,
    KP_BOOST,
    MAX_SAME_ARTICLE,
    SIMILARITY_THRESHOLD,
    dedup_items,
    rrf_fuse,
    rrf_fuse_multi,
)
from app.rag.scorer import score

# 显式权重（docs/05 §3.3）：与 settings 默认值一致，测试中显式传入保证确定性
K = 60
W_VECTOR = 0.6
W_KEYWORD = 0.4
TW = {"effective": 1.0, "amended": 0.9, "unknown": 0.8, "repealed": 0.5}


# --------------------------------------------------------------------------- #
#  rrf_fuse
# --------------------------------------------------------------------------- #
@pytest.mark.unit
def test_vector_only_fusion_score(make_item):
    """仅向量通道：score = w_vector/(K+rank) × 时效权重。"""
    items = [
        make_item(source_type="chunk", source_id=1, timeliness="effective"),
        make_item(source_type="chunk", source_id=2, timeliness="effective"),
    ]
    fused = rrf_fuse(
        items, [], rrf_k=K, w_vector=W_VECTOR, w_keyword=W_KEYWORD,
        timeliness_weights=TW,
    )

    assert len(fused) == 2
    by_id = {i.source_id: i.score for i in fused}
    assert by_id[1] == pytest.approx(W_VECTOR / (K + 1))
    assert by_id[2] == pytest.approx(W_VECTOR / (K + 2))


@pytest.mark.unit
def test_fusion_score_multiplies_timeliness_weight(make_item):
    items = [make_item(source_id=1, timeliness="unknown")]
    fused = rrf_fuse(
        items, [], rrf_k=K, w_vector=W_VECTOR, w_keyword=W_KEYWORD,
        timeliness_weights=TW,
    )
    assert fused[0].score == pytest.approx(W_VECTOR / (K + 1) * TW["unknown"])


@pytest.mark.unit
def test_two_channels_scores_accumulate_once(make_item):
    """同一实体两通道同时命中：分数累加，且只出现一次。"""
    vec = [make_item(source_type="chunk", source_id=7, timeliness="effective")]
    kw = [make_item(source_type="chunk", source_id=7, timeliness="effective")]
    fused = rrf_fuse(
        vec, kw, rrf_k=K, w_vector=W_VECTOR, w_keyword=W_KEYWORD,
        timeliness_weights=TW,
    )

    assert len(fused) == 1
    assert fused[0].score == pytest.approx(
        W_VECTOR / (K + 1) + W_KEYWORD / (K + 1)
    )


@pytest.mark.unit
def test_repealed_weight_is_half_of_effective(make_item):
    """repealed 时效权重为 effective 的一半（显式传入 timeliness_weights）。"""
    tw = {"effective": 1.0, "repealed": 0.5}
    eff = make_item(source_type="chunk", source_id=1, timeliness="effective")
    rep = make_item(source_type="chunk", source_id=2, timeliness="repealed")
    fused = rrf_fuse(
        [eff], [rep], rrf_k=K, w_vector=1.0, w_keyword=1.0, timeliness_weights=tw,
    )
    by_id = {i.source_id: i.score for i in fused}

    assert by_id[2] == pytest.approx(by_id[1] / 2)


@pytest.mark.unit
def test_knowledge_point_boost(make_item):
    """knowledge_point 类型分数 ×1.15。"""
    chunk = make_item(source_type="chunk", source_id=1, timeliness="effective")
    kp = make_item(source_type="knowledge_point", source_id=2, timeliness="effective")
    fused = rrf_fuse(
        [chunk], [kp], rrf_k=K, w_vector=1.0, w_keyword=1.0, timeliness_weights=TW,
    )
    by_key = {i.key: i.score for i in fused}

    assert by_key["knowledge_point_2"] == pytest.approx(
        by_key["chunk_1"] * KP_BOOST
    )
    assert KP_BOOST == 1.15


@pytest.mark.unit
def test_article_no_clue_boost(make_item):
    """条号精确命中 query_article_nos 时 ×1.5。"""
    item = make_item(source_type="chunk", source_id=1, article_no="第二十五条")
    plain = rrf_fuse(
        [item], [], rrf_k=K, w_vector=1.0, w_keyword=1.0, timeliness_weights=TW,
    )[0]
    boosted = rrf_fuse(
        [make_item(source_type="chunk", source_id=1, article_no="第二十五条")],
        [], rrf_k=K, w_vector=1.0, w_keyword=1.0, timeliness_weights=TW,
        query_article_nos=["第二十五条"],
    )[0]

    assert CLUE_BOOST == 1.5
    assert boosted.score == pytest.approx(plain.score * CLUE_BOOST)


@pytest.mark.unit
def test_doc_no_clue_boost(make_item):
    item_kw = dict(source_type="chunk", source_id=1, doc_no="银保监会令2018年第3号")
    plain = rrf_fuse(
        [make_item(**item_kw)], [], rrf_k=K, w_vector=1.0, w_keyword=1.0,
        timeliness_weights=TW,
    )[0]
    boosted = rrf_fuse(
        [make_item(**item_kw)], [], rrf_k=K, w_vector=1.0, w_keyword=1.0,
        timeliness_weights=TW, query_doc_nos=["银保监会令2018年第3号"],
    )[0]

    assert boosted.score == pytest.approx(plain.score * CLUE_BOOST)


@pytest.mark.unit
def test_empty_inputs_return_empty():
    assert rrf_fuse([], []) == []


@pytest.mark.unit
def test_rrf_fuse_multi_sums_weighted_channels(make_item):
    """多路融合（检索式扩展）：每路权重独立，同实体跨路累加。"""
    from app.rag.retriever.hybrid_retriever import rrf_fuse_multi

    only_vec = make_item(source_type="chunk", source_id=1, timeliness="effective")
    vec_and_expanded = make_item(source_type="chunk", source_id=2, timeliness="effective")
    fused = rrf_fuse_multi(
        [([only_vec], 0.6), ([vec_and_expanded], 0.4), ([vec_and_expanded], 0.3)],
        rrf_k=K,
        timeliness_weights=TW,
    )
    by_id = {i.source_id: i.score for i in fused}
    assert by_id[1] == pytest.approx(0.6 / (K + 1))
    assert by_id[2] == pytest.approx(0.4 / (K + 1) + 0.3 / (K + 1))
    assert [i.source_id for i in fused] == [2, 1]


@pytest.mark.unit
def test_score_norm_is_route_count_invariant(make_item, make_citation, monkeypatch):
    """回归：可信度不得随「这次跑了几路检索」（扩展缓存冷热）漂移。

    复现路径：冷启动时检索式扩展没等到（350ms 竞速超时）→ 只走原问题 1 路；
    扩展式进 L2 缓存后同一问题变 4 路，RRF 分被通道权重和线性放大 ~2.95 倍，
    归一化前 s1/s3 直接顶到 1.0，可信度从 52 分跳到 80 分（「可信度高」）。
    """
    answer = "该指标不得低于100%[1]。资本充足率不得低于11.5%[2]。"
    variant_weights = [1.0, 0.8, 0.65, 0.5]

    def fused_for(n_routes: int):
        channels = []
        for weight in variant_weights[:n_routes]:
            # 每一路都把同一批证据按同样名次召回（冷热两条路径证据相同的最坏情况）
            for w in (W_VECTOR, W_KEYWORD):
                items = [make_item(source_id=i, timeliness="effective") for i in range(1, 6)]
                channels.append((items, weight * w))
        return rrf_fuse_multi(channels, rrf_k=K, timeliness_weights=TW)

    def confidence(items) -> float:
        cits = [make_citation(cite_index=i) for i in range(1, len(items) + 1)]
        return score(answer, cits, [i.score_norm for i in items], cits)

    cold, warm = fused_for(1), fused_for(4)

    assert warm[0].score > cold[0].score * 2.5, "原始分确实被路数放大（这就是漂移的来源）"
    assert warm[0].score_norm == pytest.approx(cold[0].score_norm), "归一化后必须与路数无关"
    assert confidence(warm) == pytest.approx(confidence(cold)), "冷热两次的可信度必须一致"
    # 当前默认参考值按首名理论分校准。另在历史参考值下复现原回归场景。
    from app.core.config import settings
    monkeypatch.setattr(settings, "rrf_ref", 0.03)
    assert confidence(warm) == pytest.approx(confidence(cold))
    assert confidence(warm) < 0.80, "缓存变热不构成「可信度高」"


@pytest.mark.unit
def test_stable_sort_by_source_type_and_id(make_item):
    """同分时按 (source_type, source_id) 稳定排序。"""
    # 同分不同 source_id → 按 source_id 升序
    fused = rrf_fuse(
        [make_item(source_type="chunk", source_id=5)],
        [make_item(source_type="chunk", source_id=3)],
        rrf_k=K, w_vector=1.0, w_keyword=1.0, timeliness_weights=TW,
    )
    assert [i.source_id for i in fused] == [3, 5]

    # 同分不同 source_type → chunk 先于 knowledge_point
    fused = rrf_fuse(
        [make_item(source_type="chunk", source_id=5)],
        [make_item(source_type="knowledge_point", source_id=1)],
        rrf_k=K, w_vector=1.15, w_keyword=1.0, timeliness_weights=TW,
    )
    assert [i.source_type for i in fused] == ["chunk", "knowledge_point"]


# --------------------------------------------------------------------------- #
#  dedup_items
# --------------------------------------------------------------------------- #
def _distinct_content(i: int, n: int = 60) -> str:
    """互不重叠的字符序列，保证 3-gram 相似度为 0（不触碰相似度规则）。"""
    return "".join(chr(0x4E00 + i * 200 + k) for k in range(n))


@pytest.mark.unit
def test_dedup_knowledge_point_wins_over_primary_chunk(make_item):
    kp = make_item(source_type="knowledge_point", source_id=7, score=0.9,
                   raw_content=_distinct_content(1))
    primary = make_item(source_type="chunk", source_id=42, score=0.8,
                        raw_content=_distinct_content(2))
    other = make_item(source_type="chunk", source_id=99, score=0.7,
                      raw_content=_distinct_content(3))

    out = dedup_items([kp, primary, other], kp_primary_chunk_ids={7: 42})
    assert [(i.source_type, i.source_id) for i in out] == [
        ("knowledge_point", 7),
        ("chunk", 99),
    ]


@pytest.mark.unit
def test_dedup_same_document_article_max_two(make_item):
    """同 document + article 的滑窗块最多保留 MAX_SAME_ARTICLE=2 个。"""
    items = [
        make_item(source_type="chunk", source_id=i, document_id=3,
                  article_no="第二十条", chunk_index=i - 1, score=1.0 - i * 0.01,
                  raw_content=_distinct_content(i))
        for i in (1, 2, 3)
    ]
    out = dedup_items(items)

    assert MAX_SAME_ARTICLE == 2
    assert len(out) == 2
    assert [i.chunk_index for i in out] == [0, 1]


@pytest.mark.unit
def test_dedup_different_articles_not_limited(make_item):
    items = [
        make_item(source_type="chunk", source_id=i, document_id=3,
                  article_no=f"第{i}条", chunk_index=i, score=1.0 - i * 0.01,
                  raw_content=_distinct_content(i))
        for i in (1, 2, 3)
    ]
    assert len(dedup_items(items)) == 3


@pytest.mark.unit
def test_dedup_similarity_above_threshold(make_item):
    """内容相似度 > 0.95 → 保留先出现（高分）者。"""
    assert SIMILARITY_THRESHOLD == 0.95
    base = _distinct_content(1, 200)                      # 200 个互不相同字符
    near_dup = base[:100] + chr(0x6000) + base[101:]      # 仅 1 字不同 → 相似度 ≈ 0.97
    a = make_item(source_type="chunk", source_id=1, article_no=None,
                  raw_content=base, score=0.9)
    b = make_item(source_type="chunk", source_id=2, article_no=None,
                  raw_content=near_dup, score=0.8)

    out = dedup_items([a, b])
    assert [i.source_id for i in out] == [1]


@pytest.mark.unit
def test_dedup_dissimilar_content_kept(make_item):
    a = make_item(source_type="chunk", source_id=1, article_no=None,
                  raw_content=_distinct_content(1, 120))
    b = make_item(source_type="chunk", source_id=2, article_no=None,
                  raw_content=_distinct_content(2, 120))
    assert len(dedup_items([a, b])) == 2


@pytest.mark.unit
def test_dedup_empty_input():
    assert dedup_items([]) == []
