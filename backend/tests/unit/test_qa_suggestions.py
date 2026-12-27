"""欢迎页随机示例与问答后「猜你想问」的单元测试。"""
from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import Text, create_engine
from sqlalchemy.orm import Session

from app.core.constants import AnswerType, ErrorCode
from app.core.exceptions import BizError
from app.models.knowledge_base import KnowledgeBase
from app.models.knowledge_point import KnowledgePoint, KnowledgePointRelation
from app.models.qa import QACitation, QAMessage, QASession
from app.models.user import User
from app.rag import llm as llm_factory
from app.services.qa import _is_good_example_title, _norm_q, _parse_llm_questions, qa_service

pytestmark = pytest.mark.unit


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    # MySQL MEDIUMTEXT 在内存 SQLite 中的兼容处理
    QAMessage.__table__.c.content.type = Text()
    QACitation.__table__.c.snippet.type = Text()
    for table in (
        User.__table__,
        KnowledgeBase.__table__,
        KnowledgePoint.__table__,
        KnowledgePointRelation.__table__,
        QASession.__table__,
        QAMessage.__table__,
        QACitation.__table__,
    ):
        table.create(engine)

    with Session(engine) as session:
        session.add_all(
            [
                User(id=1, username="alice", password_hash="x", role="viewer", status=1),
                User(id=2, username="bob", password_hash="x", role="viewer", status=1),
                KnowledgeBase(id=1, code="KB-BNK", name="银行监管", category="banking"),
                KnowledgeBase(id=2, code="KB-SEC", name="证券行业", category="securities"),
                KnowledgeBase(id=3, code="KB-INS", name="保险制度", category="insurance"),
            ]
        )
        kps = [
            KnowledgePoint(
                id=1, kb_id=1, code="KP-BNK-0001", title="核心一级资本充足率最低要求",
                content="核心一级资本充足率不得低于5%。", category="banking",
                primary_document_id=10, status="published", verify_status="passed",
            ),
            KnowledgePoint(
                id=2, kb_id=1, code="KP-BNK-0002", title="储备资本与逆周期资本要求",
                content="储备资本要求为风险加权资产的2.5%。", category="banking",
                primary_document_id=10, status="published", verify_status="passed",
            ),
            KnowledgePoint(
                id=3, kb_id=1, code="KP-BNK-0003", title="系统重要性银行附加资本要求",
                content="国内系统重要性银行需满足附加资本要求。", category="banking",
                primary_document_id=10, status="published", verify_status="passed",
            ),
            KnowledgePoint(
                id=4, kb_id=1, code="KP-BNK-0004", title="商业银行杠杆率最低监管标准",
                content="杠杆率不得低于4%。", category="banking",
                primary_document_id=11, status="published", verify_status="passed",
            ),
            KnowledgePoint(
                id=5, kb_id=1, code="KP-BNK-0005", title="商业银行大额风险暴露集中度限制",
                content="单一非同业客户风险暴露不得超过一级资本净额15%。", category="banking",
                primary_document_id=12, status="published", verify_status="passed",
            ),
            KnowledgePoint(
                id=6, kb_id=2, code="KP-SEC-0001", title="普通投资者适当性特别保护",
                content="经营机构向普通投资者销售高风险产品应履行特别告知义务。", category="securities",
                primary_document_id=20, status="published", verify_status="passed",
            ),
            KnowledgePoint(
                id=7, kb_id=3, code="KP-INS-0001", title="核心偿付能力充足率最低标准",
                content="核心偿付能力充足率不得低于50%。", category="insurance",
                primary_document_id=30, status="published", verify_status="passed",
            ),
            KnowledgePoint(
                id=8, kb_id=1, code="KP-BNK-0006", title="草稿态知识点不应出现",
                content="未发布", category="banking",
                primary_document_id=10, status="draft", verify_status="pending",
            ),
        ]
        session.add_all(kps)
        session.add(
            KnowledgePointRelation(
                id=1, source_kp_id=1, target_kp_id=2, relation_type="same_topic", score=0.91
            )
        )
        session.commit()
        yield session


def test_is_good_example_title_filters_statute_fragments():
    assert _is_good_example_title("什么是流动性风险？")
    assert _is_good_example_title("核心一级资本充足率最低要求")
    assert not _is_good_example_title("什么是前款所称超额损失准备？")
    assert not _is_good_example_title("公司有前条第一款第一项情形的，可以通过修改")
    assert not _is_good_example_title("违反本法规定，处十万元以上三十万元以下罚款")
    assert not _is_good_example_title("商业银行应当按照本办法建立健全流动性风险管理体系")


def test_random_examples_respects_exclude_and_diversity(db):
    first = qa_service.random_examples(db, count=3)
    assert len(first) == 3
    assert all(q.endswith("？") for q in first)
    assert all("草稿态" not in q for q in first)

    second = qa_service.random_examples(db, count=3, exclude=first)
    assert len(second) == 3
    first_norms = {_norm_q(q) for q in first}
    # 候选充足时，“换一换”不应重复上一批
    assert all(_norm_q(q) not in first_norms for q in second)


def test_random_examples_empty_db_falls_back_to_default_pool(db):
    # 删除所有知识点后仍可从内置精选池随机返回 3 条不重复问题
    db.query(KnowledgePoint).delete()
    db.commit()
    batch1 = qa_service.random_examples(db, count=3)
    batch2 = qa_service.random_examples(db, count=3, exclude=batch1)
    assert len(batch1) == 3
    assert len(batch2) == 3
    assert set(batch1).isdisjoint(set(batch2))


def test_parse_llm_questions_handles_json_and_numbered_list():
    raw_json = '```json\n["核心一级资本不足会面临哪些监管措施？", "储备资本要求是多少？"]\n```'
    assert _parse_llm_questions(raw_json) == [
        "核心一级资本不足会面临哪些监管措施？",
        "储备资本要求是多少？",
    ]
    raw_lines = "1. 储备资本的比例是多少？\n2. 逆周期资本何时计提？"
    assert _parse_llm_questions(raw_lines) == [
        "储备资本的比例是多少？",
        "逆周期资本何时计提？",
    ]


def test_followup_suggestions_uses_llm_and_dedups_session_history(db, monkeypatch):
    user = db.get(User, 1)
    sess = QASession(id=10, session_no="s-follow-1", user_id=1, title="资本要求", message_count=4)
    # 第一轮已问过且推荐过某条建议
    u1 = QAMessage(id=101, session_id=10, user_id=1, role="user", content="核心一级资本充足率最低要求是多少？")
    a1 = QAMessage(
        id=102, session_id=10, user_id=1, role="assistant", parent_id=101,
        content="核心一级资本充足率不得低于5%[1]。", answer_type=AnswerType.answered.value,
        latency_detail={"suggestions": ["储备资本的比例要求是多少？"]},
    )
    # 第二轮用户追问
    u2 = QAMessage(id=103, session_id=10, user_id=1, role="user", content="那储备资本和逆周期资本怎么算？")
    a2 = QAMessage(
        id=104, session_id=10, user_id=1, role="assistant", parent_id=103,
        content="储备资本要求为风险加权资产的2.5%，逆周期资本在0%~2.5%之间[1]。",
        answer_type=AnswerType.answered.value,
        latency_detail={"total": 820},
    )
    c2 = QACitation(
        id=1, message_id=104, cite_index=1, knowledge_point_id=2, document_id=10,
        doc_title="商业银行资本管理办法", article_no="第二十三条",
    )
    db.add_all([sess, u1, a1, u2, a2, c2])
    db.commit()

    class StubLLM:
        async def ainvoke(self, prompt: str, **kw) -> str:
            # 确认 prompt 中包含了历史避重清单
            assert "储备资本的比例要求是多少" in prompt
            return json.dumps(
                [
                    "储备资本的比例要求是多少？",  # 故意返回已推荐过的，应被过滤
                    "系统重要性银行的附加资本要求如何分档？",
                    "资本充足率不达标将触发哪些监管纠正措施？",
                    "商业银行杠杆率的最低监管红线是多少？",
                ],
                ensure_ascii=False,
            )

    monkeypatch.setattr(llm_factory, "get_llm", lambda **kw: StubLLM())

    result = asyncio.run(qa_service.generate_followup_suggestions(db, user, 104, limit=3))
    assert result["source"] == "llm"
    assert len(result["suggestions"]) == 3
    assert "储备资本的比例要求是多少？" not in result["suggestions"]
    assert "系统重要性银行的附加资本要求如何分档？" in result["suggestions"]

    # 确认已持久化写回 message.latency_detail，重新打开历史会话可见
    db.refresh(a2)
    assert a2.latency_detail["suggestions"] == result["suggestions"]
    assert a2.latency_detail["total"] == 820


def test_followup_suggestions_falls_back_to_kb_without_repeating_across_turns(db, monkeypatch):
    user = db.get(User, 1)
    sess = QASession(id=20, session_no="s-follow-2", user_id=1, title="银行监管", message_count=4)
    u1 = QAMessage(id=201, session_id=20, user_id=1, role="user", content="核心一级资本充足率最低要求")
    a1 = QAMessage(
        id=202, session_id=20, user_id=1, role="assistant", parent_id=201,
        content="最低5%[1]。", answer_type=AnswerType.answered.value,
        latency_detail={},
    )
    c1 = QACitation(
        id=2, message_id=202, cite_index=1, knowledge_point_id=1, document_id=10,
        doc_title="商业银行资本管理办法",
    )
    db.add_all([sess, u1, a1, c1])
    db.commit()

    # LLM 超时/失败时，自动降级为知识库随机去重
    class FailingLLM:
        async def ainvoke(self, prompt: str, **kw) -> str:
            raise TimeoutError("mock timeout")

    monkeypatch.setattr(llm_factory, "get_llm", lambda **kw: FailingLLM())

    r1 = asyncio.run(qa_service.generate_followup_suggestions(db, user, 202, limit=3))
    assert len(r1["suggestions"]) == 3

    # 模拟用户继续问了第二轮，不应再把第一轮刚推荐过的 3 条原封不动返回
    u2 = QAMessage(id=203, session_id=20, user_id=1, role="user", content=r1["suggestions"][0])
    a2 = QAMessage(
        id=204, session_id=20, user_id=1, role="assistant", parent_id=203,
        content="回答内容[1]。", answer_type=AnswerType.answered.value,
        latency_detail={},
    )
    c2 = QACitation(
        id=3, message_id=204, cite_index=1, knowledge_point_id=2, document_id=10,
        doc_title="商业银行资本管理办法",
    )
    db.add_all([u2, a2, c2])
    db.commit()

    r2 = asyncio.run(qa_service.generate_followup_suggestions(db, user, 204, limit=3))
    assert len(r2["suggestions"]) == 3
    norms1 = {_norm_q(x) for x in r1["suggestions"]}
    norms2 = {_norm_q(x) for x in r2["suggestions"]}
    assert norms1.isdisjoint(norms2)


def test_followup_suggestions_rejects_other_user(db):
    sess = QASession(id=30, session_no="s-follow-3", user_id=1, title="私密会话", message_count=2)
    a1 = QAMessage(id=301, session_id=30, user_id=1, role="assistant", content="测试")
    db.add_all([sess, a1])
    db.commit()

    bob = db.get(User, 2)
    with pytest.raises(BizError) as exc:
        asyncio.run(qa_service.generate_followup_suggestions(db, bob, 301))
    assert exc.value.code == ErrorCode.FORBIDDEN
