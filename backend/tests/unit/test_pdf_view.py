"""原文预览定位：归一化、坐标还原、邻页与模糊兜底。"""
from __future__ import annotations

import fitz

from app.services.pdf_view import _normalize, locate_in_pdf


def _pdf() -> fitz.Document:
    doc = fitz.open()
    page1 = doc.new_page(width=595, height=842)
    page1.insert_text((72, 100), "Capital adequacy ratio shall not be lower than 8 percent.", fontsize=12)
    page2 = doc.new_page(width=595, height=842)
    page2.insert_text((72, 100), "Article 68 Loan risk weight is 100 percent.", fontsize=12)
    return doc


def test_normalize_handles_spacing_width_and_markup():
    text = "【表】\n<em>Ａｒｔｉｃｌｅ</em> 68  Loan-risk weight is 100％"
    assert _normalize(text) == "article68loanriskweightis100"
    assert _normalize("【银行资本管理办法｜...｜第六条】\n第八条 商业银行") == "第八条商业银行"


def test_exact_match_can_move_to_adjacent_page_and_returns_coordinates():
    doc = _pdf()
    try:
        hit = locate_in_pdf(doc, 1, "Article 68  loan-risk weight is 100％")
        assert hit is not None
        assert hit["page_no"] == 2
        assert hit["match_type"] == "exact"
        assert hit["match_score"] == 1.0
        box = hit["box"]
        assert box["x"] >= 0 and box["y"] >= 0
        assert 0 < box["width"] < 595
        assert 0 < box["height"] < 842
        assert hit["rects"]
    finally:
        doc.close()


def test_fuzzy_match_and_article_fallback():
    doc = _pdf()
    try:
        # 数字不同导致无法精确命中，但其余长片段仍然可以定位。
        fuzzy = locate_in_pdf(doc, 2, "Article 68 Loan risk weight is 99 percent")
        assert fuzzy is not None
        assert fuzzy["page_no"] == 2
        assert fuzzy["match_type"] == "fuzzy"
        assert 0 < fuzzy["match_score"] < 1

        # 正文完全不匹配时，至少定位到条号所在页。
        fallback = locate_in_pdf(doc, 1, "zzzzzzzzzzzzzzzz", "Article 68")
        assert fallback is not None
        assert fallback["page_no"] == 2
        assert fallback["match_type"] == "article"
        assert locate_in_pdf(doc, 1, "zzzzzzzzzzzzzzzz", "NotExistent") is None
    finally:
        doc.close()
