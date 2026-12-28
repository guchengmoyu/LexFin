"""文档细分标签与提问路由（软过滤）。

设计要点：
- 一个文档可同时属于多个细分标签（多标签），标签存放在 document.subcategories（逗号分隔）。
- 提问先按金融术语规则路由到标签（毫秒级，不调 LLM）；命中才启用软过滤。
- 软过滤只用于收窄候选并加权，检索结果不足时由调用方/检索层回退全库，避免误路由导致无答案。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

# code -> (kb_id, 中文名)
TAXONOMY: Dict[str, Tuple[int, str]] = {
    # 银行 / 非银
    "capital_risk": (1, "资本与风险监管"),
    "liquidity_deposit": (1, "流动性与存款保险"),
    "credit_business": (1, "信贷业务"),
    "governance_related": (1, "公司治理与关联交易"),
    "compliance_risk": (1, "合规与操作风险"),
    "consumer_protection": (1, "消费者权益保护"),
    "banking_law": (1, "银行法律制度"),
    "wealth_management": (1, "理财与代销"),
    # 证券
    "issuance": (2, "发行与承销"),
    "listed_company": (2, "上市公司与信息披露"),
    "trading_suitability": (2, "交易与适当性"),
    "institution_risk": (2, "证券机构与风控"),
    "fund": (2, "证券投资基金"),
    "securities_law": (2, "证券法律制度"),
    "enforcement": (2, "证券法律责任"),
    # 保险
    "solvency_investment": (3, "偿付能力与资金运用"),
    "product_sales": (3, "产品与销售"),
    "intermediary_reinsurance": (3, "中介与再保险"),
    "insurance_law": (3, "保险法律制度"),
    "agriculture": (3, "农业保险"),
}

# 文档打标规则：标题关键词 -> 标签（按 kb 归属过滤，避免跨库误标）
DOC_RULES: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = [
    (("资本管理办法", "杠杆率", "大额风险暴露", "风险分类"), ("capital_risk",)),
    (("流动性风险管理办法", "流动性覆盖率", "存款保险"), ("liquidity_deposit",)),
    (("固定资产贷款", "流动资金贷款", "个人贷款", "互联网贷款"), ("credit_business",)),
    (("关联交易", "信托公司管理办法", "信托公司股权", "公司治理", "信托法"), ("governance_related",)),
    (("合规管理办法", "操作风险", "全面风险管理", "反洗钱", "非法集资"), ("compliance_risk",)),
    (("消费者权益保护", "产品适当性", "金融消费投诉"), ("consumer_protection",)),
    (("商业银行法", "银行业监督管理法", "中国人民银行法"), ("banking_law",)),
    (("理财业务", "托管业务", "资产管理产品信息披露"), ("wealth_management",)),
    (("首次公开发行", "上市公司证券发行", "证券发行与承销"), ("issuance",)),
    (("上市公司信息披露",), ("listed_company",)),
    (("证券经纪业务", "投资者适当性"), ("trading_suitability",)),
    (("风险控制指标", "证券公司监督管理条例", "私募资产管理"), ("institution_risk",)),
    (("证券投资基金法", "私募投资基金"), ("fund",)),
    (("中华人民共和国证券法", "信托法"), ("securities_law",)),
    (("证券市场禁入",), ("enforcement",)),
    (("偿付能力管理规定", "保险资金运用", "保险保障基金", "资产负债管理"), ("solvency_investment",)),
    (("健康保险", "人身保险产品信息披露", "保险条款和保险费率", "保险销售行为", "互联网保险", "金融消费投诉", "资产管理产品信息披露"), ("product_sales",)),
    (("保险代理人", "再保险"), ("intermediary_reinsurance",)),
    (("保险法", "保险公司管理规定"), ("insurance_law",)),
    (("农业保险",), ("agriculture",)),
]

# 提问路由规则：术语 -> 标签（长词优先匹配，避免「保险」这类泛词误路由）
QUERY_RULES: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = [
    (("流动性覆盖率", "流动性风险", "流动性比例", "LCR", "NSFR", "净稳定资金", "存款保险"), ("liquidity_deposit",)),
    (("资本充足率", "资本管理办法", "杠杆率", "风险加权资产", "大额风险暴露", "风险分类", "拨备"), ("capital_risk",)),
    (("固定资产贷款", "流动资金贷款", "个人贷款", "受托支付", "贷款用途"), ("credit_business",)),
    (("关联交易", "关联方", "信托", "股东资格"), ("governance_related",)),
    (("首席合规官", "合规管理", "操作风险", "关键风险指标", "业务连续性", "反洗钱", "客户尽职调查"), ("compliance_risk",)),
    (("消费者权益", "投诉处理"), ("consumer_protection",)),
    (("商业银行法", "银行业监督管理法", "中国人民银行法", "货币政策"), ("banking_law",)),
    (("理财业务", "理财产品", "理财子公司", "净值型"), ("wealth_management",)),
    (("首次公开发行", "IPO", "注册制", "上市审核", "保荐", "承销", "战略配售", "超额配售"), ("issuance",)),
    # 机构主体词：避免「证券公司的流动性覆盖率」被单路由到银行库
    (("证券公司",), ("institution_risk",)),
    (("基金公司", "基金管理公司"), ("fund",)),
    (("保险公司", "保险机构"), ("insurance_law",)),
    (("上市公司信息披露", "定期报告", "临时报告"), ("listed_company",)),
    (("证券经纪", "投资者适当性"), ("trading_suitability",)),
    (("风险控制指标", "净资本", "证券公司监督管理", "私募资管", "资产管理计划"), ("institution_risk",)),
    (("基金法", "基金管理人", "基金托管人", "基金份额"), ("fund",)),
    (("证券法",), ("securities_law",)),
    (("市场禁入", "证券市场禁入"), ("enforcement",)),
    (("偿付能力", "保险资金运用", "保险保障基金"), ("solvency_investment",)),
    (("健康保险", "人身保险", "产品信息披露", "保险费率", "保险条款", "销售行为", "互联网保险"), ("product_sales",)),
    (("保险代理人", "再保险"), ("intermediary_reinsurance",)),
    (("保险公司管理规定", "保险公司设立", "保险法"), ("insurance_law",)),
    (("农业保险",), ("agriculture",)),
]


def assign_subcategories(kb_id: int, title: str, keywords: str = "") -> List[str]:
    """按标题（+关键词）为文档打多标签；只保留本库标签。"""
    text = f"{title or ''} {keywords or ''}"
    out: List[str] = []
    for terms, codes in DOC_RULES:
        if not any(term in text for term in terms):
            continue
        for code in codes:
            if TAXONOMY.get(code, (None,))[0] == kb_id and code not in out:
                out.append(code)
    return out


@dataclass
class RouteDecision:
    kb_ids: Optional[List[int]] = None
    subcategories: List[str] = field(default_factory=list)
    matched_terms: List[str] = field(default_factory=list)
    confidence: str = "none"

    @property
    def enabled(self) -> bool:
        return bool(self.subcategories)


def route_question(
    question: str,
    kb_ids: Optional[Sequence[int]] = None,
) -> RouteDecision:
    """把提问路由到细分标签；无命中则不启用过滤（全库检索）。"""
    from app.rag.synonyms import apply_synonyms  # 复用口语→术语归一

    normalized = apply_synonyms(question or "", append=False)
    text = f"{question or ''} {normalized}"
    matched_terms: List[str] = []
    codes: List[str] = []
    for terms, rule_codes in QUERY_RULES:
        hit = [t for t in terms if t in text]
        if not hit:
            continue
        matched_terms.extend(hit)
        for code in rule_codes:
            if code not in codes:
                codes.append(code)

    if not codes:
        return RouteDecision(kb_ids=list(kb_ids) if kb_ids else None)

    allowed_kbs = {int(k) for k in kb_ids} if kb_ids else None
    if allowed_kbs is not None:
        codes = [c for c in codes if TAXONOMY[c][0] in allowed_kbs]
    routed_kbs = sorted({TAXONOMY[c][0] for c in codes})
    if not codes:
        return RouteDecision(kb_ids=list(kb_ids) if kb_ids else None)

    confidence = "high" if any(len(t) >= 4 for t in matched_terms) else "medium"
    return RouteDecision(
        kb_ids=routed_kbs if not kb_ids else list(kb_ids),
        subcategories=codes,
        matched_terms=matched_terms,
        confidence=confidence,
    )
