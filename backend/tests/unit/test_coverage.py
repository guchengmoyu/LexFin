"""无覆盖识别单测（docs/05 §5.4）。

核心场景：库里没有「非银行支付机构条例」，检索只能返回字面相近的
《商业银行资本管理办法》条文——这类拒答必须判成「无覆盖」，而不是
「部分命中 + 52 分」。
"""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.rag.coverage import assess, question_content
from app.rag.prompt import build_no_coverage_note

pytestmark = pytest.mark.unit


# 截图里的真实证据：问「非银行支付机构条例」，召回的是商业银行资本管理条文
CAPITAL_RULE_ITEMS = [
    dict(
        source_id=11,
        doc_title="商业银行资本管理办法",
        doc_no="国家金融监督管理总局令2023年第4号",
        article_no="第二十九条",
        content="【商业银行资本管理办法｜第二十九条】除本办法第二十六条、第二十七条和第二十八条规定的资本要求以外，"
        "国家金融监督管理总局及其派出机构有权在第二支柱框架下提出更审慎的资本要求，包括：（一）根据风险判断，"
        "针对部分资产组合提出的特定资本要求。",
        raw_content="除本办法第二十六条、第二十七条和第二十八条规定的资本要求以外，国家金融监督管理总局及其派出机构"
        "有权在第二支柱框架下提出更审慎的资本要求。",
    ),
    dict(
        source_id=12,
        doc_title="商业银行资本管理办法",
        doc_no="国家金融监督管理总局令2023年第4号",
        article_no="第一百八十三条",
        content="【商业银行资本管理办法｜第一百八十三条】除上述监管措施外，国家金融监督管理总局可依据"
        "《中华人民共和国银行业监督管理法》采取其他监管措施。",
        raw_content="除上述监管措施外，国家金融监督管理总局可依据《中华人民共和国银行业监督管理法》采取其他监管措施。",
    ),
]

AML_ITEMS = [
    dict(
        source_id=21,
        doc_title="金融机构客户尽职调查和客户身份资料及交易记录保存管理办法",
        doc_no="中国人民银行令〔2022〕第1号",
        article_no="第五条",
        content="【金融机构客户尽职调查管理办法｜第五条】金融机构应当开展客户尽职调查，了解客户及其交易目的和性质，"
        "反洗钱义务机构应当持续关注客户交易。",
        raw_content="金融机构应当开展客户尽职调查，了解客户及其交易目的和性质，反洗钱义务机构应当持续关注客户交易。",
    )
]


def _items(make_item, specs):
    return [make_item(**spec) for spec in specs]


def test_unrelated_evidence_is_no_coverage(make_item):
    """库里没有该主题：召回全是资本管理条文 → 判无覆盖（不再给 52 分）。"""
    result = assess(
        "我现在想知道非银行支付机构条例主要监管要求",
        _items(make_item, CAPITAL_RULE_ITEMS),
        ["非银行", "支付", "机构", "条例", "监管"],
    )

    assert result.decided is True
    assert result.covered is False
    assert result.reason == "no_coverage"
    assert result.containment < 0.20
    assert result.missing_terms, "无覆盖要能说出缺了哪些主题词"
    assert "非银行支付机构" in result.content, "4-gram 不依赖分词，长实体必须完整保留"


def test_related_evidence_is_covered(make_item):
    """库里有该主题：问题与条文共享成串短语 → 判有覆盖，保持原有部分命中逻辑。"""
    result = assess(
        "反洗钱客户尽职调查有什么要求",
        _items(make_item, AML_ITEMS),
        ["反洗钱", "客户", "尽职", "调查"],
    )

    assert result.decided is True
    assert result.covered is True
    assert result.containment >= 0.20


def test_short_question_is_undecided(make_item):
    """问题内容太短（如「LCR是什么」）不下判断，按有覆盖处理，避免误判。"""
    result = assess("LCR是什么", _items(make_item, CAPITAL_RULE_ITEMS), ["LCR"])

    assert result.decided is False
    assert result.covered is True
    assert result.reason == "too_short"


def test_check_can_be_disabled(make_item, monkeypatch):
    monkeypatch.setattr(settings, "coverage_check_enabled", False)

    result = assess("我现在想知道非银行支付机构条例主要监管要求", _items(make_item, CAPITAL_RULE_ITEMS))

    assert result.decided is False
    assert result.covered is True
    assert result.reason == "disabled"


def test_evidence_title_alone_can_cover(make_item):
    """标题命中即算覆盖：问题问的就是库中某部办法的条文（正文没有「资本充足率」也能判有覆盖）。"""
    result = assess(
        "商业银行资本管理办法对资本充足率的要求",
        _items(make_item, CAPITAL_RULE_ITEMS),
        ["商业银行", "资本", "管理办法", "资本充足率"],
    )

    assert result.decided is True
    assert result.covered is True, "标题与问题共享成串 4-gram，不能被判成未覆盖"
    assert 0.3 <= result.containment < 0.9


def test_question_content_strips_fillers_and_stopwords():
    content = question_content("我现在想知道非银行支付机构条例主要监管要求")

    assert content == "非银行支付机构条例监管"
    for filler in ("现在", "知道", "主要", "要求"):
        assert filler not in content


def test_no_coverage_note_names_missing_terms():
    note = build_no_coverage_note(["非银行", "支付", "机构"], containment=0.0)

    assert "知识库未覆盖" in note
    assert "「非银行」" in note and "「支付」" in note
    assert "0%" in note
    assert "可能尚未收录" in note, "措辞不能绝对断言，覆盖判定是启发式"
