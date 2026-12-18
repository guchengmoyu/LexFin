"""检索结果字典：snippet 仍按 220 字截断，完整正文放 content / content_html（检索中心「展开全文」用）。"""
from __future__ import annotations

from app.rag.types import RetrievedItem
from app.services.retrieval import RetrievalService


def _item(text: str, article_no: str = "第一百八十条") -> RetrievedItem:
    return RetrievedItem(
        source_type="chunk",
        source_id=7,
        kb_id=1,
        document_id=2,
        raw_content=text,
        article_no=article_no,
        chunk_index=87,
    )


def test_long_item_keeps_full_content_for_expand():
    item = _item("条" * 400)
    d = RetrievalService._item_dict(1, item, [], False)
    assert d["truncated"] is True
    assert d["snippet"].endswith("……")
    assert len(d["snippet"]) == 222
    assert d["content"] == "条" * 400
    assert d["content_html"] is None
    assert d["chunk_index"] == 87


def test_short_item_not_truncated():
    d = RetrievalService._item_dict(1, _item("短条文"), [], False)
    assert d["truncated"] is False
    assert d["snippet"] == "短条文"
    assert d["content"] == "短条文"


def test_content_html_escapes_then_highlights():
    d = RetrievalService._item_dict(
        1, _item("<b>流动性覆盖率</b> 应当不低于 100%"), ["流动性覆盖率"], True
    )
    assert "&lt;b&gt;" in d["content_html"]
    assert "<em>流动性覆盖率</em>" in d["content_html"]
    # 摘要同样走转义
    assert "&lt;b&gt;" in d["highlight"]
