"""寒暄快速通道（首 token 优化 ③）的判定边界。

规则必须「窄」：只认整句寒暄，不能把「你好，理财产品能不能提前赎回」
这类真实提问误伤成固定话术。
"""
from __future__ import annotations

import pytest

from app.rag import smalltalk
from app.rag.smalltalk import classify_smalltalk, detect_smalltalk


@pytest.mark.parametrize(
    "question,kind",
    [
        ("你好", "greeting"),
        ("您好！", "greeting"),
        ("在吗？", "greeting"),
        ("Hello", "greeting"),
        ("谢谢", "thanks"),
        ("多谢了", "thanks"),
        ("好的", "thanks"),
        ("你能做什么", "who"),
        ("帮助", "who"),
        ("再见", "bye"),
    ],
)
def test_classify_smalltalk_hits(question, kind):
    assert classify_smalltalk(question) == kind


@pytest.mark.parametrize(
    "question",
    [
        "你好，理财产品能不能提前赎回",
        "谢谢，那处罚措施是什么",
        "你好请问反洗钱客户身份识别记录保存多久",
        "理财产品销售对风险承受能力评估有什么要求",
        "存款准备金率调整对银行有什么影响",
        "",
        "   ",
    ],
)
def test_classify_smalltalk_misses(question):
    assert classify_smalltalk(question) is None


def test_detect_smalltalk_returns_reply_text():
    reply = detect_smalltalk("你好")
    assert reply and "金融制度" in reply


def test_smalltalk_switch_off_disables_shortcut(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "smalltalk_shortcut_enabled", False)
    assert detect_smalltalk("你好") is None
    monkeypatch.setattr(settings, "smalltalk_shortcut_enabled", True)
    assert detect_smalltalk("你好") is not None


def test_replies_cover_all_kinds():
    assert set(smalltalk.REPLIES) == {"greeting", "thanks", "who", "bye"}
