"""寒暄 / 能力咨询的快速通道（首 token 优化 ③，docs/05 §2 前移判定）。

「你好」「谢谢」这类输入既不需要检索制度库，也不该为它付出
「扩展 + 混合检索 + LLM 首 token」的 1~2 秒；更糟的是它会被检索引擎
当成短查询，抓回一批不相关的条文并显示在证据面板里。

匹配规则刻意做得很窄：整句去标点后**完全等于**寒暄话术才命中，
且长度不超过 12 字，避免「你好，理财产品能不能提前赎回」被误判。
命中后由 QaService 直接回固定话术（毫秒级），不进检索、不调模型。
"""
from __future__ import annotations

import re
from typing import Optional

from app.core.config import settings

#: 去掉空白与常见标点后再做整句匹配
_STRIP = re.compile(r"[\s,，。.!！?？~～、:：;；'\"“”‘’()（）\[\]【】]+")

_GREETING = re.compile(
    r"^(你好|您好|hi|hello|hey|嗨|在吗|在不在|有人吗|早上好|上午好|下午好|晚上好)+$",
    re.IGNORECASE,
)
_THANKS = re.compile(
    r"^(谢谢|多谢|感谢|谢了|多谢了|谢谢了|thanks|thankyou|thx|好的|好|ok|okay|收到|明白了|懂了)+$",
    re.IGNORECASE,
)
_WHO = re.compile(
    r"^(你是谁|你是什么|你能做什么|你会什么|你能干什么|有什么功能|能帮我做什么|怎么用|如何使用|使用说明|帮助|help)+$",
    re.IGNORECASE,
)
_BYE = re.compile(r"^(再见|拜拜|bye|goodbye|下次见|回头见)+$", re.IGNORECASE)

_GREETING_REPLY = (
    "你好，我是金融制度问答助手。可以问我银行、理财、信贷、反洗钱等制度问题，"
    "例如「理财产品销售对风险承受能力评估有什么要求」。\n\n"
    "回答里引用的条文会列在右侧证据面板，点正文角标可以直接定位到对应条款。"
)
_THANKS_REPLY = "不客气。如果还要查其它制度条款，直接问我就行。"
_WHO_REPLY = (
    "我负责从已入库的金融监管制度里检索条文并作答：先按你的问题检索相关条款，"
    "再依据条款生成回答，并把引用的原文列在右侧证据面板。\n\n"
    "支持多轮追问，例如先问「理财产品销售有哪些要求」，再接着问「那处罚措施呢」。"
)
_BYE_REPLY = "再见，有制度问题随时来问。"

#: 与检测规则一一对应的固定话术
REPLIES = {
    "greeting": _GREETING_REPLY,
    "thanks": _THANKS_REPLY,
    "who": _WHO_REPLY,
    "bye": _BYE_REPLY,
}


def classify_smalltalk(question: str) -> Optional[str]:
    """返回 'greeting' / 'thanks' / 'who' / 'bye'，不是寒暄则返回 None。"""
    if not settings.smalltalk_shortcut_enabled:
        return None
    text = _STRIP.sub("", question or "")
    if not text or len(text) > 12:
        return None
    if _GREETING.match(text):
        return "greeting"
    if _THANKS.match(text):
        return "thanks"
    if _WHO.match(text):
        return "who"
    if _BYE.match(text):
        return "bye"
    return None


def detect_smalltalk(question: str) -> Optional[str]:
    """命中寒暄时返回应答话术，否则 None（供 QaService 短路使用）。"""
    kind = classify_smalltalk(question)
    if kind is None:
        return None
    return REPLIES[kind]
