"""拒答后的「无覆盖」识别（docs/05 §5.1）。

为什么要单独判一次：库里没有某主题时，混合检索仍会返回「字面相近、主题无关」
的条文（问「非银行支付机构条例」，召回的是《商业银行资本管理办法》第二十九条），
旧逻辑把这类结果当「部分命中」追加进答案并给出 52 分——用户读不到答案，还被一堆
无关条文干扰，而分数又暗示「只差一点」。真正该区分的是两种拒答：

  · 库里根本没有这个主题（无覆盖）→ 明确说明，不给分数，也不给无关条文；
  · 库里有相关条文、只是这次没答上（部分命中）→ 保留条文清单供用户改写提问。

判定式：问题去掉停用词/口语词/单字后的**内容串**，取其 4-gram 集合，看有多少
gram 出现在证据文本里（NFKC + 小写 + 去空白标点后做子串包含）。命中率低于阈值
且问题内容足够长 → 判无覆盖。

为什么不用关键词命中率：jieba 切不出「非银行支付机构」这类跨词长实体（实测切成
非银行/支付/机构），"核心长词命中"永远是 0，会把有覆盖的问题也判成无覆盖；
4-gram 直接作用在字符上，不受分词边界影响，也不依赖词典。

保守原则：只在**模型自己已经拒答**之后调用，且问题内容不足 `coverage_min_question_chars`
个字时不下判断（`decided=False`，按有覆盖处理），宁可少判，不误判可答问题。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from app.core.config import settings
from app.rag.query_rewriter import (
    COLLOQUIAL_STOPWORDS,
    FINANCE_TERMS,
    STOPWORDS,
)
from app.rag.types import RetrievedItem

try:  # 与 query_rewriter 保持同一分词器；jieba 缺失时退化为正则切分
    import jieba
except ImportError:  # pragma: no cover
    jieba = None  # type: ignore

#: 去空白与标点；\w 在 str 模式下包含中文，因此 \W 只剩标点/符号
_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)

#: 提问里的纯填充词（不进内容串，否则会稀释 4-gram 命中率）
_FILLERS = {
    "现在", "目前", "当前", "最近", "主要", "重点", "知道", "想知道", "想", "看看",
    "请问", "帮我", "麻烦", "谢谢", "求", "问", "一下", "具体", "一般", "通常",
}

#: 证据文本里参与匹配的字段（内容类算子串命中，标题类提供主题信号）
_EVIDENCE_FIELDS = (
    "doc_title", "title", "doc_no", "article_no", "chapter_no",
    "raw_content", "content",
)


@dataclass
class CoverageResult:
    """一次覆盖判定的结果（供日志与单元测试观察）。"""

    covered: bool
    decided: bool
    containment: float = 0.0
    gram: int = 4
    grams_total: int = 0
    grams_hit: int = 0
    content: str = ""
    missing_terms: List[str] = field(default_factory=list)
    reason: str = ""

    def as_dict(self) -> dict:
        return {
            "covered": self.covered,
            "decided": self.decided,
            "containment": round(self.containment, 4),
            "grams": f"{self.grams_hit}/{self.grams_total}",
            "missing_terms": list(self.missing_terms),
            "reason": self.reason,
        }


def _norm(text: str) -> str:
    """NFKC + 小写 + 去空白标点，得到可直接做子串匹配的表层文本。"""
    return _PUNCT_RE.sub("", unicodedata.normalize("NFKC", text or "").lower())


def _content_tokens(question: str) -> List[str]:
    """问题的内容词（保序、去重由拼接自然完成）：去停用词、口语词、单字与填充词。"""
    question = unicodedata.normalize("NFKC", question or "")
    if not question:
        return []
    if jieba is not None:
        words = list(jieba.cut(question))
    else:  # pragma: no cover - 兜底：按非中文切分 + 汉字串整体保留
        words = re.findall(r"[A-Za-z0-9%]+|[\u4e00-\u9fa5]+", question)

    tokens: List[str] = []
    for word in words:
        word = _norm(word)
        if len(word) < 2 or word in _FILLERS:
            continue
        if word in FINANCE_TERMS or word.upper() in FINANCE_TERMS:
            tokens.append(word)
            continue
        if word in STOPWORDS or word in COLLOQUIAL_STOPWORDS:
            continue
        tokens.append(word)
    return tokens


def question_content(question: str) -> str:
    """问题内容串（保序拼接），如「我现在想知道非银行支付机构条例主要监管要求」
    →「非银行支付机构条例监管」。"""
    return "".join(_content_tokens(question))


def _evidence_text(items: Sequence[RetrievedItem]) -> str:
    parts: List[str] = []
    for item in items:
        for name in _EVIDENCE_FIELDS:
            value = getattr(item, name, None)
            if value:
                parts.append(str(value))
    return _norm("\n".join(parts))


def _grams(content: str, gram: int) -> set:
    if len(content) < gram:
        return set()
    return {content[i : i + gram] for i in range(len(content) - gram + 1)}


def assess(
    question: str,
    items: Sequence[RetrievedItem],
    keywords: Optional[Sequence[str]] = None,
    *,
    gram: Optional[int] = None,
    min_containment: Optional[float] = None,
    min_question_chars: Optional[int] = None,
) -> CoverageResult:
    """判断「库里有没有这个主题」。

    返回 `decided=False` 表示无法判断（检查关闭 / 问题太短 / 无内容词），
    调用方应按「有覆盖」处理。
    """
    gram = int(gram if gram is not None else settings.coverage_gram)
    min_containment = float(
        min_containment
        if min_containment is not None
        else settings.coverage_min_containment
    )
    min_question_chars = int(
        min_question_chars
        if min_question_chars is not None
        else settings.coverage_min_question_chars
    )
    gram = max(gram, 2)

    content = question_content(question)
    if not settings.coverage_check_enabled:
        # 关闭检查：不下判断，调用方按「有覆盖」处理（保持旧的部分命中行为）
        return CoverageResult(True, False, content=content, reason="disabled")
    if len(content) < min_question_chars:
        return CoverageResult(True, False, content=content, reason="too_short")
    grams = _grams(content, gram)
    if not grams:
        return CoverageResult(True, False, content=content, reason="too_short")

    evidence = _evidence_text(items)
    hit = sum(1 for g in grams if g in evidence)
    containment = hit / len(grams)

    missing: List[str] = []
    content_terms = set(_content_tokens(question))
    for term in keywords or ():
        term_norm = _norm(term)
        # 只报「真的进了内容串、但证据里没有」的主题词，避免把「主要/知道」这类
        # 填充词写进说明文案（它们是关键词抽取的产物，不是缺失的主题）
        if len(term_norm) < 2 or term_norm not in content_terms:
            continue
        if term_norm not in evidence:
            missing.append(term_norm)
    covered = containment >= min_containment
    return CoverageResult(
        covered=covered,
        decided=True,
        containment=containment,
        gram=gram,
        grams_total=len(grams),
        grams_hit=hit,
        content=content,
        missing_terms=missing[:3],
        reason="covered" if covered else "no_coverage",
    )
