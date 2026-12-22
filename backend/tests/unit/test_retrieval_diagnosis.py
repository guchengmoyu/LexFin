import pytest

from app.rag.article_match import covers, first_hit
from app.services.retrieval_diagnosis import verdict


@pytest.mark.parametrize("label,target,expected", [
    ("第一条~第三条", "第二条", True),
    ("第一百零九条~第一百一十一条", "第110条", True),
    ("第 十五 条", "第五条", False),
    ("第五条之一", "第五条", False),
    ("第五条", "第 5 条", True),
    (None, "第二条", False),
    ("第一条~第二条", "第三条", False),
])
def test_article(label, target, expected):
    assert covers(label, target) is expected


def test_comparison_requires_distinct_products():
    from app.rag.query_rewriter import comparison_terms
    assert comparison_terms("基金和股票有什么区别？") == ("基金", "股票")
    assert comparison_terms("股票与证券投资基金有何不同") == ("股票", "基金")
    assert not comparison_terms("股票基金和股票有什么区别？")
    assert not comparison_terms("基金和基金有什么区别？")
    assert not comparison_terms("股票如何交易？")


def test_comparison_retains_both_sides():
    from app.rag.retriever.hybrid_retriever import rrf_fuse
    from app.rag.types import RetrievedItem
    items = [RetrievedItem("chunk", i, 1, i) for i in range(3)]
    clues = [RetrievedItem("chunk", i, 1, i, comparison_rank=i) for i in (1, 2)]
    result = rrf_fuse(items, clues)
    assert [item.source_id for item in result] == [1, 2, 0]


def test_joint_role_scope():
    from app.rag.query_rewriter import role_clue
    assert role_clue("证券投资基金由谁管理和托管？") == ("证券投资基金", "管理", "托管")
    assert role_clue("证券投资基金由谁管理？") is None
    assert role_clue("基金和股票有什么区别？") is None


def test_prompt_preserves_citation_numbers():
    from app.rag.prompt import trim_context
    from app.rag.types import RetrievedItem
    items = [RetrievedItem("chunk", n, 1, 1, score=float(n)) for n in (1, 3, 2)]
    assert trim_context(items) == items


def test_joint_role_slot():
    from app.rag.retriever.hybrid_retriever import rrf_fuse
    from app.rag.types import RetrievedItem
    items = [RetrievedItem("chunk", i, 1, i) for i in range(4)]
    clue = RetrievedItem("chunk", 4, 1, 4, role_match=True)
    result = rrf_fuse(items, [clue])
    assert result[0].source_id == 4
    assert result[0].score < result[1].score


def test_keyword_metadata_constraints():
    from app.rag.retriever.hybrid_retriever import _in_scope
    from app.rag.types import RetrievedItem
    item = RetrievedItem("chunk", 1, 2, 3, category="securities", timeliness="unknown")
    assert _in_scope(item, ["securities"], None)
    assert not _in_scope(item, ["banking"], None)
    assert not _in_scope(item, None, ["effective"])


def test_long_milvus_label_uses_only_the_generated_header():
    from app.rag.indexer import row_to_item
    label = "第一百四十七条~第一百四十九条"
    row = {"content": f"【公司法｜第六章 {label}】\n正文", "article_no": ""}
    assert row_to_item(row).article_no == label
    assert row_to_item(dict(row, article_no="第四条")).article_no == "第四条"
    assert row_to_item({"content": f"正文\n【公司法｜{label}】"}).article_no is None


def test_rank_requires_title():
    items = [dict(doc_title=t, article_no="第一条~第三条") for t in ["甲", "乙"]]
    assert first_hit(items, "乙", "第二条") == 2


@pytest.mark.parametrize("ranks,count,code", [
    ((1, 0, 1), 1, "hit"), ((1, 0, 0), 1, "fusion"),
    ((0, 0, 0), None, "unknown"), ((0, 0, 0), 0, "index_gap"),
    ((0, 0, 0), 1, "miss"), ((0, 0, None), 1, "error"),
])
def test_diagnosis(ranks, count, code):
    assert verdict(dict(zip(("keyword", "vector", "hybrid"), ranks)), count, 1)[0] == code
