"""金融监管情报中心单元测试：条线/信号打标、库内文档匹配、简报、RAG合规速读与转知识点草稿。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime

import pytest
from sqlalchemy import Text, create_engine, event
from sqlalchemy.orm import Session

from app.api.v1.news import _filter
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.models.knowledge_point import KnowledgePoint
from app.models.user import User
from app.rag import llm as llm_factory
from app.rag.retriever import hybrid_retriever as hr_mod
from app.rag.types import RetrievedItem
from app.services.news import NewsService, _classify_sector, _classify_signal, _item

pytestmark = pytest.mark.unit


@pytest.fixture()
def news_db():
    engine = create_engine("sqlite://")
    KnowledgePoint.__table__.c.content.type = Text()
    for tbl in (User.__table__, KnowledgeBase.__table__, Document.__table__, KnowledgePoint.__table__):
        tbl.create(engine)

    seq = {"kp": 100}

    def _kp_pk(mapper, connection, target):
        if target.id is None:
            seq["kp"] += 1
            target.id = seq["kp"]

    event.listen(KnowledgePoint, "before_insert", _kp_pk)
    try:
        with Session(engine) as session:
            session.add_all(
                [
                    User(id=1, username="editor", password_hash="x", role="editor", status=1),
                    KnowledgeBase(id=1, code="KB-BNK", name="银行监管", category="banking"),
                    KnowledgeBase(id=2, code="KB-SEC", name="证券行业", category="securities"),
                    KnowledgeBase(id=3, code="KB-INS", name="保险制度", category="insurance"),
                    Document(
                        id=10, kb_id=1, title="商业银行资本管理办法", category="banking",
                        file_name="cap.pdf", file_path="/tmp/cap.pdf", file_ext=".pdf",
                        file_size=1024, file_md5="a" * 32, status="ready", timeliness="effective",
                    ),
                    Document(
                        id=11, kb_id=2, title="私募投资基金监督管理条例", category="securities",
                        file_name="pf.pdf", file_path="/tmp/pf.pdf", file_ext=".pdf",
                        file_size=1024, file_md5="b" * 32, status="ready", timeliness="effective",
                    ),
                ]
            )
            session.commit()
            yield session
    finally:
        event.remove(KnowledgePoint, "before_insert", _kp_pk)


def test_sector_and_signal_classification_and_filtering():
    assert _classify_sector("商业银行流动性覆盖率监管新规发布", "银行信贷") == "banking"
    assert _classify_sector("证监会发布上市公司并购重组新政", "券商 IPO") == "securities"
    assert _classify_sector("保险公司偿付能力监管规则修订", "险资运用") == "insurance"
    assert _classify_sector("全球宏观经济展望", "宏观增长") == "macro"

    assert _classify_signal("某银行因违规放贷收到百万行政处罚罚单", "", "policy") == ("penalty", True)
    assert _classify_signal("关于修订《商业银行资本管理办法》公开征求意见", "", "policy") == ("revision", True)
    assert _classify_signal("沪深两市午盘震荡走高", "", "market") == ("market", False)

    now = datetime.now()
    items = [
        _item("金融监管总局修订商业银行资本管理办法", "https://ex.com/1", "gov_cn", now, "银行资本管理"),
        _item("某券商因违规代客理财收到罚单", "https://ex.com/2", "nfra_csrc", now, "证券处罚"),
        _item("保险公司偿付能力指标保持稳健", "https://ex.com/3", "sina_finance", now, "保险行业动态"),
    ]
    data = {"items": items}
    assert len(_filter(data, sector="banking")["items"]) == 1
    assert len(_filter(data, sector="securities")["items"]) == 1
    assert len(_filter(data, signal="change")["items"]) == 2
    assert len(_filter(data, signal="penalty")["items"]) == 1


def test_match_documents_radar(news_db):
    now = datetime.now()
    it_hit = _item(
        "金融监管总局就修订《商业银行资本管理办法》公开征求意见",
        "https://ex.com/cap",
        "gov_cn",
        now,
        "涉及资本充足率口径调整",
    )
    it_miss = _item(
        "今日科技股大涨带动指数走强",
        "https://ex.com/tech",
        "sina_finance",
        now,
        "盘面成交放量",
    )
    matched = NewsService.match_documents(news_db, [it_hit, it_miss])
    assert it_hit["id"] in matched
    assert matched[it_hit["id"]][0]["document_id"] == 10
    assert it_miss["id"] not in matched


def test_briefing_and_analyze_and_draft_kp(tmp_path, news_db, monkeypatch):
    cache_path = tmp_path / "finance_news.json"
    svc = NewsService(cache_path=cache_path)
    now = datetime.now()
    n1 = _item(
        "金融监管总局修订商业银行资本管理办法并公开征求意见",
        "https://ex.com/n1",
        "gov_cn",
        now,
        "加强银行资本充足率与大额风险暴露监管要求",
    )
    n2 = _item(
        "某银行因信贷违规被处以行政处罚罚单",
        "https://ex.com/n2",
        "nfra_csrc",
        now,
        "银行信贷合规与反洗钱监管趋严",
    )
    svc._items = [n1, n2]
    svc._last_attempt = now
    svc._last_success = now
    svc._loaded_cache = True

    # 1) 规则降级简报（FakeLLM 自动走规则兜底）
    monkeypatch.setattr(llm_factory, "get_llm", lambda **kw: llm_factory.FakeLLM())
    brief = asyncio.run(svc.get_briefing(news_db))
    assert brief["source"] == "rule"
    assert brief["change_count"] == 2
    assert len(brief["highlights"]) == 2
    assert any(hw["word"] in {"监管", "银行"} for hw in brief["hot_keywords"])

    # 2) RAG 关联现行条文 + LLM 合规速读 + 缓存命中
    fake_item = RetrievedItem(
        source_type="chunk",
        source_id=1,
        kb_id=1,
        document_id=10,
        doc_title="商业银行资本管理办法",
        article_no="第二十三条",
        page_no=5,
        timeliness="effective",
        category="banking",
        content="商业银行核心一级资本充足率不得低于5%。",
        raw_content="商业银行核心一级资本充足率不得低于5%。",
        score=0.04,
        score_norm=0.04,
    )

    async def fake_retrieve(*args, **kwargs):
        return [fake_item]

    class StubLLM:
        def __init__(self):
            self.calls = 0

        async def ainvoke(self, prompt: str, **kw) -> str:
            self.calls += 1
            return json.dumps(
                {
                    "key_points": ["拟修订银行资本管理办法", "强化资本充足率口径", "正处公开征求意见阶段"],
                    "compliance_impact": "可能影响现行《商业银行资本管理办法》第二十三条等指标要求，建议提前评估。",
                    "suggested_questions": ["现行商业银行核心一级资本充足率最低标准是多少？"],
                },
                ensure_ascii=False,
            )

    stub = StubLLM()
    monkeypatch.setattr(hr_mod.hybrid_retriever, "retrieve_multi", fake_retrieve)
    monkeypatch.setattr(llm_factory, "get_llm", lambda **kw: stub)

    res1 = asyncio.run(svc.analyze_item(news_db, n1["id"]))
    assert res1["source"] == "llm"
    assert len(res1["related_articles"]) == 1
    assert res1["matched_docs"][0]["document_id"] == 10
    assert len(res1["key_points"]) == 3
    assert stub.calls == 1

    # 二次分析应命中磁盘缓存，不再重复调 LLM
    res2 = asyncio.run(svc.analyze_item(news_db, n1["id"]))
    assert res2["key_points"] == res1["key_points"]
    assert stub.calls == 1

    # 3) 一键转为知识点草稿（跳过真实 Milvus 向量写入）
    from app.services import knowledge_point as kp_mod

    monkeypatch.setattr(kp_mod.knowledge_point_service, "_index_kp", lambda kp: None)
    editor = news_db.get(User, 1)
    draft = asyncio.run(svc.create_draft_kp(news_db, editor, n1["id"]))
    assert draft["kb_id"] == 1
    assert draft["status"] == "draft"
    saved = news_db.get(KnowledgePoint, draft["knowledge_point_id"])
    assert saved is not None
    assert "核心要点" in saved.content
    assert "https://ex.com/n1" in saved.content
